"""Cutoff v2 inside the app: service mapping, Factor 1, round lists, advisor,
fallback to the old method, and an end-to-end /recommend call on the real
v2 files (skipped when they or the ML packages are absent)."""
import asyncio
import os

import pytest

pd = pytest.importorskip("pandas")

import app.routes.recommend as rec
from app.cutoff_v2 import gate_scale as gs
from app.cutoff_v2 import service as svc_mod
from app.cutoff_v2.predictor import CutoffPredictor
from app.cutoff_v2.service import INELIGIBLE, CutoffService, app_fields

run = asyncio.run
API = "/api/v1"
CSE = "computer science and engineering"


def rec_row(year, rn, score, cat="UR", inst="NITX", prog=CSE, raw="Computer Science & Engineering",
            group="G1"):
    from app.cutoff_v2.features import ROUNDS
    return dict(record_id=f"{year}-{rn}-{cat}-{inst}-{group}-{prog}", year=year,
                round=ROUNDS[rn - 1], round_no=rn, institute_code=inst, programme_std=prog,
                programme_raw=raw, programme_code="XG", branch_family="CSE", group=group,
                category=cat, paper_pool="CS_DA", eligibility_status="official",
                opening_score=score + 40, closing_score=score)


def elig(inst, prog, group, cs, da, year=2026):
    return {"year": str(year), "institute_code": inst, "standard_programme_name": prog,
            "group": group, "accepts_cs": "1" if cs else "0", "accepts_da": "1" if da else "0"}


def service(rows, eligibility):
    return CutoffService(CutoffPredictor(pd.DataFrame(rows)), eligibility)


# ---------- service ----------
def test_service_picks_lowest_eligible_group_and_respects_paper():
    s = service([rec_row(2025, 1, 500, group="G1"), rec_row(2025, 1, 420, group="G2")],
                [elig("NITX", CSE, "G1", True, True), elig("NITX", CSE, "G2", False, False)])
    out = s.predict("NITX", "CSE", "UR", "CS", "Round 1")
    assert out["group"] == "G1"                      # G2 accepts no CS -> never used
    assert out["predicted"] == pytest.approx(round(gs.move(500, 2025, 2026), 1))
    s2 = service([rec_row(2025, 1, 500)], [elig("NITX", CSE, "G1", True, False)])
    assert s2.predict("NITX", "CSE", "UR", "DA", "Round 1") is INELIGIBLE
    assert s2.predict("NITX", "AI", "UR", "CS", "Round 1") is None      # unknown programme


def test_service_target_year():
    s = service([rec_row(2025, 1, 500), rec_row(2026, 1, 520), rec_row(2025, 2, 480)],
                [elig("NITX", CSE, "G1", True, True)])
    assert s.latest == 2026
    assert s.target_year(1) == 2027                  # Round 1 2026 published -> next year
    assert s.target_year(2) == 2026                  # Round 2 2026 not yet -> this year


def test_app_fields_keeps_round_forecast_shape():
    s = service([rec_row(2024, 1, 480), rec_row(2025, 1, 500)], [elig("NITX", CSE, "G1", True, True)])
    f = app_fields(s.predict("NITX", "CSE", "UR", "CS", "Round 1"))
    assert f["method"] == "history" and f["model"] == "cutoff_v2"
    for k in ("predicted", "sd", "low", "high", "basis_year", "basis_round"):
        assert k in f


def test_get_service_switch_and_missing_files(monkeypatch):
    svc_mod.reset()
    monkeypatch.setenv("ASCENT_CUTOFF_V2", "0")
    assert svc_mod.get_service() is None
    monkeypatch.setenv("ASCENT_CUTOFF_V2", "1")
    monkeypatch.setattr(svc_mod, "RECORDS", "/no/such/file.csv")
    assert svc_mod.get_service() is None              # no crash, old method used
    svc_mod.reset()


# ---------- Factor 1 through score_nit_programme ----------
NIT = {"nit_code": "NITX", "name": "NIT X", "nirf_rank_sort": 10, "region": "North",
       "mtech_programs": [{"program_id": "p1", "short_name": "CSE", "gate_papers": ["CS", "DA"]}]}
STUDENT = {"gate_score": 600, "category": "UR", "gate_paper": "CS", "profile_complete": True}


def test_factor1_uses_v2(fake_db, monkeypatch):
    s = service([rec_row(2024, 1, 480), rec_row(2025, 1, 500)], [elig("NITX", CSE, "G1", True, True)])
    monkeypatch.setattr(rec, "_cutoff_service", lambda: s)
    r = run(rec.score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], STUDENT))
    fc = app_fields(s.predict("NITX", "CSE", "UR", "CS", "Round 1"))
    assert r["cutoff_model"] == "v2" and r["forecast_year"] == 2026
    assert r["forecast_low"] < r["predicted_closing_score"] < r["forecast_high"]
    assert r["predicted_closing_score"] == fc["predicted"]
    assert r["score_volatility"] == fc["sd"]
    assert r["admission_probability"] == rec.probability_from_zscore(600, fc["predicted"], fc["sd"])
    assert r["score_breakdown"]["probability_factor"] == round(r["admission_probability"] / 100 * 40, 1)


