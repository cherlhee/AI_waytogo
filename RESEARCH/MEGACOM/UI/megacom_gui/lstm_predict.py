"""MEGACOM: ai_data 최신 시각 기준 LSTM 예측, 목표시각 실제온도 보정 및 MAE/RMSE 조회.

사용: python lstm_predict.py --once
      python lstm_predict.py --interval 5
"""
import argparse
import json
import logging
import time
from datetime import timedelta

import joblib
import mysql.connector
import numpy as np
import pandas as pd

from config import (
    DB_CONFIG, COMCODE, DEVICE_ID, MODEL_DIR, HORIZONS,
    FEATURES, INPUT_MINUTES,
)
from lstm_features import minute_features

LOG = logging.getLogger("lstm_predict")

# ai_data의 실제 컬럼명은 deviceId (ai_oiltemp은 device_id)
SENSOR_COLS = (
    "io003", "io028", "io010", "io044", "io045", "io046", "io048",
    "io007", "io008", "io009", "io004", "io005",
)


def get_latest(conn, comcode, device_id):
    sql = """
        SELECT
            comcode,
            deviceId,
            input_time,
            io003, io007, io008, io009, io029
        FROM ai_data
        WHERE comcode = %s
          AND deviceId = %s
        ORDER BY input_time DESC
        LIMIT 1
    """

    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(sql, (comcode, device_id))
        latest = cur.fetchone()

        if latest:
            latest["device_id"] = latest["deviceId"]
            latest["oil_temp_current"] = float(latest["io003"]) if latest["io003"] not in (None, "") else None
            latest["input_time"] = pd.Timestamp(
                latest["input_time"]
            ).to_pydatetime()

        return latest

    finally:
        cur.close()


def stop_reason(latest):
    def number(key):
        try:
            value = float(latest.get(key))
            return value if np.isfinite(value) else None
        except (TypeError, ValueError):
            return None
    currents = [number(k) for k in ("io007", "io008", "io009")]
    frequency = number("io029")
    reasons = []
    if any(v == 0 for v in currents):
        reasons.append("전류값0")
    if frequency is not None and frequency < 25:
        reasons.append("주파수25미만")
    if reasons:
        return "정지:" + ",".join(reasons)
    if frequency is None or any(v is None or v < 0 for v in currents):
        return "판정불가:전류/주파수 이상"
    return None


def get_history(conn, latest):
    """ai_oiltemp.id의 업체/설비/시각에 대응하는 ai_data 과거 38분 센서값.

    ai_data.input_time은 VARCHAR(20) 'YYYY-MM-DD HH:MM:SS' 형식을 가정.
    ISO 형식(T 구분자), 밀리초/UTC 등 다른 형식이면 수정 필요.
    """
    end = pd.Timestamp(latest["input_time"]).to_pydatetime()
    start = end - timedelta(minutes=38)
    columns = ", ".join(("input_time", *SENSOR_COLS))
    sql = f"""SELECT {columns}
              FROM ai_data
              WHERE comcode=%s AND deviceId=%s
                AND input_time > %s AND input_time <= %s
              ORDER BY input_time ASC"""
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(sql, (
            latest["comcode"], latest["device_id"],
            start.strftime("%Y-%m-%d %H:%M:%S"),
            end.strftime("%Y-%m-%d %H:%M:%S"),
        ))
        rows = cur.fetchall()
    finally:
        cur.close()
    if not rows:
        return pd.DataFrame(columns=("input_time", *SENSOR_COLS))
    df = pd.DataFrame(rows)
    df["input_time"] = pd.to_datetime(df["input_time"], errors="coerce")
    df = df.dropna(subset=["input_time"])
    for col in SENSOR_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    LOG.info("기준 input_time=%s / ai_data 센서 %d건", latest["input_time"], len(df))
    return df


