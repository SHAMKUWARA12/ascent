"""
ASCENT - Factor 1 backtest (reproducible evidence, read-only on data).

Run from backend/:  python app/f1_backtest.py
Writes data/processed/f1_backtest_results.json

Questions it answers, using real CCMT Round 1 closing scores 2021-2026
and the GATE score-to-rank tables in data/raw/gate:

 1. Does the DA table beat the CS table for AI / DS programmes?
 2. Does a multi-year (decay-weighted) anchor beat last year's score
    moved to the new GATE scale (what Factor 1 uses)?
 3. Is the probability spread honest (how often does the actual
    closing score fall inside the 80% interval)?

Test years are always scored with data from earlier years only.
"""
import bisect
import collections
import json
import math
import os
import random
import statistics as st

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE_FILE = os.path.join(HERE, "data", "raw", "gate", "gate_cs_da_2021_2026.json")
CUT_FILE = os.path.join(HERE, "data", "processed", "ccmt_cutoffs_clean.json")
OUT_FILE = os.path.join(HERE, "data", "processed", "f1_backtest_results.json")
ROUNDS = ["Round 1", "Round 2", "Round 3", "Special Round 1",
          "Special Round 2", "National Spot Round"]
Z80 = 1.2816


def load_knots(rows, paper):
    out = {}
    for r in rows:
        k = r.get("n_at_or_above_score")
        if r["paper"] == paper and k:
            xs = sorted(int(x) for x in k)
            out[int(r["year"])] = (xs, [math.log1p(k[str(x)]) for x in xs],
                                   r["appeared"])
    return out


def count_at(t, y, s):
    xs, ly, ap = t[y]
    if s >= xs[-1]:
        v = ly[-1]
    elif s <= xs[0]:
        v = ly[0] + (ly[1] - ly[0]) / (xs[1] - xs[0]) * (s - xs[0])
    else:
        i = bisect.bisect_right(xs, s) - 1
        v = ly[i] + (s - xs[i]) / (xs[i + 1] - xs[i]) * (ly[i + 1] - ly[i])
    return min(math.expm1(v), ap)


def score_at(t, y, rank):
    xs, ly, _ = t[y]
    lr = math.log1p(max(rank, 1.0))
    if lr >= ly[0]:
        return xs[0] + (xs[1] - xs[0]) / (ly[1] - ly[0]) * (lr - ly[0])
    if lr <= ly[-1]:
        return float(xs[-1])
    for i in range(len(xs) - 1):
        if ly[i] >= lr >= ly[i + 1] and ly[i] > ly[i + 1]:
            return xs[i] + (ly[i] - lr) / (ly[i] - ly[i + 1]) * (xs[i + 1] - xs[i])
    return float(xs[-1])


def mae(x):
    return round(sum(x) / len(x), 2) if x else None


