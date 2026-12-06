"""
ASCENT - round-aware closing-score forecast.

Used by the advisor and by the Part 2 / Part 3 choice lists.
It is NOT used by Factor 1 of the 5-factor score (F1 stays on last
year's closing score; see phase3_final.py for the evidence).

TWO MODES (decided per programme + round)

1. LIVE   : some of this year's rounds are already in ccmt_cutoffs, but
            the requested round has not happened yet.
            forecast = this year's closing score of the LATEST FINISHED
            round x ratio, where ratio = 0.7 x median of
            (round_score / that round's score) over past years
            + 0.3 x the same ratio for this programme last year
            (median only when the programme has no last-year pair).
2. HISTORY: no live data for this round yet.
            forecast = most recent year's score for the SAME round,
            moved to this year's GATE scale (see equivalent_score in
            routes/recommend.py) when this year's GATE table is
            published; unchanged otherwise.
            (falls back to that year's R1 x ratio if the round did
            not exist for this programme).

Back-test, CS/DA programmes, mean abs error, 2025 / 2026:
  LIVE    : was R1 x ratio, 25.4 / 24.0 over rounds 2 to NSR;
            now latest finished round x blended ratio, 13.8 / 12.9
            (Special Round 2 32.7 -> 12.2 and 34.2 -> 10.0)
  HISTORY : was last year's score, 45.6 / 22.2; with the GATE-scale
            move, 23.5 / 18.1

Each forecast carries sd = pooled error of that mode and round, so
the app can show an interval (80% = forecast +/- 1.28 sd).

LIVE DATA FLOW (2027): after each round is published, load that
round's rows into ccmt_cutoffs with year=2027 and the same field
names. The cache refreshes by itself when the row count changes.
"""
import statistics
from collections import defaultdict

ROUND_ORDER = [
    "Round 1", "Round 2", "Round 3",
    "Special Round 1", "Special Round 2", "National Spot Round",
]
ROUND_NO = {r: i + 1 for i, r in enumerate(ROUND_ORDER)}

Z80 = 1.2816  # one-sided z for an 80% two-sided interval

_cache = {"key": None, "table": None}


def _move_to_next_year(score, year):
    """
    `score` of `year` on the next year's GATE scale, or None when the
    GATE tables of those two years are not available. Uses the same
    equivalent_score as Factor 1 (routes/recommend.py).
    """
    try:
        from app.routes.recommend import equivalent_score
        return equivalent_score(score, year)
    except Exception:
        return None


def build_table(docs):
    """
    docs: iterable of dicts with year, round, institute_code,
    branch_code, category, min_score.
    Returns dict with:
      cells[(nit, branch, cat)][year][round] = min score
      latest_year, rounds_done[year] = set(rounds seen in that year)
      ratio[round] (round / Round 1), ratio_pair[(earlier, round)],
      sd_live[round], sd_hist[round], sd_hist_adj[round]
    """
    cells = defaultdict(lambda: defaultdict(dict))
    rounds_done = defaultdict(set)
    for d in docs:
        s = d.get("min_score")
        if not s or s <= 0:
            continue
        rnd = d.get("round")
        if rnd not in ROUND_NO:
            continue
        k = (d["institute_code"], d["branch_code"], d["category"])
        y = d["year"]
        old = cells[k][y].get(rnd)
        if old is None or s < old:
            cells[k][y][rnd] = s
        rounds_done[y].add(rnd)

    years = sorted(rounds_done)
    latest = years[-1] if years else None

    # A year is "complete" for ratio learning when it has a later round
    complete = [y for y in years if len(rounds_done[y]) > 1]

    ratios = defaultdict(list)
    for k, by_year in cells.items():
        for y in complete:
            r1 = by_year.get(y, {}).get("Round 1")
            if not r1:
                continue
            for rnd in ROUND_ORDER[1:]:
                v = by_year[y].get(rnd)
                if v:
                    ratios[rnd].append(v / r1)
    ratio = {r: statistics.median(v) for r, v in ratios.items() if len(v) >= 30}
    ratio["Round 1"] = 1.0

    # Ratio between any two rounds of the same year (round / earlier round)
    pairs = defaultdict(list)
    for k, by_year in cells.items():
        for y in complete:
            rr = by_year.get(y, {})
            for i, base in enumerate(ROUND_ORDER[:-1]):
                if not rr.get(base):
                    continue
                for rnd in ROUND_ORDER[i + 1:]:
                    if rr.get(rnd):
                        pairs[(base, rnd)].append(rr[rnd] / rr[base])
    ratio_pair = {p: statistics.median(v) for p, v in pairs.items()
                  if len(v) >= 30}

    # Pooled errors (in marks) of each mode
    live_err = defaultdict(list)
    hist_err = defaultdict(list)
    adj_err = defaultdict(list)
    for k, by_year in cells.items():
        ys = sorted(by_year)
        for y in complete:
            rr = by_year.get(y, {})
            for rnd in ROUND_ORDER:
                v = rr.get(rnd)
                if not v:
                    continue
                done = [b for b in ROUND_ORDER[:ROUND_NO[rnd] - 1]
                        if rr.get(b) and (b, rnd) in ratio_pair]
                if done:
                    b = done[-1]
                    live_err[rnd].append(v - rr[b] * ratio_pair[(b, rnd)])
                prev = by_year.get(y - 1, {}).get(rnd)
                if prev:
                    hist_err[rnd].append(v - prev)
                    moved = _move_to_next_year(prev, y - 1)
                    if moved is not None:
                        adj_err[rnd].append(v - moved)
    sd_live = {r: statistics.pstdev(v) for r, v in live_err.items() if len(v) >= 30}
    sd_hist = {r: statistics.pstdev(v) for r, v in hist_err.items() if len(v) >= 30}
    sd_hist_adj = {r: statistics.pstdev(v) for r, v in adj_err.items() if len(v) >= 30}

    return {
        "cells": cells,
        "latest_year": latest,
        "rounds_done": rounds_done,
        "ratio": ratio,
        "ratio_pair": ratio_pair,
        "sd_live": sd_live,
        "sd_hist": sd_hist,
        "sd_hist_adj": sd_hist_adj,
    }


