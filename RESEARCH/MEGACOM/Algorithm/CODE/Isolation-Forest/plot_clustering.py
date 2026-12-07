

from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from sklearn.preprocessing import StandardScaler
from sklearn.decomposition import PCA
from sklearn.cluster import KMeans
from tkinter import Tk, filedialog


# ==========================================
# 1. 설정
# ==========================================

N_CLUSTERS = 4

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

plt.rcParams.update({
    "font.size": 12,
    "font.weight": "bold",
    "axes.labelweight": "bold",
    "axes.titleweight": "bold"
})


# ==========================================
# 2. CSV 파일 선택
# ==========================================

root = Tk()
root.withdraw()
root.attributes("-topmost", True)

path = filedialog.askopenfilename(
    title="analyzed_data.csv 선택",
    filetypes=[("CSV files", "*.csv")]
)

root.destroy()

if not path:
    raise SystemExit("File selection cancelled")

output = Path(path).parent

df = pd.read_csv(
    path,
    encoding="utf-8-sig",
    low_memory=False
)


# ==========================================
# 3. 입력 데이터 확인
# ==========================================

required = FEATURES + ["remove_flag"]

for col in required:
    if col not in df.columns:
        raise ValueError(f"Missing column: {col}")

for col in FEATURES:
    df[col] = pd.to_numeric(
        df[col],
        errors="coerce"
    )

df[FEATURES] = df[FEATURES].replace(
    [np.inf, -np.inf],
    np.nan
)

original_count = len(df)

df = df.dropna(
    subset=FEATURES
).reset_index(drop=True)

removed = (
    df["remove_flag"]
    .astype(str)
    .str.strip()
    .str.lower()
    .isin(["true", "1", "1.0"])
    .to_numpy()
)

kept = ~removed

X = df[FEATURES].to_numpy()

if kept.sum() < N_CLUSTERS:
    raise ValueError("Insufficient retained samples")


# ==========================================
# 4. 정규화
# ==========================================

scaler = StandardScaler()

X_scaled = scaler.fit_transform(X)


# ==========================================
# 5. PCA 차원 축소
# ==========================================

pca = PCA(n_components=2)

X_pca = pca.fit_transform(X_scaled)

df["PC1"] = X_pca[:, 0]
df["PC2"] = X_pca[:, 1]

variance = (
    pca.explained_variance_ratio_ * 100
)

print("PCA explained variance")

print(f"PC1: {variance[0]:.2f}%")
print(f"PC2: {variance[1]:.2f}%")
print(f"Total: {variance.sum():.2f}%")


# ==========================================
# 6. K-means 군집화
# ==========================================

kmeans = KMeans(
    n_clusters=N_CLUSTERS,
    random_state=42,
    n_init=10
)

# 제거 후 데이터에 대해서만 군집화
# 전체 정규화 특징 공간에서 학습

labels = kmeans.fit_predict(
    X_scaled[kept]
)

centers = pca.transform(
    kmeans.cluster_centers_
)

df["cluster"] = -1

df.loc[kept, "cluster"] = labels


# ==========================================
# 7. 그래프 생성
# ==========================================

fig, axes = plt.subplots(
    2, 2,
    figsize=(16, 12),
    sharex=True,
    sharey=True
)

# ------------------------------------------
# 01. 제거 전 데이터
# ------------------------------------------

ax = axes[0, 0]

ax.scatter(
    X_pca[:, 0],
    X_pca[:, 1],
    s=5,
    c="royalblue",
    alpha=0.4
)

ax.set_title(
    f"01. Before Removal (N={len(df):,})"
)


# ------------------------------------------
# 02. 이상치 제거 대상
# ------------------------------------------

ax = axes[0, 1]

ax.scatter(
    X_pca[kept, 0],
    X_pca[kept, 1],
    s=5,
    c="royalblue",
    alpha=0.3,
    label="Retained"
)

ax.scatter(
    X_pca[removed, 0],
    X_pca[removed, 1],
    s=12,
    c="red",
    alpha=0.8,
    label="Removed"
)

ax.set_title(
    f"02. Removed Data (N={removed.sum():,})"
)

ax.legend()


# ------------------------------------------
# 03. 제거 후 데이터
# ------------------------------------------

ax = axes[1, 0]

ax.scatter(
    X_pca[kept, 0],
    X_pca[kept, 1],
    s=5,
    c="royalblue",
    alpha=0.4
)

ax.set_title(
    f"03. After Removal (N={kept.sum():,})"
)


# ------------------------------------------
# 04. K-means 군집화
# ------------------------------------------

ax = axes[1, 1]

X_clean = X_pca[kept]

colors = plt.cm.tab10.colors

for k in range(N_CLUSTERS):

    mask = labels == k

    ax.scatter(
        X_clean[mask, 0],
        X_clean[mask, 1],
        s=6,
        alpha=0.5,
        color=colors[k % len(colors)],
        label=f"Cluster {k + 1}"
    )

ax.scatter(
    centers[:, 0],
    centers[:, 1],
    marker="X",
    s=180,
    c="black",
    label="Cluster Center"
)

ax.set_title("04. K-means Clustering")

ax.legend()


# ==========================================
# 8. 공통 그래프 설정
# ==========================================

for ax in axes.flat:

    ax.set_xlabel(
        f"PC1 ({variance[0]:.2f}%)"
    )

    ax.set_ylabel(
        f"PC2 ({variance[1]:.2f}%)"
    )

    ax.grid(alpha=0.2)

fig.suptitle(
    "Isolation Forest - Before and After Removal",
    fontsize=20,
    fontweight="bold"
)

plt.tight_layout()

plt.savefig(
    output / "clustering_comparison.png",
    dpi=200
)


# ==========================================
# 9. 군집화 결과 저장
# ==========================================

df.to_csv(
    output / "clustering_result.csv",
    index=False,
    encoding="utf-8-sig"
)

summary = (
    df.loc[kept]
    .groupby("cluster")[FEATURES]
    .mean()
)

summary["sample_count"] = (
    df.loc[kept]
    .groupby("cluster")
    .size()
)

summary.to_csv(
    output / "cluster_summary.csv",
    encoding="utf-8-sig"
)


# ==========================================
# 10. 결과 출력
# ==========================================

print("\nCLUSTERING RESULTS")
print("=" * 50)

print(f"Original data : {original_count:,}")
print(f"Plotted data  : {len(df):,}")
print(f"Missing data  : {original_count-len(df):,}")
print(f"Removed data  : {removed.sum():,}")
print(f"Retained data : {kept.sum():,}")

for k in range(N_CLUSTERS):

    print(
        f"Cluster {k+1}: "
        f"{(labels == k).sum():,}"
    )

print(f"\nSaved to: {output}")

plt.show()