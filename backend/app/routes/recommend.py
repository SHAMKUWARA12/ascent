import bisect
import json
import math
import os
import statistics
import time
from fastapi import APIRouter, Depends, HTTPException
from app.database import get_db
from app.auth import decode_token, get_token

router = APIRouter()


# ── GATE score <-> rank (used inside Factor 1 only) ──────────────────
# The same GATE score is worth different amounts in different years, so
# last year's closing score is moved to this year's scale through the
# GATE CS score-to-rank tables: find the rank of last year's score in
# last year's table, then read the score at that rank in this year's
# table. Students still enter a score and every output is a score.
# Backtest (CS/DA, Round 1, mean abs error): 2025 37.2 -> 19.6,
# 2026 20.7 -> 19.7. Results: backend/data/processed/ascent_eval_results.json
# (made by app/ascent_eval.py).
_GATE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data", "raw", "gate", "gate_cs_da_2021_2026.json",
)
# Spread of the equivalent-score error, 1.4826 x median abs deviation
# of Round 1 residuals: 19.1 to 21.8 in every year 2023-2026.
EQUIVALENT_SCORE_SPREAD = 20.0
# A programme-category with only ONE year of Round 1 data is far less
# predictable: its error was 28 to 52 (median 20-27) against 17 for
# programmes with 2+ years, and a spread of 20 covered only 47-53% of
# actual closing scores (80% intended). A spread of 40 covers 75-88%.
# Evidence: data/processed/f1_backtest_results.json (app/f1_backtest.py).
SPARSE_CELL_SPREAD = 40.0
_GATE_KNOTS = None


def _gate_knots():
    """{year: (scores, log1p(count at or above score), appeared)} for CS."""
    global _GATE_KNOTS
    if _GATE_KNOTS is None:
        out = {}
        try:
            with open(_GATE_FILE, encoding="utf-8") as f:
                for r in json.load(f):
                    k = r.get("n_at_or_above_score")
                    if r.get("paper") == "CS" and k:
                        xs = sorted(int(x) for x in k)
                        out[int(r["year"])] = (
                            xs, [math.log1p(k[str(x)]) for x in xs],
                            r["appeared"],
                        )
        except (OSError, ValueError, KeyError):
            out = {}
        _GATE_KNOTS = out
    return _GATE_KNOTS


def _gate_count(year, score):
    """Candidates at or above `score` (log-linear between 100-pt knots)."""
    xs, ly, appeared = _gate_knots()[year]
    if score >= xs[-1]:
        v = ly[-1]
    elif score <= xs[0]:
        v = ly[0] + (ly[1] - ly[0]) / (xs[1] - xs[0]) * (score - xs[0])
    else:
        i = bisect.bisect_right(xs, score) - 1
        t = (score - xs[i]) / (xs[i + 1] - xs[i])
        v = ly[i] + t * (ly[i + 1] - ly[i])
    return min(math.expm1(v), appeared)


def _gate_score_at(year, rank):
    """GATE score of the candidate at `rank`."""
    xs, ly, _ = _gate_knots()[year]
    lr = math.log1p(max(rank, 1.0))
    if lr >= ly[0]:
        return xs[0] + (xs[1] - xs[0]) / (ly[1] - ly[0]) * (lr - ly[0])
    if lr <= ly[-1]:
        return float(xs[-1])
    for i in range(len(xs) - 1):
        if ly[i] >= lr >= ly[i + 1] and ly[i] > ly[i + 1]:
            t = (ly[i] - lr) / (ly[i] - ly[i + 1])
            return xs[i] + t * (xs[i + 1] - xs[i])
    return float(xs[-1])


def equivalent_score(last_score, last_year):
    """
    Last year's closing score on the next year's GATE scale, or None
    when the table of either year is missing (then the caller keeps
    last year's score unchanged).
    """
    tables = _gate_knots()
    if last_year not in tables or (last_year + 1) not in tables:
        return None
    return _gate_score_at(last_year + 1, _gate_count(last_year, last_score))


def _cutoff_service():
    """The cutoff v2 service, or None (switched off / not loadable)."""
    try:
        from app.cutoff_v2.service import get_service
        return get_service()
    except Exception:
        return None


_LATEST = {"t": 0.0, "v": None}


async def _latest_ccmt_year(db):
    """Newest CCMT year in the database (cached for 5 minutes)."""
    if _LATEST["v"] is None or time.time() - _LATEST["t"] > 300:
        _LATEST["v"] = await get_latest_year(db)
        _LATEST["t"] = time.time()
    return _LATEST["v"]