def integrated_gradients(model, x, sy, steps=16):
    import tensorflow as tf
    z = tf.convert_to_tensor(x, dtype=tf.float32)
    baseline = tf.zeros_like(z)
    total = tf.zeros_like(z)
    for alpha in np.linspace(0, 1, steps + 1)[1:]:
        v = baseline + float(alpha) * (z - baseline)
        with tf.GradientTape() as tape:
            tape.watch(v)
            y = model(v, training=False)
        grad = tape.gradient(y, v)
        if grad is None:
            raise ValueError("Integrated Gradients 계산 실패: 기울기 없음")
        total += grad
    attrs = (z - baseline) * total / steps
    by_feature = tf.reduce_sum(attrs, axis=1).numpy()[0] * float(sy.scale_[0])
    return {name: round(float(val), 4) for name, val in zip(FEATURES, by_feature)}


def importance_as_sorted_json(importance):
    """중요도 내림차순 JSON 배열 생성 (MySQL JSON 배열은 순서 유지)."""
    if isinstance(importance, dict):
        items = importance.items()
    elif isinstance(importance, list):
        items = [(row["feature"], row["importance"]) for row in importance]
    else:
        raise TypeError("중요도는 dict 또는 feature/importance 객체 배열이어야 합니다")

    ranked = [
        {"feature": str(feature), "importance": float(value)}
        for feature, value in items
    ]
    if not all(np.isfinite(row["importance"]) for row in ranked):
        raise ValueError("중요도에 NaN 또는 무한대가 있습니다")
    ranked.sort(key=lambda row: row["importance"], reverse=True)
    return json.dumps(ranked, ensure_ascii=False, allow_nan=False)


def check_schema(conn):
    cur = conn.cursor()
    try:
        cur.execute("SHOW COLUMNS FROM ai_lstm_r")
        cols = {row[0] for row in cur.fetchall()}
    finally:
        cur.close()
    device_col = next((c for c in ("device_id", "deviceId") if c in cols), None)
    required = {"idx", "comcode", "input_time", "current_datetime",
                "prediction_horizon_min", "prediction_target_time",
                "oil_temp_current", "oil_temp_actual", "prediction_error",
                "lstm_prediction", "lstm_anomaly_score", "feature_importance",
                "feature_contributions", "model_version", "created_at", "prediction_result"}
    missing = required - cols
    if not device_col or missing:
        raise ValueError(f"ai_lstm_r 스키마 확인 필요: device={device_col}, 누락={sorted(missing)}")
    return device_col


