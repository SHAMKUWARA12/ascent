"""
GATE CS score <-> rank conversion (equivalent score).

Same method as routes/recommend.py: candidates at or above a score are
interpolated log-linearly between the 100-point knots of the official GATE
report; a score of year y is moved to year y+1 by keeping its rank.
Years without knots (2021) cannot be moved: functions return None.
"""
import bisect
import json
import math
import os

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE_FILE = os.path.join(BASE, "data", "raw", "gate", "gate_cs_da_2021_2026.json")

_K = None


def stats():
    """{(year, paper): row} of the GATE statistics file."""
    return {(int(r["year"]), r["paper"]): r
            for r in json.load(open(GATE_FILE, encoding="utf-8"))}


def knots():
    global _K
    if _K is None:
        _K = {}
        for (y, p), r in stats().items():
            k = r.get("n_at_or_above_score")
            if p == "CS" and k:
                xs = sorted(int(x) for x in k)
                _K[y] = (xs, [math.log1p(k[str(x)]) for x in xs], r["appeared"])
    return _K


def n_at_or_above(year, score):
    """Candidates with CS score >= score (None if no table)."""
    if year not in knots():
        return None
    xs, ly, ap = knots()[year]
    if score >= xs[-1]:
        v = ly[-1]
    elif score <= xs[0]:
        v = ly[0] + (ly[1] - ly[0]) / (xs[1] - xs[0]) * (score - xs[0])
    else:
        i = bisect.bisect_right(xs, score) - 1
        v = ly[i] + (score - xs[i]) / (xs[i + 1] - xs[i]) * (ly[i + 1] - ly[i])
    return min(math.expm1(v), ap)


def score_at_rank(year, rank):
    xs, ly, _ = knots()[year]
    lr = math.log1p(max(rank, 1.0))
    if lr >= ly[0]:
        return xs[0] + (xs[1] - xs[0]) / (ly[1] - ly[0]) * (lr - ly[0])
    if lr <= ly[-1]:
        return float(xs[-1])
    for i in range(len(xs) - 1):
        if ly[i] >= lr >= ly[i + 1] and ly[i] > ly[i + 1]:
            return xs[i] + (ly[i] - lr) / (ly[i] - ly[i + 1]) * (xs[i + 1] - xs[i])
    return float(xs[-1])


def move(score, from_year, to_year):
    """`score` of from_year on to_year's scale, step by step (None if a table is missing)."""
    if score is None:
        return None
    s = float(score)
    for y in range(from_year, to_year):
        if y not in knots() or y + 1 not in knots():
            return None
        s = score_at_rank(y + 1, n_at_or_above(y, s))
    return s
