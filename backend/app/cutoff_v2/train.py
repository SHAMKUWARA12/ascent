"""
ASCENT cutoff v2 - final training (Phase 7).

RUN (from backend/):  python -m app.cutoff_v2.train
INPUT : data/processed/cutoff_v2/panel_v2.csv
OUTPUT: data/processed/cutoff_v2/model_v2/
        live_ridge.joblib, live_xgb.json, live_rf.joblib (each only if its
        weight > 0), live_prep.json, meta.json (weights, settings, quantiles)

What is trained
- HISTORY mode has no trained model: the equivalent-score anchor won (see
  evaluation_v2.json). Only its residual quantiles are stored, for intervals.
- LIVE mode: weighted Ridge + XGBoost + Random Forest that predicts the
  correction (actual - live round-ratio rule). Hyperparameters and weights
  are chosen on the last available year (models trained on earlier years),
  then every model is refitted on all years 2023+.
"""
import json
import os

import joblib
import numpy as np
import pandas as pd

from app.cutoff_v2 import experiments as ex

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")
OUT = os.path.join(DIR, "model_v2")
QUANTILES = (0.8, 0.9)


def hist_group(source, history_count):
    if source == "round1_fallback":
        return "round1_fallback"
    if source in ("none", "sibling_category"):
        return "sparse"
    return "1" if history_count <= 1 else "2" if history_count == 2 else "3+"


def abs_quantiles(res, groups):
    """{group: {"80": q, "90": q}} of |residual|, all groups pooled as 'all'."""
    out = {"all": {str(int(q * 100)): float(np.quantile(np.abs(res), q)) for q in QUANTILES}}
    for g in sorted(set(groups)):
        r = res[groups == g]
        if len(r) >= 30:
            out[g] = {str(int(q * 100)): float(np.quantile(np.abs(r), q)) for q in QUANTILES}
    return out


def live_frame(P):
    D = P[(P["round_no"] > 1) & P["live_rule"].notna() & (P["es_available"] == 1)].copy()
    D["live_gap"] = D["live_rule"] - D["es_anchor"]
    D["anchor_age"] = D["year"] - D["anchor_year"]
    return D


def main():
    os.makedirs(OUT, exist_ok=True)
    P = pd.read_csv(os.path.join(DIR, "panel_v2.csv"))
    meta = {"trained_on_years": None, "history": {}, "live": {}}

    # ---- HISTORY: residual quantiles of the equivalent-score anchor ----
    H = P[(P["es_available"] == 1)].copy()
    hg = np.array([hist_group(s, n) for s, n in zip(H["anchor_source"], H["history_count"])])
    meta["history"]["abs_residual_quantiles"] = abs_quantiles(
        (H["closing_score"] - H["es_anchor"]).values, hg)

    # Raw anchor (used while the target year's GATE table is not published)
    R = P[P["anchor_source"].isin(["same_round_l1", "same_round_older"]) & (P["year"] >= 2022)]
    meta["history_raw"] = {"abs_residual_quantiles": abs_quantiles(
        (R["closing_score"] - R["anchor_raw"]).values,
        np.array([hist_group(s, n) for s, n in zip(R["anchor_source"], R["history_count"])]))}

    # ---- LIVE ensemble ----
    D = live_frame(P)
    years = sorted(D["year"].unique())
    V = years[-1]
    itr, iva = D[D["year"] < V], D[D["year"] == V]
    chosen, val = {}, {}
    for name in ex.MEMBERS:
        e, p, vp = ex.tune(name, itr, iva, "resid", "live_rule", ex.LIVE_NUM, ex.CAT, ex.GRIDS[name])
        chosen[name], val[name] = p, vp
        print(name, "validation MAE", round(e, 2), p)
    w = ex.simplex_weights(np.column_stack([val[k] for k in ex.MEMBERS]),
                           iva["closing_score"].values)
    weights = dict(zip(ex.MEMBERS, map(float, w)))
    rule_mae = ex.mae(iva["live_rule"], iva["closing_score"])
    ens_mae = ex.mae(np.column_stack([val[k] for k in ex.MEMBERS]) @ w,
                     iva["closing_score"])
    print("weights", weights, "| validation MAE rule", round(rule_mae, 2), "ensemble", round(ens_mae, 2))

    prep = ex.Prep(ex.LIVE_NUM, ex.CAT).fit(D)
    y = (D["closing_score"] - D["live_rule"]).values
    for name in ex.MEMBERS:
        if weights[name] <= 0:
            continue
        X = prep.transform(D, name in ex.SCALED)
        m = ex.FIT[name](X, y, chosen[name])
        if name == "xgb":
            m.save_model(os.path.join(OUT, "live_xgb.json"))
        else:
            joblib.dump(m, os.path.join(OUT, f"live_{name}.joblib"), compress=3)
    json.dump(dict(num=prep.num, cat=prep.cat, med=prep.med.to_dict(), flags=prep.flags,
                   levels=prep.levels, mu=prep.mu.to_dict(), sd=prep.sd.to_dict()),
              open(os.path.join(OUT, "live_prep.json"), "w"), indent=1, default=float)

    # LIVE intervals: |residual| quantiles of the rule (conservative for the ensemble)
    L = P[(P["round_no"] > 1) & P["live_rule"].notna() & (P["year"] >= 2023)]
    lg = np.array([hist_group(s, n) for s, n in zip(L["anchor_source"], L["history_count"])])
    # Guard: use the ensemble only if it beat the rule on the validation year
    meta["live"]["use_model"] = bool(ens_mae < rule_mae)
    meta["live"].update(weights=weights, params=chosen, validation_year=int(V),
                        validation_mae_rule=rule_mae, validation_mae_ensemble=ens_mae,
                        abs_residual_quantiles=abs_quantiles(
                            (L["closing_score"] - L["live_rule"]).values, lg))
    meta["trained_on_years"] = [int(y) for y in years]
    json.dump(meta, open(os.path.join(OUT, "meta.json"), "w"), indent=1, default=str)
    print("saved", OUT)


if __name__ == "__main__":
    main()