def write_results(conn, latest, outputs, importances, contributions, version, device_col):
    """4개 예측 저장. 실제온도/오차는 미래 시각에 별도 보정."""
    if latest["oil_temp_current"] is None or not np.isfinite(latest["oil_temp_current"]):
        raise ValueError("현재 io003 온도가 유효하지 않습니다")
    sql = f"""
        INSERT INTO ai_lstm_r
        (comcode, `{device_col}`, input_time, current_datetime,
         prediction_horizon_min, prediction_target_time,
         oil_temp_current, lstm_prediction, lstm_anomaly_score,
         feature_importance, feature_contributions, model_version, created_at, prediction_result)
        VALUES (%s,%s,%s,NOW(3),%s,%s,%s,%s,NULL,%s,%s,%s,NOW(3),NULL)
        ON DUPLICATE KEY UPDATE
            oil_temp_current=VALUES(oil_temp_current),
            lstm_prediction=VALUES(lstm_prediction),
            prediction_result=NULL,
            feature_importance=VALUES(feature_importance),
            feature_contributions=COALESCE(VALUES(feature_contributions), feature_contributions),
            current_datetime=NOW(3)
    """
    cur = conn.cursor()
    try:
        for horizon, prediction in outputs.items():
            contribution = (json.dumps({"method": "integrated_gradients", "unit": "C",
                                        "values": contributions[horizon]}, ensure_ascii=False)
                            if contributions.get(horizon) is not None else None)
            cur.execute(sql, (latest["comcode"], latest["device_id"],
                              latest["input_time"], horizon,
                              latest["input_time"] + timedelta(minutes=horizon),
                              round(latest["oil_temp_current"], 2),
                              round(float(prediction), 2),
                              importance_as_sorted_json(importances[horizon]),
                              contribution, version))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def write_stopped(conn, latest, reason, version, device_col):
    sql = f"""
        INSERT INTO ai_lstm_r
        (comcode, `{device_col}`, input_time, current_datetime,
         prediction_horizon_min, prediction_target_time, oil_temp_current,
         lstm_prediction, lstm_anomaly_score, feature_importance,
         feature_contributions, model_version, created_at, prediction_result)
        VALUES (%s,%s,%s,NOW(3),%s,%s,%s,NULL,NULL,NULL,NULL,%s,NOW(3),%s)
        ON DUPLICATE KEY UPDATE
            current_datetime=NOW(3), oil_temp_current=VALUES(oil_temp_current),
            lstm_prediction=NULL, lstm_anomaly_score=NULL,
            feature_importance=NULL, feature_contributions=NULL,
            prediction_error=NULL, prediction_result=VALUES(prediction_result)
    """
    cur = conn.cursor()
    try:
        for horizon in HORIZONS:
            cur.execute(sql, (latest["comcode"], latest["device_id"],
                              latest["input_time"], horizon,
                              latest["input_time"] + timedelta(minutes=horizon),
                              latest["oil_temp_current"], version, reason))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def update_actuals(conn, comcode, device_id, device_col, latest_time, tolerance_seconds=5, batch=500):
    """센서 기준시각이 목표시각+허용오차에 도달한 건만 보정.

    ai_data.input_time: YYYY-MM-DD HH:MM:SS 문자열. 같은 설비의 가장 가까운
    관측값을 ±tolerance_seconds 내에서 선택. 없으면 NULL 유지.
    """
    cur = conn.cursor(dictionary=True)
    updated = 0
    try:
        # 미래 관측값까지 고려한 뒤에 확정; 누락된 센서값은 NULL로 남김.
        cutoff = latest_time - timedelta(seconds=tolerance_seconds)
        cur.execute(f"""
            SELECT idx, prediction_target_time, lstm_prediction
            FROM ai_lstm_r
            WHERE comcode=%s AND `{device_col}`=%s
              AND oil_temp_actual IS NULL
              AND lstm_prediction IS NOT NULL
              AND prediction_target_time <= %s
            ORDER BY prediction_target_time ASC LIMIT %s
        """, (comcode, device_id, cutoff, batch))
        pending = cur.fetchall()
        for row in pending:
            target = pd.Timestamp(row["prediction_target_time"]).to_pydatetime()
            lo = (target - timedelta(seconds=tolerance_seconds)).strftime("%Y-%m-%d %H:%M:%S")
            hi = (target + timedelta(seconds=tolerance_seconds)).strftime("%Y-%m-%d %H:%M:%S")
            cur.execute("""
                SELECT input_time, io003 FROM ai_data
                WHERE comcode=%s AND deviceId=%s
                  AND input_time >= %s AND input_time <= %s
                  AND io003 IS NOT NULL AND TRIM(io003) <> ''
                ORDER BY input_time ASC
            """, (comcode, device_id, lo, hi))
            candidates = []
            for r in cur.fetchall():
                try:
                    value = float(r["io003"])
                    ts = pd.Timestamp(r["input_time"]).to_pydatetime()
                    if np.isfinite(value):
                        candidates.append((abs((ts-target).total_seconds()), ts, value))
                except (ValueError, TypeError):
                    continue
            if not candidates:
                continue
            _, actual_time, actual = min(candidates, key=lambda x: (x[0], x[1]))
            prediction = float(row["lstm_prediction"])
            cur.execute("""
                UPDATE ai_lstm_r
                SET oil_temp_actual=%s, prediction_error=%s
                WHERE idx=%s AND oil_temp_actual IS NULL
            """, (round(actual, 2), round(prediction-actual, 2), row["idx"]))
            updated += cur.rowcount
        conn.commit()
        if updated:
            LOG.info("실제온도/오차 보정 %d건 (조회 %d건)", updated, len(pending))
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
    return updated


