from __future__ import annotations
import subprocess
import struct
import threading
from traceback import format_exc
from enum import IntEnum
import socketio
import time
import asyncio
import signal
from asyncio import Queue
import ctypes
from pathlib import Path
import sys
import json
from robot_config import ROBOT_ID, ROBOT_NAME, SERVER_URL, ROBOT_VERSION, is_v1
try:
    import psutil
except ImportError:
    subprocess.run(['sudo', 'pip', 'install', 'psutil', '--break-system-packages'], capture_output=True, text=True)
    import psutil
try:
    from aiortc import RTCPeerConnection, RTCSessionDescription, RTCIceCandidate, RTCDataChannel, RTCConfiguration
except ImportError:
    subprocess.run(['sudo', 'pip', 'install', 'aiortc', '--break-system-packages'], capture_output=True, text=True)
    from aiortc import RTCPeerConnection, RTCSessionDescription, RTCIceCandidate, RTCDataChannel, RTCConfiguration
try:
    from packaging.version import Version
except ImportError:
    subprocess.run(['sudo', 'pip', 'install', 'packaging', '--break-system-packages'], capture_output=True, text=True)
    from packaging.version import Version


import cv2

if is_v1():
    from findee_v1 import Findee
else:
    from findee import Findee

findee = Findee()
findee.set_oled_status("Booting...")
time.sleep(0.5)

# 서버 연결 객체
sio = socketio.Client()
current_version = Version(ROBOT_VERSION)

#region 스레드 관리
class ThreadManager:
    def __init__(self, thread: threading.Thread):
        self.thread: threading.Thread = thread
        self.stop_flag: bool = False

session_threads: dict[str, ThreadManager] = {}

def check_stop_flag(session_id: str):
    """세션별 중지 플래그를 확인하는 데코레이터. exec_code 내부에서 사용."""
    def decorator(func):
        def wrapper(*args, **kwargs):
            if session_id in session_threads and session_threads[session_id].stop_flag:
                return
            return func(*args, **kwargs)
        return wrapper
    return decorator
#endregion

#region ctypes 최적화
_async_exc_func = ctypes.pythonapi.PyThreadState_SetAsyncExc
_async_exc_func.argtypes = [ctypes.c_ulong, ctypes.py_object]
_async_exc_func.restype = ctypes.c_int

def _raise_exception_in_thread(thread: threading.Thread, exc_type=SystemExit) -> bool:
    if thread is None or not thread.is_alive():
        return False
    tid = ctypes.c_ulong(thread.ident)
    res = _async_exc_func(tid, ctypes.py_object(exc_type))
    if res > 1:
        _async_exc_func(tid, ctypes.py_object(0))
        return False
    return res == 1
#endregion

#region Error code
class ErrCode(IntEnum):
    WRTC_WORKER = 0x0001
    WRTC_WORKER_START = 0x0002
    WRTC_OFFER = 0x0003
    WRTC_OFFER_QUEUE = 0x0004
    WRTC_IMAGE_IO = 0x0005
    IMG_NOT_NUMPY = 0x0006
    WRTC_TEXT_IO = 0x0007
    WRTC_CANDIDATE_QUEUE = 0x0008
    WRTC_CANDIDATE_EXTRACT = 0x0009
    WRTC_CANDIDATE_HANDLE = 0x0010
#endregion

#region WebRTC 초기화
webrtc_task_queue = Queue()

class WebRTC_Manager:
    def __init__(self, connection: RTCPeerConnection):
        self.connection: RTCPeerConnection = connection
        self.data_channel: RTCDataChannel | None = None
        self.candidate_queue: list = []  # ICE candidate 큐 (setRemoteDescription 전에 도착한 candidate 저장)
        self.remote_description_set: bool = False  # Remote description 설정 완료 플래그

webrtc_loop = asyncio.new_event_loop()
webrtc_sessions: dict[str, WebRTC_Manager] = {}

# 위젯 데이터 저장소
PID_Wdata: dict[str, dict] = {}  # {"위젯이름": {"p": 1.0, "i": 0.5, "d": 0.2}}
Slider_Wdata: dict[str, list] = {}  # {"위젯이름": [10, 20, 30]}
# 모바일 명령 저장 (세션별 최신 명령만)
Last_Command: dict[str, tuple] = {}  # {"session_id": (x, y)} - signed int8 각각
#endregion

