"""
ASCENT Phase 3 (final) - leak-free cutoff prediction experiment.

Reads the six official CCMT JSON files (2021-2026), builds one clean
table of NIT rows, and tests whether any model predicts a round's
closing score better than "last year's same-round closing score".

RULES THAT KEEP THE TEST HONEST
- Features for year T use ONLY years < T (no target leakage).
- Rolling-origin: test 2025 (train targets 2022-2024) and
  test 2026 (train targets 2022-2025). 2026 is never used to train.
- Same key everywhere: (NIT, programme, category, group, round).
- Paired bootstrap tells whether a gain is real or noise.

RUN (from the backend folder):
    python app/phase3_final.py
    python app/phase3_final.py path/to/folder/with/json

OUTPUT: data/processed/phase3_final_results.json
"""
import glob
import json
import os
import re
import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge

warnings.filterwarnings("ignore")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE, "data", "raw")
OUT = os.path.join(BASE, "data", "processed", "phase3_final_results.json")

ROUNDS = ["Round 1", "Round 2", "Round 3", "Special Round 1",
          "Special Round 2", "National Spot Round"]
ROUND_NO = {r: i + 1 for i, r in enumerate(ROUNDS)}
KEY = ["nit", "prog", "cat", "grp"]
CATS = ["OPEN", "OBC-NCL", "EWS", "SC", "ST"]

NIT_WORDS = ["agartala", "allahabad", "andhra", "arunachal", "bhopal", "calicut",
             "delhi", "durgapur", "goa", "hamirpur", "jaipur", "jalandhar",
             "jamshedpur", "kurukshetra", "manipur", "meghalaya", "mizoram",
             "nagaland", "nagpur", "patna", "puducherry", "raipur", "rourkela",
             "sikkim", "silchar", "srinagar", "surat", "surathkal",
             "tiruchirappalli", "uttarakhand", "warangal"]
NOT_NIT = ["information technology", "planning", "nielit", "electronics",
           "teacher", "vishwavidyalaya", "university"]
NIT_NAMES = ["malaviya", "maulana", "motilal", "visvesvaraya",
             "sardar vallabhbhai", "ambedkar"]


def nit_key(name):
    n = re.sub(r"\s+", " ", name.lower())
    if any(w in n for w in NOT_NIT):
        return None
    if "national institute of technology" not in n and not any(w in n for w in NIT_NAMES):
        return None
    for k in sorted(NIT_WORDS, key=len, reverse=True):   # longest first: surathkal before surat
        if k in n:
            return k
    return None


def prog_key(p):
    p = p.lower().replace("&", "and")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", p)).strip()


def load():
    rows = []
    files = sorted(glob.glob(os.path.join(RAW_DIR, "*ccmt_20??_final.json")))
    if not files:
        sys.exit(f"No ccmt_20XX_final.json files in {RAW_DIR}")
    for f in files:
        for r in json.load(open(f, encoding="utf-8")):
            k = nit_key(r["institute"])
            if not k:
                continue
            cat = r["category"].strip()
            cat = "OBC-NCL" if cat == "OBC" else cat
            if "PwD" in cat:
                continue
            rows.append(dict(
                year=int(r["year"]), round=r["round"], nit=k,
                prog=prog_key(r["pg program"]), cat=cat,
                grp=re.sub(r"^(Group|G)\s*", "G", r["group"].strip()),
                mn=int(r["min gate score"])))
    df = pd.DataFrame(rows)
    n0 = len(df)
    df = df.drop_duplicates(["year", "round", "nit", "prog", "cat", "grp"])
    print(f"NIT rows: {n0} -> {len(df)} after removing duplicates")
    return df


def mae(a, b):
    return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def r2(y, p):
    y, p = np.asarray(y), np.asarray(p)
    return float(1 - ((y - p) ** 2).sum() / ((y - y.mean()) ** 2).sum())


def make_builder(df):
    pv = {r: df[df["round"] == r].pivot_table(
        index=KEY, columns="year", values="mn", aggfunc="first") for r in ROUNDS}

    def build(T):
        parts = []
        for r in ROUNDS:
            P = pv[r]
            if T not in P:
                continue
            d = pd.DataFrame({"y": P[T]}).dropna()
            for lag in (1, 2, 3):
                d[f"l{lag}"] = P[T - lag].reindex(d.index) if (T - lag) in P else np.nan
            R1 = pv["Round 1"]
            for lag in (1, 2):
                d[f"r1_l{lag}"] = R1[T - lag].reindex(d.index) if (T - lag) in R1 else np.nan
            mom = (P[T - 1] - P[T - 2]) if (T - 2) in P else pd.Series(np.nan, index=P.index)
            d["nit_mom"] = mom.groupby(level="nit").transform("mean").reindex(d.index)
            d["cat_code"] = pd.Categorical(d.index.get_level_values("cat"), categories=CATS).codes
            d["round_no"] = ROUND_NO[r]
            parts.append(d.reset_index())
        d = pd.concat(parts, ignore_index=True)
        d["anchor"] = (d["l1"].fillna(d["l2"]).fillna(d["l3"])
                       .fillna(d["r1_l1"]).fillna(d["r1_l2"]))
        return d.dropna(subset=["anchor"])
    return build


