"""Challenger model: points scorecard (WoE + logistic regression) vs the XGBoost champion.

Same data, same features pre-processing and the same out-of-time split as 03_train_and_explain.py.
Steps: coarse classing (monotone WoE, 2-6 bins of >= 5 %, missing as its own bin) -> WoE / IV per feature ->
selection (IV >= 0.02, |corr of WoE| < 0.6, top 15 by IV) -> logistic regression on WoE ->
points (600 points at odds 1:50 bad:good... see PDO) -> out-of-time comparison with XGBoost
(Gini, KS, calibration by decile, PSI) -> artifacts/scorecard.json + docs/MODEL_COMPARISON.md.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, roc_curve

ROOT = Path(__file__).resolve().parent.parent
DATA, ART = ROOT / "data", Path(__file__).resolve().parent / "artifacts"
MAX_FEATURES, MIN_IV, MAX_CORR, EPS = 15, 0.02, 0.6, 0.5
BASE_SCORE, BASE_ODDS, PDO = 600, 50, 20          # 600 points = good:bad odds 50:1; +20 points doubles the odds

meta = json.loads((ART / "metadata.json").read_text(encoding="utf-8"))
desc = meta["descriptions"]

print("1. Data")
static0 = pd.read_parquet(DATA / "train_static_0_0.parquet")
df = (pd.read_parquet(DATA / "train_base.parquet")
      .merge(static0, on="case_id", how="left")
      .merge(pd.read_parquet(DATA / "train_static_cb_0.parquet"), on="case_id", how="left"))
# The local copy holds only the first chunk of the static table: later applications have none of its fields.
# Compare models only on applications covered by that chunk, with a time split inside them.
n_all = len(df)
df = df[df["case_id"].isin(static0["case_id"])].reset_index(drop=True)
del static0
CUTOFF = int(df["WEEK_NUM"].quantile(0.80))
print(f"   covered by the static table: {len(df):,} of {n_all:,} applications; time cutoff week {CUTOFF}")
decision_date = pd.to_datetime(df["date_decision"], errors="coerce")
X = df[meta["features"]].copy()
for col in X.columns:
    if col in meta["categorical_features"]:
        X[col] = X[col].astype("string").astype(pd.CategoricalDtype(meta["categories"][col]))
    elif col.endswith("D"):
        X[col] = (pd.to_datetime(X[col], errors="coerce") - decision_date).dt.days.astype("float32")
    else:
        X[col] = pd.to_numeric(X[col], errors="coerce").astype("float32")
y = df["target"].astype("int8").values
train = (df["WEEK_NUM"] < CUTOFF).values
val = ~train
print(f"   train {train.sum():,} (bad {y[train].mean():.2%}) | out-of-time {val.sum():,} (bad {y[val].mean():.2%})")


# ---------------------------------------------------------------------------------------------
MAX_BINS, MIN_BIN_SHARE = 6, 0.05


def _woe_of(bad, n, tb, tg):
    return np.log(((bad + EPS) / (tb + EPS)) / ((n - bad + EPS) / (tg + EPS)))


def make_bins(s: pd.Series, t: np.ndarray):
    """Coarse classing. Categorical: up to MAX_BINS categories with >= 5 % share, rest 'OTHER'.
    Numeric: start from deciles, merge adjacent bins until WoE is monotone, every bin has >= 5 % of the
    non-missing cases and there are at most MAX_BINS bins. Missing values always get their own bin."""
    if isinstance(s.dtype, pd.CategoricalDtype):
        share = s.value_counts(normalize=True)
        return {"type": "cat", "keep": [str(c) for c in share[share >= MIN_BIN_SHARE].index[:MAX_BINS]]}
    ok = s.notna().to_numpy()
    if not ok.any():
        return {"type": "num", "edges": []}
    v, tt = s.to_numpy(dtype="float64")[ok], t[ok]
    edges = list(np.unique(np.quantile(v, np.linspace(0, 1, 11)))[1:-1])
    tb, tg = t.sum(), len(t) - t.sum()
    while edges:
        idx = np.searchsorted(edges, v, side="right")
        n = np.bincount(idx, minlength=len(edges) + 1).astype(float)
        bad = np.bincount(idx, weights=tt, minlength=len(edges) + 1)
        w = _woe_of(bad, n, tb, tg)
        d = np.diff(w)
        trend = np.sign(np.corrcoef(np.arange(len(w)), w)[0, 1]) if len(w) > 2 else np.sign(d.sum()) or 1
        small = n / n.sum() < MIN_BIN_SHARE
        bad_pairs = [i for i in range(len(d)) if np.sign(d[i]) != trend or small[i] or small[i + 1]]
        if not bad_pairs and len(edges) + 1 <= MAX_BINS:
            break
        cand = bad_pairs or list(range(len(d)))
        i = min(cand, key=lambda j: abs(d[j]))          # merge the most similar neighbours
        edges.pop(i)
    return {"type": "num", "edges": [float(e) for e in edges]}


def assign(s: pd.Series, spec) -> np.ndarray:
    if spec["type"] == "cat":
        v = s.astype("string")
        out = np.where(v.isna(), "MISSING", np.where(v.isin(spec["keep"]), v.fillna(""), "OTHER"))
        return out.astype(object)
    vals = s.to_numpy(dtype="float64")
    idx = np.searchsorted(spec["edges"], vals, side="right")
    return np.where(np.isnan(vals), "MISSING", idx.astype(str)).astype(object)


def woe_table(b: np.ndarray, t: np.ndarray):
    tab = pd.DataFrame({"b": b, "t": t}).groupby("b")["t"].agg(["count", "sum"])
    tab.columns = ["n", "bad"]
    tab["good"] = tab["n"] - tab["bad"]
    pb, pg = (tab["bad"] + EPS) / (tab["bad"].sum() + EPS), (tab["good"] + EPS) / (tab["good"].sum() + EPS)
    tab["woe"] = np.log(pb / pg)                     # > 0 = riskier than average
    iv = float(((pb - pg) * tab["woe"]).sum())
    return tab, iv


print("2. Binning, WoE and IV")
specs, tables, ivs = {}, {}, {}
for col in X.columns:
    spec = make_bins(X.loc[train, col], y[train])
    b = assign(X.loc[train, col], spec)
    tab, iv = woe_table(b, y[train])
    if len(tab) < 2:
        continue
    specs[col], tables[col], ivs[col] = spec, tab, iv
iv_rank = pd.Series(ivs).sort_values(ascending=False)
print(f"   {len(iv_rank)} features binned, {int((iv_rank >= MIN_IV).sum())} with IV >= {MIN_IV}")


def to_woe(col, mask):
    b = assign(X.loc[mask, col], specs[col])
    return pd.Series(b).map(tables[col]["woe"]).fillna(0.0).to_numpy()


print("3. Selection (IV, stability inside the training period, correlation)")
wk = df["WEEK_NUM"].values
late = train & (wk >= np.quantile(wk[train], 0.80))       # last 20 % of training weeks - no out-of-time data used
early = train & ~late


def stab_psi(col):
    a1 = pd.Series(assign(X.loc[early, col], specs[col])).value_counts(normalize=True)
    b1 = pd.Series(assign(X.loc[late, col], specs[col])).value_counts(normalize=True)
    idx = a1.index.union(b1.index)
    pa, pb = a1.reindex(idx).fillna(0) + 1e-6, b1.reindex(idx).fillna(0) + 1e-6
    return float(((pa - pb) * np.log(pa / pb)).sum())


last4 = train & (wk >= wk[train].max() - 3)               # last 4 training weeks
rest = train & ~last4


def availability_jump(col):
    """Data-availability check: share of missing values in the last 4 training weeks vs earlier training weeks."""
    return float(X.loc[last4, col].isna().mean() - X.loc[rest, col].isna().mean())


unstable, unavailable = [], []
chosen, W = [], {}
for col in iv_rank[iv_rank >= MIN_IV].index:
    if availability_jump(col) >= 0.20:
        unavailable.append(col)
        continue
    if stab_psi(col) >= 0.25:
        unstable.append(col)
        continue
    w = to_woe(col, train)
    if any(abs(np.corrcoef(w, W[c])[0, 1]) >= MAX_CORR for c in chosen):
        continue
    chosen.append(col)
    W[col] = w
    if len(chosen) == MAX_FEATURES:
        break
print(f"   source stopped (missing share +20 pp in the last 4 training weeks), excluded: {unavailable}")
print(f"   unstable (PSI >= 0.25 within training), excluded: {unstable}")
for c in chosen:
    print(f"   {c:28s} IV {ivs[c]:.3f}  {desc.get(c, '')[:60]}")

print("4. Logistic regression on WoE")
Xtr = np.column_stack([W[c] for c in chosen])
Xva = np.column_stack([to_woe(c, val) for c in chosen])
lr = LogisticRegression(C=1.0, max_iter=1000)
lr.fit(Xtr, y[train])
coef = dict(zip(chosen, lr.coef_[0]))
neg = [c for c, b in coef.items() if b <= 0]
if neg:                                              # WoE coefficients must be positive (monotone, explainable)
    print(f"   dropping non-positive coefficients: {neg}")
    chosen = [c for c in chosen if c not in neg]
    Xtr = np.column_stack([W[c] for c in chosen]); Xva = np.column_stack([to_woe(c, val) for c in chosen])
    lr.fit(Xtr, y[train]); coef = dict(zip(chosen, lr.coef_[0]))

pd_sc_tr, pd_sc = lr.predict_proba(Xtr)[:, 1], lr.predict_proba(Xva)[:, 1]

print("5. Points")
factor = PDO / np.log(2)
offset = BASE_SCORE - factor * np.log(BASE_ODDS)
k = len(chosen)
points = {}
for c in chosen:
    pts = (-(coef[c] * tables[c]["woe"]) * factor + (offset - factor * lr.intercept_[0]) / k).round().astype(int)
    points[c] = pts.to_dict()


def score_rows(mask):
    return sum(pd.Series(assign(X.loc[mask, c], specs[c])).map(points[c]).fillna(round((offset - factor * lr.intercept_[0]) / k)).to_numpy()
               for c in chosen)


score_tr, score_va = score_rows(train), score_rows(val)

feat_psi = {}
for c in chosen:
    a1 = pd.Series(assign(X.loc[train, c], specs[c])).value_counts(normalize=True)
    b1 = pd.Series(assign(X.loc[val, c], specs[c])).value_counts(normalize=True)
    idx = a1.index.union(b1.index)
    pa, pb = a1.reindex(idx).fillna(0) + 1e-6, b1.reindex(idx).fillna(0) + 1e-6
    feat_psi[c] = float(((pa - pb) * np.log(pa / pb)).sum())
    print(f"   PSI {c:28s} {feat_psi[c]:.3f}")

print("6. XGBoost champion, same configuration as production, retrained on the same split")
booster = xgb.XGBClassifier(n_estimators=200, max_depth=5, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8,
                            tree_method="hist", enable_categorical=True, random_state=42, n_jobs=-1)
booster.fit(X.loc[train], y[train])
pd_xgb = booster.predict_proba(X.loc[val])[:, 1]
pd_xgb_tr = booster.predict_proba(X.loc[train])[:, 1]


def ks(t, p):
    fpr, tpr, _ = roc_curve(t, p)
    return float(np.max(tpr - fpr))


def psi(a, b, bins=10):
    edges = np.unique(np.quantile(a, np.linspace(0, 1, bins + 1)))
    pa = np.histogram(a, edges)[0] / len(a) + 1e-6
    pb = np.histogram(np.clip(b, edges[0], edges[-1]), edges)[0] / len(b) + 1e-6
    return float(np.sum((pa - pb) * np.log(pa / pb)))


def deciles(t, p):
    d = pd.DataFrame({"t": t, "p": p})
    d["dec"] = pd.qcut(d["p"].rank(method="first"), 10, labels=False) + 1
    g = d.groupby("dec").agg(n=("t", "size"), predicted=("p", "mean"), actual=("t", "mean"))
    return g


res = {}
for name, p, ptr in (("XGBoost (champion)", pd_xgb, pd_xgb_tr), ("Scorecard (challenger)", pd_sc, pd_sc_tr)):
    auc = roc_auc_score(y[val], p)
    dec = deciles(y[val], p)
    res[name] = {"gini": 2 * auc - 1, "auc": auc, "ks": ks(y[val], p), "psi": psi(ptr, p),
                 "mean_pd": float(p.mean()), "bad_rate": float(y[val].mean()),
                 "top_decile_bad": float(dec["actual"].iloc[-1]), "bottom_decile_bad": float(dec["actual"].iloc[0]),
                 "calib_gap": float((dec["predicted"] - dec["actual"]).abs().mean()), "features": None, "deciles": dec}
res["XGBoost (champion)"]["features"] = len(meta["features"])
res["Scorecard (challenger)"]["features"] = len(chosen)
for n, r in res.items():
    print(f"   {n:24s} Gini {r['gini']:.3f}  KS {r['ks']:.3f}  PSI {r['psi']:.3f}  features {r['features']}")

# ---------------------------------------------------------------------------------------------
out = {
    "base_score": BASE_SCORE, "base_odds": BASE_ODDS, "pdo": PDO, "factor": factor, "offset": offset,
    "intercept": float(lr.intercept_[0]), "feature_psi": {c: round(v, 4) for c, v in feat_psi.items()}, "default_points": int(round((offset - factor * lr.intercept_[0]) / k)),
    "features": [{"name": c, "description": desc.get(c, c), "iv": round(ivs[c], 4), "coef": round(float(coef[c]), 4),
                  "bins": specs[c], "points": {str(b): int(v) for b, v in points[c].items()},
                  "woe": {str(b): round(float(v), 4) for b, v in tables[c]["woe"].items()},
                  "bad_rate": {str(b): round(float(r.bad / r.n), 4) for b, r in tables[c].iterrows()},
                  "n": {str(b): int(r.n) for b, r in tables[c].iterrows()}} for c in chosen],
    "validation": {n: {k2: v for k2, v in r.items() if k2 != "deciles"} for n, r in res.items()},
}
(ART / "scorecard.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


def bin_label(c, b):
    s = specs[c]
    if b in ("MISSING", "OTHER") or s["type"] == "cat":
        return {"MISSING": "missing", "OTHER": "other"}.get(b, b)
    i, e = int(b), s["edges"]
    lo = f"{e[i-1]:,.0f}" if i > 0 else "−∞"
    hi = f"{e[i]:,.0f}" if i < len(e) else "+∞"
    return f"[{lo}, {hi})"


L = ["# Model comparison — XGBoost champion vs points scorecard challenger", "",
     f"Out-of-time validation: weeks ≥ {CUTOFF} ({val.sum():,} applications, bad rate {y[val].mean():.2%}); "
     f"training on earlier weeks ({train.sum():,} applications). Both models use the same split.", "",
     f"**Data note.** The local data holds only the first chunk of the static application table, so only {len(df):,} of "
     f"{n_all:,} applications have those fields; later applications have them 100 % missing. A time split over all "
     "applications would validate on cases with no static data and understate every model. The comparison therefore uses "
     "only covered applications. The production XGBoost was validated on the uncovered period — its reported Gini should be "
     "re-measured after retraining on the full data (recommended in Appendix F).", "",
     "| Metric | XGBoost (champion) | Scorecard (challenger) | What it means |", "|---|---|---|---|"]
X1, S1 = res["XGBoost (champion)"], res["Scorecard (challenger)"]
rows = [("Gini", "gini", "{:.3f}", "Ranking power: 0 = random, 1 = perfect"),
        ("KS", "ks", "{:.3f}", "Max separation of goods and bads"),
        ("PSI (train → out-of-time)", "psi", "{:.3f}", "Stability: < 0.10 stable, 0.10–0.25 watch, > 0.25 shift"),
        ("Bad rate, safest 10 %", "bottom_decile_bad", "{:.2%}", "Defaults among the best-scored applications"),
        ("Bad rate, riskiest 10 %", "top_decile_bad", "{:.2%}", "Defaults among the worst-scored applications"),
        ("Mean calibration gap by decile", "calib_gap", "{:.2%}", "Average |predicted PD − actual default rate|"),
        ("Features used", "features", "{}", "Fewer = easier to explain and to monitor")]
for lbl, key, f, m in rows:
    L.append(f"| {lbl} | {f.format(X1[key])} | {f.format(S1[key])} | {m} |")
L += ["", "## Calibration by decile (out-of-time)", "", "| Decile | XGBoost predicted | XGBoost actual | Scorecard predicted | Scorecard actual |", "|---|---|---|---|---|"]
for i in range(10):
    a, b = X1["deciles"].iloc[i], S1["deciles"].iloc[i]
    L.append(f"| {i + 1} | {a.predicted:.2%} | {a.actual:.2%} | {b.predicted:.2%} | {b.actual:.2%} |")
L += ["", "## The scorecard", "",
      f"Score = sum of the points of each feature's bin. Scaling: {BASE_SCORE} points = good:bad odds {BASE_ODDS}:1; "
      f"every **{PDO} points doubles the odds**. Fewer points = higher risk. A feature not provided gets its *missing* bin.", ""]
for c in chosen:
    L += [f"### {c} — {desc.get(c, c)}", "", f"IV {ivs[c]:.3f} · coefficient {coef[c]:.3f} · PSI train → out-of-time {feat_psi[c]:.3f}", "",
          "| Bin | Applications | Bad rate | WoE | Points |", "|---|---|---|---|---|"]
    tab = tables[c]
    order = sorted(tab.index, key=lambda b: (b in ("MISSING", "OTHER"), int(b) if str(b).isdigit() else 0, str(b)))
    for b in order:
        r = tab.loc[b]
        L.append(f"| {bin_label(c, b)} | {int(r.n):,} | {r.bad / r.n:.2%} | {r.woe:+.3f} | {points[c][b]} |")
    L.append("")
(ROOT / "docs" / "MODEL_COMPARISON.md").write_text("\n".join(L), encoding="utf-8")
print("   saved ml/artifacts/scorecard.json and docs/MODEL_COMPARISON.md")
