


import os
import time
import math
import argparse
import re
from datetime import datetime

import mysql.connector


# ==========================================================
# 1. 기본 설정
# ==========================================================

COM_CODE = "C00088"
DEVICE_IDS = ("R00012", "R00047", "R00048")

SOURCE_TABLE = "ai_data"
TARGET_TABLE = "ai_analysis"

DEFAULT_INTERVAL = 5.0
VSD_PRESSURE_COLUMN = os.getenv("VSD_PRESSURE_COLUMN", "io037").strip()


# ==========================================================
# 2. 센서 항목 설정
#
# columns : ai_data에서 조회할 컬럼
# code    : ai_analysis에 저장할 컬럼 번호
# standard_table / standard_column / standard_where: 외부 기준값 조회 설정
# standard: 미설정 센서의 기존 고정 기준값 (외부 테이블 정보 입력 후 제거 가능)
# ==========================================================

SENSORS = {

    "유량계온도": {
        "columns": ["io045"],
        "code": "045",
        "standard_save_column": "gradestd_045",
        "standard_table": "",
        "standard_column": "",
        "standard_where": {},
        "standard": 30
    },

    "전압평균": {
        "columns": ["io004", "io005"],
        "code": "004",
        "standard_save_column": "gradestd_044",
        "standard_table": "st_comcode_set",
        "standard_column": "std_low",
        "standard_where": {"std_item": "io004"}
    },

    "전류평균": {
        "columns": ["io007", "io008", "io009"],
        "code": "007",
        "standard_save_column": "gradestd_007",
        "standard_type": "current_sp"
    },

    "토출압력": {
        "columns": ["io001"],
        "code": "001",
        "standard_save_column": "gradestd_001",
        "standard_table": "st_comcode_set",
        "standard_column": "std_high",
        "standard_where": {"std_item": "io001"},
        "standard": 8
    },

    "오일온도": {
        "columns": ["io003"],
        "code": "003",
        "standard_save_column": "gradestd_003",
        "standard_type": "oiltemp_sp"
    },

    "소모품교체주기": {
        "columns": ["io030"],
        "code": "030",
        "standard_save_column": "gradestd_030",
        "standard_table": "st_sysoption",
        "standard_column": "charval",
        "standard_comcode_column": None,  # 이 테이블에는 업체코드 컬럼이 없는 경우
        "standard_where": {"sysitem": "SOMO_HOUR"},
        "standard": 1220
    },

    "선간전압불균형": {
        "columns": ["io004", "io005"],
        "code": "900",
        "standard_save_column": "gradestd_900",
        "standard_table": "",
        "standard_column": "",
        "standard_where": {},
        "standard": 10
    },

    "전류불균형": {
        "columns": ["io007", "io008", "io009"],
        "code": "901",
        "standard_save_column": "gradestd_901",
        "standard_table": "",
        "standard_column": "",
        "standard_where": {},
        "standard": 10
    }
}


# ==========================================================
# 3. 숫자 변환
# ==========================================================

def to_float(value):

    try:
        number = float(value)

        if not math.isfinite(number):
            return None

        return number

    except (TypeError, ValueError):
        return None


# ==========================================================
# 4. 항목별 점수 계산
# ==========================================================

# 유량계 온도
def score_temperature(value, standard):

    if value < 30:
        return 0

    if value < 35:
        return 40

    if value < 40:
        return 50

    if value < 45:
        return 60

    return 70


# 전압 평균
def score_voltage(value, standard):

    if standard is None or standard <= 0:
        return None

    diff = abs(value - standard) / standard * 100

    if diff < 5:
        return 0

    if diff < 7:
        return 40

    return 70


# 전류 평균
def score_current(value, standard):

    if standard is None or standard <= 0:
        return None

    diff = abs(value - standard) / standard * 100

    if diff < 5:
        return 0

    if diff < 10:
        return 40

    if diff < 15:
        return 60

    return 70


# 토출압력: 이전 5초 측정값과 비교
def score_pressure(value, previous):

    if previous is None:
        return None

    diff = abs(value - previous)

    if diff >= 3:
        return 70

    return 0