async def get_closing_reference(db, institute_code: str,
                                branch_code: str,
                                category: str):
    """
    Returns dict: score, std_dev, years, year (the most recent year
    used as the reference). Returns None when there is no data.

    Reference = the most recent year's ROUND 1 closing score (lowest
    min score over all Round 1 rows of that programme + category).
    Round 1 is the stable, comparable point of each year; later and
    special rounds close 5-20% lower and made probabilities too high.
    std_dev = spread of the yearly Round 1 scores.
    Falls back to the all-round minimum only when a programme has no
    Round 1 row in any year.

    When this year's GATE score-to-rank table is published and the
    programme has data for the newest CCMT year, the reference is moved
    to this year's GATE scale (equivalent_score) and std_dev becomes
    EQUIVALENT_SCORE_SPREAD (SPARSE_CELL_SPREAD when the programme has
    only one year of Round 1 data). Otherwise nothing changes.
    """
    records = await db["ccmt_cutoffs"].find({
        "institute_code": institute_code,
        "branch_code":    branch_code,
        "category":       category
    }, {"_id": 0}).to_list(length=1000)

    def yearly_min(rows):
        out = {}
        for r in rows:
            score = r.get("min_score")
            if score is None:
                continue
            year = r["year"]
            if year not in out or score < out[year]:
                out[year] = score
        return out

    by_year = yearly_min(
        [r for r in records if r.get("round") == "Round 1"]
    )
    round1_only = bool(by_year)
    if not by_year:
        by_year = yearly_min(records)

    if not by_year:
        return None

    most_recent_year = max(by_year.keys())
    reference_score  = by_year[most_recent_year]
    scores  = list(by_year.values())
    std_dev = (statistics.pstdev(scores)
               if len(scores) > 1
               else reference_score * 0.08)
    std_dev = max(std_dev, 8.0)
    actual_score = reference_score      # last year's real closing score

    if round1_only and most_recent_year == await _latest_ccmt_year(db):
        moved = equivalent_score(reference_score, most_recent_year)
        if moved is not None:
            reference_score = moved
            std_dev = (EQUIVALENT_SCORE_SPREAD if len(by_year) > 1
                       else SPARSE_CELL_SPREAD)

    return {
        "score":   round(reference_score, 1),
        "raw_score": round(actual_score, 1),
        "std_dev": round(std_dev, 1),
        "years":   len(by_year),
        "year":    most_recent_year,
    }


async def get_predicted_closing_score(db, institute_code: str,
                                      branch_code: str,
                                      category: str):
    """
    Returns (most_recent_year_score, std_dev, years_of_data).
    Uses ONLY the most recent year's Round 1 closing score as reference,
    moved to this year's GATE scale when this year's table exists.
    Phase 3 research: this beats all ML models tried (CS/DA Round 1
    error 19.6 and 19.7 in 2025 and 2026 against 37.2 and 20.7 for last
    year's score). Results: data/processed/ascent_eval_results.json.
    """
    ref = await get_closing_reference(
        db, institute_code, branch_code, category
    )
    if ref is None:
        return None, None, 0
    return ref["score"], ref["std_dev"], ref["years"]


def probability_from_zscore(gate_score: float,
                             predicted: float,
                             std_dev: float) -> int:
    z = (gate_score - predicted) / std_dev

    if z >= 1.5:
        return 95
    elif z >= 1.0:
        return 85
    elif z >= 0.5:
        return 70
    elif z >= 0.0:
        return 55
    elif z >= -0.5:
        return 40
    elif z >= -1.0:
        return 25
    elif z >= -1.5:
        return 12
    else:
        return 5


# Programmes whose newest closing-score data is this many years behind
# the latest year are left out (they probably no longer run).
STALE_YEARS = 2


async def get_latest_year(db):
    doc = await db["ccmt_cutoffs"].find_one(
        {}, {"_id": 0, "year": 1}, sort=[("year", -1)]
    )
    return doc["year"] if doc else None


def is_stale(result: dict, latest_year) -> bool:
    ry = result.get("reference_year")
    return bool(latest_year and ry is not None
                and ry < latest_year - (STALE_YEARS - 1))