FEATS = ["anchor", "l1", "l2", "l3", "r1_l1", "round_no", "nit_mom", "cat_code"]


def run_year(build, T, train_years, rng):
    tr = pd.concat([build(t) for t in train_years], ignore_index=True)
    te = build(T)
    med = tr[FEATS].median()
    Xtr, Xte = tr[FEATS].fillna(med), te[FEATS].fillna(med)
    ytr = tr["y"] - tr["anchor"]
    mu, sd = Xtr.mean(), Xtr.std() + 1e-6

    ridge = Ridge(alpha=200).fit((Xtr - mu) / sd, ytr)
    gbm = HistGradientBoostingRegressor(
        loss="absolute_error", max_depth=3, learning_rate=0.04, max_iter=150,
        min_samples_leaf=60, l2_regularization=10, random_state=0).fit(Xtr, ytr)
    rf = RandomForestRegressor(n_estimators=200, max_depth=6, min_samples_leaf=40,
                               random_state=0, n_jobs=-1).fit(Xtr, ytr)
    pr, pg, pf = ridge.predict((Xte - mu) / sd), gbm.predict(Xte), rf.predict(Xte)

    a = te["anchor"].values
    preds = {
        "Baseline (last year, same round)": a,
        "Ridge on delta": a + pr,
        "Random Forest on delta": a + pf,
        "Gradient Boosting (L1) on delta": a + pg,
        "Ensemble Ridge+RF+GBM": a + (pr + pf + pg) / 3,
        "Baseline + 0.5 x GBM (shrunk)": a + 0.5 * pg,
    }
    y = te["y"].values
    table = {k: dict(MAE=round(mae(p, y), 2), RMSE=round(rmse(p, y), 2), R2=round(r2(y, p), 3))
             for k, p in preds.items()}

    per_round = {}
    for rn in range(1, 7):
        m = (te["round_no"] == rn).values
        if m.any():
            per_round[ROUNDS[rn - 1]] = dict(
                n=int(m.sum()),
                **{k: round(mae(p[m], y[m]), 1) for k, p in preds.items()})

    base_err = np.abs(preds["Baseline (last year, same round)"] - y)
    gain = {}
    for k, p in preds.items():
        if k.startswith("Baseline ("):
            continue
        d = base_err - np.abs(p - y)
        bs = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(500)]
        gain[k] = dict(mean_gain=round(float(d.mean()), 2),
                       ci95=[round(float(np.percentile(bs, 2.5)), 2),
                             round(float(np.percentile(bs, 97.5)), 2)])
    return dict(test_year=T, train_targets=train_years, n_train=int(len(tr)),
                n_test=int(len(te)), overall=table, per_round=per_round,
                paired_gain_vs_baseline=gain)


def main():
    df = load()
    build = make_builder(df)
    rng = np.random.default_rng(0)
    results = []
    for T, tr in [(2025, [2022, 2023, 2024]), (2026, [2022, 2023, 2024, 2025])]:
        res = run_year(build, T, tr, rng)
        results.append(res)
        print(f"\n=== TEST {T} | train rows {res['n_train']} | test rows {res['n_test']} ===")
        print(f"{'Model':36s}{'MAE':>8}{'RMSE':>8}{'R2':>8}")
        for k, v in res["overall"].items():
            print(f"{k:36s}{v['MAE']:>8}{v['RMSE']:>8}{v['R2']:>8}")
        print("Per-round MAE (baseline | GBM | ensemble):")
        for r, v in res["per_round"].items():
            print(f"  {r:22s} n={v['n']:5d}  {v['Baseline (last year, same round)']:>5} | "
                  f"{v['Gradient Boosting (L1) on delta']:>5} | {v['Ensemble Ridge+RF+GBM']:>5}")
        print("Paired gain vs baseline (positive = model better; 95% CI):")
        for k, g in res["paired_gain_vs_baseline"].items():
            print(f"  {k:36s}{g['mean_gain']:+.2f}  {g['ci95']}")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(results, open(OUT, "w"), indent=2)
    print(f"\nSaved {OUT}")


if __name__ == "__main__":
    main()