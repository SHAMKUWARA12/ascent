"""
ASCENT - build ONE training table for the cutoff model.

One row = one (year, NIT, programme, category, group, round) cell whose closing
score is known. Every feature of a row uses only information that exists before
that counselling starts:
  - CCMT results of EARLIER years (lags, history)
  - GATE statistics of year T and T-1 (published before CCMT opens)
The only exception is r1_cur (this year's Round 1 score of the same cell). It is
filled for rounds 2+ only, for the in-counselling model. Never use it for Round 1.

Never split this table at random. Split by year (rolling origin):
    test 2025 <- train rows of years 2022-2024
    test 2026 <- train rows of years 2022-2025

RUN (from backend/):
    python app/build_training_table.py
INPUT : data/raw/parsed/ccmt_20XX_final.json (2021-2026)
        data/raw/gate/gate_cs_da_2021_2026.json
OUTPUT: data/processed/ascent_panel.csv
Touches no database.
"""
import glob, json, os, re, sys
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.process_cutoffs import classify_programme            # CS/DA scope test

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(BASE, "data", "raw", "parsed")
GATE = os.path.join(BASE, "data", "raw", "gate", "gate_cs_da_2021_2026.json")
OUT = os.path.join(BASE, "data", "processed", "ascent_panel.csv")

ROUNDS = ["Round 1", "Round 2", "Round 3", "Special Round 1", "Special Round 2",
          "National Spot Round"]
ROUND_NO = {r: i + 1 for i, r in enumerate(ROUNDS)}
KEY = ["nit", "prog", "cat", "grp"]
CAT_MAP = {"OPEN": "UR", "GEN": "UR", "GENERAL": "UR", "UR": "UR", "OBC-NCL": "OBC",
           "OBC": "OBC", "EWS": "EWS", "SC": "SC", "ST": "ST"}
CATS = ["UR", "OBC", "EWS", "SC", "ST"]                       # cat_code 0..4
NITS = ["agartala", "allahabad", "andhra", "arunachal", "bhopal", "calicut", "delhi",
        "durgapur", "goa", "hamirpur", "jaipur", "jalandhar", "jamshedpur",
        "kurukshetra", "manipur", "meghalaya", "mizoram", "nagaland", "nagpur", "patna",
        "puducherry", "raipur", "rourkela", "sikkim", "silchar", "srinagar", "surat",
        "surathkal", "tiruchirappalli", "uttarakhand", "warangal"]
NOT_NIT = ["information technology", "planning", "nielit", "electronics", "teacher",
           "vishwavidyalaya", "university"]
NIT_NAMES = ["malaviya", "maulana", "motilal", "visvesvaraya", "sardar vallabhbhai",
             "ambedkar"]


# ------------------------------------------------------------------ GATE table
# Cumulative count of candidates at or above a GATE score, interpolated log-linearly
# between the printed 100-point knots (median error 1.5%, worst 6.9% in the top tail).
KN, APP = {}, {}
for _r in json.load(open(GATE, encoding="utf-8")):
    APP[(_r["year"], _r["paper"])] = _r["appeared"]
    _k = _r.get("n_at_or_above_score")
    if _k:
        _s = sorted(int(x) for x in _k)
        KN[(_r["year"], _r["paper"])] = (np.array(_s, float),
                                         np.array([_k[str(x)] for x in _s], float))


def have(y, p="CS"):
    return (y, p) in KN


def n_ge(y, s, p="CS"):
    """Number of candidates with GATE score >= s (rank of a candidate scoring s)."""
    xs, ns = KN[(y, p)]
    ly = np.log1p(ns)
    s = np.asarray(s, float)
    out = np.interp(s, xs, ly)
    out = np.where(s < xs[0], ly[0] + (ly[1] - ly[0]) / (xs[1] - xs[0]) * (s - xs[0]), out)
    return np.minimum(np.expm1(out), APP[(y, p)])


def score_at(y, r, p="CS"):
    """GATE score of the candidate at rank r."""
    xs, ns = KN[(y, p)]
    ly = np.log1p(ns)
    lr = np.log1p(np.maximum(np.asarray(r, float), 1.0))
    out = np.interp(lr, ly[::-1], xs[::-1])
    return np.where(lr > ly[0], xs[0] + (xs[1] - xs[0]) / (ly[1] - ly[0]) * (lr - ly[0]), out)


# ------------------------------------------------------------------ CCMT data
def nit_key(name):
    n = re.sub(r"\s+", " ", name.lower())
    if any(w in n for w in NOT_NIT):
        return None
    if "national institute of technology" not in n and not any(w in n for w in NIT_NAMES):
        return None
    for k in sorted(NITS, key=len, reverse=True):      # longest first: 'surathkal' before 'surat'
        if k in n:
            return k
    return None


def prog_key(p):
    p = p.lower().replace("&", "and")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", p)).strip()


def branch_family(p):
    if "artificial" in p or re.search(r"\bai\b", p):
        return 1
    if "data" in p and "science" in p:
        return 2
    if "cyber" in p or "security" in p:
        return 3
    if "information technology" in p or re.search(r"\bit\b", p):
        return 4
    if "software" in p:
        return 5
    if "computer science" in p or "computer engineering" in p:
        return 6
    return 0


