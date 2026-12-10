from fastapi import APIRouter, Depends, HTTPException
from app.database import get_db
from app.auth import decode_token, get_token
from app.routes.recommend import quality_key

router = APIRouter()

# Part -> round whose forecast drives that list.
# Part 1 uses Factor 1 as is (the Round 1 cutoff forecast).
# Part 2 is filed before Special Round 1, Part 3 before the National
# Spot Round, so each list is ranked with that round's forecast.
# Forecasts come from cutoff v2 (app/cutoff_v2/service.py), with the
# old round_forecast / last-year method as fallback.
PART_ROUND = {
    1: None,
    2: "Special Round 1",
    3: "National Spot Round",
}
# Round the student was allotted in (1-6) -> list used for that round
ROUND_PART = {1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 3}


async def get_scored_nits(student, db, round_name=None):
    from app.routes.recommend import (
        score_nit_programme, get_latest_year, is_stale,
        build_sentiment_lookup
    )
    from app.round_forecast import load_table

    round_table = await load_table(db) if round_name else None

    nits = await db["nits"].find(
        {}, {"_id": 0}
    ).to_list(length=100)

    sentiment_docs = await db["nit_sentiment"].find(
        {}, {"_id": 0}
    ).to_list(length=100)
    sentiment_lookup = build_sentiment_lookup(sentiment_docs)

    latest_year = await get_latest_year(db)

    scored = []
    for nit in nits:
        for programme in nit.get("mtech_programs", []):
            result = await score_nit_programme(
                db, nit, programme, student, sentiment_lookup,
                round_name=round_name, round_table=round_table
            )
            # Skip programmes whose newest data is 2+ years old.
            if result and not is_stale(result, latest_year):
                scored.append(result)

    scored.sort(key=lambda x: x["total_score"], reverse=True)
    return scored


# Risk appetite = how many low-probability (Ambitious) entries may
# appear in the list. It does not change any probability or any of
# the 5 factors. CCMT allots the highest eligible preference, so extra
# Ambitious entries cost nothing; the cap only keeps the list focused
# for students who prefer to play safe. When capped, the most
# desirable Ambitious entries are kept.
AMBITIOUS_CAP = {"Safe": 3, "Moderate": 8, "Ambitious": None}
MIN_SAFE_OPTIONS = 3


def list_warnings(preferences: list, check_safe: bool = True) -> list:
    """
    Plain-language checks on a generated list. check_safe is False when
    the student already holds a seat (a list with no Safe options is then
    fine, because the current seat is the safety net).
    """
    warnings = []
    safe_n = sum(1 for p in preferences if p["bucket"] == "Safe")
    if check_safe and safe_n < MIN_SAFE_OPTIONS:
        warnings.append(
            f"Only {safe_n} Safe option(s) in this list. If none of the "
            "higher choices is allotted you may end up with no seat. "
            "Consider adding safer NITs or branches."
        )
    over = sum(1 for p in preferences if p.get("within_budget") is False)
    if over:
        warnings.append(
            f"{over} option(s) are above your yearly fee budget "
            "(yearly fee + hostel + mess). They stay in the list but are marked."
        )
    return warnings


def generate_preference_list(scored: list, student=None) -> list:
    """
    One list, best institute first (quality_key: NIRF + sentiment +
    branch priority + home state bonus). CCMT allots the highest-ranked option the student
    qualifies for, so a better seat must never sit below a weaker one.
    Probability only sets the Safe / Target / Ambitious label and the
    risk-appetite cap; it does not change the order.
    """
    cap = None
    if student is not None:
        cap = AMBITIOUS_CAP.get(student.get("risk_appetite", "Moderate"))

    items = sorted(scored, key=quality_key)
    if cap is not None:
        kept_amb = 0
        capped   = []
        for n in items:
            if n["bucket"] == "Ambitious":
                if kept_amb >= cap:
                    continue
                kept_amb += 1
            capped.append(n)
        items = capped

    ordered = items

    preferences = []
    for i, nit in enumerate(ordered, 1):
        nirf_display = nit.get("nirf_rank_display") or (
            f"#{nit['nirf_rank']}" if nit.get("nirf_rank")
            else "Band 101+"
        )
        preferences.append({
            "preference_no":     i,
            "nit_code":          nit["nit_code"],
            "nit_name":          nit["nit_name"],
            "branch":            nit["branch"],
            "branch_full":       nit.get("branch_full", ""),
            "category":          nit["category"],
            "probability":       nit["admission_probability"],
            "bucket":            nit["bucket"],
            "total_score":       nit["total_score"],
            "nirf_rank":         nit.get("nirf_rank"),
            "nirf_display":      nirf_display,
            "predicted_closing": nit.get("predicted_closing_score"),
            "annual_cost":       nit.get("annual_cost"),
            "within_budget":     nit.get("within_budget"),
            "budget_gap":        nit.get("budget_gap"),
            "forecast_method":   nit.get("forecast_method"),
            "forecast_low":      nit.get("forecast_low"),
            "forecast_high":     nit.get("forecast_high"),
        })

    return preferences


