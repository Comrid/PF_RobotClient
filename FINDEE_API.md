# Findee 모듈 사용자 가이드

Findee 모듈은 라즈베리파이 기반 자율주행 자동차의 하드웨어를 제어하는 Python 모듈입니다.

**로봇 타입**: 동일 저장소에서 **프로토타입**(`findee.py`)과 **V1**(`findee_v1.py`, OLED+IMU+INA219+Buzzer)을 지원합니다. Robot_ID 첫 글자가 `'A'`이면 V1, 아니면 프로토타입입니다. **공통 API**는 두 타입에서 동일한 시그니처로 제공됩니다. **V1 전용 API**(`set_oled_status`, `set_code_running`, `get_oled`, 배터리 관련)는 프로토타입에서는 no-op 스텁 또는 미제공이므로, 호출해도 에러가 나지 않습니다.

## 모듈 임포트

```python
from findee import Findee
```

## Findee 객체 생성

Findee는 싱글톤 패턴을 사용하므로, 어디서든 `Findee()`를 호출하면 같은 인스턴스를 반환합니다.

```python
findee = Findee()
```

---

## 모터 제어 함수

### 기본 이동 함수

#### `move_forward(speed, duration)`
로봇을 전진시킵니다.

**파라미터:**
- `speed` (float, 기본값: 80.0): 속도 (20~100 범위)
- `duration` (float, 기본값: 0.0): 이동 시간 (초). 0이면 계속 이동, 0보다 크면 지정 시간 후 자동 정지

**사용 예:**
```python
findee.move_forward(80, 2.0)  # 80 속도로 2초 전진
findee.move_forward()          # 기본 속도로 계속 전진
```

---

#### `move_backward(speed, duration)`
로봇을 후진시킵니다.

**파라미터:**
- `speed` (float, 기본값: 80.0): 속도 (20~100 범위)
- `duration` (float, 기본값: 0.0): 이동 시간 (초)

**사용 예:**
```python
findee.move_backward(70, 1.5)  # 70 속도로 1.5초 후진
```

---

### 회전 함수

#### `turn_left(speed, duration)`
로봇을 제자리에서 왼쪽으로 회전시킵니다.

**파라미터:**
- `speed` (float, 기본값: 80.0): 회전 속도 (20~100 범위)
- `duration` (float, 기본값: 0.0): 회전 시간 (초)

**사용 예:**
```python
findee.turn_left(80, 1.0)  # 1초 동안 왼쪽으로 회전
```

---

#### `turn_right(speed, duration)`
로봇을 제자리에서 오른쪽으로 회전시킵니다.

**파라미터:**
- `speed` (float, 기본값: 80.0): 회전 속도 (20~100 범위)
- `duration` (float, 기본값: 0.0): 회전 시간 (초)

**사용 예:**
```python
findee.turn_right(80, 1.0)  # 1초 동안 오른쪽으로 회전
```

---

### 곡선 이동 함수

#### `curve_left(speed, ratio, duration)`
로봇을 왼쪽으로 곡선 이동시킵니다.

**파라미터:**
- `speed` (float, 기본값: 80.0): 속도 (20~100 범위)
- `ratio` (float, 기본값: 0.5): 좌측/우측 속도 비율 (0~1)
- `duration` (float, 기본값: 0.0): 이동 시간 (초)

**사용 예:**
```python
findee.curve_left(80, 0.5, 2.0)  # 비율 0.5로 왼쪽 곡선 2초
```

---

#### `curve_right(speed, ratio, duration)`
로봇을 오른쪽으로 곡선 이동시킵니다.

**파라미터:**
- `speed` (float, 기본값: 80.0): 속도 (20~100 범위)
- `ratio` (float, 기본값: 0.5): 좌측/우측 속도 비율 (0~1)
- `duration` (float, 기본값: 0.0): 이동 시간 (초)

**사용 예:**
```python
findee.curve_right(80, 0.5, 2.0)  # 비율 0.5로 오른쪽 곡선 2초
```

---

### 정지 함수

#### `stop()`
로봇을 즉시 정지시킵니다.

**사용 예:**
```python
findee.stop()
```

---

## 초음파 센서 함수

### `get_distance()`
초음파 센서를 사용하여 앞쪽 장애물까지의 거리를 측정합니다.

**반환값:**
- `float`: 거리 (cm). 측정 성공 시 0 이상의 값
- `-1`: Trig 타임아웃 (센서 초기화 실패)
- `-2`: Echo 타임아웃 (반사 신호 수신 실패)