def test_factor1_ineligible_paper_drops_programme(fake_db, monkeypatch):
    s = service([rec_row(2025, 1, 500)], [elig("NITX", CSE, "G1", True, False)])
    monkeypatch.setattr(rec, "_cutoff_service", lambda: s)
    da = dict(STUDENT, gate_paper="DA")
    assert run(rec.score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], da)) is None


def test_factor1_falls_back_to_old_method(fake_db, monkeypatch):
    monkeypatch.setattr(rec, "_cutoff_service", lambda: None)
    fake_db["ccmt_cutoffs"].docs += [{"year": 2025, "round": "Round 1", "institute_code": "NITX",
                                      "branch_code": "CSE", "category": "UR", "min_score": 500}]
    r = run(rec.score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], STUDENT))
    assert r["cutoff_model"] == "legacy" and r["reference_closing_score"] == 500


def test_round_list_uses_v2_live(fake_db, monkeypatch):
    rows = []
    for y in (2023, 2024, 2025):                        # pooled SR1/R1 ratio needs 30+ pairs
        for i in range(35):
            rows += [rec_row(y, 1, 500 + i, inst=f"N{i}"), rec_row(y, 4, 450 + i, inst=f"N{i}")]
    rows += [rec_row(y, r, 500 - 10 * r) for y in (2024, 2025) for r in (1, 4)]
    rows += [rec_row(2026, 1, 520)]                     # 2026 Round 1 out, SR1 not yet
    el = [elig("NITX", CSE, "G1", True, True)] + [elig(f"N{i}", CSE, "G1", True, True) for i in range(35)]
    s = service(rows, el)
    monkeypatch.setattr(rec, "_cutoff_service", lambda: s)
    r = run(rec.score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], STUDENT,
                                    round_name="Special Round 1", round_table=None))
    assert r["cutoff_model"] == "v2" and r["forecast_method"] == "live"
    assert r["predicted_closing_score"] < 520


# ---------- end to end on the real v2 files ----------
REAL = os.path.exists(svc_mod.RECORDS) and os.path.exists(os.path.join(svc_mod.MODEL_DIR, "meta.json"))


@pytest.mark.skipif(not REAL, reason="cutoff v2 data files not present")
def test_recommend_endpoint_end_to_end(client, fake_db, monkeypatch):
    pytest.importorskip("xgboost")
    pytest.importorskip("sklearn")
    monkeypatch.setenv("ASCENT_CUTOFF_V2", "1")
    svc_mod.reset()
    real = svc_mod.get_service()
    assert real is not None and real.latest >= 2026
    fake_db["nits"].docs.append({
        "nit_code": "NITSLR", "name": "NIT Silchar", "nirf_rank_sort": 20, "region": "North East",
        "mtech_programs": [{"program_id": "NITSLR_CSE", "short_name": "CSE", "gate_papers": ["CS", "DA"]},
                           {"program_id": "NITSLR_AI", "short_name": "AI", "gate_papers": ["CS", "DA"]}]})
    from tests.test_scoring import _login
    h = _login(client, fake_db, gate_score=600, category="UR", gate_paper="CS")
    r = client.get(f"{API}/recommend", headers=h)
    assert r.status_code == 200, r.text
    rows = r.json()["ranked"]
    assert rows and all(x["cutoff_model"] == "v2" for x in rows)
    for x in rows:
        assert 5 <= x["admission_probability"] <= 95
        assert x["forecast_low"] < x["predicted_closing_score"] < x["forecast_high"]
    svc_mod.reset()


def test_round_list_skips_category_without_seats_in_that_round(fake_db, monkeypatch):
    rows = [rec_row(y, r, 500 - 10 * r) for y in (2024, 2025) for r in (1, 4)]   # UR has SR1
    rows += [rec_row(y, 1, 380, cat="ST") for y in (2024, 2025)]                 # ST: Round 1 only
    s = service(rows, [elig("NITX", CSE, "G1", True, True)])
    monkeypatch.setattr(rec, "_cutoff_service", lambda: s)
    assert s.offered_before("NITX", "CSE", "Special Round 1", "UR")
    assert not s.offered_before("NITX", "CSE", "Special Round 1", "ST")
    st = dict(STUDENT, category="ST")
    assert run(rec.score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], st,
                                       round_name="Special Round 1")) is None
    assert run(rec.score_nit_programme(fake_db, NIT, NIT["mtech_programs"][0], STUDENT,
                                       round_name="Special Round 1")) is not None