def load():
    rows = []
    for f in sorted(glob.glob(os.path.join(RAW, "ccmt_20??_final.json"))):
        for r in json.load(open(f, encoding="utf-8")):
            k = nit_key(r["institute"])
            cat = CAT_MAP.get(r["category"].strip())
            if not k or not cat:                      # PwD and other categories dropped
                continue
            g = re.sub(r"^(Group|G)\s*", "G", r["group"].strip())
            rows.append(dict(year=int(r["year"]), round=r["round"], nit=k,
                             prog=prog_key(r["pg program"]), cat=cat, grp=g,
                             mn=int(r["min gate score"]), mx=int(r["max gate score"])))
    df = pd.DataFrame(rows)
    n0 = len(df)
    df = df.drop_duplicates(["year", "round", "nit", "prog", "cat", "grp"])
    print(f"rows {n0} -> {len(df)} after removing exact duplicates")
    return df


def build_year(df, T, pv, px):
    parts = []
    for r in ROUNDS:
        P, X = pv[r], px[r]
        if T not in P:
            continue
        d = pd.DataFrame({"y": P[T], "y_max": X[T]}).dropna()
        for lag in (1, 2, 3):
            d[f"l{lag}"] = P[T - lag].reindex(d.index) if (T - lag) in P else np.nan
        R1 = pv["Round 1"]
        for lag in (1, 2):
            d[f"r1_l{lag}"] = R1[T - lag].reindex(d.index) if (T - lag) in R1 else np.nan
        past = [c for c in P.columns if c < T]
        H = P[past].reindex(d.index) if past else pd.DataFrame(index=d.index)
        d["h_mean"] = H.mean(axis=1) if past else np.nan
        d["h_std"] = H.std(axis=1, ddof=0) if past else np.nan
        d["h_n"] = H.notna().sum(axis=1) if past else 0
        d["mx_l1"] = X[T - 1].reindex(d.index) if (T - 1) in X else np.nan
        d["gap_l1"] = d["mx_l1"] - d["l1"]
        d["ratio_l1"] = d["l1"] / d["r1_l1"]
        d["mom1"] = d["l1"] - d["l2"]
        mom = (P[T - 1] - P[T - 2]) if (T - 2) in P else pd.Series(np.nan, index=P.index)
        d["nit_mom"] = mom.groupby(level="nit").transform("mean").reindex(d.index)
        idx = d.index
        d["cat_code"] = pd.Categorical(idx.get_level_values("cat"), categories=CATS).codes
        d["nit_code"] = pd.Categorical(idx.get_level_values("nit"), categories=NITS).codes
        d["fam"] = [branch_family(p) for p in idx.get_level_values("prog")]
        d["grp_no"] = [int(re.sub(r"\D", "", g) or 0) for g in idx.get_level_values("grp")]
        d["round"] = r
        d["round_no"] = ROUND_NO[r]
        if r != "Round 1" and T in pv["Round 1"].columns:
            d["r1_cur"] = pv["Round 1"][T].reindex(d.index)     # in-counselling only
        else:
            d["r1_cur"] = np.nan
        parts.append(d.reset_index())
    d = pd.concat(parts, ignore_index=True)
    d["anchor"] = (d["l1"].fillna(d["l2"]).fillna(d["l3"])
                   .fillna(d["r1_l1"]).fillna(d["r1_l2"]))
    d = d.dropna(subset=["anchor"]).reset_index(drop=True)
    d["year"] = T
    # scope: CS / data / AI / IT / cyber programmes (classify_programme is the app's own test)
    sc = {p: classify_programme(p) for p in d["prog"].unique()}
    d["branch_code"] = d["prog"].map(sc)
    d["in_scope"] = d["branch_code"].notna().astype(int)
    # GATE rank-space features (CS paper table; valid for in-scope rows only)
    d["gate_app"] = APP.get((T, "CS"), np.nan)
    d["gate_app_prev"] = APP.get((T - 1, "CS"), np.nan)
    for c in ["es", "es_delta", "es_logrank", "es_t1_logrank", "pool600", "pool500",
              "app_ratio"]:
        d[c] = np.nan
    if have(T) and have(T - 1):
        a = d["anchor"].values
        r_prev = n_ge(T - 1, a)                  # rank of last year's cutoff in last year's table
        d["es"] = score_at(T, r_prev)            # equivalent score: same rank in this year's table
        d["es_delta"] = d["es"] - a
        d["es_logrank"] = np.log1p(r_prev)
        d["es_t1_logrank"] = np.log1p(n_ge(T, a))
        d["pool600"] = float(n_ge(T, 600) / n_ge(T - 1, 600))
        d["pool500"] = float(n_ge(T, 500) / n_ge(T - 1, 500))
        d["app_ratio"] = APP[(T, "CS")] / APP[(T - 1, "CS")]
        off = d["in_scope"].values == 0          # CS table is the wrong paper for other branches
        for c in ["es", "es_delta", "es_logrank", "es_t1_logrank"]:
            d.loc[off, c] = np.nan
    d["anchor_es"] = d["es"].fillna(d["anchor"])
    return d


def main():
    df = load()
    pv = {r: df[df["round"] == r].pivot_table(index=KEY, columns="year", values="mn",
                                              aggfunc="first") for r in ROUNDS}
    px = {r: df[df["round"] == r].pivot_table(index=KEY, columns="year", values="mx",
                                              aggfunc="first") for r in ROUNDS}
    years = sorted(df["year"].unique())
    panel = pd.concat([build_year(df, T, pv, px) for T in years if T >= years[0] + 1],
                      ignore_index=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    panel.to_csv(OUT, index=False)
    print(f"saved {OUT}  rows {len(panel)}  columns {panel.shape[1]}")
    print(panel.groupby("year").agg(rows=("y", "size"), in_scope=("in_scope", "sum"),
                                    round1=("round_no", lambda s: int((s == 1).sum()))))


if __name__ == "__main__":
    main()
