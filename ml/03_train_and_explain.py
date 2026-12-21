import json
from pathlib import Path
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import roc_auc_score

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

print("1. Loading data...")
feat_defs = pd.read_csv(DATA_DIR / "feature_definitions.csv")
desc_map = dict(zip(feat_defs["Variable"], feat_defs["Description"]))

base = pd.read_parquet(DATA_DIR / "train_base.parquet")
static_0 = pd.read_parquet(DATA_DIR / "train_static_0_0.parquet")
# The local copy holds only the first chunk of the static table: keep the applications it covers,
# otherwise the later (out-of-time) weeks would have all of its fields missing.
n_all = len(base)
base = base[base["case_id"].isin(static_0["case_id"])]
print(f"   covered by the static table: {len(base):,} of {n_all:,} applications")
static_cb = pd.read_parquet(DATA_DIR / "train_static_cb_0.parquet")

df = (
    base.merge(static_0, on="case_id", how="left")
    .merge(static_cb, on="case_id", how="left")
)
del static_0, static_cb

print("2. Preparing features...")
meta_cols = ["case_id", "date_decision", "MONTH", "WEEK_NUM", "target"]
missing_pct = df.isna().mean()
keep_cols = [c for c in df.columns if c not in meta_cols and missing_pct[c] <= 0.80]

decision_date = pd.to_datetime(df["date_decision"], errors="coerce")
X = df[keep_cols].copy()
cat_cols = []
cat_categories = {}

for col in X.columns:
    if col.endswith("D"):
        dt = pd.to_datetime(X[col], errors="coerce")
        X[col] = (dt - decision_date).dt.days.astype("float32")
    elif pd.api.types.is_bool_dtype(X[col]):
        X[col] = X[col].astype("float32")
    elif isinstance(X[col].dtype, pd.CategoricalDtype):
        X[col] = X[col].cat.rename_categories(lambda v: str(v))
        cat_cols.append(col)
        cat_categories[col] = list(X[col].cat.categories)
    elif pd.api.types.is_string_dtype(X[col]) or pd.api.types.is_object_dtype(X[col]):
        X[col] = X[col].astype("string").astype("category")
        cat_cols.append(col)
        cat_categories[col] = [str(v) for v in X[col].cat.categories]
    else:
        X[col] = pd.to_numeric(X[col], errors="coerce").astype("float32")

y = df["target"].astype("int8")
weeks = df["WEEK_NUM"]
case_ids = df["case_id"]

cutoff_week = int(weeks.quantile(0.80))
train_mask = weeks < cutoff_week
val_mask = weeks >= cutoff_week

X_train, y_train = X[train_mask], y[train_mask]
X_val, y_val = X[val_mask], y[val_mask]
val_case_ids = case_ids[val_mask].reset_index(drop=True)

print("3. Training XGBoost...")
model = xgb.XGBClassifier(
    n_estimators=200,
    max_depth=5,
    learning_rate=0.05,
    subsample=0.8,
    colsample_bytree=0.8,
    tree_method="hist",
    enable_categorical=True,
    eval_metric="auc",
    random_state=42,
    n_jobs=-1,
)
model.fit(X_train, y_train)          # fixed 200 trees: the out-of-time set is not used for early stopping

# Save model and metadata
model_path = ARTIFACTS_DIR / "xgb_model.json"
model.save_model(model_path)

meta = {
    "features": keep_cols,
    "categorical_features": cat_cols,
    "categories": cat_categories,
    "cutoff_week": cutoff_week,
    "training_population": f"{len(base):,} applications covered by train_static_0_0 (of {n_all:,})",
    "thresholds": {
        "approve_max_pd": 0.03,
        "manual_review_max_pd": 0.07,
    },
    "descriptions": {c: desc_map.get(c, c) for c in keep_cols},
}
with open(ARTIFACTS_DIR / "metadata.json", "w", encoding="utf-8") as f:
    json.dump(meta, f, ensure_ascii=False, indent=2)

print(f"\n   Saved model: {model_path}")

print("\n4. Decision policy simulation (out-of-time):")
preds = model.predict_proba(X_val)[:, 1]
auc = roc_auc_score(y_val, preds)
print(f"   ROC-AUC: {auc:.4f} | Gini: {2 * auc - 1:.4f}")
meta["validation"] = {"oot_auc": round(float(auc), 4), "oot_gini": round(float(2 * auc - 1), 4),
                      "oot_applications": int(len(y_val)), "oot_bad_rate": round(float(y_val.mean()), 4)}
with open(ARTIFACTS_DIR / "metadata.json", "w", encoding="utf-8") as f:
    json.dump(meta, f, ensure_ascii=False, indent=2)

approve_t = meta["thresholds"]["approve_max_pd"]
review_t = meta["thresholds"]["manual_review_max_pd"]

val_results = pd.DataFrame({
    "case_id": val_case_ids,
    "pd": preds,
    "target": y_val.reset_index(drop=True),
})
val_results["decision"] = np.where(
    val_results["pd"] < approve_t,
    "APPROVE",
    np.where(val_results["pd"] < review_t, "MANUAL_REVIEW", "REJECT"),
)

summary = (
    val_results.groupby("decision")
    .agg(
        count=("case_id", "count"),
        share_pct=("case_id", lambda s: len(s) / len(val_results) * 100),
        avg_pd_pct=("pd", lambda s: s.mean() * 100),
        actual_default_rate_pct=("target", lambda s: s.mean() * 100),
    )
    .reindex(["APPROVE", "MANUAL_REVIEW", "REJECT"])
)
print(summary.round(2))

print("\n5. Example SHAP reason codes for a REJECT case:")
reject_idx = val_results[val_results["decision"] == "REJECT"].index[0]
sample_row = X_val.iloc[[reject_idx]]
sample_pd = val_results.loc[reject_idx, "pd"]
sample_case = val_results.loc[reject_idx, "case_id"]
sample_actual = val_results.loc[reject_idx, "target"]

dmatrix = xgb.DMatrix(sample_row, enable_categorical=True)
contribs = model.get_booster().predict(dmatrix, pred_contribs=True)[0, :-1]
shap_series = pd.Series(contribs, index=keep_cols).sort_values(ascending=False)

print(f"   case_id: {sample_case} | PD: {sample_pd:.2%} | Actual target: {sample_actual}")
print("   Top 5 factors increasing risk:")
for feat, val in shap_series.head(5).items():
    raw_val = sample_row[feat].iloc[0]
    print(f"   + {feat:32s} = {str(raw_val):15s} | SHAP: +{val:.3f} | {desc_map.get(feat, 'no description')}")