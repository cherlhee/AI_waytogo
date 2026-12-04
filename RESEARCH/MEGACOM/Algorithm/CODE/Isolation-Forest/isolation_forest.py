

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import joblib
import matplotlib.pyplot as plt

from sklearn.ensemble import IsolationForest


# ==========================================
# 1. 기본 설정
# ==========================================

CONTAMINATION = 0.005
N_ESTIMATORS = 300
RANDOM_STATE = 42

MIN_FREQUENCY = 25
PROTECT_TEMP = 80
PROTECT_MINUTES = 120

RAW_FEATURES = [
    "io028",
    "io010",
    "io044",
    "io045",
    "io046",
    "io007",
    "io008",
    "io009",
    "io004",
    "io005",
    "io029"
]

FEATURES = RAW_FEATURES + [
    "current_avg",
    "voltage_avg",
    "current_unbalance"
]


# ==========================================
# 2. CSV 파일 읽기
# ==========================================

def read_csv(path):

    for encoding in [
        "utf-8-sig",
        "cp949",
        "euc-kr"
    ]:

        try:

            for header in [0, 1]:

                df = pd.read_csv(
                    path,
                    encoding=encoding,
                    header=header,
                    low_memory=False
                )

                df.columns = (
                    df.columns.str.strip()
                    .str.lower()
                )

                if "io003" in df.columns:
                    return df

        except UnicodeDecodeError:
            continue

    raise ValueError(
        "Cannot read CSV or find sensor columns"
    )


# ==========================================
# 3. 데이터 전처리
# ==========================================

def prepare_data(df):

    df = df.copy()

    if "_time" in df.columns:

        df.rename(
            columns={"_time": "input_time"},
            inplace=True
        )

    if "input_time" not in df.columns:

        raise ValueError(
            "Missing input_time column"
        )

    # 시간대가 있는 데이터는 한국 시간으로 변환
    # 시간대가 없는 데이터는 기존 시간 유지

    def parse_time(value):

        try:

            t = pd.Timestamp(value)

            if t.tzinfo is not None:

                t = (
                    t.tz_convert("Asia/Seoul")
                    .tz_localize(None)
                )

            return t

        except Exception:
            return pd.NaT

    df["input_time"] = (
        df["input_time"].map(parse_time)
    )

    df = (
        df.dropna(subset=["input_time"])
        .sort_values("input_time")
        .reset_index(drop=True)
    )

    # 한 설비의 데이터만 처리

    for col in ["deviceid", "device_id"]:

        if col in df.columns:

            if df[col].dropna().nunique() > 1:

                raise ValueError(
                    "Use one device per CSV"
                )

    required = RAW_FEATURES + ["io003"]

    for col in required:

        if col not in df.columns:

            raise ValueError(
                f"Missing column: {col}"
            )

        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df[required] = df[required].replace(
        [np.inf, -np.inf],
        np.nan
    )

    return df


# ==========================================
# 4. 시간 순서 기반 데이터 분할
# ==========================================

def split_data(df):

    start = df["input_time"].min()
    end = df["input_time"].max()

    duration = end - start

    if duration <= pd.Timedelta(0):

        raise ValueError(
            "Invalid time range"
        )

    train_end = start + duration * 0.70
    val_end = start + duration * 0.85

    df["data_split"] = np.select(
        [
            df["input_time"] < train_end,
            df["input_time"] < val_end
        ],
        [
            "train",
            "validation"
        ],
        default="test"
    )

    print(f"Training end   : {train_end}")
    print(f"Validation end : {val_end}")

    return df


# ==========================================
# 5. 정지 상태 판정
# ==========================================

def detect_stopped_data(df):

    df["stop_current"] = (
        (df["io007"] <= 0) |
        (df["io008"] <= 0) |
        (df["io009"] <= 0)
    )

    df["stop_frequency"] = (
        df["io029"] <= MIN_FREQUENCY
    )

    df["invalid_sensor"] = (
        df[
            RAW_FEATURES + ["io003"]
        ].isna().any(axis=1)
    )

    df["stop_flag"] = (
        df["stop_current"] |
        df["stop_frequency"]
    )

    return df


# ==========================================
# 6. 파생 특징 생성
# ==========================================

