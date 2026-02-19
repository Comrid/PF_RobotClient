# 라즈베리파이 제로 2에 AP 연결시 나오는 개인 전용 웹 사이트
# 사용자가 연결할 와이파이, 비밀번호를 입력하면 와이파이 정보를 wpa_supplicant.conf에 저장하고 재설정
# 로봇 이름은 랜덤 ID를 부여하고 robot_config.py에 저장(단, 이름 중복 문제가 있음. 나중에 개선 필요)
# 이후 로봇 클라이언트가 이 파일을 읽어서 와이파이 정보와 로봇 이름을 사용
# 클라이언트 모드로 변경
from pathlib import Path
from flask import Flask, render_template, request, jsonify, redirect, url_for
import subprocess
import platform
import time
import threading

from robot_config import is_v1

def get_default_robot_name():
    # /etc/pf_default_robot_name에서 로봇 이름 읽기
    result = subprocess.run(["cat", "/etc/pf_default_robot_name"], capture_output=True, text=True, check=True)
    return result.stdout.strip()

def get_robot_id():
    # /etc/pf_id에서 로봇 ID 읽기
    result = subprocess.run(["cat", "/etc/pf_id"], capture_output=True, text=True, check=True)
    return result.stdout.strip()

def restore_ap_mode():
    subprocess.run(["sudo", "nmcli", "con", "up", "Pathfinder-AP"], capture_output=True, timeout=10)


# V1일 때만 OLED 사용 (ID 첫 글자 'A')
_oled = None
_oled_scroll_stop = False
CHAR_WIDTH = 6
TEXT_AREA_WIDTH = 65

def _init_oled_if_v1() -> bool:
    """V1이면 findee_v1._OLED로 I2C OLED 초기화. 성공 시 True."""
    global _oled
    try:
        robot_id = get_robot_id()
    except Exception:
        robot_id = None
    if not is_v1(robot_id) or _oled is not None:
        return _oled is not None
    try:
        import smbus2
        from findee_v1 import _OLED
        bus = smbus2.SMBus(1)
        _oled = _OLED(bus)
        _oled.init()
        return True
    except Exception:
        return False

# http://10.0.0.1 QR 코드 21x21 하드코딩 (1=검정, 0=흰색) - 라이브러리 없음
_QR_10_0_0_1 = (
    (1,1,1,1,1,1,1,0,0,1,0,0,1,0,1,1,1,1,1,1,1),
    (1,0,0,0,0,0,1,0,0,1,1,1,0,0,1,0,0,0,0,0,1),
    (1,0,1,1,1,0,1,0,1,1,0,1,1,0,1,0,1,1,1,0,1),
    (1,0,1,1,1,0,1,0,0,1,0,1,0,0,1,0,1,1,1,0,1),
    (1,0,1,1,1,0,1,0,0,0,1,1,0,0,1,0,1,1,1,0,1),
    (1,0,0,0,0,0,1,0,0,0,0,1,0,0,1,0,0,0,0,0,1),
    (1,1,1,1,1,1,1,0,1,0,1,0,1,0,1,1,1,1,1,1,1),
    (0,0,0,0,0,0,0,0,1,1,0,1,1,0,0,0,0,0,0,0,0),
    (1,1,1,0,1,1,1,1,1,1,1,1,0,1,1,0,0,0,1,0,0),
    (1,1,0,0,0,0,0,1,0,1,0,1,1,1,0,0,1,0,0,0,1),
    (1,1,1,1,1,1,1,1,0,0,0,0,1,1,1,0,1,0,1,1,1),
    (1,1,1,0,0,0,0,0,1,0,0,1,0,1,0,0,1,0,0,1,0),
    (1,1,1,1,1,0,1,0,1,1,0,0,1,1,0,1,0,1,0,0,0),
    (0,0,0,0,0,0,0,0,1,0,1,0,1,1,0,1,1,0,0,1,1),
    (1,1,1,1,1,1,1,0,1,1,1,0,1,0,1,0,1,0,1,1,1),
    (1,0,0,0,0,0,1,0,1,0,0,1,1,1,0,0,1,0,0,0,1),
    (1,0,1,1,1,0,1,0,1,0,1,1,0,0,0,1,0,1,0,1,0),
    (1,0,1,1,1,0,1,0,0,1,0,1,1,0,1,1,1,1,0,1,0),
    (1,0,1,1,1,0,1,0,1,1,0,0,1,0,0,0,1,0,1,0,1),
    (1,0,0,0,0,0,1,0,1,0,0,1,0,1,0,1,1,1,0,1,0),
    (1,1,1,1,1,1,1,0,1,1,1,0,1,1,0,0,0,1,0,1,1),
)

def _draw_qr_and_static_text(oled, line_y_positions, static_lines, scroll_line, scroll_x):
    """QR + 고정 문구 + 스크롤 문구 한 프레임 그리기. static_lines[2] 자리는 scroll_line으로 그림."""
    W, H = 21, 21
    scale = 3
    out_w, out_h = W * scale, H * scale
    x_off = 128 - out_w
    y_off = (64 - out_h) // 2
    oled.clear(0)
    for i in range(H):
        for j in range(W):
            pixel = _QR_10_0_0_1[i][j]
            for di in range(scale):
                for dj in range(scale):
                    oled.draw_pixel(x_off + j * scale + dj, y_off + i * scale + di, pixel)
    for i in (0, 1, 3, 4):
        oled.draw_text(static_lines[i], 0, line_y_positions[i])
    oled.draw_text(scroll_line, scroll_x, line_y_positions[2])
    oled.show()

