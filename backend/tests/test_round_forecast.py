"""Round forecast: empty data, unknown cells, LIVE and HISTORY modes."""
import app.routes.recommend as rec
from app.round_forecast import build_table, forecast, ROUND_ORDER


def row(y, rnd, score, code="NITS", br="CSE", cat="UR"):
    return {"year": y, "round": rnd, "institute_code": code,
            "branch_code": br, "category": cat, "min_score": score}


def test_empty_table_gives_none():
    t = build_table([])
    assert t["latest_year"] is None
    assert forecast(t, "NITS", "CSE", "UR", "Round 2") is None


def test_unknown_programme_or_round_gives_none():
    t = build_table([row(2025, "Round 1", 500)])
    assert forecast(t, "NITX", "CSE", "UR", "Round 2") is None
    assert forecast(t, "NITS", "CSE", "UR", "Round 9") is None


def test_rows_without_score_or_round_are_ignored():
    t = build_table([row(2025, "Round 1", None), row(2025, "Round 1", 0),
                     row(2025, "Bogus", 400)])
    assert not t["cells"] and t["latest_year"] is None


def test_history_mode_uses_last_years_same_round(monkeypatch):
    monkeypatch.setattr(rec, "_GATE_KNOTS", {})        # no scale move
    t = build_table([row(2025, "Round 1", 500), row(2025, "Round 2", 470),
                     row(2026, "Round 1", 510)])
    fc = forecast(t, "NITS", "CSE", "UR", "Round 2")
    assert fc is not None
    # round 2 of 2026 not held: live mode from 2026 R1 needs a learned ratio
    # (needs >= 30 pairs), so it falls back to last year's Round 2
    assert fc["method"] == "history" and fc["predicted"] == 470.0
    assert fc["basis_year"] == 2025 and fc["offered_before"] is True
    assert fc["low"] < fc["predicted"] < fc["high"]


def test_live_mode_uses_latest_finished_round(monkeypatch):
    monkeypatch.setattr(rec, "_GATE_KNOTS", {})
    docs = []
    for i in range(40):                                  # 40 programmes
        br = f"B{i}"
        docs += [row(2025, "Round 1", 500 + i, br=br),
                 row(2025, "Round 2", 475 + i, br=br),
                 row(2026, "Round 1", 510 + i, br=br)]
    t = build_table(docs)
    fc = forecast(t, "NITS", "B0", "UR", "Round 2")
    assert fc["method"] == "live" and fc["basis_round"] == "Round 1"
    assert 470 < fc["predicted"] < 500


def test_round_without_seats_before_is_not_offered(monkeypatch):
    monkeypatch.setattr(rec, "_GATE_KNOTS", {})
    t = build_table([row(2025, "Round 1", 500), row(2026, "Round 1", 510)])
    fc = forecast(t, "NITS", "CSE", "UR", "Special Round 1")
    assert fc is None or fc["offered_before"] is False


def test_every_round_name_is_known():
    assert ROUND_ORDER[0] == "Round 1" and len(ROUND_ORDER) == 6