def create_features(df):

    currents = df[
        ["io007", "io008", "io009"]
    ]

    df["current_avg"] = currents.mean(axis=1)

    df["voltage_avg"] = df[
        ["io004", "io005"]
    ].mean(axis=1)

    deviation = currents.sub(
        df["current_avg"],
        axis=0
    ).abs()

    df["current_unbalance"] = (
        deviation.max(axis=1)
        / df["current_avg"].replace(0, np.nan)
        * 100
    )

    df[FEATURES] = df[FEATURES].replace(
        [np.inf, -np.inf],
        np.nan
    )

    return df


# ==========================================
# 7. 고온 데이터 보호
# ==========================================

def protect_high_temperature(df):

    train = df["data_split"].eq("train")

    time = pd.DatetimeIndex(
        df["input_time"]
    )

    high_temp = (
        train &
        df["io003"].ge(PROTECT_TEMP)
    )

    high_times = time[high_temp.to_numpy()]

    # 고온 도달 이전 120분 보호
    # 구간 누적 방식으로 대용량 데이터 처리

    delta = pd.Timedelta(
        minutes=PROTECT_MINUTES
    )

    left = time.searchsorted(
        high_times - delta,
        side="left"
    )

    right = time.searchsorted(
        high_times,
        side="right"
    )

    counts = np.zeros(
        len(df) + 1,
        dtype=np.int64
    )

    np.add.at(counts, left, 1)
    np.add.at(counts, right, -1)

    df["protected"] = (
        (np.cumsum(counts[:-1]) > 0)
        & train.to_numpy()
    )

    return df


# ==========================================
# 8. Isolation Forest 사전학습
# ==========================================

def train_isolation_forest(
    df,
    contamination
):

    train = df["data_split"].eq("train")

    running = ~df["stop_flag"]

    valid = (
        ~df["invalid_sensor"]
        & df[FEATURES].notna().all(axis=1)
    )

    fit_mask = train & running & valid

    X_train = df.loc[
        fit_mask,
        FEATURES
    ]

    if len(X_train) < 100:

        raise ValueError(
            "Insufficient valid training data"
        )

    print("\nIsolation Forest Training")

    print(
        f"Training samples: {len(X_train):,}"
    )

    model = IsolationForest(
        n_estimators=N_ESTIMATORS,
        contamination=contamination,
        max_samples="auto",
        random_state=RANDOM_STATE,
        n_jobs=-1
    )

    model.fit(X_train)

    print("Training completed")

    df["isolation_score"] = np.nan
    df["isolation_label"] = 0

    #  1 : 정상
    # -1 : 이상치
    #  0 : 미평가

    df.loc[
        fit_mask,
        "isolation_label"
    ] = model.predict(X_train)

    df.loc[
        fit_mask,
        "isolation_score"
    ] = model.decision_function(X_train)

    return df, model


# ==========================================
# 9. 최종 학습 제외 조건
# ==========================================

def detect_removal(df):

    df["iforest_outlier"] = (
        df["isolation_label"] == -1
    )

    # 고온 및 고온 전조 데이터는 보호

    df["iforest_remove"] = (
        df["data_split"].eq("train") &
        df["iforest_outlier"] &
        ~df["protected"]
    )

    # 정지 및 결측 데이터는 우선 제외

    df["remove_flag"] = (
        df["stop_flag"] |
        df["invalid_sensor"] |
        df["iforest_remove"]
    )

    df["remove_reason"] = np.select(
        [
            df["stop_current"],
            df["stop_frequency"],
            df["invalid_sensor"],
            df["iforest_remove"]
        ],
        [
            "CURRENT_ZERO",
            "FREQUENCY_LOW",
            "INVALID_SENSOR",
            "ISOLATION_FOREST"
        ],
        default="KEEP"
    )

    return df


# ==========================================
# 10. 결과 통계
# ==========================================

def print_results(df):

    print("\n" + "=" * 60)
    print("ISOLATION FOREST RESULTS")
    print("=" * 60)

    items = {
        "Total samples": len(df),
        "Training samples":
            df["data_split"].eq("train").sum(),
        "Validation samples":
            df["data_split"].eq("validation").sum(),
        "Test samples":
            df["data_split"].eq("test").sum(),
        "Current stopped":
            df["stop_current"].sum(),
        "Frequency stopped":
            df["stop_frequency"].sum(),
        "Stopped total":
            df["stop_flag"].sum(),
        "Invalid sensors":
            df["invalid_sensor"].sum(),
        "Isolation outliers":
            df["iforest_outlier"].sum(),
        "Protected samples":
            df["protected"].sum(),
        "Isolation removed":
            df["iforest_remove"].sum(),
        "Total excluded":
            df["remove_flag"].sum(),
        "Remaining samples":
            (~df["remove_flag"]).sum()
    }

    for name, value in items.items():

        print(f"{name:25s}: {value:,}")

    print("\nHIGH TEMPERATURE DATA")

    for temp in [80, 85, 90]:

        before = df["io003"].ge(temp).sum()

        after = (
            df["io003"].ge(temp)
            & ~df["remove_flag"]
        ).sum()

        print(
            f"{temp} C : "
            f"Before={before:,}, "
            f"After={after:,}"
        )

    return items