def build_sentiment_lookup(docs) -> dict:
    """
    {nit_code: overall_score} from nit_sentiment documents.
    A document with no nit_code or no usable score (missing, not a
    number, outside 0-10) is skipped, so that NIT gets the neutral 6.0
    instead of the whole request failing.
    """
    lookup = {}
    for doc in docs or []:
        code  = doc.get("nit_code")
        score = doc.get("overall_score")
        if (code and isinstance(score, (int, float))
                and not isinstance(score, bool)
                and 0 <= score <= 10):
            lookup[code] = float(score)
    return lookup


def quality_score(n: dict) -> float:
    """
    Desirability for ORDERING a list: NIRF + sentiment + branch
    priority factors + the home state bonus. Probability and location
    are left out so a safe NIT does not jump above a better institute.
    The home state bonus (5 points) is the student's wish to study
    near home: it moves the home-state NIT up the choice list only.
    It does not change the admission probability or the bucket.
    The 5-factor total itself is not changed.
    """
    b = n["score_breakdown"]
    return (b["nirf_factor"] + b["sentiment_factor"]
            + b["branch_factor"] + b.get("home_bonus", 0))


def quality_key(n: dict):
    return (-quality_score(n), n.get("nirf_rank_sort") or 31,
            n.get("nit_name") or "", n.get("branch") or "")


