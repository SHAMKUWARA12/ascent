"""
ASCENT cutoff v2 - evaluation (Phase 4).

RUN (from backend/):  python -m app.cutoff_v2.evaluate
INPUT : panel_v2.csv, predictions_v2.csv
OUTPUT: data/processed/cutoff_v2/evaluation_v2.json   overall + paired tests + intervals
        data/processed/cutoff_v2/evaluation_subgroups_v2.csv   every subgroup with n
"""
import json
import os

import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")
REF = {"HISTORY": "B1 equivalent-score anchor", "LIVE": "B2 live round-ratio rule"}
rng = np.random.default_rng(0)


def metrics(y, p):
    e = np.asarray(p) - np.asarray(y)
    a = np.abs(e)
    ss = ((y - y.mean()) ** 2).sum()
    return dict(n=int(len(a)), MAE=round(float(a.mean()), 2),
                RMSE=round(float(np.sqrt((e ** 2).mean())), 2),
                R2=round(float(1 - (e ** 2).sum() / ss), 3) if ss > 0 else None,
                MedAE=round(float(np.median(a)), 2),
                within5=round(float((a <= 5).mean() * 100), 1),
                within10=round(float((a <= 10).mean() * 100), 1),
                within20=round(float((a <= 20).mean() * 100), 1))


def cluster_gain(err_ref, err_m, clusters, n=2000):
    """MAE(ref) - MAE(method); 95% CI by bootstrap over NIT-programme clusters."""
    u, inv = np.unique(clusters, return_inverse=True)
    sa, sb, c = (np.bincount(inv, err_ref), np.bincount(inv, err_m), np.bincount(inv))
    k = len(u)
    bs = []
    for _ in range(n):
        i = rng.integers(0, k, k)
        bs.append((sa[i].sum() - sb[i].sum()) / c[i].sum())
    return (round(float((sa.sum() - sb.sum()) / c.sum()), 2),
            [round(float(np.percentile(bs, 2.5)), 2), round(float(np.percentile(bs, 97.5)), 2)])


def hist_group(r):
    return ("new/none" if r.anchor_source == "none" else
            "round1_fallback" if r.anchor_source == "round1_fallback" else
            "1 prior year" if r.history_count <= 1 else
            "2 prior years" if r.history_count == 2 else "3+ prior years")


def intervals(P, base_col, years):
    """Empirical 80/90% intervals: residual quantiles of the rule from years < T,
    by history group (fallback: all rows). Coverage checked on year T."""
    D = P[P[base_col].notna()].copy()
    D["res"] = D["closing_score"] - D[base_col]
    out = {}
    for T in years:
        tr, te = D[(D["year"] < T) & (D["year"] >= 2023)], D[D["year"] == T]
        res = {}
        for lvl, (lo, hi) in {"80": (10, 90), "90": (5, 95)}.items():
            cov, width = [], []
            for g, part in te.groupby("hgroup"):
                src = tr[tr["hgroup"] == g]["res"]
                src = src if len(src) >= 30 else tr["res"]
                ql, qh = np.percentile(src, lo), np.percentile(src, hi)
                inside = (part["res"] >= ql) & (part["res"] <= qh)
                cov += list(inside)
                width += [qh - ql] * len(part)
            res[lvl] = dict(coverage=round(float(np.mean(cov)) * 100, 1),
                            mean_width=round(float(np.mean(width)), 1))
        out[int(T)] = res
    return out


def main():
    P = pd.read_csv(os.path.join(DIR, "panel_v2.csv"))
    P["hgroup"] = [hist_group(r) for r in P.itertuples()]
    P["cluster"] = P["institute_code"] + "|" + P["programme_std"]
    P["round_group"] = np.where(P["round_no"] <= 3, "regular (R1-R3)", "special (SR1, SR2, NSR)")
    X = pd.read_csv(os.path.join(DIR, "predictions_v2.csv")).merge(P, on="record_id")
    X["err"] = (X["pred"] - X["closing_score"]).abs()
    res, sub = {}, []
    for mode, M in X.groupby("mode"):
        res[mode] = {}
        ref = REF[mode]
        for T, Y in M.groupby("test_year"):
            ids = set.intersection(*[set(g["record_id"]) for _, g in Y.groupby("method")])
            Y = Y[Y["record_id"].isin(ids)]
            R = Y[Y["method"] == ref].set_index("record_id")
            out = {}
            for meth, g in Y.groupby("method"):
                g = g.set_index("record_id").loc[R.index]
                m = metrics(g["closing_score"].values, g["pred"].values)
                if meth != ref:
                    m["gain_vs_ref"], m["gain_ci95"] = cluster_gain(
                        R["err"].values, g["err"].values, R["cluster"].values)
                out[meth] = m
                for col in ["round", "round_group", "category", "branch_family", "group",
                            "paper_pool", "hgroup", "institute_code", "programme_code"]:
                    for v, gg in g.groupby(col):
                        mm = metrics(gg["closing_score"].values, gg["pred"].values)
                        sub.append(dict(mode=mode, test_year=int(T), method=meth, by=col,
                                        value=v, **mm))
            res[mode][int(T)] = out
    res["intervals_HISTORY_es_anchor"] = intervals(P[P["es_available"] == 1], "es_anchor",
                                                   [2024, 2025, 2026])
    L = P[(P["round_no"] > 1) & P["live_rule"].notna()]
    res["intervals_LIVE_rule"] = intervals(L, "live_rule", [2024, 2025, 2026])
    json.dump(res, open(os.path.join(DIR, "evaluation_v2.json"), "w"), indent=1)
    pd.DataFrame(sub).to_csv(os.path.join(DIR, "evaluation_subgroups_v2.csv"), index=False)
    print("saved evaluation_v2.json, evaluation_subgroups_v2.csv")


if __name__ == "__main__":
    main()