**사용 예:**
```python
distance = findee.get_distance()
if distance > 0:
    print(f"앞에 장애물이 {distance}cm 떨어져 있습니다.")
elif distance == -1:
    print("센서 초기화 실패")
elif distance == -2:
    print("센서 신호 수신 실패")
```

---

## 카메라 함수

### `get_frame()`
카메라에서 현재 프레임을 캡처합니다.

**반환값:**
- `numpy.ndarray`: RGB 이미지 배열 (numpy 배열)

**사용 예:**
```python
frame = findee.get_frame()
# frame은 numpy 배열이므로 OpenCV나 다른 이미지 처리 라이브러리에서 사용 가능
```

---

### `set_fps(fps)`
카메라의 FPS(초당 프레임 수)를 설정합니다.

**파라미터:**
- `fps` (int): 설정할 FPS 값 (1~60 범위)

**사용 예:**
```python
findee.set_fps(30)  # 30 FPS로 설정
```

---

### `set_resolution(resolution)`
카메라의 해상도를 설정합니다.

**파라미터:**
- `resolution` (tuple[int, int]): (너비, 높이) 튜플

**사용 예:**
```python
findee.set_resolution((640, 480))   # 640x480 해상도
findee.set_resolution((1280, 720))  # 1280x720 해상도
```

---

## V1 전용 API (프로토타입에서는 no-op 또는 미제공)

- `set_oled_status(status: str) -> None`: OLED 상태 문구 표시. 프로토타입에서는 no-op.
- `set_code_running(running: bool) -> None`: 코드 실행 중 표시 제어. 프로토타입에서는 no-op.
- `get_oled()`: OLED 객체 (V1만 반환, 프로토타입에서는 미제공 시 AttributeError 가능).
- 배터리: V1은 내부 `_battery`, `_battery_remaining_pct` 등으로 INA219 사용. 프로토타입에는 없음.

---

## 주의사항

1. **속도 범위**: 모터 속도는 자동으로 20~100 범위로 제한됩니다.
2. **싱글톤 패턴**: Findee 객체는 어디서든 같은 인스턴스를 반환하므로, 여러 번 생성해도 동일한 객체입니다.
3. **자동 정리**: 프로그램 종료 시 자동으로 GPIO와 카메라 리소스가 정리됩니다.
4. **카메라 프레임**: `get_frame()`으로 받은 프레임은 numpy 배열이므로, OpenCV나 다른 이미지 처리 라이브러리와 함께 사용할 수 있습니다.
5. **공통 API**: `control_motors` 반환값은 사용하지 않는 것이 좋습니다 (프로토타입은 bool, V1은 None).

---

## 함수 목록

### 공통 API (프로토타입 / V1 동일)

**모터 제어**
- `move_forward(speed, duration)` - 전진
- `move_backward(speed, duration)` - 후진
- `turn_left(speed, duration)` - 왼쪽 회전
- `turn_right(speed, duration)` - 오른쪽 회전
- `curve_left(speed, ratio, duration)` - 왼쪽 곡선
- `curve_right(speed, ratio, duration)` - 오른쪽 곡선
- `stop()` - 정지
- `control_motors(left, right)` - 반환값 미사용 권장

**초음파 센서**
- `get_distance()` - 거리 측정

**카메라**
- `get_frame()` - 프레임 캡처
- `set_fps(fps)` - FPS 설정
- `set_resolution(resolution)` - 해상도 설정

**기타**
- `mask_image(hsv_image, slider_values)`, `detect_traffic_light(...)`, `cleanup()`, `constrain(...)`

### V1 전용
- `set_oled_status(status)` - OLED 상태 문구 (프로토타입: no-op)
- `set_code_running(running)` - 코드 실행 표시 (프로토타입: no-op)
- `get_oled()` - OLED 객체

---

## 리팩토링 후 검증 체크리스트

- **프로토타입**: ROBOT_ID가 'A'가 아닌 값일 때 `robot_client` 기동 → 서버 연결, 코드 실행(이동/초음파/카메라), WebRTC 영상 확인.
- **V1**: ROBOT_ID가 'A'로 시작할 때 `robot_client` 기동 → OLED 상태 문구, 코드 실행, 배터리/센서 요청, WebRTC 확인.
- **app_wifi**: V1 보드에서 AP 모드 진입 시 OLED에 QR·설정 화면 표시 확인.
- 서버에서 내려준 블록/코드가 두 타입 모두에서 동일한 Findee 공통 API만 사용할 때 동일하게 동작하는지 확인.
