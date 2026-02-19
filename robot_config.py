ROBOT_VERSION = "2.0.0"
SERVER_URL = "https://pathfinder-kit.duckdns.org"
ROBOT_ID = None
ROBOT_NAME = None

# 로봇 타입: Robot_ID 첫 글자가 'A'이면 V1(OLED+IMU+INA219+Buzzer), 아니면 프로토타입
ROBOT_TYPE_PROTOTYPE = 0x0
ROBOT_TYPE_V1 = 0x1


def is_v1(robot_id: str | None = None) -> bool:
    """로봇 ID 첫 글자가 대문자 'A'이면 V1. robot_id가 None이면 ROBOT_ID 사용."""
    rid = robot_id if robot_id is not None else ROBOT_ID
    return bool(rid and isinstance(rid, str) and len(rid) > 0 and rid[0] == "A")


ROBOT_TYPE = ROBOT_TYPE_V1 if is_v1() else ROBOT_TYPE_PROTOTYPE