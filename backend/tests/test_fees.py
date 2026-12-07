"""Fee data: shape of every record, derived totals, annual cost in recommend."""
import asyncio

import pytest

import app.update_fees_hostel as fees
from app.routes.recommend import score_nit_programme
import app.routes.recommend as rec
import math

run = asyncio.run


def test_every_entry_has_four_semesters():
    for code, d in fees.NIT_FEE_DATA.items():
        assert len(d["acad_gen"]) == 4, code
        assert len(d["acad_sc_st"]) == 4, code
        assert d["hostel"] is None or len(d["hostel"]) == 4, code
        assert d["src"][0] in ("O", "A"), code


def test_sc_st_never_pays_more_than_general():
    for code, d in fees.NIT_FEE_DATA.items():
        for g, s in zip(d["acad_gen"], d["acad_sc_st"]):
            assert 0 <= s <= g, code


def test_all_31_nits_have_fee_data():
    assert len(fees.NIT_FEE_DATA) == 31
    assert {"NITP", "NITAP"} <= set(fees.NIT_FEE_DATA)


def test_patna_and_andhra_totals():
    p = fees.build_fee_structure(fees.NIT_FEE_DATA["NITP"])
    assert p["annual_approx_general_obc_ews"] == 176500
    assert p["annual_approx_sc_st"] == 51500
    a = fees.build_fee_structure(fees.NIT_FEE_DATA["NITAP"])
    assert a["annual_approx_general_obc_ews"] == 91500
    assert a["hostel_year1"] == 22000 and a["mess_year1"] == 39200


def test_build_fee_structure_totals():
    d = {"acad_gen": [100, 50, 80, 50], "acad_sc_st": [40, 10, 20, 10],
         "hostel": [10, 8, 10, 8], "mess_per_sem": 20, "deposits": 5,
         "src": ("O", "O", "A"), "estimated": False, "note": "n"}
    fs = fees.build_fee_structure(d)
    assert fs["annual_approx_general_obc_ews"] == 150
    assert fs["annual_approx_sc_st"] == 50
    assert fs["year2_general_obc_ews"] == 130
    assert fs["hostel_year1"] == 18 and fs["hostel_per_semester"] == 9
    assert fs["mess_year1"] == 40 and fs["refundable_deposits"] == 5
    assert fs["data_quality"] == "mixed"


def test_mess_can_differ_in_semester_one():
    d = {"acad_gen": [1, 1, 1, 1], "acad_sc_st": [0, 0, 0, 0],
         "hostel": [5, 5, 5, 5], "mess_per_sem": [25, 20, 20, 20],
         "deposits": 0, "src": ("O", "O", "O"), "estimated": False, "note": ""}
    fs = fees.build_fee_structure(d)
    assert fs["mess_year1"] == 45 and fs["mess_per_semester"] == 22


def test_checked_nits_match_their_notices():
    c = fees.build_fee_structure(fees.NIT_FEE_DATA["NITC"])
    assert c["annual_approx_general_obc_ews"] == 138500
    assert c["hostel_year1"] == 60500 and c["mess_year1"] == 45000
    s = fees.build_fee_structure(fees.NIT_FEE_DATA["NITSR"])
    assert s["hostel_year1"] == 18000 and s["mess_year1"] == 41000
    m = fees.build_fee_structure(fees.NIT_FEE_DATA["MANIT"])
    assert m["hostel_year1"] == 21000 and m["mess_year1"] == 32500


def test_missing_hostel_is_flagged_not_zero_cost_hidden():
    d = {"acad_gen": [1, 1, 1, 1], "acad_sc_st": [0, 0, 0, 0], "hostel": None,
         "mess_per_sem": None, "deposits": None, "src": ("A", None, None),
         "estimated": True, "note": ""}
    fs = fees.build_fee_structure(d)
    assert fs["hostel_known"] is False and fs["mess_known"] is False
    assert fs["data_quality"] == "unofficial" and fs["estimated"] is True


# ---------- annual_cost in the recommendation ----------
@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    xs = list(range(0, 1001, 100))
    knots = (xs, [math.log1p(100000 * math.exp(-x / 150)) for x in xs], 100000)
    monkeypatch.setattr(rec, "_GATE_KNOTS", {2025: knots, 2026: knots})
    monkeypatch.setitem(rec._LATEST, "v", None)
    monkeypatch.setitem(rec._LATEST, "t", 0.0)


def _nit(fee):
    return {"nit_code": "NITS", "name": "NIT Silchar", "nirf_rank_sort": 40,
            "region": "North East", "fee_structure": fee,
            "mtech_programs": [{"program_id": "p1", "short_name": "CSE",
                                "gate_papers": ["CS"]}]}


def _score(fake_db, nit, **student):
    for cat in ("UR", "SC"):
        fake_db["ccmt_cutoffs"].docs += [{
            "year": 2025, "round": "Round 1", "institute_code": "NITS",
            "branch_code": "CSE", "category": cat, "min_score": 500}]
    s = {"gate_score": 600, "category": "UR", "gate_paper": "CS",
         "profile_complete": True, **student}
    return run(score_nit_programme(fake_db, nit, nit["mtech_programs"][0], s))


FEE = {"annual_approx_general_obc_ews": 100000, "annual_approx_sc_st": 30000,
       "hostel_year1": 20000, "mess_year1": 40000, "hostel_per_semester": 10000}


def test_annual_cost_includes_hostel_and_mess(fake_db):
    r = _score(fake_db, _nit(FEE), fee_budget=150000)
    assert r["annual_cost"] == 160000
    assert r["within_budget"] is False and r["budget_gap"] == 10000


def test_annual_cost_without_hostel(fake_db):
    r = _score(fake_db, _nit(FEE), hostel_needed=False, fee_budget=150000)
    assert r["annual_cost"] == 100000 and r["within_budget"] is True


def test_annual_cost_sc_uses_waived_fee(fake_db):
    r = _score(fake_db, _nit(FEE), category="SC", hostel_needed=False)
    assert r["annual_cost"] == 30000


def test_annual_cost_old_record_without_new_fields(fake_db):
    old = {"annual_approx_general_obc_ews": 100000, "hostel_per_semester": 8000}
    r = _score(fake_db, _nit(old))
    assert r["annual_cost"] == 116000


def test_no_fee_data_gives_no_cost(fake_db):
    r = _score(fake_db, _nit(None), fee_budget=1)
    assert r["annual_cost"] is None and r["within_budget"] is None
