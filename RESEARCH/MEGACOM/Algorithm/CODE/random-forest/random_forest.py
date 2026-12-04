

import argparse
from pathlib import Path
from datetime import datetime

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import joblib

from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance

from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    r2_score
)


# ==========================================
# 1. 기본 설정
# ==========================================

HORIZONS = [10, 30, 60, 120]

N_ESTIMATORS = 300
MAX_DEPTH = 15
MIN_SAMPLES_LEAF = 5
RANDOM_STATE = 42

# 2025년 데이터: 5분
# 2026년 데이터: 1분 집계 권장

SAMPLE_MINUTES = 5

FEATURES = [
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
    "io029",
    "current_avg",
    "voltage_avg",
    "current_unbalance"
]

FEATURE_NAMES = {
    "io028": "Load",
    "io010": "Active Power",
    "io044": "Pressure",
    "io045": "Flow Temperature",
    "io046": "Flow Rate",
    "io007": "Current U",
    "io008": "Current V",
    "io009": "Current W",
    "io004": "Voltage UV",
    "io005": "Voltage VW",
    "io029": "Frequency",
    "current_avg": "Average Current",
    "voltage_avg": "Average Voltage",
    "current_unbalance": "Current Unbalance"
}

plt.rcParams.update({
    "font.size": 12,
    "font.weight": "bold",
    "axes.labelweight": "bold",
    "axes.titleweight": "bold"
})


# ==========================================
# 2. CSV 파일 선택
# ==========================================

def select_csv():

    from tkinter import Tk, filedialog

    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)

    path = filedialog.askopenfilename(
        title="Random Forest 학습 CSV 선택",
        filetypes=[("CSV files", "*.csv")]
    )

    root.destroy()

    return path


# ==========================================
# 3. CSV 파일 읽기
# ==========================================

def read_csv(path):

    for encoding in ["utf-8-sig", "cp949", "euc-kr"]:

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

    raise ValueError("Cannot read CSV file")


# ==========================================
# 4. Boolean 데이터 변환
# ==========================================

def to_bool(series):

    return (
        series.astype(str)
        .str.strip()
        .str.lower()
        .isin(["true", "1", "1.0", "yes"])
    )


# ==========================================
# 5. 데이터 전처리
# ==========================================

