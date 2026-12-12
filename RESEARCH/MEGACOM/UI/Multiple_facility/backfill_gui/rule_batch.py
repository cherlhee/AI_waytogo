


import os
import math
import argparse
import re
from datetime import datetime, timedelta

import mysql.connector


# ==========================================================
# 1. 기본 설정
# ==========================================================

from targets import COMPANIES, DEVICES as DEVICE_IDS, pairs
COM_CODE = "ALL"

SOURCE_TABLE = "ai_data"
TARGET_TABLE = "ai_analysis"
VSD_PRESSURE_COLUMN = "io037"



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
        "standard_save_column": "gradestd_045"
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
        "standard_where": {"std_item": "io001"}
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

    if diff < 8:
        return 0

    if diff < 10:
        return 40

    return 70


# 전류 평균
def score_current(value, standard):

    if standard is None or standard <= 0:
        return None

    diff = (value - standard) / standard * 100

    if diff < 5:
        return 0

    if diff < 20:
        return 40

    if diff < 25:
        return 60

    return 70


# 토출압력: 현재 측정값과 DB 기준압력 비교
def score_pressure(value, standard):
    if value is None or standard is None:
        return None
    return 70 if value > standard else 0



# 오일온도
def score_oil(value, standard):

    if value is None or standard is None or standard <= 0:
        return None

    diff = (value - standard) / standard * 100

    if diff < 8:
        return 0

    if diff < 15:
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

    if value < 8:
        return 0

    if value <= 15:
        return 40

    return 70


# 전류 불균형
def score_current_unbalance(value, standard):

    if value < 60:
        return 0

    if value <= 80:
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


# ==========================================================
# 9. 최신 데이터 조회
# ==========================================================

def get_sensor_data(cursor, device_id, after_time=None, limit=100, overwrite=False):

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
        "io045",   # 외부온도 (유량계 온도)
        "io020", VSD_PRESSURE_COLUMN
    ]

    for col in required_columns:
        if col not in columns:
            columns.append(col)

    # SQL 컬럼 문자열 생성
    column_sql = ", ".join(
        f"`{column}`" for column in columns
    )

    # 각 장비별로 미처리 시각을 순서대로 조회한다.
    # 기존 ai_analysis에 존재하는 시각은 재분석하지 않는다.
    existing_filter = "" if overwrite else """AND NOT EXISTS (
              SELECT 1 FROM `{TARGET_TABLE}` AS a
              WHERE a.comcode=d.comcode AND a.deviceId=d.deviceId
                AND a.input_time=d.input_time
          )"""
    sql = f"""
        SELECT d.input_time, {', '.join('d.`' + c + '`' for c in columns)}
        FROM `{SOURCE_TABLE}` AS d
        WHERE d.comcode = %s AND d.deviceId = %s
          AND d.input_time >= %s
          AND d.input_time < %s
          AND (%s IS NULL OR d.input_time > %s)
          {existing_filter}
        ORDER BY d.input_time ASC
        LIMIT %s
    """
    cursor.execute(sql, (COM_CODE, device_id, BACKFILL_FROM, BACKFILL_TO,
                         after_time, after_time, limit))
    keys = ["input_time"] + columns
    return [dict(zip(keys, row)) for row in cursor.fetchall()]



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
        raise ValueError(f"기준값 조회 결과가 2건 이상입니다: {table}, {extra_where}")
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

def has_io020(current):
    value = current.get("io020")
    return value is not None and str(value).strip() != ""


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
    if has_io020(current):
        exclude(SENSORS, "io020 값 존재")
    return excluded


def is_stopped(current):
    frequency = to_float(current.get("io029"))
    return (frequency is not None and frequency < 25) or any(
        to_float(current.get(c)) == 0 for c in ("io007", "io008", "io009")
    )