@router.get("/choice-filing/part1")
async def get_choice_filing_part1(token: str = Depends(get_token)):
    db = get_db()

    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email}, {"_id": 0, "password": 0}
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

    scored      = await get_scored_nits(student, db)
    preferences = generate_preference_list(scored, student)

    return {
        "part":        "Part 1 — Regular Rounds (R1, R2, R3)",
        "important_note": " ".join(list_warnings(preferences)) or None,
        "description": (
            "Submit this list on the CCMT portal before "
            "Round 1 opens. The same list is valid for all "
            "three regular rounds. The list is ordered from the "
            "seat you want most to the one you want least. CCMT "
            "allots your highest eligible preference "
            "automatically, so each seat's chance is shown but "
            "does not change the order."
        ),
        "total":       len(preferences),
        "preferences": preferences
    }


@router.get("/choice-filing/round-list")
async def get_round_list(
    token: str = Depends(get_token),
    part: int = 1,
    current_nit: str = "",
    current_branch: str = ""
):
    """
    One endpoint for all three parts.
    Part 1: regular rounds, ranked with last year's closing score.
    Part 2: Special Rounds, ranked with the Special Round 1 forecast;
            programmes with no seats in special rounds last time are
            removed (a seat that never opened cannot be allotted).
    Part 3: National Spot Round, same idea with the NSR forecast.
    """
    if part not in PART_ROUND:
        raise HTTPException(status_code=400, detail="part must be 1, 2 or 3")

    db = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email}, {"_id": 0, "password": 0}
    )
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    if not student.get("profile_complete"):
        raise HTTPException(
            status_code=400,
            detail="Please complete your profile first"
        )

    round_name = PART_ROUND[part]
    scored     = await get_scored_nits(student, db, round_name)
    removed    = 0
    if round_name:
        all_scored = await get_scored_nits(student, db, None)
        removed    = max(len(all_scored) - len(scored), 0)

    preferences = generate_preference_list(scored, student)

    # Student already holds a seat: keep only options ranked ABOVE it.
    # Anything at or below the current seat can never be an upgrade.
    current_pref_no = None
    dropped_below   = 0
    if current_nit and current_branch:
        for p in preferences:
            if (p["nit_name"].lower() == current_nit.strip().lower()
                    and p["branch"].upper() ==
                    current_branch.strip().upper()):
                current_pref_no = p["preference_no"]
                break
        if current_pref_no:
            kept          = [p for p in preferences
                             if p["preference_no"] < current_pref_no]
            dropped_below = len(preferences) - len(kept)
            preferences   = [
                {**p, "preference_no": i}
                for i, p in enumerate(kept, 1)
            ]

    list_note = " ".join(
        list_warnings(preferences, check_safe=current_pref_no is None)
    ) or None

    titles = {
        1: "Part 1 — Regular Rounds (R1, R2, R3)",
        2: "Part 2 — Special Rounds (SR1, SR2)",
        3: "Part 3 — National Spot Round",
    }
    notes = {
        1: ("Submit before Round 1. The same list is valid for all "
            "three regular rounds. Ordered from the seat you want most "
            "to the one you want least; CCMT allots your highest "
            "eligible preference, so chance does not change the order."),
        2: ("Ordered from the seat you want most to the least. Chances "
            "use the Special Round 1 closing-score forecast. Only "
            "programmes that had seats in special rounds last time "
            "are listed."),
        3: ("Ordered from the seat you want most to the least. Chances "
            "use the National Spot Round forecast. Only programmes that "
            "had seats in this round last time are listed."),
    }
    return {
        "part":            titles[part],
        "part_number":     part,
        "description":     notes[part],
        "forecast_round":  round_name,
        "important_note":  list_note,
        "removed_no_seats": removed,
        "current_found":    current_pref_no is not None,
        "dropped_at_or_below_current": dropped_below,
        "total":           len(preferences),
        "preferences":     preferences,
    }