def prepare_data(
    df,
    sample_minutes,
    frequency_scale
):

    df = df.copy()

    if "_time" in df.columns:

        df.rename(
            columns={"_time": "input_time"},
            inplace=True
        )

    if "input_time" not in df.columns:
        raise ValueError("Missing input_time")

    df["input_time"] = pd.to_datetime(
        df["input_time"],
        errors="coerce",
        utc=True
    )

    df = (
        df.dropna(subset=["input_time"])
        .sort_values("input_time")
    )

    for col in ["deviceid", "device_id"]:

        if col in df.columns:

            if df[col].dropna().nunique() > 1:
                raise ValueError(
                    "Use one device per CSV"
                )

    raw_features = [
        f for f in FEATURES
        if f.startswith("io")
    ]

    required = raw_features + ["io003"]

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

    # 주파수 물리량 변환

    df["io029"] = (
        df["io029"] / frequency_scale
    )

    # 정지 상태 판정

    df["stop_flag"] = (
        df["io007"].le(0) |
        df["io008"].le(0) |
        df["io009"].le(0) |
        df["io029"].le(25) |
        df[
            ["io007", "io008", "io009", "io029"]
        ].isna().any(axis=1)
    )

    # Isolation Forest 판정 정보

    if "iforest_remove" in df.columns:

        df["iforest_remove"] = to_bool(
            df["iforest_remove"]
        )

    else:

        df["iforest_remove"] = False

        print(
            "[WARNING] No Isolation Forest flag"
        )

    # 원본 데이터의 시간 분할 정보 보존

    if "data_split" not in df.columns:

        start = df["input_time"].min()
        end = df["input_time"].max()

        duration = end - start

        train_end = start + duration * 0.70
        val_end = start + duration * 0.85

        df["data_split"] = np.select(
            [
                df["input_time"] < train_end,
                df["input_time"] < val_end
            ],
            ["train", "validation"],
            default="test"
        )

    else:

        df["data_split"] = (
            df["data_split"]
            .astype(str)
            .str.strip()
            .str.lower()
        )

    # Isolation Forest 이상치는 Training에서만 제외

    df["exclude_input"] = (
        df["stop_flag"] |
        df[required].isna().any(axis=1) |
        (
            df["data_split"].eq("train") &
            df["iforest_remove"]
        )
    )

    # 미래 실제 온도 계산을 위한 원본 온도 보존

    truth = (
        df.set_index("input_time")["io003"]
        .resample(f"{sample_minutes}min")
        .mean()
    )

    # 제외된 입력값은 평균 계산에 사용하지 않음

    df.loc[
        df["exclude_input"],
        required
    ] = np.nan

    df = df.set_index("input_time")

    rule = f"{sample_minutes}min"

    m = df[required].resample(rule).mean()

    # 분할 경계가 혼합된 구간은 제외

    split = df["data_split"].resample(rule).first()

    split_count = (
        df["data_split"]
        .resample(rule)
        .nunique()
    )

    m["data_split"] = split

    m.loc[
        split_count.ne(1),
        "data_split"
    ] = None

    m["oil_temp_actual"] = truth

    # 파생 특징

    currents = m[
        ["io007", "io008", "io009"]
    ]

    m["current_avg"] = currents.mean(axis=1)

    m["voltage_avg"] = m[
        ["io004", "io005"]
    ].mean(axis=1)

    deviation = currents.sub(
        m["current_avg"],
        axis=0
    ).abs()

    m["current_unbalance"] = (
        deviation.max(axis=1)
        / m["current_avg"].replace(0, np.nan)
        * 100
    )

    m.replace(
        [np.inf, -np.inf],
        np.nan,
        inplace=True
    )

    print(f"Time-series samples: {len(m):,}")

    return m


# ==========================================
# 6. 미래 온도 상승량 생성
# ==========================================

def create_target(df, horizon, sample_minutes):

    if horizon % sample_minutes != 0:

        raise ValueError(
            "Horizon must be divisible by sample interval"
        )

    steps = horizon // sample_minutes

    data = df.copy()

    data["future_temp"] = (
        data["oil_temp_actual"].shift(-steps)
    )

    data["target"] = (
        data["future_temp"] - data["io003"]
    )

    data["future_split"] = (
        data["data_split"].shift(-steps)
    )

    # 미래 정답이 다른 분할 영역에 포함되면 제외

    data = data[
        data["data_split"].eq(
            data["future_split"]
        )
    ]

    data = data.dropna(
        subset=FEATURES + ["target"]
    )

    return data


# ==========================================
# 7. Feature Importance 그래프
# ==========================================

def plot_importance(
    importance,
    horizon,
    output
):

    result = importance.sort_values(
        "rf_importance",
        ascending=True
    )

    plt.figure(figsize=(12, 8))

    plt.barh(
        result["feature_name"],
        result["rf_importance"]
    )

    plt.xlabel("Feature Importance")

    plt.title(
        f"Random Forest Feature Importance "
        f"({horizon} min)"
    )

    plt.grid(axis="x", alpha=0.3)

    plt.tight_layout()

    plt.savefig(
        output / f"rf_importance_{horizon}min.png",
        dpi=200
    )

    plt.close()


# ==========================================
# 8. Permutation Importance 그래프
# ==========================================

def plot_permutation(
    importance,
    horizon,
    output
):

    result = importance.sort_values(
        "permutation_importance",
        ascending=True
    )

    plt.figure(figsize=(12, 8))

    plt.barh(
        result["feature_name"],
        result["permutation_importance"],
        xerr=result["permutation_std"]
    )

    plt.axvline(0, linestyle="--")

    plt.xlabel("Increase in MAE (C)")

    plt.title(
        f"Permutation Importance ({horizon} min)"
    )

    plt.grid(axis="x", alpha=0.3)

    plt.tight_layout()

    plt.savefig(
        output / f"permutation_{horizon}min.png",
        dpi=200
    )

    plt.close()


# ==========================================
# 9. 실제값 및 예측값 비교
# ==========================================