async def score_nit_programme(db, nit, programme, student,
                               sentiment_lookup=None,
                               round_name=None, round_table=None):
    """
    Factor 1 cutoff: the cutoff v2 predictor (app/cutoff_v2/service.py)
    for this programme, category and the student's GATE paper - Round 1
    for the normal recommendation and the Part 1 list, `round_name` for
    the Part 2 and Part 3 lists. Its predicted closing score and sd go
    into probability_from_zscore unchanged.

    When v2 has no cell with history for the programme (or is switched
    off), the old method runs: round_forecast for round lists
    (round_name / round_table), else last year's Round 1 closing score
    moved to this year's GATE scale (get_closing_reference).
    """

    gate_score = student.get("gate_score") or 0
    category   = (student.get("category") or "UR").upper()

    cat_map = {
        "UR": "UR", "GENERAL": "UR",
        "OBC": "OBC", "OBC-NCL": "OBC",
        "SC": "SC", "ST": "ST", "EWS": "EWS"
    }
    cat_key = cat_map.get(category, "UR")

    nit_code = nit.get("nit_code", "")
    prog_id  = programme.get("program_id", "")
    branch   = programme.get("short_name", "")

    student_paper = (student.get("gate_paper") or "CS").upper()

    # ── Cutoff model v2 (app/cutoff_v2) ──────────────────────
    # Factor 1 and the round lists use the v2 predictor when it has
    # an eligible cell for this programme; otherwise the old method
    # below runs unchanged (see app/cutoff_v2/service.py).
    round_fc = None
    v2 = None
    svc = _cutoff_service()
    if svc is not None:
        from app.cutoff_v2.service import INELIGIBLE, app_fields
        raw = svc.predict(nit_code, branch, cat_key, student_paper,
                          round_name or "Round 1")
        if raw is INELIGIBLE:
            return None          # no group of it accepts the student's paper
        if raw is not None:
            v2 = app_fields(raw)
            if round_name and not svc.offered_before(nit_code, branch, round_name, cat_key):
                return None      # no seats in this round in any past year
            v2["offered_before"] = True
            round_fc = v2
            predicted_closing = v2["predicted"]
            std_dev           = v2["sd"]
            years_available   = (v2["history_count"] or 0) + 1
            reference_year    = v2["basis_year"] or v2["target_year"] - 1
            reference_actual  = (v2["basis_score"] if v2["basis_score"] is not None
                                 else predicted_closing)

    if v2 is None and round_name and round_table is not None:
        from app.round_forecast import forecast
        round_fc = forecast(
            round_table, nit_code, branch, cat_key, round_name
        )
        # No seats in this round last time -> programme is not offered
        if round_fc is None or not round_fc["offered_before"]:
            return None
        predicted_closing = round_fc["predicted"]
        std_dev           = round_fc["sd"]
        years_available   = len(
            round_table["cells"].get((nit_code, branch, cat_key), {})
        )
        reference_year = round_fc["basis_year"]
        reference_actual  = predicted_closing
    elif v2 is None:
        ref = await get_closing_reference(
            db, nit_code, branch, cat_key
        )
        if ref is None:
            return None
        predicted_closing = ref["score"]
        std_dev           = ref["std_dev"]
        years_available   = ref["years"]
        reference_year    = ref["year"]
        # real last-year score; "score" may be moved to this year's scale
        reference_actual  = ref.get("raw_score", ref["score"])

    if predicted_closing is None:
        return None

    # GATE paper eligibility check
    accepted_papers = programme.get("gate_papers", ["CS"])
    if student_paper not in accepted_papers:
        return None

    # Strict branch filter
    branch_priorities = student.get("branch_priorities", [])
    strict_filter     = student.get("strict_filter", False)
    if strict_filter and branch not in branch_priorities:
        return None

    probability = probability_from_zscore(
        gate_score, predicted_closing, std_dev
    )

    # ── 5-FACTOR SYSTEM (UNCHANGED) ──────────────────────
    # These 5 factors are the core of ASCENT's recommendation.
    # Weights sum to 100 points max (plus home bonus).
    # This system is NOT modified by the CV feature.

    # Factor 1: Admission Probability (40pts max)
    factor1 = (probability / 100) * 40

    # Factor 2: NIRF rank (20pts max)
    # Uses nirf_rank_sort (always 1-31, never None)
    nirf_sort = nit.get("nirf_rank_sort") or 31
    if nirf_sort <= 5:
        factor2 = 20
    elif nirf_sort <= 10:
        factor2 = 17
    elif nirf_sort <= 15:
        factor2 = 14
    elif nirf_sort <= 20:
        factor2 = 11
    elif nirf_sort <= 25:
        factor2 = 8
    else:
        factor2 = 5

    # Factor 3: Student Sentiment (15pts max)
    if sentiment_lookup and nit_code in sentiment_lookup:
        sentiment = sentiment_lookup[nit_code]
    else:
        sentiment = 6.0
    factor3 = (sentiment / 10) * 15

    # Factor 4: Location match (15pts max)
    preferred_region = student.get("preferred_region", "Any")
    nit_region       = nit.get("region", "")
    if preferred_region == "Any":
        factor4 = 10
    elif preferred_region.lower() in nit_region.lower():
        factor4 = 15
    else:
        factor4 = 5

    # Factor 5: Branch priority match (10pts max)
    factor5 = 0
    if branch in branch_priorities:
        idx = branch_priorities.index(branch)
        if idx == 0:
            factor5 = 10
        elif idx == 1:
            factor5 = 8
        elif idx == 2:
            factor5 = 6
        else:
            factor5 = 4

    # Home state bonus (+5 flat, not part of 5-factor weights).
    # Its job is to move the home-state NIT up the choice list.
    home_nit   = student.get("home_state_nit", "")
    home_bonus = 5 if nit.get("name") == home_nit else 0

    # ── COST vs BUDGET (informational, NOT a scoring factor) ──
    # Annual cost = year-1 institute dues for the student's category
    # + hostel and mess (2 semesters each) when the student needs a hostel.
    # Excludes refundable deposits and the single-room supplement.
    # Missing hostel / mess figures count as 0, so the cost is a floor.
    annual_cost   = None
    within_budget = None
    budget_gap    = None
    fee = nit.get("fee_structure") or {}
    base_fee = (
        fee.get("annual_approx_sc_st")
        if cat_key in ("SC", "ST")
        else fee.get("annual_approx_general_obc_ews")
    )
    if base_fee:
        annual_cost = base_fee
        if student.get("hostel_needed", True):
            hostel_year = fee.get("hostel_year1")
            if hostel_year is None:
                hostel_year = 2 * (
                    nit.get("hostel_per_semester")
                    or fee.get("hostel_per_semester")
                    or 0
                )
            annual_cost += hostel_year + (fee.get("mess_year1") or 0)
        budget = student.get("fee_budget")
        if budget:
            within_budget = annual_cost <= budget
            budget_gap    = max(annual_cost - budget, 0)

    # ── 5-FACTOR TOTAL ────────────────────────────────────
    total_5_factor = (
        factor1 + factor2 + factor3 +
        factor4 + factor5 + home_bonus
    )

    # ── OPTIONAL CV BONUS (SEPARATE from 5-factor) ───────
    # This is NOT a core factor. It is an optional add-on.
    # The 5-factor system is unchanged regardless of this.
    # Student controls this via use_cv_in_recommendations toggle.
    # Max bonus: +5 (CS_IT branch + CGPA>=8.5)
    # Max penalty: -4 (non-CS branch + CGPA<7.0)

    cv_bonus = 0
    if student.get("use_cv_in_recommendations", True):
        if student.get("cv_confirmed", False):
            from app.cv_extractor import get_cv_bonus
            cv_bonus = get_cv_bonus(student)

    # Final total
    total = total_5_factor + cv_bonus

    # Bucket is determined by PROBABILITY only (not total score)
    # This ensures CV bonus does not affect Safe/Target/Ambitious
    if probability >= 80:
        bucket = "Safe"
    elif probability >= 40:
        bucket = "Target"
    else:
        bucket = "Ambitious"

    # Display rank (may be None for band NITs)
    nirf_display = nit.get("nirf_rank")

    return {
        "nit_code":                nit_code,
        "nit_name":                nit.get("name"),
        "programme_id":            prog_id,
        "branch":                  branch,
        "branch_full":             programme.get("official_name"),
        "location":                nit.get("location"),
        "region":                  nit.get("region"),
        "nirf_rank":               nirf_display,
        "nirf_rank_sort":          nirf_sort,
        "nirf_rank_display":       nit.get("nirf_rank_display"),
        "nirf_rank_exact":         nit.get("nirf_rank_exact"),
        "predicted_closing_score": predicted_closing,
        "reference_closing_score": reference_actual,
        "reference_year":          reference_year,
        "score_volatility":        std_dev,
        "years_of_data":           years_available,
        "forecast_method":         round_fc["method"] if round_fc else None,
        "forecast_low":            round_fc["low"] if round_fc else None,
        "forecast_high":           round_fc["high"] if round_fc else None,
        "forecast_basis_year":     (round_fc["basis_year"]
                                    if round_fc else None),
        "forecast_round":          (round_name or "Round 1") if v2 else round_name,
        "forecast_year":           (round_fc or {}).get("target_year"),
        "cutoff_model":            "v2" if v2 else "legacy",
        "cutoff_model_method":     v2["model_method"] if v2 else None,
        "annual_cost":             annual_cost,
        "within_budget":           within_budget,
        "budget_gap":              budget_gap,
        "your_score":              gate_score,
        "category":                cat_key,
        "admission_probability":   probability,
        "sentiment_score":         sentiment,
        "total_5_factor_score":    round(total_5_factor, 1),
        "cv_bonus":                cv_bonus,
        "cv_included":             cv_bonus != 0,
        "total_score":             round(total, 1),
        "bucket":                  bucket,
        "home_state":              nit.get("name") == home_nit,
        "score_breakdown": {
            "probability_factor": round(factor1, 1),
            "nirf_factor":        round(factor2, 1),
            "sentiment_factor":   round(factor3, 1),
            "location_factor":    round(factor4, 1),
            "branch_factor":      round(factor5, 1),
            "home_bonus":         home_bonus,
            "cv_bonus":           cv_bonus,
        }
    }


