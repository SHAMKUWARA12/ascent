"""Tests for the cutoff v2 pipeline: normalisation, point-in-time features,
prediction modes and fallbacks. Uses small synthetic records and the real
GATE statistics file; needs no database and no trained model."""
import math

import pytest

pd = pytest.importorskip("pandas")     # data-science deps: requirements-scripts.txt

from app.build_cutoff_dataset_v2 import norm_group, norm_prog, paper_code
from app.cutoff_v2 import features as fe
from app.cutoff_v2 import gate_scale as gs
from app.cutoff_v2.predictor import CutoffPredictor


# ---------- dataset normalisation ----------
def test_norm_prog_and_group():
    assert norm_prog("Computer Science & Engineering") == "computer science and engineering"
    assert norm_prog("M.Tech in Artificial Intelligence and Machine Learning") == \
        "artificial intelligence and machine learning"
    assert norm_prog("Mathematics & Computing (MC)") == "mathematics and computing"
    assert norm_group("Group 2") == "G2" and norm_group("G1") == "G1"
    assert norm_group("All") is None
    assert paper_code("Data Science and Artificial Intelligence-(DA)") == "DA"


# ---------- GATE scale ----------
def test_move_same_year_is_identity_and_missing_table_is_none():
    assert gs.move(500, 2025, 2025) == 500
    assert gs.move(500, 2021, 2022) is None          # no 2021 table
    assert gs.move(500, 2026, 2027) is None          # 2027 not published
    assert gs.move(None, 2025, 2026) is None


def test_move_keeps_order():
    a, b = gs.move(450, 2025, 2026), gs.move(550, 2025, 2026)
    assert a is not None and b is not None and a < b


# ---------- synthetic records ----------
def rec(year, rn, score, cat="UR", inst="NITX", prog="computer science and engineering",
        group="G1"):
    return dict(record_id=f"{year}-{rn}-{cat}-{inst}", year=year, round=fe.ROUNDS[rn - 1],
                round_no=rn, institute_code=inst, programme_std=prog, programme_code="XG",
                branch_family="CSE", group=group, category=cat, paper_pool="CS_DA",
                eligibility_status="official", opening_score=score + 40,
                closing_score=score)


def records(rows):
    return pd.DataFrame(rows)


def test_features_use_only_past_years_for_history():
    d = records([rec(2024, 1, 500), rec(2025, 1, 520), rec(2026, 1, 999)])
    d["cell"] = list(zip(*[d[c] for c in fe.CELL]))
    h = fe.History(d)
    r = d[d["year"] == 2026].iloc[0]
    f = fe.row_features(h, r, 2026)
    assert f["prev_same_round"] == 520 and f["anchor_source"] == "same_round_l1"
    assert f["es_anchor"] == pytest.approx(gs.move(520, 2025, 2026))
    assert 999 not in (f["prev_same_round"], f["anchor_raw"], f["es_anchor"])
    assert math.isnan(f["live_rule"])                 # Round 1 never gets live data


def test_live_uses_only_earlier_rounds_of_same_year():
    rows = []
    for y in (2023, 2024, 2025):                     # enough pairs for a pooled ratio
        for i in range(40):
            rows += [rec(y, 1, 500 + i, inst=f"N{i}"), rec(y, 2, 480 + i, inst=f"N{i}")]
    rows += [rec(2026, 1, 600, inst="N0"), rec(2026, 2, 123, inst="N0")]
    d = records(rows)
    d["cell"] = list(zip(*[d[c] for c in fe.CELL]))
    h = fe.History(d)
    r = d[(d["year"] == 2026) & (d["round_no"] == 2)].iloc[0]
    f = fe.row_features(h, r, 2026)
    assert f["live_prev_round_no"] == 1 and f["live_prev_score"] == 600
    assert 550 < f["live_rule"] < 600                 # 600 x ratio below 1, never the 123


# ---------- predictor modes and fallbacks ----------
def test_history_prediction_is_equivalent_score():
    cp = CutoffPredictor(records([rec(2024, 1, 500), rec(2025, 1, 520)]))
    out = cp.predict("NITX", "computer science and engineering", "G1", "UR", 1, 2026)
    assert out["mode"] == "HISTORY" and out["method"] == "equivalent_score"
    assert out["predicted"] == pytest.approx(round(gs.move(520, 2025, 2026), 1))


def test_pending_gate_table_keeps_raw_anchor():
    cp = CutoffPredictor(records([rec(2025, 1, 500), rec(2026, 1, 520)]))
    out = cp.predict("NITX", "computer science and engineering", "G1", "UR", 1, 2027)
    assert out["method"] == "gate_scale_pending" and out["predicted"] == 520


def test_older_year_anchor_is_flagged():
    cp = CutoffPredictor(records([rec(2024, 3, 400), rec(2025, 1, 500)]))
    out = cp.predict("NITX", "computer science and engineering", "G1", "UR", 3, 2026)
    assert out["anchor_source"] == "same_round_older" and out["anchor_year"] == 2024


def test_sibling_category_fallback_and_unknown_programme():
    rows = []
    for y in (2024, 2025):
        for i in range(5):
            rows += [rec(y, 1, 500 + i, inst=f"N{i}"), rec(y, 1, 450 + i, "OBC", inst=f"N{i}")]
    rows += [rec(2025, 1, 520, inst="NEW")]           # NEW has UR only
    cp = CutoffPredictor(records(rows))
    out = cp.predict("NEW", "computer science and engineering", "G1", "OBC", 1, 2026)
    assert out["anchor_source"] == "sibling_category"
    assert out["predicted"] < gs.move(520, 2025, 2026)
    assert cp.predict("NEW", "no such programme", "G1", "UR", 1, 2026) is None


def test_groups_are_never_merged():
    cp = CutoffPredictor(records([rec(2025, 1, 500, group="G1"), rec(2025, 1, 300, group="G2")]))
    g1 = cp.predict("NITX", "computer science and engineering", "G1", "UR", 1, 2026)
    g2 = cp.predict("NITX", "computer science and engineering", "G2", "UR", 1, 2026)
    assert g1["predicted"] > g2["predicted"]


def test_interval_and_sd_from_meta():
    meta = {"history": {"abs_residual_quantiles": {"all": {"80": 25.6, "90": 35.0}}}}
    cp = CutoffPredictor(records([rec(2025, 1, 500)]), meta=meta)
    out = cp.predict("NITX", "computer science and engineering", "G1", "UR", 1, 2026)
    assert out["low80"] < out["predicted"] < out["high80"]
    assert out["low90"] < out["low80"] and out["sd"] == pytest.approx(20.0, abs=0.1)