def plot_prediction(
    actual,
    predicted,
    horizon,
    output
):

    plt.figure(figsize=(15, 6))

    plt.plot(
        actual,
        label="Actual",
        linewidth=1
    )

    plt.plot(
        predicted,
        label="Predicted",
        linewidth=1
    )

    plt.xlabel("Test Sample")
    plt.ylabel("Temperature Rise (C)")

    plt.title(
        f"Actual / Predicted Temperature Rise "
        f"({horizon} min)"
    )

    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()

    plt.savefig(
        output / f"prediction_{horizon}min.png",
        dpi=200
    )

    plt.close()


# ==========================================
# 10. Random Forest 학습
# ==========================================

def train_rf(
    df,
    horizon,
    sample_minutes,
    output
):

    print("\n" + "=" * 60)
    print(f"Random Forest Training: {horizon} min")
    print("=" * 60)

    data = create_target(
        df,
        horizon,
        sample_minutes
    )

    train = data[
        data["data_split"].eq("train")
    ]

    val = data[
        data["data_split"].eq("validation")
    ]

    test = data[
        data["data_split"].eq("test")
    ]

    print(f"Training   : {len(train):,}")
    print(f"Validation : {len(val):,}")
    print(f"Test       : {len(test):,}")

    if min(len(train), len(val), len(test)) < 100:

        print("[WARNING] Insufficient samples")

        return None, None

    X_train = train[FEATURES]
    y_train = train["target"]

    X_val = val[FEATURES]
    y_val = val["target"]

    X_test = test[FEATURES]
    y_test = test["target"]

    model = RandomForestRegressor(
        n_estimators=N_ESTIMATORS,
        max_depth=MAX_DEPTH,
        min_samples_leaf=MIN_SAMPLES_LEAF,
        random_state=RANDOM_STATE,
        n_jobs=-1,
        verbose=1
    )

    print("Training started")

    model.fit(
        X_train,
        y_train
    )

    print("Training completed")

    # Validation 성능

    val_pred = model.predict(X_val)

    val_mae = mean_absolute_error(
        y_val,
        val_pred
    )

    # Test 성능

    pred = model.predict(X_test)

    mae = mean_absolute_error(
        y_test,
        pred
    )

    rmse = np.sqrt(
        mean_squared_error(
            y_test,
            pred
        )
    )

    r2 = r2_score(
        y_test,
        pred
    )

    # 온도 변화가 없다고 가정한 기준 모델

    baseline_mae = mean_absolute_error(
        y_test,
        np.zeros(len(y_test))
    )

    print(f"Validation MAE : {val_mae:.4f}")
    print(f"Test MAE       : {mae:.4f}")
    print(f"Test RMSE      : {rmse:.4f}")
    print(f"Test R2        : {r2:.4f}")
    print(f"Baseline MAE   : {baseline_mae:.4f}")

    # ======================================
    # Feature Importance
    # ======================================

    rf_importance = model.feature_importances_

    # ======================================
    # Permutation Importance
    # Validation 데이터 사용
    # ======================================

    print("Permutation Importance started")

    permutation = permutation_importance(
        model,
        X_val,
        y_val,
        scoring="neg_mean_absolute_error",
        n_repeats=5,
        random_state=RANDOM_STATE,
        n_jobs=1
    )

    importance = pd.DataFrame({

        "horizon_min": horizon,

        "feature": FEATURES,

        "feature_name": [
            FEATURE_NAMES[f]
            for f in FEATURES
        ],

        "rf_importance": rf_importance,

        "permutation_importance":
            permutation.importances_mean,

        "permutation_std":
            permutation.importances_std
    })

    importance = importance.sort_values(
        "rf_importance",
        ascending=False
    )

    print("\nFEATURE IMPORTANCE")

    for _, row in importance.iterrows():

        print(
            f"{row['feature_name']:22s} "
            f"{row['rf_importance']:.6f}"
        )

    # ======================================
    # 모델 저장
    # ======================================

    joblib.dump(
        {
            "model": model,
            "features": FEATURES,
            "horizon_min": horizon,
            "sample_minutes": sample_minutes,
            "target": "temperature_rise"
        },
        output / f"rf_{horizon}min.joblib"
    )

    # 중요도 저장

    importance.to_csv(
        output / f"importance_{horizon}min.csv",
        index=False,
        encoding="utf-8-sig"
    )

    # 예측 결과 저장

    prediction = pd.DataFrame({

        "input_time": test.index,

        "current_temp":
            test["io003"].to_numpy(),

        "actual_temp":
            test["future_temp"].to_numpy(),

        "actual_rise":
            y_test.to_numpy(),

        "predicted_rise":
            pred,

        "predicted_temp":
            test["io003"].to_numpy() + pred
    })

    prediction.to_csv(
        output / f"prediction_{horizon}min.csv",
        index=False,
        encoding="utf-8-sig"
    )

    # 그래프 저장

    plot_importance(
        importance,
        horizon,
        output
    )

    plot_permutation(
        importance,
        horizon,
        output
    )

    plot_prediction(
        y_test.to_numpy(),
        pred,
        horizon,
        output
    )

    metrics = {
        "horizon_min": horizon,
        "train_count": len(train),
        "validation_count": len(val),
        "test_count": len(test),
        "validation_mae": val_mae,
        "mae": mae,
        "rmse": rmse,
        "r2": r2,
        "baseline_mae": baseline_mae
    }

    return metrics, importance