def analyze(cursor, current, device_id):

    results = {}
    excluded = alarm_exclusions(current)
    frequency = to_float(current.get("io029"))
    stopped = is_stopped(current)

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


        # 불균형 항목은 측정값 중 최댓값을 저장
        if name in ("선간전압불균형", "전류불균형"):
            standard_to_save = max(values) if value is not None else None
        else:
            standard_to_save = standard




        score = None

        if value is not None:
            score = SCORE_FUNCTIONS[name](value, standard)

        results[name] = {
            "value": value,
            "standard": standard,
            "standard_to_save": standard_to_save,
            "score": score,
            "alarm": 7 if stopped else 0 if name in excluded else set_alarm(score),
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

def save_analysis(cursor, conn, current, results, device_id, overwrite=False):

    input_time = str(current["input_time"])[:19]

    # 중복 확인
    if not overwrite and already_exists(cursor, input_time, device_id):

        print(
            f"[{datetime.now()}] "
            f"이미 저장된 데이터: {input_time}"
        )

        return False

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
        to_float(current.get("io029")),
        7 if any(to_float(current.get(c)) == 0 for c in ("io007", "io008", "io009")) else (None if to_float(current.get("io029")) is None else (7 if to_float(current.get("io029")) < 25 else 0))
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

        # io900 stores the absolute voltage difference (V), not the percentage.
        # Scoring and alarm decisions still use the original percentage.
        value_to_save = result["value"]
        if name == "선간전압불균형" and value_to_save is not None:
            voltages = [to_float(current.get(col)) for col in sensor["columns"]]
            value_to_save = max(voltages) - min(voltages)
        elif name == "전류불균형" and value_to_save is not None:
            currents = [to_float(current.get(col)) for col in sensor["columns"]]
            value_to_save = max(currents) - min(currents)

        values.extend([
            value_to_save,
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

    if overwrite:
        cursor.execute(
            f"SELECT 1 FROM `{TARGET_TABLE}` WHERE comcode=%s AND deviceId=%s AND input_time=%s FOR UPDATE",
            tuple(values[:3]),
        )
        existing = cursor.fetchall()
        if len(existing) > 1:
            raise RuntimeError(f"Duplicate analysis keys: {COM_CODE}/{device_id}/{input_time}")
        if existing:
            assignments = ", ".join(f"`{c}`=%s" for c in columns[3:])
            cursor.execute(
                f"UPDATE `{TARGET_TABLE}` SET {assignments} WHERE comcode=%s AND deviceId=%s AND input_time=%s",
                tuple(values[3:] + values[:3]),
            )
            return True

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

    # 호출자가 ai_analysis 트랜잭션을 확정

    return True


# ==========================================================
# 13. Historical backfill with alarm recording
# ==========================================================
def parse_time(value):

    if isinstance(value, datetime):
        return value

    return datetime.strptime(
        str(value)[:19],
        "%Y-%m-%d %H:%M:%S"
    )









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
    if has_io020(current):
        return 0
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

        cursor.execute("SELECT 1 FROM ai_alarm WHERE comcode=%s AND deviceId=%s AND std_item=%s AND alarm_dt=%s LIMIT 1", (COM_CODE, device_id, std_item, alarm_dt))
        if cursor.fetchone():
            continue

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
                   WHERE comcode=%s AND deviceId=%s AND std_item=%s AND alarm_dt <= %s
                   ORDER BY alarm_dt DESC LIMIT 1""",
                (COM_CODE, device_id, std_item, alarm_dt),
            )
            alarm_row = cursor.fetchone()
            if alarm_row:
                elapsed = (parse_time(alarm_dt) - parse_time(alarm_row[0])).total_seconds() / 60
                if elapsed == 0 or elapsed < cooldown_min:
                    print(f"[알람 제한] {device_id} {std_item}: "
                          f"경과={elapsed:.2f}분 / 제한={cooldown_min:g}분")
                    continue

        value = result["value"]
        standard = result["standard"]
        grade = result["score"]
        
        #alarm_cont = f"{std_item} 경고: 현재값={value}, 기준값={standard}"
        fmt = lambda x: "NULL" if x is None else f"{x:.2f}"
        alarm_cont = f"{std_item} 경고: 현재값={fmt(value)}, 기준값={fmt(standard)}"

        remark = "룰베이스 배치 분석 경고"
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
            remark = "룰베이스 배치 분석 정지"

        cursor.execute(
            """INSERT INTO ai_alarm
               (alarm_dt, comcode, deviceId, std_item, grade,
                alarm_cont, remark)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (alarm_dt, COM_CODE, device_id, std_item, grade,
             alarm_cont[:100], remark),
        )
        alarm_count += 1
        print(f"[알람 발생] deviceId={device_id} {std_item} "
              f"현재={result['alarm']} / {alarm_cont}")

    return alarm_count



BACKFILL_FROM = "2026-12-01 00:00:00"
BACKFILL_TO = "2026-12-02 00:00:00"


def connect_db():
    from config import DB_CONFIG
    settings = dict(DB_CONFIG)
    settings["autocommit"] = False
    return mysql.connector.connect(**settings)


def process_device(conn, device_id, batch_size, save_alarms=False, overwrite=False):
    cursor = conn.cursor()
    watermark = None
    total = 0
    try:
        while True:
            rows = get_sensor_data(cursor, device_id, watermark, batch_size, overwrite)
            if not rows:
                conn.rollback()
                return total
            saved_count = 0
            alarm_count = 0
            skipped_stop = 0
            for current in rows:
                stamp = current["input_time"]
                watermark = stamp
                if is_stopped(current):
                    skipped_stop += 1
                    cols = ["io029", "alarm_029"]
                    for sensor in SENSORS.values():
                        code = sensor["code"]
                        cols.extend([f"io{code}", f"grade_{code}", f"alarm_{code}"])
                        if sensor.get("standard_save_column"):
                            cols.append(sensor["standard_save_column"])
                    cursor.execute(f"UPDATE `{TARGET_TABLE}` SET " + ", ".join(f"`{c}`=NULL" for c in cols) + " WHERE comcode=%s AND deviceId=%s AND input_time=%s", (COM_CODE, device_id, str(stamp)[:19]))
                    # Preserve stop alarm handling without writing ai_analysis.
                    if save_alarms and not has_io020(current):
                        stop_results = {"전류평균": {"alarm": 7, "value": None,
                                                    "standard": None, "score": None}}
                        alarm_count += save_alarm(cursor, current, stop_results, device_id)
                    continue
                results = analyze(cursor, current, device_id)
                saved = save_analysis(cursor, conn, current, results, device_id, overwrite)
                if saved and save_alarms:
                    alarm_count += save_alarm(cursor, current, results, device_id)
                saved_count += int(saved)
                watermark = stamp
            conn.commit()
            total += saved_count
            print(f"[{device_id}] batch={saved_count} skipped_stop={skipped_stop} alarms={alarm_count} total={total} last={watermark}", flush=True)
    except BaseException:
        conn.rollback()
        raise
    finally:
        cursor.close()


def main():
    global BACKFILL_FROM, BACKFILL_TO, COM_CODE
    parser = argparse.ArgumentParser(description="RULE historical backfill (inclusive calendar dates)")
    parser.add_argument("--comcode", choices=("ALL", *COMPANIES), default="ALL")
    parser.add_argument("--date", help="Single day: YYYY-MM-DD")
    parser.add_argument("--start-date", help="First day: YYYY-MM-DD")
    parser.add_argument("--end-date", help="Last day (inclusive): YYYY-MM-DD")
    parser.add_argument("--device-id", choices=DEVICE_IDS)
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--save-alarm", action="store_true", help="Also write historical alarms to ai_alarm")
    parser.add_argument("--overwrite", action="store_true", default=True, help="Reanalyze and update existing RULE columns")
    args = parser.parse_args()
    COM_CODE = args.comcode
    if args.date and (args.start_date or args.end_date):
        parser.error("Use --date or --start-date/--end-date, not both")
    if bool(args.start_date) != bool(args.end_date):
        parser.error("Specify both --start-date and --end-date")
    try:
        start = datetime.strptime(args.date or args.start_date or "2026-12-01", "%Y-%m-%d")
        end = datetime.strptime(args.date or args.end_date or "2026-12-01", "%Y-%m-%d")
        if end < start:
            parser.error("--end-date must not precede --start-date")
        BACKFILL_FROM = start.strftime("%Y-%m-%d %H:%M:%S")
        BACKFILL_TO = (end + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError):
        parser.error("Dates must be valid YYYY-MM-DD values")
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")
    try:
        selected = pairs(args.comcode, args.device_id)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Backfill: {BACKFILL_FROM} <= input_time < {BACKFILL_TO}")
    print("Target: ai_analysis and ai_alarm; historical alarms enabled" if args.save_alarm else "Target: ai_analysis only; alarm recording disabled")
    print("Mode: overwrite" if args.overwrite else "Mode: new only")
    conn = connect_db()
    try:
        if args.overwrite:
            cur = conn.cursor()
            try:
                cur.execute("SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s", (TARGET_TABLE,))
                row = cur.fetchone()
                if not row or row[0].upper() != "INNODB":
                    raise RuntimeError("Overwrite requires InnoDB ai_analysis")
            finally:
                cur.close()
            conn.rollback()
        total = 0
        for index, (COM_CODE, device) in enumerate(selected, 1):
            print(f"[{index}/{len(selected)}] {COM_CODE}/{device}", flush=True)
            count = process_device(conn, device, args.batch_size, args.save_alarm, args.overwrite)
            total += count
            print(f"[{device}] completed: {count} processed rows", flush=True)
        print(f"Backfill completed: {total} processed rows", flush=True)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