def log_metrics(conn, comcode, device_id, device_col):
    """예측기간별 누적 MAE/RMSE (실제온도 확보 건만)."""
    cur = conn.cursor()
    try:
        cur.execute(f"""
            SELECT prediction_horizon_min, COUNT(*),
                   ROUND(AVG(ABS(prediction_error)),3),
                   ROUND(SQRT(AVG(POW(prediction_error,2))),3)
            FROM ai_lstm_r
            WHERE comcode=%s AND `{device_col}`=%s
              AND prediction_error IS NOT NULL
              AND lstm_prediction IS NOT NULL
            GROUP BY prediction_horizon_min ORDER BY prediction_horizon_min
        """, (comcode, device_id))
        for horizon, n, mae, rmse in cur.fetchall():
            LOG.info("%s분 성능: N=%d MAE=%s°C RMSE=%s°C", horizon, n, mae, rmse)
    finally:
        cur.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="한 번만 실행")
    parser.add_argument("--interval", type=float, default=5, help="폴링 간격(초)")
    parser.add_argument("--explain-every", type=int, default=12,
                        help="새 ID 몇 건마다 IG를 계산할지 (0=미계산)")
    parser.add_argument("--comcode", default=COMCODE)
    parser.add_argument("--device-id", default=DEVICE_ID)
    args = parser.parse_args()
    if not args.comcode or not args.device_id:
        parser.error("--comcode 및 --device-id를 지정하세요")
    if args.interval <= 0 or args.explain_every < 0:
        parser.error("--interval은 양수, --explain-every는 0 이상이어야 합니다")

    from tensorflow.keras.models import load_model
    meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
    if (tuple(meta["features"]) != tuple(FEATURES)
            or int(meta["input_minutes"]) != INPUT_MINUTES
            or tuple(meta["horizons"]) != tuple(HORIZONS)):
        raise ValueError("학습 모델과 추론 설정이 다릅니다")

    scaler_x = joblib.load(MODEL_DIR / "scaler_X.pkl")
    scaler_y = joblib.load(MODEL_DIR / "scaler_y.pkl")
    models = {h: load_model(MODEL_DIR / f"lstm_{h}min.keras", compile=False)
              for h in HORIZONS}
    importances = {
        h: json.loads((MODEL_DIR / f"importance_{h}min.json").read_text(encoding="utf-8"))
        for h in HORIZONS
    }

    last_success = None
    schema_device_col = None
    count = 0
    while True:
        conn = None
        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            if schema_device_col is None:
                schema_device_col = check_schema(conn)
            latest = get_latest(conn, args.comcode, args.device_id)
            # 실제온도 보정은 새로운 LSTM 예측보다 먼저 실행합니다.
            # io044 등 입력 특징의 결측으로 예측이 실패하더라도 과거 예측의
            # oil_temp_actual / prediction_error 갱신은 계속 수행됩니다.
            if latest is not None:
                try:
                    updated = update_actuals(
                        conn, args.comcode, args.device_id,
                        schema_device_col, latest["input_time"]
                    )
                    if updated or args.once:
                        log_metrics(conn, args.comcode, args.device_id, schema_device_col)
                except Exception:
                    LOG.exception("과거 예측 실제온도 보정 실패 (새 예측은 계속 시도)")
                    conn.rollback()

            reason = stop_reason(latest) if latest is not None else None
            if latest is None:
                LOG.warning("ai_data에 해당 업체/설비의 데이터가 없습니다")
            elif latest["input_time"] != last_success and reason is not None:
                if reason.startswith("정지:"):
                    write_stopped(conn, latest, reason, meta["version"], schema_device_col)
                    LOG.info("%s %s %s: LSTM 예측 생략, 정지 %d행 저장",
                             args.device_id, latest["input_time"], reason, len(HORIZONS))
                else:
                    LOG.warning("%s %s: LSTM 예측 생략", args.device_id, reason)
                last_success = latest["input_time"]
            elif latest["input_time"] != last_success:
                history = get_history(conn, latest)
                if history.empty:
                    raise ValueError("ai_data 과거 센서 데이터가 없습니다. 시간 형식을 확인하세요")


                # ///////////////////

                # minute_data = minute_features(history, anchor=latest["input_time"], realtime=True)
                
                # tail = minute_data.iloc[-INPUT_MINUTES:]
                
                # if len(tail) != INPUT_MINUTES or tail[list(FEATURES)].isna().any().any():
                #     raise ValueError("과거 30분 입력이 부족하거나 센서 결측값이 있습니다")
                # //////////////////////////////////




                minute_data = minute_features(
                    history,
                    anchor=latest["input_time"],
                    realtime=True
                )

                tail = minute_data.iloc[-INPUT_MINUTES:]

                print("\n========== LSTM 입력 데이터 검사 ==========")
                print("원본 센서 데이터:", len(history))
                print("1분 특징 데이터:", len(minute_data))
                print("LSTM 입력 데이터:", len(tail))
                print("필요한 데이터:", INPUT_MINUTES)

                # 특징별 결측값 확인
                missing = tail[list(FEATURES)].isna().sum()

                print("\n특징별 결측값:")
                print(missing[missing > 0])

                # 결측값이 발생한 시각 확인
                invalid = tail[tail[list(FEATURES)].isna().any(axis=1)]

                if not invalid.empty:
                    print("\n결측값 발생 행:")
                    print(invalid[list(FEATURES)].to_string())

                if len(tail) != INPUT_MINUTES:
                    raise ValueError(
                        f"입력 데이터 부족: {len(tail)}/{INPUT_MINUTES}"
                    )


                # ==========================================
                # 결측값 발생 컬럼 및 시각 확인
                # ==========================================

                missing = tail[list(FEATURES)].isna().sum()

                print("\n========== 결측값 검사 ==========")

                for col, missing_count in missing.items():
                    if missing_count > 0:
                        print(f"결측 컬럼: {col}, 결측 개수: {missing_count}")

                # 결측값이 발생한 행 확인
                invalid = tail[tail[list(FEATURES)].isna().any(axis=1)]

                if not invalid.empty:
                    print("\n결측값 발생 데이터:")
                    print(invalid.to_string())





                # ==========================================
                # LSTM 입력 결측값 검사
                # ==========================================

                invalid = tail[tail[list(FEATURES)].isna().any(axis=1)]

                if not invalid.empty:
                    print("\n========== LSTM 결측값 상세 분석 ==========")

                    for t, row in invalid.iterrows():
                        missing_cols = row.index[row.isna()].tolist()

                        print(f"\n결측 발생 시각: {t}")
                        print(f"결측 특징값: {missing_cols}")

                        # 해당 시각 이전 60초의 원본 센서 데이터 확인
                        start = t - pd.Timedelta(minutes=1)

                        raw_window = history[
                            (history["input_time"] > start) &
                            (history["input_time"] <= t)
                        ]

                        print(f"해당 1분 원본 데이터: {len(raw_window)}건")

                        if not raw_window.empty:
                            print("원본 센서 결측 개수:")
                            print(
                                raw_window[list(SENSOR_COLS)]
                                .isna()
                                .sum()
                                .to_string()
                            )

                    raise ValueError(
                        "LSTM 입력 특징값에 결측값이 있습니다"
                    )















                x = scaler_x.transform(tail[list(FEATURES)]).astype("float32")
                x = x.reshape(1, INPUT_MINUTES, len(FEATURES))
                outputs = {
                    h: float(scaler_y.inverse_transform(models[h].predict(x, verbose=0))[0, 0])
                    for h in HORIZONS
                }
                explain = args.explain_every > 0 and count % args.explain_every == 0
                contributions = {
                    h: integrated_gradients(models[h], x, scaler_y) if explain else None
                    for h in HORIZONS
                }
                write_results(conn, latest, outputs, importances, contributions, meta["version"], schema_device_col)
                last_success = latest["input_time"]
                count += 1
                LOG.info("저장 완료 input_time=%s, oil_temp_current=%.2f°C, 예측=%s, IG=%s",
                         last_success, latest["oil_temp_current"], outputs, explain)
            if args.once:
                break
        except Exception:
            LOG.exception("예측/DB 처리 실패")
            if args.once:
                raise
        finally:
            if conn is not None and conn.is_connected():
                conn.close()
        if not args.once:
            time.sleep(args.interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    main()