# ==========================================
# 11. 예측시간별 중요도 비교
# ==========================================

def compare_importance(results, output):

    df = pd.concat(
        results,
        ignore_index=True
    )

    df.to_csv(
        output / "feature_importance_all.csv",
        index=False,
        encoding="utf-8-sig"
    )

    pivot = df.pivot(
        index="feature_name",
        columns="horizon_min",
        values="rf_importance"
    )

    pivot.to_csv(
        output / "importance_comparison.csv",
        encoding="utf-8-sig"
    )

    ax = pivot.plot(
        kind="bar",
        figsize=(17, 8)
    )

    ax.set_title(
        "Random Forest Importance by Horizon"
    )

    ax.set_xlabel("Feature")
    ax.set_ylabel("Feature Importance")

    ax.legend(
        title="Horizon (min)"
    )

    plt.xticks(
        rotation=45,
        ha="right"
    )

    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()

    plt.savefig(
        output / "importance_comparison.png",
        dpi=200
    )

    plt.close()


# ==========================================
# 12. MAIN
# ==========================================

def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--csv-path",
        default=None
    )

    parser.add_argument(
        "--sample-minutes",
        type=int,
        default=SAMPLE_MINUTES
    )

    parser.add_argument(
        "--frequency-scale",
        type=float,
        default=1
    )

    args = parser.parse_args()

    if args.frequency_scale <= 0:
        raise ValueError("Invalid frequency scale")

    if args.sample_minutes <= 0:
        raise ValueError("Invalid sample interval")

    path = args.csv_path

    if not path:
        path = select_csv()

    if not path:
        return

    path = Path(path)

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    output = (
        path.parent /
        "RF_OUTPUT" /
        timestamp
    )

    output.mkdir(
        parents=True,
        exist_ok=True
    )

    print("PROGRESS 0")

    df = read_csv(path)

    df = prepare_data(
        df,
        args.sample_minutes,
        args.frequency_scale
    )

    metrics_list = []
    importance_list = []

    for i, horizon in enumerate(HORIZONS):

        metrics, importance = train_rf(
            df,
            horizon,
            args.sample_minutes,
            output
        )

        if metrics is not None:

            metrics_list.append(metrics)
            importance_list.append(importance)

        progress = int(
            (i + 1) / len(HORIZONS) * 100
        )

        print(
            f"PROGRESS {progress}",
            flush=True
        )

    if not metrics_list:

        raise RuntimeError(
            "No Random Forest model trained"
        )

    pd.DataFrame(metrics_list).to_csv(
        output / "metrics.csv",
        index=False,
        encoding="utf-8-sig"
    )

    compare_importance(
        importance_list,
        output
    )

    print("\nTraining completed")
    print(f"Model directory: {output}")


if __name__ == "__main__":

    main()