"""
ASCENT - round-aware closing-score forecast.

Used by the advisor and by the Part 2 / Part 3 choice lists.
It is NOT used by Factor 1 of the 5-factor score (F1 stays on last
year's closing score; see phase3_final.py for the evidence).

TWO MODES (decided per programme + round)

1. LIVE   : this year's Round 1 is already in ccmt_cutoffs, but the
            requested round has not happened yet.
            forecast = this year's R1 closing score x round ratio
            (ratio = median of round_score / R1_score over past years).
2. HISTORY: no live R1 yet.
            forecast = most recent year's score for the SAME round
            (falls back to that year's R1 x ratio if the round did
            not exist for this programme).

Back-test (phase3 experiments, 2025 and 2026 test years):
  LIVE    : Round 2 MAE about 15, Round 3 about 18, SR1 about 27,
            SR2 about 28, NSR about 30
  HISTORY : Round 2 about 29, Round 3 about 31, SR1 about 34,
            SR2 about 39, NSR about 37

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


def build_table(docs):
    """
    docs: iterable of dicts with year, round, institute_code,
    branch_code, category, min_score.
    Returns dict with:
      cells[(nit, branch, cat)][year][round] = min score
      latest_year, rounds_done[year] = set(rounds seen in that year)
      ratio[round], sd_live[round], sd_hist[round]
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

    # Pooled errors (in marks) of each mode
    live_err = defaultdict(list)
    hist_err = defaultdict(list)
    for k, by_year in cells.items():
        ys = sorted(by_year)
        for y in complete:
            r1 = by_year.get(y, {}).get("Round 1")
            for rnd in ROUND_ORDER:
                v = by_year.get(y, {}).get(rnd)
                if not v:
                    continue
                if r1 and rnd != "Round 1" and rnd in ratio:
                    live_err[rnd].append(v - r1 * ratio[rnd])
                prev = by_year.get(y - 1, {}).get(rnd)
                if prev:
                    hist_err[rnd].append(v - prev)
    sd_live = {r: statistics.pstdev(v) for r, v in live_err.items() if len(v) >= 30}
    sd_hist = {r: statistics.pstdev(v) for r, v in hist_err.items() if len(v) >= 30}

    return {
        "cells": cells,
        "latest_year": latest,
        "rounds_done": rounds_done,
        "ratio": ratio,
        "sd_live": sd_live,
        "sd_hist": sd_hist,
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

    # LIVE: latest year has R1 for this programme, requested round not yet held
    live_r1 = by_year.get(latest, {}).get("Round 1")
    if (round_name != "Round 1" and live_r1 and ratio
            and round_name not in done_latest):
        sd = table["sd_live"].get(round_name, 30.0)
        pred = live_r1 * ratio
        return _pack(pred, sd, "live", latest, offered_before)

    # HISTORY: most recent year with this round for this programme
    for y in sorted(by_year, reverse=True):
        if y == latest and round_name not in done_latest:
            continue
        v = by_year[y].get(round_name)
        if v:
            sd = table["sd_hist"].get(round_name, 38.0)
            return _pack(float(v), sd, "history", y, True)

    # Fallback: that year's R1 x ratio (programme had no seats in this round)
    if ratio:
        for y in sorted(by_year, reverse=True):
            r1 = by_year[y].get("Round 1")
            if r1 and not (y == latest and "Round 1" not in done_latest):
                sd = table["sd_hist"].get(round_name, 38.0) * 1.15
                return _pack(r1 * ratio, sd, "history_ratio", y, False)
    return None


def _pack(pred, sd, method, year, offered_before):
    return {
        "predicted": round(pred, 1),
        "sd": round(sd, 1),
        "low": round(pred - Z80 * sd, 1),
        "high": round(pred + Z80 * sd, 1),
        "method": method,
        "basis_year": year,
        "offered_before": offered_before,
    }