def _oled_scroll_loop() -> None:
    """전광판: 와이파이 이름이 왼쪽으로 스크롤, 끝나면 1초 대기 후 처음부터."""
    global _oled_scroll_stop
    if _oled is None:
        return
    try:
        robot_name = get_default_robot_name()
    except Exception:
        robot_name = ""
    scroll_line = f"PF_Kit_Wifi({robot_name})"
    total_width = len(scroll_line) * CHAR_WIDTH
    LINE_SPACING = 10
    FONT_H = 8
    num_lines = 6
    text_block_h = (num_lines - 1) * LINE_SPACING + FONT_H
    text_y_start = (64 - text_block_h) // 2
    line_y_positions = [text_y_start + i * LINE_SPACING for i in range(num_lines)]
    static_lines = [
        "Wifi Setup!",
        "Connect:",
        "",
        "PW:",
        "12345678",
    ]
    while not _oled_scroll_stop:
        try:
            for offset in range(0, total_width + TEXT_AREA_WIDTH + 1, 2):
                if _oled_scroll_stop or _oled is None:
                    return
                scroll_x = TEXT_AREA_WIDTH - total_width - offset
                _draw_qr_and_static_text(_oled, line_y_positions, static_lines, scroll_line, scroll_x)
                time.sleep(0.05)
            time.sleep(1.0)
        except Exception:
            pass

def _show_qr_on_oled() -> None:
    """OLED 오른쪽에 QR, 왼쪽에 문구 표시. 와이파이 이름은 전광판 스크롤. V1 + OLED 사용 가능할 때만."""
    global _oled_scroll_stop
    if _oled is None and not _init_oled_if_v1():
        return
    if _oled is None:
        return
    try:
        _oled_scroll_stop = False
        t = threading.Thread(target=_oled_scroll_loop, daemon=True)
        t.start()
    except Exception:
        pass


app = Flask(__name__)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/robot-name')
def get_robot_name():
    return jsonify({"success": True, "robot_name": get_default_robot_name()})

@app.route("/generate_204")
@app.route("/gen_204")
@app.route("/hotspot-detect.html")
@app.route("/library/test/success.html")
@app.route("/success.txt")
@app.route("/connecttest.txt")
@app.route("/redirect")
@app.route("/ncsi.txt")
def captive_probe_redirect():
    return redirect(url_for("index"), code=302)

@app.route('/connect', methods=['POST'])
def connect():
    try:
        data = request.get_json()
        ssid = data.get('ssid')
        password = data.get('password')

        # 기본 검증
        if not ssid:
            return jsonify({"success": False, "error": "SSID를 입력해주세요."}), 400
        # 비밀번호가 있는 경우에만 길이 검증
        if password and not (8 <= len(password) <= 63):
            return jsonify({"success": False, "error": "WiFi 비밀번호는 8자 이상, 63자 이하여야 합니다."}), 400

        if platform.system() == "Linux":
            try:
                # 동일한 이름의 프로필이 있다면 삭제
                PROFILE_NAME = "Pathfinder-Client"
                subprocess.run(["sudo", "nmcli", "connection", "delete", PROFILE_NAME], capture_output=True)

                # 새로운 프로필 추가
                if password and password.strip():
                    # 비밀번호가 있는 경우: 프로필 생성 시 모든 설정 포함
                    add_command = [
                        "sudo", "nmcli", "connection", "add",
                        "type", "wifi",
                        "con-name", PROFILE_NAME,
                        "ifname", "wlan0",
                        "ssid", ssid,
                        "wifi-sec.key-mgmt", "wpa-psk",
                        "wifi-sec.psk", password,
                        "connection.autoconnect", "yes"
                    ]
                else:
                    # 비밀번호가 없는 경우: 보안 설정 없이 프로필 생성 (NetworkManager가 자동 감지)
                    add_command = [
                        "sudo", "nmcli", "connection", "add",
                        "type", "wifi",
                        "con-name", PROFILE_NAME,
                        "ifname", "wlan0",
                        "ssid", ssid,
                        "connection.autoconnect", "yes"
                    ]
                subprocess.run(add_command, check=True, text=True, capture_output=True, timeout=15)

                # 로봇 설정 업데이트
                ScriptDir = Path(__file__).parent.absolute() # 현재 파일의 디렉토리
                robot_id = get_robot_id()
                subprocess.run(f"sed -i 's/ROBOT_ID = .*/ROBOT_ID = \"{robot_id}\"/' {ScriptDir}/robot_config.py", shell=True, check=True)
                subprocess.run(f"sed -i 's/ROBOT_NAME = .*/ROBOT_NAME = \"{get_default_robot_name()}\"/' {ScriptDir}/robot_config.py", shell=True, check=True)

                # /etc/pf_env 파일 수정
                subprocess.run("echo 'MODE=CLIENT' | sudo tee /etc/pf_env", shell=True, check=True)

                return jsonify({
                    "success": True,
                    "message": "WiFi 정보 저장 성공! 클라이언트 모드로 전환합니다.",
                    "robot_name": get_default_robot_name()
                })
            except Exception as e:
                return jsonify({"success": False, "error": str(e) + "(WIFI SETUP ERROR)"}), 500
            finally:
                # 모드 전환 스크립트 실행(백그라운드)
                subprocess.Popen(["sudo", "/usr/local/bin/pf-netmode-bookworm.sh"])
        else:
            time.sleep(2)
            return jsonify({"success": True, "robot_name": "Testbot", "message": "Linux 환경이 아닙니다."})

    except Exception as e:
        return jsonify({"success": False, "error": str(e) + "(API ERROR)"}), 500


if __name__ == '__main__':
    try:
        _robot_id = get_robot_id()
    except Exception:
        _robot_id = None
    if is_v1(_robot_id):
        _show_qr_on_oled()
    app.run(host='0.0.0.0', port=5000, debug=False)