#region WebRTC 워커 및 초기화
def _webrtc_parse_offer(d): return (d.get('session_id'), d.get('offer')) if (d.get('session_id') and d.get('offer')) else None
def _webrtc_parse_candidate(d): return (d.get('session_id'), d.get('candidate')) if (d.get('session_id') and d.get('candidate')) else None
def _webrtc_parse_send_image(d): return (d.get('session_id'), d.get('image_bytes'), d.get('widget_id')) if (d.get('session_id') and d.get('image_bytes') and d.get('widget_id')) else None
def _webrtc_parse_send_text(d): return (d.get('session_id'), d.get('text'), d.get('widget_id')) if (d.get('session_id') and d.get('text') and d.get('widget_id')) else None
def _webrtc_parse_system_info(d): return (d.get('session_id'),) if d.get('session_id') else None

async def webrtc_worker():
    asyncio.set_event_loop(webrtc_loop)
    # (parser, coro_fn). 런타임에 정의해 순환 참조 방지.
    task_handlers = {
        'offer': (_webrtc_parse_offer, handle_webrtc_offer),
        'candidate': (_webrtc_parse_candidate, handle_webrtc_ice_candidate),
        'send_image': (_webrtc_parse_send_image, send_image_via_webrtc),
        'send_text': (_webrtc_parse_send_text, send_text_via_webrtc),
        'send_system_info': (_webrtc_parse_system_info, send_system_info_via_webrtc),
    }

    while True:
        try:
            task_type, data = await webrtc_task_queue.get()

            if task_type == 'shutdown':
                # WebRTC 세션 정리 (해당 루프에서 실행해 스레드 안전)
                if webrtc_sessions:
                    tasks = [s.connection.close() for s in webrtc_sessions.values()]
                    await asyncio.gather(*tasks, return_exceptions=True)
                    webrtc_sessions.clear()
                break

            handler = task_handlers.get(task_type)
            if not handler:
                continue
            parse_fn, coro_fn = handler
            args = parse_fn(data)
            if args is not None:
                asyncio.create_task(coro_fn(*args))

        except Exception:
            print(ErrCode.WRTC_WORKER)

def start_webrtc_loop():
    webrtc_loop.run_until_complete(webrtc_worker())
#endregion

#region WebRTC 시그널링 (연결 설정)
async def _apply_queued_ice_candidates(session: WebRTC_Manager, pc: RTCPeerConnection) -> None:
    """setRemoteDescription 전에 도착한 ICE candidate를 pc에 추가."""
    if not session.candidate_queue:
        return
    for candidate_dict in session.candidate_queue:
        try:
            candidate_str = candidate_dict.get('candidate', '')
            if candidate_str:
                candidate = create_ice_candidate(
                    candidate_str,
                    sdp_mid=candidate_dict.get('sdpMid'),
                    sdp_m_line_index=candidate_dict.get('sdpMLineIndex')
                )
                if candidate:
                    await pc.addIceCandidate(candidate)
        except Exception:
            pass
    session.candidate_queue = []

async def _create_and_emit_answer(pc: RTCPeerConnection, session_id: str) -> None:
    """Answer 생성 후 로컬에 설정하고 서버로 전송."""
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)
    sio.emit('webrtc_answer', {
        'answer': {'type': pc.localDescription.type, 'sdp': pc.localDescription.sdp},
        'session_id': session_id
    })

@sio.event
def webrtc_offer(data):
    try:
        webrtc_loop.call_soon_threadsafe(webrtc_task_queue.put_nowait, ('offer', data))
    except Exception:
        print(ErrCode.WRTC_OFFER_QUEUE)

