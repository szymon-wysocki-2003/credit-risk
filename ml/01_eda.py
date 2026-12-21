from pathlib import Path
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# 1. Wczytanie słownika cech
feat_defs = pd.read_csv(DATA_DIR / "feature_definitions.csv")
print("=== SŁOWNIK CECH ===")
print(f"Liczba definicji: {len(feat_defs)}")
print(feat_defs.head(5), "\n")

# 2. Wczytanie tabel treningowych
base = pd.read_parquet(DATA_DIR / "train_base.parquet")
static_0 = pd.read_parquet(DATA_DIR / "train_static_0_0.parquet")
static_cb = pd.read_parquet(DATA_DIR / "train_static_cb_0.parquet")

print("=== ROZMIARY TABEL ===")
print(f"train_base:       {base.shape}")
print(f"train_static_0_0: {static_0.shape}")
print(f"train_static_cb:  {static_cb.shape}\n")

# 3. Rozkład zmiennej celu (target = 1 oznacza default)
print("=== ROZKŁAD TARGETU (DEFAULT RATE) ===")
print(base["target"].value_counts(dropna=False))
print(f"Default rate: {base['target'].mean():.2%}\n")

# 4. Zakres dat wniosków
print("=== ZAKRES DAT ===")
print(f"Od: {base['date_decision'].min()}  |  Do: {base['date_decision'].max()}")
print(f"Unikalnych tygodni (WEEK_NUM): {base['WEEK_NUM'].nunique()}\n")

# 5. Połączenie tabel po case_id (left join do base)
df = (
    base.merge(static_0, on="case_id", how="left")
    .merge(static_cb, on="case_id", how="left")
)
print(f"=== POŁĄCZONA TABELA: {df.shape} ===")

# 6. Top 10 kolumn z największym udziałem braków
missing_pct = (df.isna().mean() * 100).sort_values(ascending=False)
print("\n=== TOP 10 KOLUMN Z BRAKAMI (%) ===")
print(missing_pct.head(10).round(2))
print(f"\nKolumn z >80% braków: {(missing_pct > 80).sum()}")
print(f"Kolumn z 0% braków:   {(missing_pct == 0).sum()}")