# ==========================================
# 11. 이상치 그래프 저장
# ==========================================

def save_graphs(df, output):

    scored = df["isolation_score"].notna()

    plt.figure(figsize=(12, 5))

    plt.hist(
        df.loc[scored, "isolation_score"],
        bins=100
    )

    plt.axvline(
        0,
        linestyle="--",
        label="Anomaly threshold"
    )

    plt.xlabel("Isolation Score")
    plt.ylabel("Frequency")
    plt.title("Isolation Forest Score Distribution")
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()

    plt.savefig(
        output / "score_distribution.png",
        dpi=150
    )

    plt.close()

    # 오일온도 및 제거 대상 표시

    plt.figure(figsize=(15, 5))

    plt.plot(
        df["input_time"],
        df["io003"],
        linewidth=0.7,
        label="Oil Temperature"
    )

    removed = df["iforest_remove"]

    plt.scatter(
        df.loc[removed, "input_time"],
        df.loc[removed, "io003"],
        s=8,
        label="Isolation Forest Outliers"
    )

    plt.axhline(
        80,
        linestyle="--",
        label="Protection Temperature"
    )

    plt.xlabel("Time")
    plt.ylabel("Oil Temperature (C)")
    plt.title("Oil Temperature and Detected Outliers")
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()

    plt.savefig(
        output / "outlier_detection.png",
        dpi=150
    )

    plt.close()


# ==========================================
# 12. 결과 저장
# ==========================================

def save_results(df, model, stats, output):

    output.mkdir(
        parents=True,
        exist_ok=True
    )

    df.to_csv(
        output / "analyzed_data.csv",
        index=False,
        encoding="utf-8-sig"
    )

    df.loc[~df["remove_flag"]].to_csv(
        output / "cleaned_data.csv",
        index=False,
        encoding="utf-8-sig"
    )

    df.loc[df["remove_flag"]].to_csv(
        output / "removed_data.csv",
        index=False,
        encoding="utf-8-sig"
    )

    df.loc[df["iforest_remove"]].to_csv(
        output / "isolation_outliers.csv",
        index=False,
        encoding="utf-8-sig"
    )

    df.loc[df["stop_flag"]].to_csv(
        output / "stopped_data.csv",
        index=False,
        encoding="utf-8-sig"
    )

    pd.DataFrame(
        stats.items(),
        columns=["item", "count"]
    ).to_csv(
        output / "statistics.csv",
        index=False,
        encoding="utf-8-sig"
    )

    joblib.dump(
        {
            "model": model,
            "features": FEATURES,
            "contamination": model.contamination,
            "min_frequency": MIN_FREQUENCY,
            "protect_temp": PROTECT_TEMP,
            "protect_minutes": PROTECT_MINUTES
        },
        output / "isolation_forest.joblib"
    )

    save_graphs(df, output)

    print(f"\nResults saved: {output}")


# ==========================================
# 13. MAIN
# ==========================================

def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--csv-path",
        required=True
    )

    parser.add_argument(
        "--contamination",
        type=float,
        default=CONTAMINATION
    )

    args = parser.parse_args()

    if not 0 < args.contamination <= 0.5:

        raise ValueError(
            "Invalid contamination"
        )

    path = Path(args.csv_path)

    print("PROGRESS 0")

    df = read_csv(path)

    df = prepare_data(df)

    df = split_data(df)

    print("PROGRESS 20")

    df = detect_stopped_data(df)

    df = create_features(df)

    df = protect_high_temperature(df)

    print("PROGRESS 40")

    df, model = train_isolation_forest(
        df,
        args.contamination
    )

    print("PROGRESS 70")

    df = detect_removal(df)

    stats = print_results(df)

    output = (
        path.parent /
        f"{path.stem}_isolation_output"
    )

    save_results(
        df,
        model,
        stats,
        output
    )

    print("PROGRESS 100")


if __name__ == "__main__":

    main()