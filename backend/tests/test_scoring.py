"""Factor 1 pieces, closing reference, recommend endpoint, missing-data fallbacks."""
import asyncio
import math

import pytest

import app.routes.recommend as rec
from app.routes.recommend import (
    build_sentiment_lookup, equivalent_score, get_closing_reference,
    probability_from_zscore, score_nit_programme,
)

run = asyncio.run
API = "/api/v1"


# ---------- synthetic GATE tables (no data file needed) ----------
def _table(scale):
    xs = list(range(0, 1001, 100))
    counts = {str(x): 100000 * math.exp(-x / scale) for x in xs}
    xs_sorted = sorted(int(x) for x in counts)
    return (xs_sorted, [math.log1p(counts[str(x)]) for x in xs_sorted], 100000)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(rec, "_GATE_KNOTS", {2025: _table(150), 2026: _table(130)})
    monkeypatch.setitem(rec._LATEST, "v", None)
    monkeypatch.setitem(rec._LATEST, "t", 0.0)


def cutoff(year, rnd, score, code="NITS", br="CSE", cat="UR"):
    return {"year": year, "round": rnd, "institute_code": code,
            "branch_code": br, "category": cat, "min_score": score}


NIT = {"nit_code": "NITS", "name": "NIT Silchar", "nirf_rank_sort": 40,
       "region": "North East", "mtech_programs": [
           {"program_id": "p1", "short_name": "CSE", "gate_papers": ["CS"]}]}
STUDENT = {"gate_score": 600, "category": "UR", "gate_paper": "CS",
           "profile_complete": True}


# ---------- probability bands ----------
@pytest.mark.parametrize("gate,expected", [
    (700, 95), (650, 85), (625, 70), (600, 55), (575, 40),
    (550, 25), (525, 12), (400, 5)])
def test_probability_bands(gate, expected):
    assert probability_from_zscore(gate, 600, 50) == expected


def test_probability_never_outside_5_95():
    for g in range(0, 1001, 50):
        assert 5 <= probability_from_zscore(g, 500, 30) <= 95


# ---------- equivalent score ----------
def test_equivalent_score_monotone_and_missing_year():
    a = equivalent_score(500, 2025)
    b = equivalent_score(600, 2025)
    assert a is not None and b is not None and b > a
    assert equivalent_score(500, 2026) is None   # no 2027 table
    assert equivalent_score(500, 2019) is None


def test_equivalent_score_without_gate_file(monkeypatch):
    monkeypatch.setattr(rec, "_GATE_KNOTS", {})
    assert equivalent_score(500, 2025) is None


# ---------- sentiment lookup ----------
def test_sentiment_lookup_skips_bad_docs():
    docs = [{"nit_code": "A", "overall_score": 7.5},
            {"nit_code": "B"},                          # no score
            {"overall_score": 8},                       # no code
            {"nit_code": "C", "overall_score": "9"},    # not a number
            {"nit_code": "D", "overall_score": 42},     # out of range
            {"nit_code": "E", "overall_score": True},   # bool
            {"nit_code": "F", "overall_score": 0}]
    assert build_sentiment_lookup(docs) == {"A": 7.5, "F": 0.0}
    assert build_sentiment_lookup(None) == {}


# ---------- closing reference ----------
def test_reference_uses_round1_minimum_over_groups(fake_db):
    fake_db["ccmt_cutoffs"].docs += [
        cutoff(2025, "Round 1", 520), cutoff(2025, "Round 1", 500),
        cutoff(2025, "Round 2", 430), cutoff(2024, "Round 1", 480)]
    ref = run(get_closing_reference(fake_db, "NITS", "CSE", "UR"))
    assert ref["raw_score"] == 500 and ref["year"] == 2025
    assert ref["years"] == 2 and ref["std_dev"] >= 8.0


def test_reference_moves_to_new_scale_for_latest_year(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", 500)]
    ref = run(get_closing_reference(fake_db, "NITS", "CSE", "UR"))
    assert ref["raw_score"] == 500
    assert ref["score"] == round(equivalent_score(500, 2025), 1)
    assert ref["std_dev"] == rec.SPARSE_CELL_SPREAD   # only one year


def test_reference_two_years_uses_equivalent_score_spread(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2024, "Round 1", 480),
                                     cutoff(2025, "Round 1", 500)]
    ref = run(get_closing_reference(fake_db, "NITS", "CSE", "UR"))
    assert ref["std_dev"] == rec.EQUIVALENT_SCORE_SPREAD


def test_reference_without_round1_uses_any_round(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 2", 450)]
    ref = run(get_closing_reference(fake_db, "NITS", "CSE", "UR"))
    assert ref["raw_score"] == 450


def test_reference_no_data_is_none(fake_db):
    assert run(get_closing_reference(fake_db, "NITS", "CSE", "UR")) is None


def test_reference_ignores_rows_without_score(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", None)]
    assert run(get_closing_reference(fake_db, "NITS", "CSE", "UR")) is None


# ---------- score_nit_programme ----------
def test_score_has_all_five_factors(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", 500)]
    r = run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], STUDENT))
    b = r["score_breakdown"]
    assert {"probability_factor", "nirf_factor", "sentiment_factor",
            "location_factor", "branch_factor"} <= set(b)
    assert r["sentiment_score"] == 6.0           # neutral fallback
    assert b["sentiment_factor"] == 9.0
    assert 5 <= r["admission_probability"] <= 95
    assert r["bucket"] in ("Safe", "Target", "Ambitious")