@router.post("/choice-filing/part2")
async def get_choice_filing_part2(
    token: str = Depends(get_token),
    current_allocation: str = "No seat"
):
    db = get_db()

    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email}, {"_id": 0, "password": 0}
    )
    if not student:
        raise HTTPException(
            status_code=404, detail="Student not found"
        )

    got_seat = (
        current_allocation.strip().lower() not in
        ["no seat", "no", "none", ""]
    )

    if not got_seat:
        scored      = await get_scored_nits(student, db)
        preferences = generate_preference_list(scored, student)
        return {
            "part":               "Part 2 — Special Rounds (SR1, SR2)",
            "current_allocation": None,
            "got_seat":           False,
            "description":        (
                "You did not receive a seat in regular rounds. "
                "Submit this fresh list for Special Rounds."
            ),
            "total":              len(preferences),
            "preferences":        preferences
        }

    scored      = await get_scored_nits(student, db)
    upgrade     = [
        n for n in scored
        if n["nit_name"] not in current_allocation
        or n["branch"] not in current_allocation
    ]
    preferences = generate_preference_list(upgrade, student)

    return {
        "part":               "Part 2 — Special Rounds (SR1, SR2)",
        "current_allocation": current_allocation,
        "got_seat":           True,
        "description":        (
            "You have a current seat. This list focuses on "
            "upgrade options. Your current seat is safe — "
            "FLOAT and SLIDE are risk-free choices."
        ),
        "total":              len(preferences),
        "preferences":        preferences
    }


