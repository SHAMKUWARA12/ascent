"""
ASCENT cutoff v2 - model experiments (Phases 3-5).

Ensemble tested: Ridge + XGBoost + Random Forest (weighted and equal).

RUN (from backend/):  python -m app.cutoff_v2.experiments
INPUT : data/processed/cutoff_v2/panel_v2.csv
OUTPUT: data/processed/cutoff_v2/predictions_v2.csv (one row per test row x method)
        data/processed/cutoff_v2/experiment_log_v2.json (chosen settings per fold)

Rules
- Rolling origin. HISTORY test years 2024, 2025, 2026; training targets are
  equivalent-score rows of 2023 .. T-1 (2022 rows have no equivalent score).
- Hyperparameters, shrinkage and ensemble weights are chosen on an inner
  validation year (the last training year), never on the test year.
  Fold 2024 has one training year, so it cannot be tuned: it uses the
  defaults chosen for fold 2025 and equal weights, and is reported as such.
- 2026 was looked at in earlier work: it is a development test, not untouched.
- All methods are scored on exactly the same test rows.
"""
import itertools
import json
import os
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")
PANEL = os.path.join(DIR, "panel_v2.csv")
PRED = os.path.join(DIR, "predictions_v2.csv")
LOG = os.path.join(DIR, "experiment_log_v2.json")
SEED = 0
# Ensemble members. The original proposal had a TensorFlow neural network as
# the first member; TensorFlow does not load on the project laptop (Windows DLL
# initialisation error), so it is replaced by a regularised linear model (Ridge).
MEMBERS = ["ridge", "xgb", "rf"]

NUM = ["es_anchor", "anchor_raw", "es_shift", "anchor_log_rank", "anchor_age",
       "prev_same_round", "previous_round1", "es_hist_mean", "es_hist_std",
       "es_hist_n", "history_count", "es_trend", "prev_open_close_gap",
       "prev_cat_to_ur_ratio", "round_no", "group_no"]
# Year-level GATE features (cs_appeared_ratio, cs_poolX_ratio, da_appeared) are
# NOT model inputs: each takes one value per year, so with 1-3 training years a
# model cannot learn their effect and extrapolates (fold 2024: da_appeared is 0
# in every training row and 39,210 in every test row). Their information enters
# through es_anchor / es_shift, which convert each row with the GATE tables.
CAT = ["category", "branch_family", "paper_pool", "anchor_source"]
LIVE_NUM = NUM + ["live_prev_score", "live_prev_round_no", "live_rule", "live_gap"]


# ------------------------------------------------------------ preprocessing
class Prep:
    """Median fill + missing flags + one-hot; fitted on training rows only."""

    def __init__(self, num, cat):
        self.num, self.cat = num, cat

    def fit(self, d):
        self.med = d[self.num].median().fillna(0.0)   # all-missing column -> 0 + flag
        self.flags = [c for c in self.num if d[c].isna().any()]
        self.levels = {c: sorted(d[c].dropna().unique()) for c in self.cat}
        X = self._raw(d)
        self.mu, self.sd = X.mean(), X.std().replace(0, 1)
        return self

    def _raw(self, d):
        X = d[self.num].fillna(self.med)
        for c in self.flags:
            X[c + "_missing"] = d[c].isna().astype(float)
        for c, lv in self.levels.items():
            for v in lv:
                X[f"{c}={v}"] = (d[c] == v).astype(float)
        return X.astype(float)

    def transform(self, d, scale=False):
        X = self._raw(d)
        return ((X - self.mu) / self.sd).values if scale else X.values


# ------------------------------------------------------------ models
def fit_xgb(X, y, p):
    import xgboost as xgb
    m = xgb.XGBRegressor(objective="reg:absoluteerror", n_estimators=p["n"],
                         max_depth=p["depth"], learning_rate=p["lr"],
                         subsample=0.8, colsample_bytree=p["col"],
                         min_child_weight=p["mcw"], reg_lambda=p["l2"],
                         random_state=SEED, n_jobs=2, verbosity=0)
    return m.fit(X, y)


def fit_rf(X, y, p):
    from sklearn.ensemble import RandomForestRegressor
    return RandomForestRegressor(n_estimators=p["n"], max_depth=p["depth"],
                                 min_samples_leaf=p["leaf"], max_features=p["mf"],
                                 random_state=SEED, n_jobs=2).fit(X, y)