async def handle_webrtc_offer(session_id, offer_dict):
    try:
        # 기존 연결이 있으면 정리
        old_session = webrtc_sessions.get(session_id)
        if old_session:
            await old_session.connection.close()
            del webrtc_sessions[session_id]

        # 새로운 피어 연결 생성
        configuration = RTCConfiguration(iceServers=[])
        pc = RTCPeerConnection(configuration=configuration)
        webrtc_sessions[session_id] = WebRTC_Manager(pc)

        # 데이터 채널 이벤트 처리
        @pc.on("datachannel")
        def on_datachannel(channel: RTCDataChannel):
            webrtc_sessions[session_id].data_channel = channel

            # 시스템 정보 전송 루프 시작
            async def system_info_loop():
                while session_id in webrtc_sessions:
                    session = webrtc_sessions.get(session_id)
                    if session and session.data_channel and session.data_channel.readyState == 'open':
                        try:
                            webrtc_loop.call_soon_threadsafe(
                                webrtc_task_queue.put_nowait,
                                ('send_system_info', {'session_id': session_id})
                            )
                        except Exception:
                            pass
                    await asyncio.sleep(1.0)  # 1초마다 전송

            asyncio.create_task(system_info_loop())

            @channel.on("message")
            def on_message(message):
                try:
                    # 바이너리 데이터인 경우 (2바이트 명령: X, Y)
                    if isinstance(message, bytes) and len(message) >= 2:
                        # signed int8로 파싱 (X, Y)
                        x_value, y_value = struct.unpack('bb', message[:2])
                        Last_Command[session_id] = (x_value, y_value)
                        return

                    # JSON 문자열로 전송된 위젯 데이터 파싱
                    data = json.loads(message)
                    widget_type = data.get('type')
                    widget_id = data.get('widget_id')

                    if not widget_id:
                        return

                    if widget_type == "pid_update":
                        update_pid_data(widget_id, data.get('p', 0.0), data.get('i', 0.0), data.get('d', 0.0))
                    elif widget_type == "slider_update":
                        update_slider_data(widget_id, data.get('values', []))
                except json.JSONDecodeError:
                    # JSON이 아닌 경우 무시 (이미지/텍스트 데이터일 수 있음)
                    pass
                except Exception as e:
                    print(f"위젯 데이터 수신 오류: {e}")

        # ICE candidate 이벤트 처리
        @pc.on("icecandidate")
        def on_ice_candidate(candidate):
            if candidate:
                candidate_str = candidate.candidate
                sio.emit('webrtc_ice_candidate', {
                    'candidate': {
                        'candidate': candidate_str,
                        'sdpMLineIndex': candidate.sdpMLineIndex,
                        'sdpMid': candidate.sdpMid
                    },
                    'session_id': session_id
                })
            else:
                sio.emit('webrtc_ice_candidate', {
                    'candidate': None,
                    'session_id': session_id
                })

        # 연결 상태 변경 모니터링
        @pc.on("connectionstatechange")
        def on_connection_state_change():
            if pc.connectionState == "failed" or pc.connectionState == "closed":
                # 연결 실패 시 정리
                if session_id in webrtc_sessions:
                    del webrtc_sessions[session_id]

        # ICE 수집 상태 변경 모니터링
        @pc.on("icegatheringstatechange")
        def on_ice_gathering_state_change():
            if pc.iceGatheringState == "complete" and pc.localDescription:
                extract_and_send_candidates_from_sdp(pc.localDescription.sdp, session_id)

        # Offer 설정
        offer = RTCSessionDescription(sdp=offer_dict['sdp'], type=offer_dict['type'])
        await pc.setRemoteDescription(offer)

        session = webrtc_sessions[session_id]
        session.remote_description_set = True

        await _apply_queued_ice_candidates(session, pc)
        await _create_and_emit_answer(pc, session_id)
    except Exception:
        print(ErrCode.WRTC_OFFER)

@sio.event
def webrtc_ice_candidate(data):
    try:
        webrtc_loop.call_soon_threadsafe(webrtc_task_queue.put_nowait, ('candidate', data))
    except Exception:
        print(ErrCode.WRTC_CANDIDATE_QUEUE)

async def handle_webrtc_ice_candidate(session_id, candidate_dict):
    try:
        session = webrtc_sessions.get(session_id)
        if not session:
            return

        candidate_str = candidate_dict.get('candidate', '')
        if not candidate_str:
            return

        # Remote description 체크
        if not session.remote_description_set:
            # 큐에 저장
            session.candidate_queue.append(candidate_dict)
            return

        # Remote description이 설정되었으면 바로 추가
        try:
            candidate = create_ice_candidate(
                candidate_str,
                sdp_mid=candidate_dict.get('sdpMid'),
                sdp_m_line_index=candidate_dict.get('sdpMLineIndex')
            )
            if candidate:
                await session.connection.addIceCandidate(candidate)
        except Exception:
            pass  # 일부 candidate 실패는 정상

    except Exception:
        print(ErrCode.WRTC_CANDIDATE_HANDLE)
