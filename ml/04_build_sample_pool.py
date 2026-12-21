"""Build a small pool of real, out-of-time feature vectors (validation weeks) for the sample-data generator.

Output: ml/artifacts/sample_feature_pool.json  {band: [ {pd, features}, ... ]}
Bands follow the policy PD grades (A..F). Vectors are anonymised model inputs only (no identifiers).
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ART = ROOT / "ml" / "artifacts"
meta = json.loads((ART / "metadata.json").read_text(encoding="utf-8"))
FEATURES, CATS = meta["features"], set(meta["categorical_features"])

base = pd.read_parquet(DATA / "train_base.parquet")
covered = pd.read_parquet(DATA / "train_static_0_0.parquet", columns=["case_id"])["case_id"]
base = base[(base["WEEK_NUM"] >= meta["cutoff_week"]) & base["case_id"].isin(covered)].sample(n=40000, random_state=7)
df = (base.merge(pd.read_parquet(DATA / "train_static_0_0.parquet"), on="case_id", how="left")
          .merge(pd.read_parquet(DATA / "train_static_cb_0.parquet"), on="case_id", how="left"))
dec = pd.to_datetime(df["date_decision"], errors="coerce")
X = pd.DataFrame(index=df.index)
for col in FEATURES:
    s = df[col] if col in df else pd.Series(np.nan, index=df.index)
    if col.endswith("D") and col not in CATS:
        X[col] = (pd.to_datetime(s, errors="coerce") - dec).dt.days.astype("float32")
    elif col in CATS:
        X[col] = pd.Categorical(s.astype("string"), categories=meta["categories"].get(col, []))
    else:
        X[col] = pd.to_numeric(s, errors="coerce").astype("float32")

booster = xgb.Booster()
booster.load_model(ART / "xgb_model.json")
pdv = booster.predict(xgb.DMatrix(X, enable_categorical=True))
bands = [("A", 0, 0.025), ("B", 0.025, 0.04), ("C", 0.04, 0.055), ("D", 0.055, 0.07), ("E", 0.07, 0.10), ("F", 0.10, 1)]
pool = {}
rng = np.random.default_rng(7)
for name, lo, hi in bands:
    idx = np.where((pdv >= lo) & (pdv < hi))[0]
    pick = rng.choice(idx, size=min(60, len(idx)), replace=False) if len(idx) else []
    rows = []
    for i in pick:
        feats = {}
        for col in FEATURES:
            v = X[col].iloc[i]
            if pd.isna(v):
                continue
            feats[col] = str(v) if col in CATS else round(float(v), 4)
        rows.append({"pd": round(float(pdv[i]), 5), "features": feats})
    pool[name] = rows
    print(name, len(idx), "available,", len(rows), "kept")
(ART / "sample_feature_pool.json").write_text(json.dumps(pool), encoding="utf-8")
print("saved", (ART / "sample_feature_pool.json").stat().st_size // 1024, "KB")