# 오일온도
def score_oil(value, standard):


    if value is None or standard is None or standard <= 0:
        return None

    # 기준 오일온도 이하이면 알람 제외
    if value <= standard:
        return 0

    # 기준 오일온도 초과율 계산
    diff = (value - standard) / standard * 100

    if diff < 5:
        return 0

    if diff < 10:
        return 40

    return 70





# 소모품 교체주기
def score_consumable(value, standard):

    if standard is None or standard <= 0:
        return None

    ratio = value / standard * 100

    if ratio < 90:
        return 0

    if ratio < 100:
        return 40

    return 70


# 선간전압 불균형
def score_voltage_unbalance(value, standard):

    if value < 7:
        return 0

    if value <= 10:
        return 40

    return 70


# 전류 불균형
def score_current_unbalance(value, standard):

    if value < 10:
        return 0

    if value <= 15:
        return 40

    return 70


# ==========================================================
# 5. 판정 함수 연결
# ==========================================================

SCORE_FUNCTIONS = {

    "유량계온도": score_temperature,

    "전압평균": score_voltage,

    "전류평균": score_current,

    "토출압력": score_pressure,

    "오일온도": score_oil,

    "소모품교체주기": score_consumable,

    "선간전압불균형": score_voltage_unbalance,

    "전류불균형": score_current_unbalance
}


# ==========================================================
# 6. 알람단계
#
# 7 = 정지 (alarm_007, alarm_029)
# 0 = 정상
# 5 = 주의
# 9 = 경고
# ==========================================================

def set_alarm(score):

    if score is None:
        return None

    if score == 0:
        return 0

    if score < 70:
        return 5

    return 9


# ==========================================================
# 7. 센서 현재값 계산
# ==========================================================

def calculate_value(name, values):

    if any(v is None for v in values):
        return None

    # 전류는 0 이하를 결측 처리
    if name in ("전류평균", "전류불균형"):

        if any(v <= 0 for v in values):
            return None


    # 선간전압불균형
    if name == "선간전압불균형":

        if any(v <= 0 for v in values):
            return None

        voltage_max = max(values)
        voltage_min = min(values)

        voltage_diff = voltage_max - voltage_min

        unbalance = (
            voltage_diff / voltage_max
        ) * 100

        return unbalance



    # 전류 불균형
    if name == "전류불균형":

        if any(v <= 0 for v in values):
            return None

        current_max = max(values)
        current_min = min(values)

        current_diff = current_max - current_min

        unbalance = (
            current_diff / current_max
        ) * 100

        return unbalance
    
    

    # 나머지 센서: 평균 또는 단일 측정값
    return sum(values) / len(values)


# ==========================================================
# 8. 측정시각 변환
# ==========================================================

def parse_time(value):

    if isinstance(value, datetime):
        return value

    return datetime.strptime(
        str(value)[:19],
        "%Y-%m-%d %H:%M:%S"
    )








# ==========================================================
# 9. 최신 데이터 조회
# ==========================================================

def get_sensor_data(cursor, device_id, after_time=None, limit=100):

    # SENSORS에 등록된 컬럼
    columns = list(dict.fromkeys(
        col
        for sensor in SENSORS.values()
        for col in sensor["columns"]
    ))

    # SP 기준값 조회에 필요한 컬럼 추가
    required_columns = [
        "io029",   # 주파수
        "io001",   # 토출압력
        "io045"    # 외부온도 (유량계 온도)
    ]

    if VSD_PRESSURE_COLUMN:
        required_columns.append(VSD_PRESSURE_COLUMN)

    for col in required_columns:
        if col not in columns:
            columns.append(col)

    # SQL 컬럼 문자열 생성
    column_sql = ", ".join(
        f"`{column}`" for column in columns
    )

    # 각 장비별로 미처리 시각을 순서대로 조회한다.
    # 기존 ai_analysis에 존재하는 시각은 재분석하지 않는다.
    sql = f"""
        SELECT d.input_time, {', '.join('d.`' + c + '`' for c in columns)}
        FROM `{SOURCE_TABLE}` AS d
        WHERE d.comcode = %s AND d.deviceId = %s
          AND d.input_time >= %s
          AND (%s IS NULL OR d.input_time > %s)
          AND NOT EXISTS (
              SELECT 1 FROM `{TARGET_TABLE}` AS a
              WHERE a.comcode=d.comcode AND a.deviceId=d.deviceId
                AND a.input_time=d.input_time
          )
        ORDER BY d.input_time ASC
        LIMIT %s
    """
    cursor.execute(sql, (COM_CODE, device_id, BACKFILL_FROM,
                         after_time, after_time, limit))
    keys = ["input_time"] + columns
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def get_previous_sensor_data(cursor, device_id, before_time):
    columns = list(dict.fromkeys(
        col for sensor in SENSORS.values() for col in sensor["columns"]
    ))
    sql = f"""SELECT input_time, {', '.join('`' + c + '`' for c in columns)}
              FROM `{SOURCE_TABLE}`
              WHERE comcode=%s AND deviceId=%s AND input_time < %s
              ORDER BY input_time DESC LIMIT 1"""
    cursor.execute(sql, (COM_CODE, device_id, before_time))
    row = cursor.fetchone()
    return dict(zip(["input_time"] + columns, row)) if row else None





