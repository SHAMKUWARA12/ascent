"""
ASCENT - rolling-origin evaluation from the ONE training table (ascent_panel.csv).

Compares, on CS/DA programmes only (the programmes the app serves):
  1. Baseline        : last year's closing score, same round
  2. Equivalent score: last year's cutoff converted to a GATE rank, then to the
                       score at that same rank in this year's GATE table (no training)
  3. Rule + ML       : equivalent score + 0.5 x a 4-feature tree ensemble
and, for rounds 2+, the in-counselling rule that uses this year's Round 1.

Test years 2025 and 2026 only. Training rows come only from earlier years.
RUN (from backend/):  python app/ascent_eval.py
OUTPUT: data/processed/ascent_eval_results.json
"""
import json, os, warnings
import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor, GradientBoostingRegressor, \
    HistGradientBoostingRegressor

warnings.filterwarnings("ignore")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PANEL = os.path.join(BASE, "data", "processed", "ascent_panel.csv")
OUT = os.path.join(BASE, "data", "processed", "ascent_eval_results.json")
SPLITS = [(2025, [2022, 2023, 2024]), (2026, [2022, 2023, 2024, 2025])]
F4 = ["es_delta", "ratio_l1", "h_std", "h_mean"]          # top 4 by gain on 2022-2024 rows; more adds nothing
rng = np.random.default_rng(0)


def mae(p, y):
    return float(np.mean(np.abs(p - y)))


def cluster_gain(err_a, err_b, keys, n=2000):
    """MAE(a) - MAE(b), 95% CI by bootstrap over (NIT, programme) clusters."""
    u, inv = np.unique(keys, return_inverse=True)
    sa = np.bincount(inv, weights=err_a); sb = np.bincount(inv, weights=err_b)
    c = np.bincount(inv); k = len(u)
    boot = []
    for _ in range(n):
        i = rng.integers(0, k, k)
        boot.append((sa[i].sum() - sb[i].sum()) / c[i].sum())
    return (sa.sum() - sb.sum()) / c.sum(), np.percentile(boot, 2.5), np.percentile(boot, 97.5)


def ml_models():
    return [HistGradientBoostingRegressor(loss="absolute_error", max_depth=3, learning_rate=0.04,
                                          max_iter=150, min_samples_leaf=60,
                                          l2_regularization=10, random_state=0),
            GradientBoostingRegressor(loss="absolute_error", n_estimators=150, max_depth=3,
                                      learning_rate=0.04, subsample=0.8, min_samples_leaf=30,
                                      random_state=0),
            ExtraTreesRegressor(n_estimators=200, max_depth=6, min_samples_leaf=15,
                                random_state=0, n_jobs=2)]


def main():
    d = pd.read_csv(PANEL)
    d = d[d["in_scope"] == 1].copy()
    out = {}
    for T, trn in SPLITS:
        te = d[d["year"] == T].copy()
        tr = d[d["year"].isin(trn)].copy()
        y = te["y"].values; rn = te["round_no"].values; keys = (te["nit"] + "|" + te["prog"]).values
        med = tr[F4].median()
        fit = lambda m: m.fit(tr[F4].fillna(med), (tr["y"] - tr["anchor_es"]).values)
        ml = np.mean([fit(m).predict(te[F4].fillna(med)) for m in ml_models()], axis=0)
        P = {"Baseline: last year": te["anchor"].values,
             "Equivalent score (rule)": te["anchor_es"].values}
        P["Rule + 0.5 x ML (4 features)"] = te["anchor_es"].values + 0.5 * ml
        res = {}
        for k, p in P.items():
            res[k] = dict(MAE_all_rounds=mae(p, y), MAE_R1=mae(p[rn == 1], y[rn == 1]),
                          MAE_R2_R3=mae(p[(rn == 2) | (rn == 3)], y[(rn == 2) | (rn == 3)]),
                          MAE_late=mae(p[rn >= 4], y[rn >= 4]))
        for sub, m in [("R1", rn == 1), ("all rounds", np.ones(len(y), bool))]:
            for a, b in [("Baseline: last year", "Equivalent score (rule)"),
                         ("Equivalent score (rule)", "Rule + 0.5 x ML (4 features)")]:
                g, lo, hi = cluster_gain(np.abs(P[a] - y)[m], np.abs(P[b] - y)[m], keys[m])
                res[f"gain {sub}: {a} -> {b}"] = dict(mae_drop=g, ci_lo=lo, ci_hi=hi)
        # in-counselling: rounds 2+, this year's Round 1 of the same cell is known
        late = te[(te["round_no"] >= 2) & te["r1_cur"].notna()]
        hist = d[d["year"].isin(trn) & (d["round_no"] >= 2) & d["r1_cur"].notna()]
        gm = (hist["y"] / hist["r1_cur"]).groupby(hist["round_no"]).median()
        med_r = late["round_no"].map(gm).values
        cell = (late["l1"] / late["r1_l1"]).values
        ratio = np.where(np.isnan(cell), med_r, 0.5 * cell + 0.5 * med_r)
        pin = late["r1_cur"].values * ratio
        yl = late["y"].values; rl = late["round_no"].values
        res["in-counselling rule (Round 1 now x ratio)"] = dict(
            MAE_all_rounds=mae(pin, yl), MAE_R2_R3=mae(pin[rl <= 3], yl[rl <= 3]),
            MAE_late=mae(pin[rl >= 4], yl[rl >= 4]),
            MAE_equivalent_score_same_rows=mae(late["anchor_es"].values, yl))
        out[T] = dict(n_test_rows=int(len(te)), n_test_round1=int((rn == 1).sum()),
                      n_train_rows=int(len(tr)), results=res)
        print(f"\n=== test {T}: CS/DA programmes, {len(te)} cells ({int((rn==1).sum())} in Round 1); "
              f"train rows {len(tr)} ===")
        for k, v in res.items():
            print(f"{k:55s} " + "  ".join(f"{a}={b:+.2f}" if a in ("mae_drop", "ci_lo", "ci_hi")
                                           else f"{a}={b:.1f}" for a, b in v.items()))
    json.dump(out, open(OUT, "w"), indent=1, default=float)
    print(f"\nsaved {OUT}")


if __name__ == "__main__":
    main()