@router.post("/advisor")
async def advisor(
    token: str = Depends(get_token),
    current_nit: str    = "",
    current_branch: str = "",
    target_nit: str     = "",
    target_branch: str  = "Any",
    round_no: int       = 0
):
    """
    round_no: the round (1-6) in which the student holds the current
    allotment. The target is judged for the NEXT round. round_no=0
    keeps the old behaviour (last year's closing score).
    """
    db = get_db()

    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email}, {"_id": 0, "password": 0}
    )
    if not student:
        raise HTTPException(
            status_code=404, detail="Student not found"
        )

    if not current_nit or not current_branch or not target_nit:
        raise HTTPException(
            status_code=400,
            detail="Please provide current NIT, branch, and target NIT"
        )

    # The frontend sends "Any branch"; treat every spelling the same.
    if (target_branch or "").strip().lower() in ("", "any", "any branch"):
        target_branch = "Any"
    is_any_branch = target_branch == "Any"

    nits = await db["nits"].find(
        {}, {"_id": 0}
    ).to_list(length=100)

    sentiment_docs = await db["nit_sentiment"].find(
        {}, {"_id": 0}
    ).to_list(length=100)
    from app.routes.recommend import build_sentiment_lookup
    sentiment_lookup = build_sentiment_lookup(sentiment_docs)

    current_nit_doc = None
    target_nit_doc  = None

    for nit in nits:
        name_lower = nit.get("name", "").lower()
        code_lower = nit.get("nit_code", "").lower()

        if (name_lower == current_nit.strip().lower() or
                code_lower == current_nit.strip().lower()):
            current_nit_doc = nit

        if (name_lower == target_nit.strip().lower() or
                code_lower == target_nit.strip().lower()):
            target_nit_doc = nit

    if not current_nit_doc:
        raise HTTPException(
            status_code=404,
            detail=f"Current NIT '{current_nit}' not found"
        )
    if not target_nit_doc:
        raise HTTPException(
            status_code=404,
            detail=f"Target NIT '{target_nit}' not found"
        )

    # Sort ranks — always integers 1-31 (lower = better NIT)
    current_nirf_sort = current_nit_doc.get("nirf_rank_sort") or 31
    target_nirf_sort  = target_nit_doc.get("nirf_rank_sort")  or 31

    # Display ranks — may be None for band NITs
    current_nirf = current_nit_doc.get("nirf_rank")
    target_nirf  = target_nit_doc.get("nirf_rank")

    current_nirf_display = (
        f"#{current_nirf}" if current_nirf
        else current_nit_doc.get("nirf_rank_display", "Band 101+")
    )
    target_nirf_display = (
        f"#{target_nirf}" if target_nirf
        else target_nit_doc.get("nirf_rank_display", "Band 101+")
    )

    branch_priorities = student.get("branch_priorities", [])

    def pref_index(branch):
        try:
            return branch_priorities.index(branch.upper())
        except ValueError:
            return 999

    current_pref_idx = pref_index(current_branch)
    target_pref_idx  = (
        pref_index(target_branch) if not is_any_branch else 999
    )

    # Compare the resolved NIT records, so "NIT Silchar" and "NITSLR"
    # count as the same institute
    same_nit    = (current_nit_doc.get("nit_code") ==
                   target_nit_doc.get("nit_code"))
    same_branch = (current_branch.strip().upper() ==
                   target_branch.strip().upper())

    # Compute probability of getting target
    from app.routes.recommend import (
        get_predicted_closing_score,
        probability_from_zscore
    )
    from app.round_forecast import (
        ROUND_ORDER, load_table,
        forecast as round_forecast
    )

    cat_map = {
        "UR": "UR", "GENERAL": "UR",
        "OBC": "OBC", "OBC-NCL": "OBC",
        "SC": "SC", "ST": "ST", "EWS": "EWS"
    }
    cat_key    = cat_map.get(
        (student.get("category") or "UR").upper(), "UR"
    )
    gate_score = student.get("gate_score") or 0

    target_nit_code = target_nit_doc.get("nit_code", "")

    next_round  = ROUND_ORDER[round_no] if 1 <= round_no < 6 else None
    final_round = (round_no == 6)

    forecast_info = None
    predicted, std_dev, years = None, None, 0
    probability = None

    # Cutoff model v2 first (app/cutoff_v2/service.py); the old
    # round_forecast / last-year method only when v2 has nothing.
    from app.routes.recommend import _cutoff_service
    svc = _cutoff_service()
    paper = (student.get("gate_paper") or "CS").upper()
    if not is_any_branch:
        cand = [target_branch.strip().upper()]
    elif next_round:
        cand = [
            p.get("short_name")
            for p in target_nit_doc.get("mtech_programs", [])
            if p.get("short_name")
        ]
    else:                    # old behaviour: "Any" means the current branch
        cand = [current_branch.strip().upper()]

    if svc is not None and not final_round:
        from app.cutoff_v2.service import INELIGIBLE, app_fields
        v2_round = next_round or "Round 1"
        best = None
        for br in cand:
            raw = svc.predict(target_nit_code, br, cat_key, paper, v2_round)
            if raw is None or raw is INELIGIBLE:
                continue
            if next_round and not svc.offered_before(target_nit_code, br, next_round, cat_key):
                continue
            fc = app_fields(raw)
            prob = probability_from_zscore(gate_score, fc["predicted"], fc["sd"])
            if best is None or prob > best[0]:
                best = (prob, br, fc)
        if best:
            probability, used_branch, fc = best
            predicted, std_dev = fc["predicted"], fc["sd"]
            years = (fc["history_count"] or 0) + 1
            if next_round:
                forecast_info = {"round": next_round, "branch": used_branch,
                                 "offered_before": True, **fc}

    if probability is not None:
        pass                 # v2 answered
    elif next_round:
        # Old method, round-aware: judge the target for the NEXT round
        table = await load_table(db)

        best = None
        for br in cand:
            fc = round_forecast(
                table, target_nit_code, br, cat_key, next_round
            )
            if not fc:
                continue
            prob = probability_from_zscore(
                gate_score, fc["predicted"], fc["sd"]
            )
            rank = (fc["offered_before"], prob)
            if best is None or rank > best[0]:
                best = (rank, br, fc, prob)

        if best:
            _, used_branch, fc, probability = best
            predicted, std_dev = fc["predicted"], fc["sd"]
            years = len(table["cells"].get(
                (target_nit_code, used_branch, cat_key), {}
            ))
            forecast_info = {
                "round":  next_round,
                "branch": used_branch,
                **fc,
            }
    else:
        # Old method: last year's closing score
        target_branch_for_calc = (
            current_branch if is_any_branch else target_branch
        )
        predicted, std_dev, years = await get_predicted_closing_score(
            db, target_nit_code, target_branch_for_calc, cat_key
        )
        probability = (
            probability_from_zscore(gate_score, predicted, std_dev)
            if predicted is not None else 50
        )

    if probability is None:
        prob_text = "No cutoff history for this target, so no probability."
    elif next_round:
        prob_text = (
            f"Probability of getting the target in {next_round}: "
            f"{probability}%."
        )
    else:
        prob_text = f"Probability of getting target: {probability}%."

    # Preference list the student filed for the round they hold a seat in
    list_round = PART_ROUND.get(ROUND_PART.get(round_no, 1))
    scored      = await get_scored_nits(student, db, list_round)
    preferences = generate_preference_list(scored, student)

    # Find what preference number matches current allocation
    current_pref_no = None
    target_pref_no  = None
    for p in preferences:
        if (p["nit_name"].lower() == current_nit.strip().lower()
                and p["branch"].upper() == current_branch.strip().upper()):
            current_pref_no = p["preference_no"]
        if (p["nit_name"].lower() == target_nit.strip().lower()
                and (is_any_branch or p["branch"].upper() ==
                     target_branch.strip().upper())):
            # for "Any branch" keep the best (lowest) preference number
            if target_pref_no is None:
                target_pref_no = p["preference_no"]

    # Preferences BETTER than current allocation
    # (lower preference number = higher priority = better)
    better_preferences = []
    if current_pref_no:
        better_preferences = [
            p for p in preferences
            if p["preference_no"] < current_pref_no
        ]

    # ── LAST ROUND ──────────────────────────────────────────
    if final_round:
        return {
            "recommendation":       "FREEZE",
            "risk_level":           "NONE",
            "reason":               (
                "The National Spot Round is the last round, so there "
                "is no later round to float or slide into. FREEZE to "
                "confirm this seat."
            ),
            "current_nirf_display": current_nirf_display,
            "target_nirf_display":  target_nirf_display,
            "probability":          None,
            "current_pref_no":      current_pref_no,
            "target_pref_no":       target_pref_no,
            "better_preferences":   better_preferences,
            "next_round":           None,
            "forecast":             None,
            "all_options":          _all_options_explanation()
        }

    # ── SAME SEAT ───────────────────────────────────────────
    if same_nit and same_branch:
        return {
            "recommendation":       "FREEZE",
            "risk_level":           "NONE",
            "reason":               (
                f"You selected the same seat you currently have "
                f"({current_nit} — {current_branch}). "
                f"FREEZE to confirm this seat permanently."
            ),
            "current_nirf_display": current_nirf_display,
            "target_nirf_display":  target_nirf_display,
            "probability":          100,
            "current_pref_no":      current_pref_no,
            "target_pref_no":       target_pref_no,
            "better_preferences":   better_preferences,
            "next_round":           next_round,
            "forecast":             forecast_info,
            "all_options":          _all_options_explanation()
        }

    # ── SAME NIT ─────────────────────────────────────────────
    if same_nit:
        if target_pref_idx < current_pref_idx:
            recommendation = "SLIDE"
            risk_level     = "NONE"
            reason = (
                f"You want a better branch at {current_nit}. "
                f"SLIDE is completely safe — if {target_branch} "
                f"cutoff is too high you automatically keep "
                f"{current_branch}. "
                f"{prob_text}"
            )
        else:
            recommendation = "FREEZE"
            risk_level     = "NONE"
            reason = (
                f"Your current branch ({current_branch}) is already "
                f"equal or higher priority than {target_branch} at "
                f"{current_nit}. FREEZE to confirm your current seat."
            )
        return {
            "recommendation":       recommendation,
            "risk_level":           risk_level,
            "reason":               reason,
            "probability":          probability,
            "current_nit":          current_nit,
            "current_branch":       current_branch,
            "current_nirf_display": current_nirf_display,
            "current_nirf_sort":    current_nirf_sort,
            "target_nit":           target_nit,
            "target_branch":        target_branch,
            "target_nirf_display":  target_nirf_display,
            "target_nirf_sort":     target_nirf_sort,
            "predicted_closing":    predicted,
            "years_of_data":        years,
            "current_pref_no":      current_pref_no,
            "target_pref_no":       target_pref_no,
            "better_preferences":   better_preferences,
            "next_round":           next_round,
            "forecast":             forecast_info,
            "all_options":          _all_options_explanation()
        }

    # ── DIFFERENT NIT ─────────────────────────────────────────
    # FIX: target NIT must be strictly better ranked (lower sort
    # number) to recommend FLOAT. Branch preference alone is NOT
    # enough to justify moving to a worse-ranked NIT.
    target_is_strictly_better_nit = (
        target_nirf_sort < current_nirf_sort
    )

    # Target preference number must be lower (higher priority)
    # than current in the generated list
    target_is_better_in_list = (
        target_pref_no is not None and
        current_pref_no is not None and
        target_pref_no < current_pref_no
    )

    if target_is_strictly_better_nit or target_is_better_in_list:
        recommendation = "FLOAT"
        risk_level     = "NONE"
        reason = (
            f"Your target ({target_nit} — {target_branch}, "
            f"NIRF {target_nirf_display}) is ranked higher than "
            f"your current seat ({current_nit} — {current_branch}, "
            f"NIRF {current_nirf_display}). "
            f"FLOAT is completely safe — if you don't get "
            f"{target_nit} you automatically keep "
            f"{current_nit} — {current_branch}. "
            f"{prob_text}"
        )
    else:
        recommendation = "FREEZE"
        risk_level     = "NONE"
        reason = (
            f"Your current seat ({current_nit} — {current_branch}, "
            f"NIRF {current_nirf_display}) is already better than "
            f"your target ({target_nit} — {target_branch}, "
            f"NIRF {target_nirf_display}). "
            f"There is no benefit to floating toward a lower-ranked "
            f"NIT. FREEZE to confirm your current seat permanently."
        )

    return {
        "recommendation":       recommendation,
        "risk_level":           risk_level,
        "reason":               reason,
        "probability":          probability,
        "current_nit":          current_nit,
        "current_branch":       current_branch,
        "current_nirf_display": current_nirf_display,
        "current_nirf_sort":    current_nirf_sort,
        "target_nit":           target_nit,
        "target_branch":        target_branch,
        "target_nirf_display":  target_nirf_display,
        "target_nirf_sort":     target_nirf_sort,
        "predicted_closing":    predicted,
        "years_of_data":        years,
        "current_pref_no":      current_pref_no,
        "target_pref_no":       target_pref_no,
        "better_preferences":   better_preferences,
        "next_round":           next_round,
        "forecast":             forecast_info,
        "all_options":          _all_options_explanation()
    }