def test_score_no_cutoff_data_returns_none(fake_db):
    assert run(score_nit_programme(
        fake_db, NIT, NIT["mtech_programs"][0], STUDENT)) is None


def test_score_wrong_gate_paper_returns_none(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", 500)]
    s = {**STUDENT, "gate_paper": "DA"}
    assert run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], s)) is None


def test_score_tolerates_none_fields(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", 500)]
    s = {"gate_score": None, "category": None, "gate_paper": None}
    r = run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], s))
    assert r is not None and r["admission_probability"] == 5


def test_score_uses_sentiment_when_present(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", 500)]
    r = run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0],
                                STUDENT, {"NITS": 8.0}))
    assert r["sentiment_score"] == 8.0
    assert r["score_breakdown"]["sentiment_factor"] == 12.0


def test_strict_filter_drops_other_branches(fake_db):
    fake_db["ccmt_cutoffs"].docs += [cutoff(2025, "Round 1", 500)]
    s = {**STUDENT, "strict_filter": True, "branch_priorities": ["AI"]}
    assert run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], s)) is None


# ---------- endpoints with missing data ----------
def _login(client, fake_db, **student):
    from app.auth import create_access_token
    doc = {"email": "a@b.com", "full_name": "A", **STUDENT, **student}
    fake_db["students"].docs.append(doc)
    return {"Authorization": "Bearer " + create_access_token({"sub": "a@b.com"})}


def test_recommend_with_empty_database(client, fake_db):
    h = _login(client, fake_db)
    r = client.get(f"{API}/recommend", headers=h)
    assert r.status_code == 200
    assert r.json()["total_eligible"] == 0 and r.json()["ranked"] == []


def test_recommend_profile_incomplete_is_400(client, fake_db):
    h = _login(client, fake_db, profile_complete=False)
    assert client.get(f"{API}/recommend", headers=h).status_code == 400


def test_recommend_survives_bad_sentiment_doc(client, fake_db):
    h = _login(client, fake_db)
    fake_db["nits"].docs.append(NIT)
    fake_db["ccmt_cutoffs"].docs.append(cutoff(2025, "Round 1", 500))
    fake_db["nit_sentiment"].docs.append({"nit_code": "NITS"})  # no score
    r = client.get(f"{API}/recommend", headers=h)
    assert r.status_code == 200
    assert r.json()["ranked"][0]["sentiment_score"] == 6.0


def test_part1_with_empty_database(client, fake_db):
    h = _login(client, fake_db)
    r = client.get(f"{API}/choice-filing/part1", headers=h)
    assert r.status_code == 200 and r.json()["total"] == 0


@pytest.mark.parametrize("part", [2, 3])
def test_round_lists_with_empty_database(client, fake_db, part):
    h = _login(client, fake_db)
    r = client.get(f"{API}/choice-filing/round-list?part={part}", headers=h)
    assert r.status_code == 200 and r.json()["total"] == 0


def test_database_not_connected_is_503(client, monkeypatch):
    import app.database as database
    monkeypatch.setattr(database, "db", None)
    r = client.get(f"{API}/nits")
    assert r.status_code == 503
    assert isinstance(r.json()["detail"], str)


def test_mongo_error_is_503(client, fake_db):
    from pymongo.errors import ServerSelectionTimeoutError

    class Broken:
        def find(self, *a, **k):
            raise ServerSelectionTimeoutError("no server")

    fake_db["nits"] = Broken()
    r = client.get(f"{API}/nits")
    assert r.status_code == 503
    assert "unavailable" in r.json()["detail"].lower()


# ---------- home state bonus moves the choice list ----------
def _item(code, nirf, home=0, sent=9.0, branch=10.0):
    return {"nit_code": code, "nit_name": code, "branch": "CSE",
            "nirf_rank_sort": 5,
            "score_breakdown": {"nirf_factor": nirf, "sentiment_factor": sent,
                                "branch_factor": branch, "home_bonus": home}}


def test_home_bonus_lifts_home_nit_in_list():
    from app.routes.recommend import quality_key
    better = _item("BETTER", nirf=17)
    home = _item("HOME", nirf=14, home=5)
    far_home = _item("WEAK", nirf=5, home=5)
    order = [n["nit_code"] for n in sorted([far_home, better, home],
                                           key=quality_key)]
    # 14 + 5 = 19 beats 17, so the home NIT (3 NIRF points behind) moves up
    assert order == ["HOME", "BETTER", "WEAK"]
    # a much weaker home NIT does not jump above a much better NIT
    assert sorted([better, far_home], key=quality_key)[0]["nit_code"] == "BETTER"


def test_home_bonus_does_not_change_probability(fake_db):
    fake_db["ccmt_cutoffs"].docs.append(cutoff(2025, "Round 1", 500))
    plain = run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], STUDENT))
    home = run(score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0],
                                   {**STUDENT, "home_state_nit": "NIT Silchar"}))
    assert home["score_breakdown"]["home_bonus"] == 5
    assert home["admission_probability"] == plain["admission_probability"]
    assert home["bucket"] == plain["bucket"]
