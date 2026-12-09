"""
ASCENT cutoff v2 - point-in-time features (Phase 2).

RUN (from backend/):  python -m app.cutoff_v2.features
INPUT : data/processed/cutoff_v2/training_scope_v2.csv
OUTPUT: data/processed/cutoff_v2/panel_v2.csv

One row = one observed closing score (year T, round, institute, programme,
group, category). Cell = (institute, programme, group, category).

HISTORY features use only CCMT years < T and GATE statistics of T and T-1
(GATE results are out before CCMT opens). LIVE features additionally use
rounds of year T that finished before the target round. Round ratios are
learned from years < T only. No value is imputed: a missing feature stays
missing and has a matching flag.

Equivalent score (es_*): CS GATE rank kept, score re-read in year T's table.
It exists only when every table between the anchor year and T exists
(2022-2026); so es_anchor is never available for T = 2022 or for anchors
taken from 2021. Rows without it are kept with es_available = 0 and are not
used to train or test the equivalent-score models.
"""
import collections
import math
import os
import statistics

import numpy as np
import pandas as pd

from app.cutoff_v2 import gate_scale as gs

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")
SRC = os.path.join(DIR, "training_scope_v2.csv")
OUT = os.path.join(DIR, "panel_v2.csv")

ROUNDS = ["Round 1", "Round 2", "Round 3", "Special Round 1",
          "Special Round 2", "National Spot Round"]
CELL = ["institute_code", "programme_std", "group", "category"]
MIN_PAIRS = 30          # pairs needed before a pooled round ratio is used


def load(path=SRC):
    d = pd.read_csv(path)
    d["cell"] = list(zip(*[d[c] for c in CELL]))
    return d


class History:
    """Lookup of closing/opening scores and point-in-time round ratios."""

    def __init__(self, d):
        self.close, self.open = {}, {}
        for r in d.itertuples(index=False):
            k = (r.cell, r.year, r.round_no)
            self.close[k] = r.closing_score
            self.open[k] = r.opening_score
        self.by_cell = collections.defaultdict(set)
        for (c, y, rn) in self.close:
            self.by_cell[c].add((y, rn))
        self._ratio = {}

    def get(self, cell, year, rn):
        return self.close.get((cell, year, rn))

    def ratio(self, T, base_rn, rn):
        """Median closing(rn)/closing(base_rn), same cell and year, years < T."""
        k = (T, base_rn, rn)
        if k not in self._ratio:
            v = [self.close[(c, y, rn)] / self.close[(c, y, base_rn)]
                 for (c, y, r0), s in self.close.items()
                 if r0 == base_rn and y < T and (c, y, rn) in self.close and s > 0]
            self._ratio[k] = statistics.median(v) if len(v) >= MIN_PAIRS else None
        return self._ratio[k]


def gate_context(T):
    st = gs.stats()
    out = {}
    cs, cs0 = st.get((T, "CS")), st.get((T - 1, "CS"))
    out["cs_appeared_ratio"] = (cs["appeared"] / cs0["appeared"]
                                if cs and cs0 else np.nan)
    for s in (400, 500, 600):
        a, b = gs.n_at_or_above(T, s), gs.n_at_or_above(T - 1, s)
        out[f"cs_pool{s}_ratio"] = a / b if a and b else np.nan
    da = st.get((T, "DA"))
    out["da_appeared"] = da["appeared"] if da else 0
    return out


