"""
ASCENT cutoff v2 - bridge between the trained predictor and the app.

The app keys programmes by (nit_code, branch_code), where branch_code comes
from process_cutoffs.classify_programme (CSE, AI, DS, IS, IT, ...). The v2
predictor keys cells by (institute, programme, group, category, round). This
module maps one to the other:

  app (nit_code, branch_code, category, GATE paper)
    -> every v2 programme at that NIT whose name classify_programme maps to
       branch_code, and every group of it that accepts the student's GATE
       paper (data/processed/cutoff_v2/eligibility_v2.csv, newest year)
    -> one prediction per cell; the cell with the lowest predicted closing
       score is returned (the most reachable eligible group/programme,
       the same rule the old Factor 1 used, but never across ineligible
       groups).

Which year and mode:
  latest = newest CCMT year in training_scope_v2.csv.
  A round already published in `latest` (or Factor 1, which always uses
  Round 1) is forecast for latest + 1 in HISTORY mode. A round not yet
  published in `latest` is forecast for `latest`: LIVE when an earlier round
  of that year is published for the cell, HISTORY otherwise.

New counselling data: put ccmt_<year>_final.json in data/raw/parsed and run
`python app/build_cutoff_dataset_v2.py`; the service reloads by itself when
training_scope_v2.csv changes. Retrain the LIVE ensemble once a year with
`python -m app.cutoff_v2.features` and `python -m app.cutoff_v2.train`.

Set ASCENT_CUTOFF_V2=0 to switch the app back to the old method. If the v2
files or packages are missing, get_service() returns None and the app falls
back to the old method by itself.
"""
import csv
import logging
import os
import threading

log = logging.getLogger("ascent.cutoff_v2")

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")
RECORDS = os.path.join(DIR, "training_scope_v2.csv")
ELIGIBILITY = os.path.join(DIR, "eligibility_v2.csv")
MODEL_DIR = os.path.join(DIR, "model_v2")

ROUND_NO = {"Round 1": 1, "Round 2": 2, "Round 3": 3, "Special Round 1": 4,
            "Special Round 2": 5, "National Spot Round": 6}

INELIGIBLE = {"ineligible": True}
# Spread used only if the interval tables (model_v2/meta.json) are missing:
# the old Factor 1 spread for the equivalent score (routes/recommend.py).
DEFAULT_SD = 20.0

_lock = threading.Lock()
_state = {"mtime": None, "service": None, "failed_mtime": None}


def enabled():
    return os.environ.get("ASCENT_CUTOFF_V2", "1") != "0"


class CutoffService:
    def __init__(self, predictor, eligibility_rows):
        from app.process_cutoffs import classify_programme
        self.p = predictor
        d = predictor.d
        self.latest = int(d["year"].max())
        self.rounds_done = {int(y): set(map(int, g["round_no"].unique()))
                            for y, g in d.groupby("year")}
        # (nit, app branch) -> {(programme_std, group)}
        self.cells = {}
        for r in d[["institute_code", "programme_std", "programme_raw", "group"]] \
                .drop_duplicates().itertuples(index=False):
            br = classify_programme(r.programme_raw)
            if br:
                self.cells.setdefault((r.institute_code, br), set()).add(
                    (r.programme_std, r.group))
        # (nit, programme_std, group) -> (year, accepts_cs, accepts_da), newest year
        self.elig = {}
        for e in eligibility_rows:
            k = (e["institute_code"], e["standard_programme_name"], e["group"])
            y = int(e["year"])
            if k not in self.elig or y > self.elig[k][0]:
                self.elig[k] = (y, e["accepts_cs"] == "1", e["accepts_da"] == "1")

    # ------------------------------------------------------------------
    def target_year(self, round_no):
        """Year being forecast for this round (see module docstring)."""
        if round_no in self.rounds_done.get(self.latest, set()):
            return self.latest + 1
        return self.latest

    def eligible(self, nit, prog, group, paper):
        e = self.elig.get((nit, prog, group))
        if e is None:
            return False
        _, cs, da = e
        return cs if paper == "CS" else da if paper == "DA" else False

    def predict(self, nit, branch, category, paper="CS", round_name="Round 1"):
        """
        Best (lowest predicted cutoff) eligible cell for an app programme.
        Returns INELIGIBLE when v2 knows the programme but none of its groups
        accepts the student's GATE paper, None when v2 has no cell with
        history for it (the caller then uses the old method).
        """
        rn = ROUND_NO.get(round_name)
        if rn is None:
            return None
        T = self.target_year(rn)
        best = None
        cells = sorted(self.cells.get((nit, (branch or "").upper()), ()))
        ok = [(p, g) for p, g in cells
              if self.eligible(nit, p, g, (paper or "CS").upper())]
        if cells and not ok:
            return INELIGIBLE
        for prog, group in ok:
            out = self.p.predict(nit, prog, group, category, rn, T)
            if out is None:
                continue
            out = dict(out, programme_std=prog, group=group, round=round_name)
            if best is None or out["predicted"] < best["predicted"]:
                best = out
        return best

    def offered_before(self, nit, branch, round_name, category=None):
        """
        Did this programme have a closing score in this round in any past
        year - for this category when one is given (the same test as the
        old round_forecast, which works per category)? A category with no
        seat in that round before gets no forecast for it.
        """
        rn = ROUND_NO.get(round_name)
        cells = self.cells.get((nit, (branch or "").upper()), ())
        progs = {p for p, _ in cells}
        d = self.p.d
        m = (d["institute_code"] == nit) & d["programme_std"].isin(progs) & (d["round_no"] == rn)
        if category:
            m &= d["category"] == category
        return bool(m.any())