@router.get("/recommend")
async def get_recommendations(token: str = Depends(get_token)):
    db = get_db()

    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email},
        {"_id": 0, "password": 0}
    )

    if not student:
        raise HTTPException(
            status_code=404, detail="Student not found"
        )

    if not student.get("profile_complete"):
        raise HTTPException(
            status_code=400,
            detail="Please complete your profile first"
        )

    sentiment_docs = await db["nit_sentiment"].find(
        {}, {"_id": 0}
    ).to_list(length=100)
    sentiment_lookup = build_sentiment_lookup(sentiment_docs)

    nits = await db["nits"].find(
        {}, {"_id": 0}
    ).to_list(length=100)

    latest_year = await get_latest_year(db)

    scored = []
    for nit in nits:
        for programme in nit.get("mtech_programs", []):
            result = await score_nit_programme(
                db, nit, programme, student, sentiment_lookup
            )
            if result and not is_stale(result, latest_year):
                scored.append(result)

    scored.sort(key=lambda x: x["total_score"], reverse=True)

    # One list, best institute first. Bucket stays on every row.
    ranked = sorted(scored, key=quality_key)

    safe      = [n for n in scored if n["bucket"] == "Safe"]
    target    = [n for n in scored if n["bucket"] == "Target"]
    ambitious = [n for n in scored if n["bucket"] == "Ambitious"]

    return {
        "student": {
            "name":         student.get("full_name"),
            "gate_score":   student.get("gate_score"),
            "category":     student.get("category"),
            "domicile":     student.get("domicile_state"),
            "gate_paper":   student.get("gate_paper"),
            "btech_branch": student.get("btech_branch"),
            "btech_cgpa":   student.get("btech_cgpa"),
            "cv_included":  student.get(
                "use_cv_in_recommendations", False
            ) and student.get("cv_confirmed", False),
        },
        "total_eligible": len(scored),
        "ranked":         ranked,
        "safe":           safe,
        "target":         target,
        "ambitious":      ambitious
    }