#endregion

#region WebRTC ICE Candidate 처리
def extract_and_send_candidates_from_sdp(sdp: str, session_id: str):
    """SDP에서 ICE candidate를 추출하여 브라우저로 전송 (aiortc는 Trickle ICE 미지원)"""
    try:
        # SDP에서 candidate 라인 찾기 (a=candidate: 제거하면서 바로 추출)
        candidate_lines = [line[2:] for line in sdp.split('\n') if line.startswith('a=candidate:')]

        if not candidate_lines:
            return

        # 각 candidate 전송 (파싱 없이 그대로 전송)
        for candidate_str in candidate_lines:
            try:
                # 최소 길이 검증만 (파싱 불필요 - 브라우저에서 파싱함)
                if len(candidate_str) < 20:
                    continue

                sio.emit('webrtc_ice_candidate', {
                    'candidate': {'candidate': candidate_str, 'sdpMLineIndex': 0, 'sdpMid': '0'},
                    'session_id': session_id
                })
            except Exception:
                pass  # 개별 candidate 실패는 무시

        # candidate 수집 완료 신호 전송
        sio.emit('webrtc_ice_candidate', {'candidate': None, 'session_id': session_id})
    except Exception:
        print(ErrCode.WRTC_CANDIDATE_EXTRACT)

def create_ice_candidate(candidate_str, sdp_mid=None, sdp_m_line_index=None):
    """SDP candidate 문자열을 파싱하여 RTCIceCandidate 객체 생성"""
    try:
        if not candidate_str or not isinstance(candidate_str, str):
            return None

        # candidate: 접두사 제거
        if candidate_str.startswith('candidate:'): candidate_str = candidate_str[10:]
        parts = candidate_str.strip().split()
        if len(parts) < 8:
            return None

        foundation = parts[0]
        component = int(parts[1])
        protocol = parts[2].upper()
        priority = int(parts[3])
        ip = parts[4]
        port = int(parts[5])

        # 한 번의 루프로 typ, raddr, rport 찾기
        typ = 'host'  # 기본값
        related_address = None
        related_port = None

        for i, part in enumerate(parts):
            if part == 'typ' and i + 1 < len(parts):
                typ = parts[i + 1]
            elif part == 'raddr' and i + 1 < len(parts):
                related_address = parts[i + 1]
            elif part == 'rport' and i + 1 < len(parts):
                related_port = int(parts[i + 1])

        return RTCIceCandidate(
            foundation=foundation,
            component=component,
            protocol=protocol,
            priority=priority,
            ip=ip,
            port=port,
            type=typ,
            relatedAddress=related_address,
            relatedPort=related_port,
            sdpMid=sdp_mid,
            sdpMLineIndex=sdp_m_line_index
        )
    except Exception:
        return None
#endregion

#region WebRTC 데이터 전송
# 바이너리 프로토콜: [타입(1)][widget_id 길이(1)][widget_id(가변)][페이로드(가변)] — 타입 0x01=image, 0x02=text
def _get_open_data_channel(session_id: str):
    """세션의 열린 DataChannel 반환, 없거나 닫혀 있으면 None."""
    session = webrtc_sessions.get(session_id)
    if not session or not session.data_channel or session.data_channel.readyState != 'open':
        return None
    return session.data_channel

def _webrtc_header(type_byte: int, widget_id: str) -> bytes:
    """위젯 전송용 헤더 바이트 생성."""
    widget_id_bytes = widget_id.encode('utf-8')
    return bytes([type_byte, len(widget_id_bytes)]) + widget_id_bytes

async def send_image_via_webrtc(session_id, image_bytes, widget_id):
    try:
        channel = _get_open_data_channel(session_id)
        if not channel:
            return
        channel.send(_webrtc_header(0x01, widget_id) + image_bytes)
    except Exception:
        pass

async def send_text_via_webrtc(session_id, text, widget_id):
    try:
        channel = _get_open_data_channel(session_id)
        if not channel:
            return
        channel.send(_webrtc_header(0x02, widget_id) + text.encode('utf-8'))
    except Exception:
        pass