# ==========================================================
# 9-1. 공통 기준값 조회 (센서별 하나의 외부 테이블)
# ==========================================================

def get_standard(cursor, sensor):
    table = sensor.get("standard_table")
    column = sensor.get("standard_column")
    if not table and not column:
        return to_float(sensor.get("standard"))
    if not table or not column:
        raise ValueError(f"기준값 설정 오류: table={table!r}, column={column!r}")

    extra_where = sensor.get("standard_where", {})

    # SQL 식별자는 바인딩할 수 없으므로 설정값의 형식을 검증하고 백틱 처리
    def quote_identifier(identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", identifier):
            raise ValueError(f"잘못된 DB 식별자: {identifier!r}")
        return f"`{identifier}`"

    table_sql = quote_identifier(table)
    column_sql = quote_identifier(column)
    comcode_column = sensor.get("standard_comcode_column", "comcode")
    conditions = []
    params = []
    if comcode_column:
        conditions.append(f"{quote_identifier(comcode_column)} = %s")
        params.append(COM_CODE)

    for field, expected in extra_where.items():
        conditions.append(f"{quote_identifier(field)} = %s")
        params.append(expected)

    where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"SELECT DISTINCT {column_sql} FROM {table_sql}{where_sql} LIMIT 2"
    try:
        cursor.execute(sql, tuple(params))
    except mysql.connector.Error:
        print(f"[기준값 조회 실패] SQL={sql}, PARAMS={params}")
        raise
    rows = cursor.fetchall()
    if not rows:
        print(f"[기준값 없음] table={table}, 조건={extra_where}, comcode={COM_CODE}")
        return None
    if len(rows) > 1:
        raise ValueError(f"서로 다른 기준값이 존재합니다: {table}, {extra_where}, values={rows}")
    return to_float(rows[0][0])





# ==========================================================
# 9-2. 기준전류 조회 (Stored Procedure)
# ==========================================================

def get_current_standard(cursor, current, device_id):

    frequency = to_float(current.get("io029"))
    pressure = to_float(current.get("io001"))

    if frequency is None or pressure is None:
        return None

    cursor.execute(
        """
        CALL sp_get_current_std(
            %s, %s, %s, %s
        )
        """,
        (
            COM_CODE,
            device_id,
            frequency,
            pressure
        )
    )

    row = cursor.fetchone()

    print("[기준전류 SP 반환값]", row)

    standard = to_float(row[5]) if row else None

    while cursor.nextset():
        pass

    return standard






# ==========================================================
# 9-3. 기준오일온도 조회 (Stored Procedure)
# ==========================================================

def get_oiltemp_standard(cursor, current, device_id):

    frequency = to_float(current.get("io029"))
    pressure = to_float(current.get("io001"))
    outside_temp = to_float(current.get("io045"))

    if outside_temp == 36.75 or (outside_temp is not None and outside_temp >= 100):
        return None

    if any(v is None for v in (
        frequency,
        pressure,
        outside_temp
    )):
        return None

    cursor.execute(
        """
        CALL sp_get_oiltemp_std(
            %s, %s, %s, %s, %s
        )
        """,
        (
            COM_CODE,
            device_id,
            frequency,
            pressure,
            outside_temp
        )
    )

    row = cursor.fetchone()

    print("[기준오일온도 SP 반환값]", row)

    standard = to_float(row[4]) if row else None

    while cursor.nextset():
        pass

    return standard





# ==========================================================
# 10. 룰베이스 분석
# ==========================================================

def alarm_exclusions(current):
    """항목별 알람 제외 사유. 제외는 정상 판정과 구분한다."""
    excluded = {}
    def exclude(names, reason):
        for name in names:
            excluded.setdefault(name, []).append(reason)

    temp = to_float(current.get("io045"))
    if temp == 36.75 or (temp is not None and temp >= 100):
        exclude(("유량계온도", "오일온도"), "유량계 온도 오류")
    frequency = to_float(current.get("io029"))
    if frequency is not None and frequency < 25:
        exclude(SENSORS, "주파수 25Hz 미만")
    currents = [to_float(current.get(c)) for c in ("io007", "io008", "io009")]
    if any(v == 0 for v in currents):
        exclude(SENSORS, "3상 전류 중 하나 이상 0")
    if VSD_PRESSURE_COLUMN:
        command = to_float(current.get(VSD_PRESSURE_COLUMN))
        pressure = to_float(current.get("io001"))
        if command is not None and pressure is not None and command > pressure:
            exclude(SENSORS, "VSD 압력지령 > 토출압력: 출력 상승 중")
    return excluded


def analyze(cursor, current, previous, device_id):

    results = {}
    excluded = alarm_exclusions(current)
    frequency = to_float(current.get("io029"))
    currents = [to_float(current.get(c)) for c in ("io007", "io008", "io009")]
    stopped = (frequency is not None and frequency < 25) or any(v == 0 for v in currents)

    for name, sensor in SENSORS.items():

        values = [
            to_float(current.get(col))
            for col in sensor["columns"]
        ]

        value = calculate_value(name, values)



        # standard = get_standard(cursor, sensor)
        standard_type = sensor.get("standard_type")

        if standard_type == "current_sp":
            standard = get_current_standard(cursor, current, device_id)

        elif standard_type == "oiltemp_sp":
            standard = get_oiltemp_standard(cursor, current, device_id)

        else:
            standard = get_standard(cursor, sensor)


        # 불균형 항목은 측정값 중 최댓값을 저장 기준값으로 사용
        if name in ("선간전압불균형", "전류불균형"):
            standard_to_save = max(values) if value is not None else None
        else:
            standard_to_save = standard




        score = None

        if value is not None:

            if name == "토출압력":

                old_pressure = None

                if previous is not None:

                    try:
                        current_time = parse_time(
                            current["input_time"]
                        )

                        previous_time = parse_time(
                            previous["input_time"]
                        )

                        time_diff = (
                            current_time - previous_time
                        ).total_seconds()

                        if time_diff == 5:

                            old_pressure = to_float(
                                previous.get("io001")
                            )

                    except (ValueError, TypeError):
                        pass

                score = score_pressure(
                    value,
                    old_pressure
                )

            else:

                score = SCORE_FUNCTIONS[name](
                    value,
                    standard
                )

        results[name] = {
            "value": value,
            "standard": standard,
            "standard_to_save": standard_to_save,
            "score": score,
            "alarm": (7 if stopped
                      else 0 if name in excluded else set_alarm(score)),
            "alarm_excluded": excluded.get(name, [])
        }

    return results


# ==========================================================
# 11. DB 중복 저장 확인
# ==========================================================

def already_exists(cursor, input_time, device_id):

    sql = f"""
        SELECT 1
        FROM `{TARGET_TABLE}`
        WHERE comcode = %s
          AND deviceId = %s
          AND input_time = %s
        LIMIT 1
    """

    cursor.execute(
        sql,
        (COM_CODE, device_id, input_time)
    )

    return cursor.fetchone() is not None


# ==========================================================
# 12. ai_analysis INSERT
# ==========================================================

def save_analysis(cursor, conn, current, results, device_id):

    input_time = str(current["input_time"])[:19]

    # 중복 확인
    if already_exists(cursor, input_time, device_id):

        print(
            f"[{datetime.now()}] "
            f"이미 저장된 데이터: {input_time}"
        )

        return False

    frequency = to_float(current.get("io029"))
    columns = [
        "comcode",
        "deviceId",
        "input_time",
        "io029",
        "alarm_029"
    ]

    values = [
        COM_CODE,
        device_id,
        input_time,
        frequency,
        7 if any(to_float(current.get(c)) == 0 for c in ("io007", "io008", "io009"))
        else (None if frequency is None else (7 if frequency < 25 else 0))
    ]

    # 8개 항목의 현재값, 점수, 알람 및 지정된 기준값만 저장
    for name, sensor in SENSORS.items():

        code = sensor["code"]

        result = results[name]

        columns.extend([
            f"io{code}",
            f"grade_{code}",
            f"alarm_{code}"
        ])

        values.extend([
            result["value"],
            result["score"],
            result["alarm"]
        ])

        # 외부 테이블 조회값 또는 고정 기준값을 지정 컬럼에 저장
        standard_save_column = sensor.get("standard_save_column")
        if standard_save_column:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", standard_save_column):
                raise ValueError(f"잘못된 기준값 저장 컬럼: {standard_save_column!r}")
            if standard_save_column in columns:
                raise ValueError(f"중복 저장 컬럼: {standard_save_column}")
            columns.append(standard_save_column)
            values.append(result["standard_to_save"])

    column_sql = ", ".join(
        f"`{column}`" for column in columns
    )

    placeholders = ", ".join(
        ["%s"] * len(values)
    )

    sql = f"""
        INSERT INTO `{TARGET_TABLE}`
        ({column_sql})
        VALUES ({placeholders})
    """

    cursor.execute(sql, values)

    # ai_alarm과 같은 트랜잭션에서 함께 확정

    return True


# ==========================================================
# 12-1. ai_alarm 경고 저장
# ==========================================================

ALARM_TABLE = "ai_alarm"

ALARM_ITEM_NAMES = {
    "유량계온도": "외부온도",
    "전압평균": "U-V전압",
    "전류평균": "전류평균",
    "토출압력": "토출압력",
    "오일온도": "오일온도",
    "소모품교체주기": "소모품교체",
    "선간전압불균형": "전압불균형",
    "전류불균형": "전류불균형"
}


def get_alarm_cooldown(cursor):
    """DB 설정값(분)을 읽는다. 설정 오류 시 기본 60분 적용."""
    for table in ("st-sysoptions", "st_sysoptions", "st_sysoption"):
        try:
            cursor.execute(
                f"SELECT charval FROM `{table}` WHERE sysitem=%s LIMIT 2",
                ("ALRM-COOLDOWN-MIN",),
            )
            rows = cursor.fetchall()
        except mysql.connector.Error as exc:
            if exc.errno == 1146:
                continue
            raise
        if not rows:
            continue
        value = to_float(rows[0][0]) if len(rows) == 1 else None
        if value is not None and value >= 0:
            return value
        break
    print("[알람 설정 경고] ALRM-COOLDOWN-MIN 설정 없음/오류: 기본 60분 적용")
    return 60.0


def save_alarm(cursor, current, results, device_id):
    """경고(9)는 제한시간 적용, 정지(7)는 재가동 전까지 1회만 저장한다."""
    excluded = alarm_exclusions(current)
    alarm_dt = str(current["input_time"])[:19]
    alarm_count = 0
    if not any(r["alarm"] == 7 or (r["alarm"] == 9 and name not in excluded)
               for name, r in results.items()):
        return 0
    cooldown_min = None

    for name, result in results.items():
        is_stop = name == "전류평균" and result["alarm"] == 7
        if not is_stop and (name in excluded or result["alarm"] != 9):
            continue

        std_item = ALARM_ITEM_NAMES.get(name, name)

        if is_stop:
            # 마지막 정지 알람 이후 실제 재가동 기록이 있어야 다시 정지 알람을 허용한다.
            cursor.execute(
                """SELECT alarm_dt FROM ai_alarm
                   WHERE comcode=%s AND deviceId=%s AND std_item=%s
                     AND alarm_cont LIKE %s AND alarm_dt <= %s
                   ORDER BY alarm_dt DESC LIMIT 1""",
                (COM_CODE, device_id, std_item, "정지:%", alarm_dt),
            )
            last_stop = cursor.fetchone()
            if last_stop:
                cursor.execute(
                    """SELECT 1 FROM ai_data
                       WHERE comcode=%s AND deviceId=%s
                         AND input_time > %s AND input_time < %s
                         AND io007 > 0 AND io008 > 0 AND io009 > 0
                         AND io029 >= 25 LIMIT 1""",
                    (COM_CODE, device_id, last_stop[0], alarm_dt),
                )
                if not cursor.fetchone():
                    print(f"[정지 유지] {device_id}: 재가동 전 정지 알람 중복 차단")
                    continue
        else:
            if cooldown_min is None:
                cooldown_min = get_alarm_cooldown(cursor)
            # 동일 업체/호기/항목의 마지막 알람 발생 시각만 조회
            cursor.execute(
                """SELECT alarm_dt FROM ai_alarm
                   WHERE comcode=%s AND deviceId=%s AND std_item=%s
                   ORDER BY alarm_dt DESC LIMIT 1""",
                (COM_CODE, device_id, std_item),
            )
            alarm_row = cursor.fetchone()
            if alarm_row:
                elapsed = (parse_time(alarm_dt) - parse_time(alarm_row[0])).total_seconds() / 60
                if elapsed < cooldown_min:
                    print(f"[알람 제한] {device_id} {std_item}: "
                          f"경과={elapsed:.2f}분 / 제한={cooldown_min:g}분")
                    continue

        value = result["value"]
        standard = result["standard"]
        grade = result["score"]
        
        #alarm_cont = f"{std_item} 경고: 현재값={value}, 기준값={standard}"
        alarm_cont = f"{std_item} 경고: 현재값={value:.2f}, 기준값={standard:.2f}"

        remark = "룰베이스 분석 경고"
        if is_stop:
            frequency = to_float(current.get("io029"))
            currents = [to_float(current.get(c)) for c in ("io007", "io008", "io009")]
            reasons = []
            if any(v == 0 for v in currents):
                reasons.append("정지:전류값0")
            if frequency is not None and frequency < 25:
                reasons.append("정지: 주파수25미만")
            alarm_cont = " / ".join(reasons)
            grade = None
            remark = "룰베이스 분석 정지"

        cursor.execute(
            """INSERT INTO ai_alarm
               (alarm_dt, comcode, deviceId, std_item, grade,
                alarm_cont, remark, alarm_send_yn)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (alarm_dt, COM_CODE, device_id, std_item, grade,
             alarm_cont[:100], remark, "N"),
        )
        alarm_count += 1
        print(f"[알람 발생] deviceId={device_id} {std_item} "
              f"현재={result['alarm']} / {alarm_cont}")

    return alarm_count


# ==========================================================
# 13. 세 설비 분석 / 누락 복구
# ==========================================================

BACKFILL_FROM = "2026-11-22 00:00:00"  # CLI에서 변경 가능


def connect_db():
    """config.py의 DB_CONFIG 사용 (MYSQL_* 환경변수와 호환)."""
    from config import DB_CONFIG
    settings = dict(DB_CONFIG)
    settings["autocommit"] = False
    return mysql.connector.connect(**settings)


def process_device(conn, device_id, watermark, batch_size, alarm_live_seconds):
    """장비 하나의 미처리 데이터 최대 batch_size건 처리. 실패 시 다른 장비는 계속."""
    cursor = conn.cursor()
    count = 0
    try:
        rows = get_sensor_data(cursor, device_id, watermark, batch_size)
        if not rows:
            conn.rollback()  # 읽기 트랜잭션 종료
            return watermark, 0
        previous = get_previous_sensor_data(cursor, device_id, rows[0]["input_time"])
        for current in rows:
            stamp = current["input_time"]
            try:
                results = analyze(cursor, current, previous, device_id)
                exclusions = alarm_exclusions(current)
                if exclusions:
                    print(f"[알람 제외] {device_id} {stamp}: {exclusions}", flush=True)
                saved = save_analysis(cursor, conn, current, results, device_id)
                alarm_count = 0
                # 과거 복구 데이터는 ai_alarm으로 재발송하지 않는다.
                age = (datetime.now() - parse_time(stamp)).total_seconds()
                if saved and 0 <= age <= alarm_live_seconds:
                    alarm_count = save_alarm(cursor, current, results, device_id)
                conn.commit()
                watermark = stamp
                count += int(saved)
                if saved:
                    print(f"[{device_id}] 저장 {stamp} / 알람 {alarm_count}건 / "
                          f"{'복구' if age > alarm_live_seconds else '실시간'}")
                previous = current
            except Exception as exc:
                conn.rollback()
                print(f"[ERROR] {device_id} {stamp}: {type(exc).__name__}: {exc}", flush=True)
                # 해당 장비는 다음 주기에 같은 시각부터 재시도
                break
        return watermark, count
    finally:
        cursor.close()


def main():
    global BACKFILL_FROM, VSD_PRESSURE_COLUMN
    parser = argparse.ArgumentParser(description="MEGACOM 3설비 룰베이스 분석 및 누락 복구")
    parser.add_argument("--once", action="store_true", help="각 설비 한 배치 처리 후 종료")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    parser.add_argument("--device-id", choices=DEVICE_IDS, default=None,
                        help="지정 설비만 처리 (생략 시 3개 모두)")
    parser.add_argument("--backfill-from", default=BACKFILL_FROM,
                        help="누락 복구 시작 시각 YYYY-MM-DD HH:MM:SS")
    parser.add_argument("--batch-size", type=int, default=100,
                        help="설비당 한 주기에 처리할 최대 건수")
    parser.add_argument("--alarm-live-seconds", type=int, default=30,
                        help="최근 데이터에만 ai_alarm 저장 (기본 30초)")
    parser.add_argument("--vsd-pressure-column", default=VSD_PRESSURE_COLUMN,
                        help="ai_data VSD 압력지령 컬럼명")
    args = parser.parse_args()
    VSD_PRESSURE_COLUMN = args.vsd_pressure_column.strip()
    if VSD_PRESSURE_COLUMN and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", VSD_PRESSURE_COLUMN):
        parser.error("잘못된 VSD 압력지령 컬럼명")
    if not VSD_PRESSURE_COLUMN:
        print("[설정 경고] VSD 압력지령 컬럼 미설정: 조건 4 미적용", flush=True)
    if args.interval <= 0 or args.batch_size <= 0 or args.alarm_live_seconds < 0:
        parser.error("interval, batch-size는 양수, alarm-live-seconds는 0 이상이어야 합니다")
    try:
        datetime.strptime(args.backfill_from, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        parser.error("--backfill-from 형식: YYYY-MM-DD HH:MM:SS")
    BACKFILL_FROM = args.backfill_from
    devices = (args.device_id,) if args.device_id else DEVICE_IDS
    # 시작할 때는 지정한 시작 시각부터 기존 저장 여부를 대조한다.
    watermarks = {device: None for device in devices}
    print(f"설비: {devices} / 복구 시작: {BACKFILL_FROM} / batch={args.batch_size}")
    conn = None
    try:
        while True:
            for device in devices:
                try:
                    if conn is None or not conn.is_connected():
                        conn = connect_db()
                        print("MySQL 연결 성공")
                    else:
                        conn.ping(reconnect=True, attempts=3, delay=2)
                    watermarks[device], n = process_device(
                        conn, device, watermarks[device], args.batch_size,
                        args.alarm_live_seconds)
                    if n:
                        print(f"[{device}] 이번 주기 {n}건 저장")
                except Exception as exc:
                    print(f"[ERROR] {device}: {type(exc).__name__}: {exc}", flush=True)
                    if conn is not None:
                        try:
                            conn.rollback()
                            conn.close()
                        except Exception:
                            pass
                    conn = None
            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("사용자 요청으로 종료")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        print("프로그램 종료")


if __name__ == "__main__":
    main()