def main():
    gate = json.load(open(GATE_FILE, encoding="utf-8"))
    K = {"CS": load_knots(gate, "CS"), "DA": load_knots(gate, "DA")}

    def eq(paper, s, y):
        t = K[paper]
        if y not in t or y + 1 not in t:
            return None
        return score_at(t, y + 1, count_at(t, y, s))

    def chain(s, y0, y1, paper="CS"):
        for y in range(y0, y1):
            s = eq(paper, s, y)
            if s is None:
                return None
        return s

    rows = json.load(open(CUT_FILE, encoding="utf-8"))
    M = collections.defaultdict(lambda: collections.defaultdict(dict))
    for r in rows:
        if r["min_score"]:
            k = (r["institute_code"], r["branch_code"], r["category"], r["round"])
            y = r["year"]
            if y not in M[k] or r["min_score"] < M[k][y]:
                M[k][y] = r["min_score"]
    R1 = {k[:3]: v for k, v in M.items() if k[3] == "Round 1"}

    def anchor(v, Y, n, w):
        ys = [y for y in range(Y - 1, Y - 1 - n, -1) if y in v]
        al, ww = [], []
        for i, y in enumerate(ys):
            a = chain(v[y], y, Y)
            if a is not None:
                al.append(a)
                ww.append(w ** i)
        if not al:
            return None, 0
        return sum(a * b for a, b in zip(al, ww)) / sum(ww), len(al)

    res = {}

    # 1. DA vs CS table, Round 1, one-year anchor
    t1 = {}
    for Y in (2025, 2026):
        g = collections.defaultdict(lambda: collections.defaultdict(list))
        for k, v in R1.items():
            if Y in v and Y - 1 in v:
                grp = "AI/DS" if k[1] in ("AI", "DS") else "other branches"
                a, act = v[Y - 1], v[Y]
                c, d = eq("CS", a, Y - 1), eq("DA", a, Y - 1)
                g[grp]["raw last year"].append(abs(a - act))
                if c:
                    g[grp]["CS table"].append(abs(c - act))
                if d:
                    g[grp]["DA table"].append(abs(d - act))
        t1[Y] = {grp: {m: {"mae": mae(x), "n": len(x)} for m, x in mm.items()}
                 for grp, mm in g.items()}
    res["da_vs_cs_table_round1"] = t1

    # 2. anchor window, paired bootstrap, per round
    random.seed(7)
    t2, pooled = [], []
    for rd in ROUNDS:
        for Y in (2024, 2025, 2026):
            e1, e3 = [], []
            for k, v in M.items():
                if k[3] != rd or Y not in v:
                    continue
                a1, _ = anchor(v, Y, 1, 1)
                a3, n3 = anchor(v, Y, 3, 0.5)
                if a1 is None or n3 < 2:
                    continue
                e1.append(abs(a1 - v[Y]))
                e3.append(abs(a3 - v[Y]))
            if len(e1) < 20:
                continue
            d = [a - b for a, b in zip(e1, e3)]
            bs = sorted(sum(random.choice(d) for _ in d) / len(d)
                        for _ in range(600))
            t2.append({"round": rd, "test_year": Y, "n": len(d),
                       "mae_last_year_moved": mae(e1),
                       "mae_3yr_decay": mae(e3),
                       "gain": round(sum(d) / len(d), 2),
                       "ci95": [round(bs[15], 2), round(bs[585], 2)]})
            pooled += d
    bs = sorted(sum(random.choice(pooled) for _ in pooled) / len(pooled)
                for _ in range(600))
    res["anchor_window"] = {
        "rows": t2,
        "pooled_gain": round(sum(pooled) / len(pooled), 2),
        "pooled_ci95": [round(bs[15], 2), round(bs[585], 2)],
        "n": len(pooled)}

    # 3. interval honesty by history length (Round 1, anchor = 1 year moved)
    t3 = {}
    for Y in (2024, 2025, 2026):
        grp = {"2+ years": [], "1 year": []}
        for k, v in R1.items():
            if Y not in v:
                continue
            a, _ = anchor(v, Y, 1, 1)
            if a is None:
                continue
            prior = [y for y in v if y < Y and chain(v[y], y, Y) is not None]
            grp["2+ years" if len(prior) >= 2 else "1 year"].append(
                abs(a - v[Y]))
        t3[Y] = {}
        for g, e in grp.items():
            if e:
                t3[Y][g] = {
                    "n": len(e), "mae": mae(e),
                    "cover_80_sd20": round(sum(x <= Z80 * 20 for x in e) / len(e), 3),
                    "cover_80_sd40": round(sum(x <= Z80 * 40 for x in e) / len(e), 3)}
    res["interval_coverage_round1"] = t3
    res["notes"] = [
        "Last-year anchor = last year's score moved to the target year's "
        "GATE scale (Factor 1).",
        "Coverage target for an 80% interval is 0.80.",
    ]
    json.dump(res, open(OUT_FILE, "w", encoding="utf-8"), indent=1)
    print("wrote", OUT_FILE)


if __name__ == "__main__":
    main()