async def send_system_info_via_webrtc(session_id):
    """시스템 정보를 WebRTC DataChannel로 전송"""
    try:
        channel = _get_open_data_channel(session_id)
        if not channel:
            return

        # 시스템 정보 수집
        cpu_percent = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory()
        ram_percent = memory.percent
        ram_used = memory.used / (1024**3)  # GB
        ram_total = memory.total / (1024**3)  # GB

        # 온도 정보 (라즈베리파이)
        temp = None
        try:
            with open('/sys/class/thermal/thermal_zone0/temp', 'r') as f:
                temp_raw = int(f.read().strip())
                temp = temp_raw / 1000.0  # 섭씨
        except:
            pass

        # JSON 형식으로 전송
        system_info = {
            'type': 'system_info',
            'cpu_percent': round(cpu_percent, 1),
            'ram_percent': round(ram_percent, 1),
            'ram_used': round(ram_used, 2),
            'ram_total': round(ram_total, 2),
            'temp': round(temp, 1) if temp else None
        }

        channel.send(json.dumps(system_info))
    except Exception:
        pass
#endregion

#region SocketIO 이벤트 핸들러 (서버 연결)
@sio.event
def connect():
    # 로봇 > 서버
    findee.set_oled_status("Connecting...")
    sio.emit('robot_connected', {'robot_id': ROBOT_ID, 'robot_name': ROBOT_NAME, 'robot_version': ROBOT_VERSION})

@sio.event
def robot_registered(data):
    if data.get('success'):
        findee.set_oled_status("Connected !")
        time.sleep(1)
        findee.set_oled_status("")
    else:
        findee.set_oled_status(f"Fail:{data.get('error')}")

@sio.event
def disconnect():
    findee.set_oled_status("Disconnected...")
    def reconnect_loop():
        while not sio.connected:
            try:
                time.sleep(5)
                if not sio.connected:
                    sio.connect(SERVER_URL)
            except Exception:
                pass
    threading.Thread(target=reconnect_loop, daemon=True).start()
#endregion

#region 위젯 데이터 접근 함수
def update_pid_data(widget_id: str, p: float, i: float, d: float) -> None:
    """PID 위젯 데이터 갱신 (WebRTC/SocketIO 공통)."""
    PID_Wdata[widget_id] = {"p": float(p), "i": float(i), "d": float(d)}

def update_slider_data(widget_id: str, values: list) -> None:
    """Slider 위젯 데이터 갱신 (WebRTC/SocketIO 공통)."""
    if isinstance(values, list):
        Slider_Wdata[widget_id] = values

def get_pid(widget_id: str) -> tuple[float | None, float | None, float | None]:
    """PID 위젯 데이터 가져오기"""
    data = PID_Wdata.get(widget_id)
    if data:
        return data['p'], data['i'], data['d']
    return None, None, None

def get_slider(widget_id: str) -> list:
    """Slider 위젯 데이터 가져오기 (항상 배열)"""
    return Slider_Wdata.get(widget_id, [])

def get_command(session_id: str = None) -> tuple:
    """모바일 명령 가져오기 (2바이트: X, Y) - 최신 명령만 반환
    Args:
        session_id: 세션 ID (None이면 첫 번째 세션 사용)
    Returns:
        tuple: (x, y) - signed int8 각각, 범위 -128~127
               중립은 (0, 0), 명령이 없으면 (0, 0) 반환
    """
    # session_id가 없으면 첫 번째 세션 사용
    if session_id is None:
        if Last_Command:
            session_id = list(Last_Command.keys())[0]
        else:
            return (0, 0)

    # 최신 명령 반환 (없으면 (0, 0))
    return Last_Command.get(session_id, (0, 0))
#endregion

#region 코드 실행
def _queue_webrtc_or_emit_socket(session_id: str, widget_id: str, task_type: str, task_payload: dict, sio_event: str, sio_payload: dict, err_code: ErrCode) -> None:
    """WebRTC DataChannel이 열려 있으면 task_queue에 넣고, 아니면 SocketIO로 전송."""
    channel = _get_open_data_channel(session_id)
    if channel:
        try:
            webrtc_loop.call_soon_threadsafe(webrtc_task_queue.put_nowait, (task_type, task_payload))
            return
        except Exception:
            print(err_code)
    sio.emit(sio_event, sio_payload)