def row_features(h, r, T):
    c, rn = r.cell, r.round_no
    f = {}
    # ---- same-round history (years < T) ----
    prev = {y: h.get(c, y, rn) for y in range(T - 1, 2020, -1)}
    prev = {y: v for y, v in prev.items() if v is not None}
    f["prev_same_round"] = prev.get(T - 1, np.nan)
    f["prev_2_year_same_round"] = prev.get(T - 2, np.nan)
    f["prev_3_year_same_round"] = prev.get(T - 3, np.nan)
    f["previous_round1"] = h.get(c, T - 1, 1) if h.get(c, T - 1, 1) is not None else np.nan
    f["history_count"] = len(prev)
    o = h.open.get((c, T - 1, rn))
    f["prev_open_close_gap"] = (o - prev[T - 1]) if (o is not None and T - 1 in prev) else np.nan
    ur = h.get((c[0], c[1], c[2], "UR"), T - 1, rn)
    f["prev_cat_to_ur_ratio"] = (prev[T - 1] / ur) if (T - 1 in prev and ur) else np.nan

    # ---- anchor with explicit source ----
    anchor, src, ay = np.nan, "none", np.nan
    if T - 1 in prev:
        anchor, src, ay = prev[T - 1], "same_round_l1", T - 1
    elif prev:
        ay = max(prev)
        anchor, src = prev[ay], "same_round_older"
    else:
        r1y = [y for y in range(T - 1, 2020, -1) if h.get(c, y, 1) is not None]
        rat = h.ratio(T, 1, rn) if rn != 1 else 1.0
        if r1y and rat:
            ay = r1y[0]
            anchor, src = h.get(c, ay, 1) * rat, "round1_fallback"
    f["anchor_raw"], f["anchor_source"], f["anchor_year"] = anchor, src, ay

    # ---- equivalent-score versions (CS table) ----
    es = gs.move(anchor, int(ay), T) if src != "none" else None
    f["es_anchor"] = es if es is not None else np.nan
    f["es_available"] = int(es is not None)
    f["es_shift"] = (es - anchor) if es is not None else np.nan
    n = gs.n_at_or_above(int(ay), anchor) if src != "none" else None
    f["anchor_log_rank"] = math.log1p(n) if n else np.nan
    moved = [gs.move(v, y, T) for y, v in prev.items()]
    moved = [m for m in moved if m is not None]
    f["es_hist_mean"] = float(np.mean(moved)) if moved else np.nan
    f["es_hist_std"] = float(np.std(moved)) if len(moved) > 1 else np.nan
    f["es_hist_n"] = len(moved)
    m1 = gs.move(prev.get(T - 1), T - 1, T) if T - 1 in prev else None
    m2 = gs.move(prev.get(T - 2), T - 2, T) if T - 2 in prev else None
    f["es_trend"] = (m1 - m2) if (m1 is not None and m2 is not None) else np.nan

    # ---- LIVE: latest finished earlier round of year T (rounds 2+) ----
    f["live_prev_round_no"], f["live_prev_score"], f["live_rule"] = np.nan, np.nan, np.nan
    if rn > 1:
        for b in range(rn - 1, 0, -1):
            v = h.get(c, T, b)
            med = h.ratio(T, b, rn)
            if v is not None and med:
                ratio = med
                p0, p1 = h.get(c, T - 1, b), h.get(c, T - 1, rn)
                if p0 and p1:                       # same blend as round_forecast.py
                    ratio = 0.7 * med + 0.3 * p1 / p0
                f["live_prev_round_no"], f["live_prev_score"] = b, v
                f["live_rule"] = v * ratio
                break
    return f


def build(d=None):
    d = load() if d is None else d
    h = History(d)
    rows = []
    gctx = {T: gate_context(T) for T in sorted(d["year"].unique())}
    for r in d.itertuples(index=False):
        T = int(r.year)
        f = row_features(h, r, T)
        f.update(gctx[T])
        rows.append(f)
    F = pd.DataFrame(rows)
    keep = ["record_id", "year", "round", "round_no", "institute_code", "programme_std",
            "programme_code", "branch_family", "group", "category", "paper_pool",
            "eligibility_status", "opening_score", "closing_score"]
    P = pd.concat([d[keep].reset_index(drop=True), F], axis=1)
    P["group_no"] = P["group"].str[1:].astype(int)
    P["resid_es"] = P["closing_score"] - P["es_anchor"]
    return P


if __name__ == "__main__":
    P = build()
    P.to_csv(OUT, index=False)
    print("saved", OUT, P.shape)
    print(P.groupby("year").agg(rows=("closing_score", "size"),
                                es=("es_available", "sum")).to_string())
    print(P["anchor_source"].value_counts().to_string())