async def load_table(db):
    """Cached table; rebuilt when the number of cutoff rows changes."""
    n = await db["ccmt_cutoffs"].estimated_document_count()
    if _cache["key"] == n and _cache["table"] is not None:
        return _cache["table"]
    docs = await db["ccmt_cutoffs"].find(
        {},
        {"_id": 0, "year": 1, "round": 1, "institute_code": 1,
         "branch_code": 1, "category": 1, "min_score": 1},
    ).to_list(length=200000)
    table = build_table(docs)
    _cache["key"], _cache["table"] = n, table
    return table


def forecast(table, nit, branch, cat, round_name):
    """
    Returns dict:
      predicted, sd, low, high, method, basis_year, offered_before
    or None when nothing can be said about this programme.
    """
    by_year = table["cells"].get((nit, branch, cat))
    if not by_year or round_name not in ROUND_NO:
        return None

    latest = table["latest_year"]
    ratio = table["ratio"].get(round_name)
    done_latest = table["rounds_done"].get(latest, set())

    offered_before = any(round_name in by_year[y] for y in by_year
                         if y != latest or round_name in done_latest)

    # LIVE: this year's latest finished round for this programme is known,
    # the requested round is not yet held
    if round_name != "Round 1" and round_name not in done_latest:
        cur = by_year.get(latest, {})
        prev_year = by_year.get(latest - 1, {})
        for b in reversed(ROUND_ORDER[:ROUND_NO[round_name] - 1]):
            med = table["ratio_pair"].get((b, round_name))
            if not (cur.get(b) and med):
                continue
            ratio_used = med
            if prev_year.get(round_name) and prev_year.get(b):
                ratio_used = (0.3 * prev_year[round_name] / prev_year[b]
                              + 0.7 * med)
            sd = table["sd_live"].get(round_name, 30.0)
            return _pack(cur[b] * ratio_used, sd, "live", latest,
                         offered_before, basis_round=b)

    # HISTORY: most recent year with this round for this programme
    # target year = latest if this round is not yet held there, else the next
    target_year = latest + 1 if round_name in done_latest else latest
    for y in sorted(by_year, reverse=True):
        if y == latest and round_name not in done_latest:
            continue
        v = by_year[y].get(round_name)
        if v:
            if y + 1 == target_year:
                moved = _move_to_next_year(float(v), y)
                if moved is not None:
                    sd = table["sd_hist_adj"].get(
                        round_name, table["sd_hist"].get(round_name, 38.0) * 0.8)
                    return _pack(moved, sd, "history", y, True,
                                 basis_round=round_name)
            sd = table["sd_hist"].get(round_name, 38.0)
            return _pack(float(v), sd, "history", y, True,
                         basis_round=round_name)

    # Fallback: that year's R1 x ratio (programme had no seats in this round)
    if ratio:
        for y in sorted(by_year, reverse=True):
            r1 = by_year[y].get("Round 1")
            if r1 and not (y == latest and "Round 1" not in done_latest):
                sd = table["sd_hist"].get(round_name, 38.0) * 1.15
                return _pack(r1 * ratio, sd, "history_ratio", y, False)
    return None


def _pack(pred, sd, method, year, offered_before, basis_round=None):
    return {
        "predicted": round(pred, 1),
        "sd": round(sd, 1),
        "low": round(pred - Z80 * sd, 1),
        "high": round(pred + Z80 * sd, 1),
        "method": method,
        "basis_year": year,
        "offered_before": offered_before,
        "basis_round": basis_round,
    }