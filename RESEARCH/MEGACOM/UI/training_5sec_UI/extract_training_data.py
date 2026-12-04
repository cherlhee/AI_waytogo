import mysql.connector
import pandas as pd
import os
from pathlib import Path
from dotenv import load_dotenv

# ==========================================
# 1. 기본 설정
# ==========================================
ROOT = Path(__file__).resolve().parent

DEVICE_ID = "R00012"
COMCODE = "C00088"

START_DATE = "2026-11-01 00:00:00"
END_DATE = "2026-12-01 00:00:00"

OUTPUT_FILE = ROOT / "R00012_202611.csv"

# ==========================================
# 2. MySQL 환경설정
# ==========================================
load_dotenv(ROOT / "mysql_config.env", override=True)

DB_CONFIG = {
    "host": os.getenv("MYSQL_HOST") or os.getenv("DB_HOST"),
    "port": int(
        os.getenv("MYSQL_PORT") or
        os.getenv("DB_PORT") or 3307
    ),
    "user": os.getenv("MYSQL_USER") or os.getenv("DB_USER"),
    "password": (
        os.getenv("MYSQL_PASSWORD") or
        os.getenv("DB_PASSWORD")
    ),
    "database": (
        os.getenv("MYSQL_DATABASE") or
        os.getenv("DB_NAME") or "airpredict"
    ),
    "connection_timeout": 30
}

# ==========================================
# 3. 데이터 추출 SQL
# ==========================================
SQL = """
SELECT
    input_time,
    comcode,
    deviceId,
    io003,
    io028,
    io010,
    io044,
    io045,
    io046,
    io048,
    io007,
    io008,
    io009,
    io004,
    io005
FROM ai_data
WHERE comcode = %s
  AND deviceId = %s
  AND input_time >= %s
  AND input_time < %s
ORDER BY input_time ASC
"""

# ==========================================
# 4. 데이터 추출 및 저장
# ==========================================
def main():

    conn = None
    cursor = None

    try:
        print("=" * 60)
        print("MEGACOM TRAINING DATA EXTRACTION")
        print("=" * 60)

        print(f"Device ID  : {DEVICE_ID}")
        print(f"Start Date : {START_DATE}")
        print(f"End Date   : {END_DATE}")

        conn = mysql.connector.connect(**DB_CONFIG)

        print("MySQL 연결 성공")
        print("데이터 추출 중...")

        cursor = conn.cursor()

        cursor.execute(
            SQL,
            (
                COMCODE,
                DEVICE_ID,
                START_DATE,
                END_DATE
            )
        )

        columns = [col[0] for col in cursor.description]
        rows = cursor.fetchall()

        df = pd.DataFrame(rows, columns=columns)

        if df.empty:
            print("[WARNING] 조회된 데이터가 없습니다.")
            return

        print(f"전체 데이터: {len(df):,}건")

        # 숫자형 데이터 변환
        sensor_columns = [
            col for col in df.columns
            if col.startswith("io")
        ]

        for col in sensor_columns:
            df[col] = pd.to_numeric(
                df[col], errors="coerce"
            )

        # ==================================
        # 5. CSV 저장
        # ==================================
        df.to_csv(
            OUTPUT_FILE,
            index=False,
            encoding="utf-8-sig"
        )

        print("\nCSV 파일 저장 완료")
        print(f"저장 위치: {OUTPUT_FILE}")

        # ==================================
        # 6. 데이터 통계
        # ==================================
        print("\n" + "=" * 60)
        print("DATA STATISTICS")
        print("=" * 60)

        print(f"전체 데이터 : {len(df):,}건")
        print(f"최초 시간   : {df['input_time'].min()}")
        print(f"최종 시간   : {df['input_time'].max()}")

        print(f"최저 온도   : {df['io003'].min():.2f}℃")
        print(f"최고 온도   : {df['io003'].max():.2f}℃")
        print(f"평균 온도   : {df['io003'].mean():.2f}℃")

        # 정상 운전 데이터
        running = df[
            (df["io007"] > 0) &
            (df["io008"] > 0) &
            (df["io009"] > 0)
        ]

        print(f"\n정상 운전 데이터: {len(running):,}건")

        # 고온 데이터 통계
        for temp in [80, 85, 90]:

            count = (running["io003"] >= temp).sum()

            ratio = (
                count / len(running) * 100
                if len(running) > 0 else 0
            )

            print(
                f"{temp}℃ 이상: "
                f"{count:,}건 ({ratio:.2f}%)"
            )

        # 결측치 확인
        print("\n[MISSING DATA]")
        print(df.isnull().sum())

        print("\n[FILE SIZE]")
        print(
            f"{OUTPUT_FILE.stat().st_size / 1024**2:.2f} MB"
        )

        print("\n데이터 추출 완료")

    except Exception as e:
        print(f"[ERROR] {e}")

    finally:

        if cursor is not None:
            cursor.close()

        if conn is not None:
            conn.close()

        print("MySQL 연결 종료")


if __name__ == "__main__":
    main()