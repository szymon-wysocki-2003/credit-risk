from pathlib import Path
import pandas as pd
import xgboost as xgb
from sklearn.metrics import roc_auc_score

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

print("1. Wczytywanie danych...")
feat_defs = pd.read_csv(DATA_DIR / "feature_definitions.csv")
desc_map = dict(zip(feat_defs["Variable"], feat_defs["Description"]))

base = pd.read_parquet(DATA_DIR / "train_base.parquet")
static_0 = pd.read_parquet(DATA_DIR / "train_static_0_0.parquet")
static_cb = pd.read_parquet(DATA_DIR / "train_static_cb_0.parquet")

df = (
    base.merge(static_0, on="case_id", how="left")
    .merge(static_cb, on="case_id", how="left")
)
del static_0, static_cb
print(f"   Połączone: {df.shape}")

print("2. Czyszczenie i przygotowanie cech (>80% braków out)...")
meta_cols = ["case_id", "date_decision", "MONTH", "WEEK_NUM", "target"]
missing_pct = df.isna().mean()
keep_cols = [c for c in df.columns if c not in meta_cols and missing_pct[c] <= 0.80]

decision_date = pd.to_datetime(df["date_decision"], errors="coerce")
X = df[keep_cols].copy()

for col in X.columns:
    # 1. Daty (kończące się na 'D') -> różnica w dniach względem decyzji
    if col.endswith("D"):
        dt = pd.to_datetime(X[col], errors="coerce")
        X[col] = (dt - decision_date).dt.days.astype("float32")
    # 2. Kolumny logiczne (bool) -> liczby 0.0 / 1.0 (NaN zostaje jako NaN)
    elif pd.api.types.is_bool_dtype(X[col]):
        X[col] = X[col].astype("float32")
    # 3. Istniejące kategorie -> wymuszenie typu tekstowego na etykietach
    elif isinstance(X[col].dtype, pd.CategoricalDtype):
        X[col] = X[col].cat.rename_categories(lambda v: str(v))
    # 4. Teksty i object -> category (jako czyste stringi)
    elif pd.api.types.is_string_dtype(X[col]) or pd.api.types.is_object_dtype(X[col]):
        X[col] = X[col].astype("string").astype("category")
    # 5. Pozostałe (liczby) -> float32
    else:
        X[col] = pd.to_numeric(X[col], errors="coerce").astype("float32")

y = df["target"].astype("int8")
weeks = df["WEEK_NUM"]

print(f"   Liczba cech po czyszczeniu: {X.shape[1]}")

print("3. Podział w czasie (Out-of-Time Split)...")
cutoff_week = int(weeks.quantile(0.80))
train_mask = weeks < cutoff_week
val_mask = weeks >= cutoff_week

X_train, y_train = X[train_mask], y[train_mask]
X_val, y_val = X[val_mask], y[val_mask]

print(f"   Cutoff WEEK_NUM: {cutoff_week}")
print(f"   Train: {X_train.shape[0]:,} wierszy | default rate: {y_train.mean():.2%}")
print(f"   Val:   {X_val.shape[0]:,} wierszy | default rate: {y_val.mean():.2%}")

print("4. Trenowanie XGBoost (baseline)...")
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
    early_stopping_rounds=20,
)

model.fit(
    X_train, y_train,
    eval_set=[(X_val, y_val)],
    verbose=50,
)

print("\n5. Wyniki na zbiorze walidacyjnym (Out-of-Time):")
preds = model.predict_proba(X_val)[:, 1]
auc = roc_auc_score(y_val, preds)
gini = 2 * auc - 1
print(f"   ROC-AUC: {auc:.4f}")
print(f"   Gini:    {gini:.4f}")

print("\n6. Top 10 najważniejszych cech:")
importances = pd.Series(model.feature_importances_, index=X.columns)
for feat, imp in importances.sort_values(ascending=False).head(10).items():
    print(f"   {feat:35s} ({imp:.4f}) -> {desc_map.get(feat, 'brak opisu')}")