def get_service():
    """Shared CutoffService, reloaded when the records file changes; None if
    v2 is switched off or cannot load (the app then uses the old method)."""
    if not enabled():
        return None
    try:
        mtime = os.path.getmtime(RECORDS)
    except OSError:
        return None
    if _state["mtime"] == mtime and _state["service"] is not None:
        return _state["service"]
    if _state["failed_mtime"] == mtime:
        return None
    with _lock:
        if _state["mtime"] == mtime and _state["service"] is not None:
            return _state["service"]
        try:
            from app.cutoff_v2.predictor import CutoffPredictor
            pred = CutoffPredictor.load(RECORDS, MODEL_DIR)
            with open(ELIGIBILITY, encoding="utf-8") as f:
                elig = list(csv.DictReader(f))
            _state["service"] = CutoffService(pred, elig)
            _state["mtime"] = mtime
            log.info("cutoff v2 loaded: latest year %s, LIVE models %s",
                     _state["service"].latest, sorted(pred.models))
        except Exception as exc:                       # never break the app
            log.warning("cutoff v2 unavailable, using the old method: %s", exc)
            _state["failed_mtime"] = mtime
            _state["service"] = None
            return None
    return _state["service"]


def app_fields(fc):
    """
    The forecast dict in the shape the app and frontend already use
    (round_forecast.forecast): predicted, sd, low, high, method
    ('live' | 'history' | 'history_ratio'), basis_year, basis_round,
    offered_before, plus model details.
    """
    if fc["mode"] == "LIVE":
        method = "live"
    elif fc["anchor_source"] in ("same_round_l1", "same_round_older"):
        method = "history"
    else:
        method = "history_ratio"
    sd = fc.get("sd")
    if not sd:                       # model files without interval tables
        sd = DEFAULT_SD
    low = fc.get("low80", round(fc["predicted"] - 1.2816 * sd, 1))
    high = fc.get("high80", round(fc["predicted"] + 1.2816 * sd, 1))
    return {
        "predicted": fc["predicted"], "sd": sd,
        "low": low, "high": high,
        "low90": fc.get("low90"), "high90": fc.get("high90"),
        "method": method, "basis_year": fc.get("basis_year"),
        "basis_round": fc.get("basis_round"), "basis_score": fc.get("basis_score"),
        "target_year": fc.get("target_year"), "history_count": fc.get("history_count"),
        "model": "cutoff_v2", "model_method": fc["method"],
        "programme": fc.get("programme_std"), "group": fc.get("group"),
    }


def reset():
    """Forget the cached service (tests)."""
    _state.update(mtime=None, service=None, failed_mtime=None)