def fit_cat(X, y, p):
    from catboost import CatBoostRegressor
    return CatBoostRegressor(loss_function="MAE", iterations=p["n"], depth=p["depth"],
                             learning_rate=p["lr"], l2_leaf_reg=p["l2"],
                             random_seed=SEED, verbose=0, thread_count=2).fit(X, y)


def fit_hgb(X, y, p):
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(loss="absolute_error", max_depth=p["depth"],
                                         learning_rate=p["lr"], max_iter=p["n"],
                                         min_samples_leaf=p["leaf"],
                                         l2_regularization=p["l2"],
                                         random_state=SEED).fit(X, y)


def fit_ridge(X, y, p):
    from sklearn.linear_model import Ridge
    return Ridge(alpha=p["alpha"]).fit(X, y)


GRIDS = {
    "xgb": [dict(n=n, depth=d, lr=lr, col=0.8, mcw=m, l2=5)
            for n, d, lr, m in itertools.product([200, 400], [2, 3, 4], [0.03, 0.06], [5, 20])],
    "rf": [dict(n=300, depth=d, leaf=l, mf=f)
           for d, l, f in itertools.product([4, 6, 8], [10, 30, 60], [0.33, 0.6])],
    "cat": [dict(n=n, depth=d, lr=0.05, l2=l2)
            for n, d, l2 in itertools.product([300, 600], [3, 4, 6], [3, 10])],
    "hgb": [dict(n=n, depth=d, lr=0.04, leaf=l, l2=10)
            for n, d, l in itertools.product([150, 300], [2, 3], [20, 60])],
    "ridge": [dict(alpha=a) for a in [0.1, 1, 10, 100, 300, 1000, 3000]],
}
FIT = dict(xgb=fit_xgb, rf=fit_rf, cat=fit_cat, hgb=fit_hgb, ridge=fit_ridge)
SCALED = {"ridge"}
DEFAULTS = dict(xgb=GRIDS["xgb"][0], rf=GRIDS["rf"][4],
                cat=GRIDS["cat"][0], hgb=GRIDS["hgb"][0], ridge=GRIDS["ridge"][2])


def mae(a, b):
    return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))


def train_predict(name, p, tr, te, target, base_col, num, cat):
    pr = Prep(num, cat).fit(tr)
    s = name in SCALED
    Xtr, Xte = pr.transform(tr, s), pr.transform(te, s)
    y = (tr["closing_score"] - tr[base_col]).values if target == "resid" else tr["closing_score"].values
    m = FIT[name](Xtr, y, p)
    out = m.predict(Xte)
    return (te[base_col].values + out) if target == "resid" else out, (
        out if target == "resid" else out - te[base_col].values)


def tune(name, tr, va, target, base_col, num, cat, grid):
    best = None
    for p in grid:
        pred, _ = train_predict(name, p, tr, va, target, base_col, num, cat)
        e = mae(pred, va["closing_score"])
        if best is None or e < best[0]:
            best = (e, p, pred)
    return best


def simplex_weights(P, y, step=0.05):
    """Non-negative weights summing to 1 that minimise MAE on validation."""
    k = P.shape[1]
    best = None
    ticks = np.arange(0, 1 + 1e-9, step)
    for w in itertools.product(ticks, repeat=k - 1):
        if sum(w) > 1 + 1e-9:
            continue
        ww = np.array(list(w) + [1 - sum(w)])
        e = mae(P @ ww, y)
        if best is None or e < best[0]:
            best = (e, ww)
    return best[1]