def _all_options_explanation():
    return {
        "FREEZE": {
            "title":      "FREEZE — Confirm Current Seat",
            "definition": (
                "You are satisfied with your current allotment. "
                "Not considered for better choices in subsequent "
                "rounds. Current allotment permanently confirmed."
            ),
            "use_when":   "You are fully happy with your current seat.",
            "risk":       "NONE — your seat is confirmed.",
            "safe":       True
        },
        "FLOAT": {
            "title":      "FLOAT — Try for Better NIT or Branch",
            "definition": (
                "Considered for ALL better-preferred choices across "
                "ANY institute in the next round. If better allotted, "
                "current seat is forfeited. If nothing better is "
                "allotted, you RETAIN your current seat."
            ),
            "use_when":   (
                "You want to try for a better NIT or branch anywhere. "
                "Completely safe — cannot get worse."
            ),
            "risk":       "NONE — you keep current seat if nothing better.",
            "safe":       True
        },
        "SLIDE": {
            "title":      "SLIDE — Try for Better Branch at Same NIT",
            "definition": (
                "Considered for better-preferred choices ONLY within "
                "the SAME institute. If nothing better within same NIT "
                "you RETAIN your current seat."
            ),
            "use_when":   (
                "You want a better branch at the same NIT. "
                "Completely safe — cannot get worse."
            ),
            "risk":       "NONE — you keep current branch if nothing better.",
            "safe":       True
        }
    }