def exec_code(code, session_id):
    if session_id in session_threads:
        session_threads[session_id].stop_flag = False

    # OLED/표정: 사용자 코드 실행 중에는 기본 표정 루프 비표시 (화면 깨짐 방지)
    findee.set_code_running(True)

    _check = check_stop_flag(session_id)

    @_check
    def realtime_print(*args, **kwargs):
        output = ' '.join(str(arg) for arg in args)
        if output:
            sio.emit('robot_stdout', {'session_id': session_id, 'output': output})

    try:
        #TODO 프레임 스킵
        @_check
        def emit_image(image, widget_id):
            if not hasattr(image, 'shape'):
                print(ErrCode.IMG_NOT_NUMPY)
                raise Exception(str(ErrCode.IMG_NOT_NUMPY))
            ok, buffer = cv2.imencode('.jpg', image, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
            if not ok:
                return
            image_bytes = buffer.tobytes()
            _queue_webrtc_or_emit_socket(
                session_id, widget_id,
                'send_image', {'session_id': session_id, 'image_bytes': image_bytes, 'widget_id': widget_id},
                'robot_emit_image', {'session_id': session_id, 'image_data': image_bytes, 'widget_id': widget_id},
                ErrCode.WRTC_IMAGE_IO
            )

        @_check
        def emit_text(text, widget_id):
            _queue_webrtc_or_emit_socket(
                session_id, widget_id,
                'send_text', {'session_id': session_id, 'text': text, 'widget_id': widget_id},
                'robot_emit_text', {'session_id': session_id, 'text': text, 'widget_id': widget_id},
                ErrCode.WRTC_TEXT_IO
            )

        exec_namespace = {
            'Findee': Findee,
            'emit_image': emit_image,
            'emit_text': emit_text,
            'print': realtime_print,
            'get_pid': get_pid,
            'get_slider': get_slider,
            'get_command': lambda: get_command(session_id)
        }
        compiled_code = compile(code, '<string>', 'exec')
        exec(compiled_code, exec_namespace)
    except Exception:
        for line in format_exc().splitlines():
            sio.emit('robot_stderr', {'session_id': session_id, 'output': line})
    finally:
        findee.set_code_running(False)
        # 세션별 정리
        if session_id in session_threads:
            del session_threads[session_id]
        sio.emit('robot_finished', {'session_id': session_id})
        Findee().stop()

@sio.event
def execute_code(data):
    try:
        code = data.get('code', '')
        session_id = data.get('session_id', '')

        # 기존 실행 중인 스레드가 있으면 먼저 정리
        if session_id in session_threads:
            old_manager = session_threads[session_id]
            if old_manager.thread.is_alive():
                old_manager.stop_flag = True
                _raise_exception_in_thread(old_manager.thread, SystemExit)
                old_manager.thread.join(timeout=0.5)

        # 새 스레드 시작
        thread = threading.Thread(target=exec_code, args=(code, session_id), daemon=True)
        session_threads[session_id] = ThreadManager(thread)
        thread.start()
    except Exception as e:
        sio.emit('robot_stderr', {'session_id': session_id, 'output': f'코드 실행 중 오류: {str(e)}'})

@sio.event
def stop_execution(data):
    try:
        session_id = data.get('session_id', '')

        if session_id not in session_threads:
            sio.emit('robot_stderr', {'session_id': session_id, 'output': '실행 중인 코드가 없습니다.'})
            return

        manager = session_threads[session_id]
        manager.stop_flag = True

        if manager.thread.is_alive():
            _raise_exception_in_thread(manager.thread, SystemExit)
            manager.thread.join(timeout=1.0)

        # 세션별 정리
        if session_id in session_threads:
            del session_threads[session_id]
    except Exception as e:
        sio.emit('robot_stderr', {'session_id': session_id, 'output': f'코드 중지 중 오류: {str(e)}'})

@sio.event
def request_sensor_data(data):
    """블록코딩 등에서 초음파/배터리 요청 시 값 전송 (robot_emit_text로 세션에 전달)."""
    try:
        session_id = data.get('session_id', '')
        if not session_id:
            return
        dist = findee.get_distance()
        if dist is None:
            dist = -1
        sio.emit('robot_emit_text', {'session_id': session_id, 'text': str(round(float(dist), 1)), 'widget_id': 'ultrasonic'})
        pct = 0
        if hasattr(findee, '_battery') and getattr(findee, '_battery', None) and hasattr(findee, '_battery_remaining_pct'):
            try:
                v = findee._battery.voltage()
                pct = findee._battery_remaining_pct(v)
            except Exception:
                pass
        sio.emit('robot_emit_text', {'session_id': session_id, 'text': str(round(pct)), 'widget_id': 'battery'})
    except Exception as e:
        print(f"request_sensor_data 오류: {e}")

@sio.event
def pid_update(data):
    """PID 업데이트 데이터 수신 (SocketIO fallback)"""
    try:
        widget_id = data.get('widget_id')
        if widget_id:
            update_pid_data(widget_id, data.get('p', 0.0), data.get('i', 0.0), data.get('d', 0.0))
    except Exception as e:
        print(f"PID 업데이트 수신 오류: {e}")

@sio.event
def slider_update(data):
    """Slider 업데이트 데이터 수신 (SocketIO fallback)"""
    try:
        widget_id = data.get('widget_id')
        if widget_id:
            update_slider_data(widget_id, data.get('values', []))
    except Exception as e:
        print(f"Slider 업데이트 수신 오류: {e}")
#endregion

#region 로봇 업데이트/초기화
def force_git_pull(script_dir: Path) -> None:
    """로컬 변경사항 stash 후 Git pull."""
    subprocess.run(['git', 'stash', 'push', '-m', '"Temp"'], capture_output=True, text=True, cwd=str(script_dir))
    subprocess.run(['git', 'pull', 'origin', 'main'], capture_output=True, text=True, cwd=str(script_dir))

def _restore_robot_config(config_path: Path, robot_id, robot_name) -> None:
    """robot_config.py에서 ROBOT_ID, ROBOT_NAME만 현재 값으로 복원 (Python으로 직접 수정)."""
    text = config_path.read_text(encoding='utf-8')
    lines = text.splitlines()
    out = []
    for line in lines:
        s = line.strip()
        if s.startswith('ROBOT_ID ='):
            out.append(f'ROBOT_ID = {repr(robot_id)}')
        elif s.startswith('ROBOT_NAME ='):
            out.append(f'ROBOT_NAME = {repr(robot_name)}')
        else:
            out.append(line)
    config_path.write_text('\n'.join(out) + '\n', encoding='utf-8')

@sio.event
def client_update(data):
    try:
        findee.set_oled_status("Updating...")
        script_dir = Path(__file__).resolve().parent
        robot_id, robot_name = ROBOT_ID, ROBOT_NAME
        force_git_pull(script_dir)
        _restore_robot_config(script_dir / 'robot_config.py', robot_id, robot_name)
        findee.set_oled_status("Update Complete!")
            time.sleep(1.5)
        subprocess.run(['sudo', 'systemctl', 'restart', 'robot_client.service'], capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass

@sio.event
def client_reset(data):
    findee.set_oled_status("Resetting...")
    subprocess.run(['sudo', 'tee', '/etc/pf_env'], input=b'MODE=AP\n', check=True, capture_output=True)
    script_dir = Path(__file__).resolve().parent
    force_git_pull(script_dir)
    findee.set_oled_status("Reset Complete!")
        time.sleep(1.5)
    subprocess.Popen(['sudo', 'reboot'])
#endregion

#region Signal handler
def signal_handler(signum, frame):
    """종료 시 WebRTC worker에 shutdown 전달 후 SocketIO 연결 끊고 종료."""
    try:
        webrtc_loop.call_soon_threadsafe(webrtc_task_queue.put_nowait, ('shutdown', None))
    except Exception:
        pass
    time.sleep(0.5)  # worker가 정리할 시간 허용
    sio.disconnect()
    sys.exit(0)
#endregion

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)
    findee.set_oled_status("WebRTC Starting...")
    webrtc_thread = threading.Thread(target=start_webrtc_loop, daemon=True)
    webrtc_thread.start()
    sio.connect(SERVER_URL)
    while True:
        time.sleep(5)