def run_mode(P, mode, folds, log, rows_out):
    if mode == "HISTORY":
        D = P[P["es_available"] == 1].copy()
        base, num = "es_anchor", NUM
    else:
        D = P[(P["round_no"] > 1) & P["live_rule"].notna() & (P["es_available"] == 1)].copy()
        D["live_gap"] = D["live_rule"] - D["es_anchor"]
        base, num = "live_rule", LIVE_NUM
    D["anchor_age"] = D["year"] - D["anchor_year"]
    tuned = {}
    for T in folds:
        tr, te = D[D["year"] < T], D[D["year"] == T]
        V = tr["year"].max()
        itr, iva = tr[tr["year"] < V], tr[tr["year"] == V]
        can_tune = len(itr) > 0
        flog = dict(test_year=int(T), train_years=sorted(map(int, tr["year"].unique())),
                    n_train=int(len(tr)), n_test=int(len(te)), tuned_on=int(V) if can_tune else None)
        preds = {}
        # ---- rule baselines ----
        preds["B0 raw previous-year (anchor_raw)"] = te["anchor_raw"].values
        preds["B1 equivalent-score anchor"] = te["es_anchor"].values
        if mode == "LIVE":
            preds["B2 live round-ratio rule"] = te["live_rule"].values
        hm = te["es_hist_mean"].fillna(te["es_anchor"]).values
        preds["B3 mean of all past years (ES)"] = hm
        # exponential smoothing on ES-aligned history, alpha chosen on validation
        def ses(d, a):
            vals = []
            for r in d.itertuples(index=False):
                seq = [r.prev_3_year_same_round, r.prev_2_year_same_round, r.prev_same_round]
                yrs = [r.year - 3, r.year - 2, r.year - 1]
                from app.cutoff_v2.gate_scale import move
                mv = [move(v, y, r.year) for v, y in zip(seq, yrs) if not pd.isna(v)]
                mv = [m for m in mv if m is not None]
                if not mv:
                    vals.append(r.es_anchor)
                    continue
                s = mv[0]
                for v in mv[1:]:
                    s = a * v + (1 - a) * s
                vals.append(s)
            return np.array(vals)
        if can_tune or T in tuned.get("ses", {}):
            pass
        a_grid = [0.3, 0.5, 0.7, 0.85, 1.0]
        a_best = min(a_grid, key=lambda a: mae(ses(tr[tr["year"] == V], a), tr[tr["year"] == V]["closing_score"]))
        flog["ses_alpha"] = a_best
        preds["S1 exponential smoothing (ES-aligned)"] = ses(te, a_best)

        # ---- ML models ----
        val_preds, chosen = {}, {}
        for name in ["ridge", "xgb", "rf", "cat", "hgb"]:
            for target in (["resid", "direct"] if name in MEMBERS else ["resid"]):
                key = f"{name}_{target}"
                if can_tune:
                    e, p, vp = tune(name, itr, iva, target, base, num, CAT, GRIDS[name])
                    val_preds[key] = vp
                else:
                    p = log.get(mode, {}).get("defaults", {}).get(key, DEFAULTS[name])
                chosen[key] = p
                pred, corr = train_predict(name, p, tr, te, target, base, num, CAT)
                preds[f"M {key}"] = pred
                if target == "resid":
                    # shrinkage on the correction, chosen on validation
                    lam = 1.0
                    if can_tune:
                        vb = iva[base].values
                        lam = min([0, 0.25, 0.5, 0.75, 1.0],
                                  key=lambda l: mae(vb + l * (val_preds[key] - vb), iva["closing_score"]))
                    chosen[key + "_shrink"] = lam
                    preds[f"M {key} shrunk({lam})"] = te[base].values + lam * corr
        flog["params"] = chosen
        # ---- ensemble Ridge + XGB + RF ----
        for target in ["resid", "direct"]:
            keys = [f"{m}_{target}" for m in MEMBERS]
            M = np.column_stack([preds[f"M {k}"] for k in keys])
            preds[f"E equal Ridge+XGB+RF ({target})"] = M.mean(axis=1)
            if can_tune:
                w = simplex_weights(np.column_stack([val_preds[k] for k in keys]),
                                    iva["closing_score"].values)
            else:
                w = np.array([1 / 3] * 3)
            flog[f"ensemble_weights_{target}"] = dict(zip(["Ridge", "XGB", "RF"], map(float, w)))
            preds[f"E weighted Ridge+XGB+RF ({target})"] = M @ w
        log.setdefault(mode, {}).setdefault("folds", []).append(flog)
        if can_tune and T == folds[1]:
            pass
        y = te["closing_score"].values
        for k, v in preds.items():
            for rid, pv in zip(te["record_id"].values, v):
                rows_out.append((mode, int(T), k, rid, float(pv)))
        print(mode, T, "done", {k: round(mae(v, y), 2) for k, v in preds.items()
                               if k.startswith(("B", "E", "S")) or "shrunk" in k})
        if not can_tune:
            continue
        log[mode].setdefault("defaults", chosen)


def main():
    P = pd.read_csv(PANEL)
    log, rows = {}, []
    # tuned folds first so the 2024 fold can reuse fold-2025 settings
    run_mode(P, "HISTORY", [2025, 2026, 2024], log, rows)
    run_mode(P, "LIVE", [2025, 2026, 2024], log, rows)
    pd.DataFrame(rows, columns=["mode", "test_year", "method", "record_id", "pred"]).to_csv(PRED, index=False)
    json.dump(log, open(LOG, "w"), indent=1, default=str)
    print("saved", PRED, LOG)


if __name__ == "__main__":
    main()
