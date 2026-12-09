"""
ASCENT cutoff v2 - inference (Phase 7). Not wired into the app yet.

    from app.cutoff_v2.predictor import CutoffPredictor
    cp = CutoffPredictor.load()                        # reads cutoff_v2 files
    cp.predict("NITSLR", "computer science and engineering", "G1", "UR",
               round_no=1, target_year=2027)

Key = (institute_code, programme_std, group, category, round): the same
granularity as the training data. Programmes or groups are never merged.

HISTORY mode (no round of the target year published for this cell):
    equivalent-score anchor = this cell's latest same-round closing score moved
    to the target year's GATE CS scale. If the target year's GATE table is not
    published yet, the anchor is used unmoved ("gate_scale_pending").
    No same-round history: earlier Round 1 x round ratio. No history at all:
    a sibling category of the same programme/group/round x category ratio.
LIVE mode (an earlier round of the target year is published for this cell):
    live round-ratio rule + weighted Ridge/XGBoost/RF correction (model_v2/).
    Without the model files (or features) the rule alone is used.
Interval: |residual| quantiles from past years by history group.
sd for Factor 1 = 80% half-width / 1.2816 (feeds the existing z-score mapping).
"""
import json
import os
import types

import numpy as np
import pandas as pd

from app.cutoff_v2 import features as fe

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")
MODEL_DIR = os.path.join(DIR, "model_v2")
Z80 = 1.2816


def _hist_group(source, history_count):
    if source == "round1_fallback":
        return "round1_fallback"
    if source in ("none", "sibling_category"):
        return "sparse"
    return "1" if history_count <= 1 else "2" if history_count == 2 else "3+"


class CutoffPredictor:
    def __init__(self, records, meta=None, live_models=None, live_prep=None):
        d = records.copy()
        d["cell"] = list(zip(*[d[c] for c in fe.CELL]))
        self.d = d
        self.h = fe.History(d)
        self.meta = meta or {}
        self.models = live_models or {}
        self.prep = live_prep
        self._cat_ratio = {}

    # ---------------------------------------------------------------- load
    @classmethod
    def load(cls, records_path=fe.SRC, model_dir=MODEL_DIR):
        rec = pd.read_csv(records_path)
        meta, models, prep = {}, {}, None
        mp = os.path.join(model_dir, "meta.json")
        if os.path.exists(mp):
            meta = json.load(open(mp, encoding="utf-8"))
            prep = json.load(open(os.path.join(model_dir, "live_prep.json"), encoding="utf-8"))
            w = meta.get("live", {}).get("weights", {})
            if w.get("xgb", 0) > 0 and os.path.exists(os.path.join(model_dir, "live_xgb.json")):
                import xgboost as xgb
                m = xgb.XGBRegressor()
                m.load_model(os.path.join(model_dir, "live_xgb.json"))
                models["xgb"] = m
            for name in ("ridge", "rf"):
                path = os.path.join(model_dir, f"live_{name}.joblib")
                if w.get(name, 0) > 0 and os.path.exists(path):
                    import joblib
                    models[name] = joblib.load(path)
        return cls(rec, meta, models, prep)

    # ---------------------------------------------------------------- helpers
    def _category_ratio(self, T):
        """Median closing(cat) / closing(UR), same programme/group/round/year, years < T."""
        if T not in self._cat_ratio:
            x = self.d[self.d["year"] < T]
            m = x.pivot_table(index=["institute_code", "programme_std", "group", "round_no", "year"],
                              columns="category", values="closing_score")
            self._cat_ratio[T] = {c: float((m[c] / m["UR"]).dropna().median())
                                  for c in m.columns if "UR" in m.columns}
        return self._cat_ratio[T]

    def _features(self, inst, prog, group, cat, rn, T):
        r = types.SimpleNamespace(cell=(inst, prog, group, cat), round_no=rn)
        f = fe.row_features(self.h, r, T)
        f.update(dict(year=T, round_no=rn, category=cat, group_no=int(group[1:])))
        row = self.d[(self.d["institute_code"] == inst) & (self.d["programme_std"] == prog)]
        f["branch_family"] = row["branch_family"].iloc[-1] if len(row) else None
        f["paper_pool"] = row["paper_pool"].iloc[-1] if len(row) else None
        return f

    def _live_correction(self, f):
        if (not self.models or self.prep is None or not f["es_available"]
                or not self.meta.get("live", {}).get("use_model", False)):
            return None
        f = dict(f)
        f["live_gap"] = f["live_rule"] - f["es_anchor"]
        f["anchor_age"] = f["year"] - f["anchor_year"]
        X = pd.DataFrame([f])
        p = self.prep
        raw = X[p["num"]].astype(float).fillna(pd.Series(p["med"]))
        for c in p["flags"]:
            raw[c + "_missing"] = X[c].isna().astype(float)
        for c, lv in p["levels"].items():
            for v in lv:
                raw[f"{c}={v}"] = (X[c] == v).astype(float)
        raw = raw.astype(float)
        w = self.meta["live"]["weights"]
        out, tot = 0.0, 0.0
        for name, m in self.models.items():
            if name == "ridge":                     # trained on standardised inputs
                Z = ((raw - pd.Series(p["mu"])) / pd.Series(p["sd"])).values
                v = float(m.predict(Z)[0])
            else:
                v = float(m.predict(raw.values)[0])
            out += w[name] * v
            tot += w[name]
        return out / tot if tot > 0 else None

    def _interval(self, mode, group, pred):
        q = self.meta.get(mode, {}).get("abs_residual_quantiles", {})
        qq = q.get(group) or q.get("all")
        if not qq:
            return {}
        return dict(low80=round(pred - qq["80"], 1), high80=round(pred + qq["80"], 1),
                    low90=round(pred - qq["90"], 1), high90=round(pred + qq["90"], 1),
                    sd=round(qq["80"] / Z80, 1))

    # ---------------------------------------------------------------- predict
    def predict(self, inst, prog, group, cat, round_no, target_year):
        T, rn = int(target_year), int(round_no)
        f = self._features(inst, prog, group, cat, rn, T)
        # ---- LIVE ----
        if rn > 1 and not pd.isna(f["live_rule"]):
            corr = self._live_correction(f)
            pred = f["live_rule"] + (corr or 0.0)
            g = _hist_group(f["anchor_source"], f["history_count"])
            return dict(predicted=round(pred, 1), mode="LIVE",
                        method="rule+ensemble" if corr is not None else "rule",
                        basis_round=int(f["live_prev_round_no"]), anchor_source=f["anchor_source"],
                        basis_year=T, basis_score=f["live_prev_score"],
                        history_count=int(f["history_count"]), target_year=T,
                        history_group=g, **self._interval("live", g, pred))
        # ---- HISTORY ----
        src = f["anchor_source"]
        if src != "none":
            if f["es_available"]:
                pred, method = f["es_anchor"], "equivalent_score"
            else:
                pred, method = f["anchor_raw"], "gate_scale_pending"
        else:
            pred, method = self._sibling(inst, prog, group, cat, rn, T)
            if pred is None:
                return None
            src = "sibling_category"
        g = _hist_group(src, f["history_count"])
        qkey = "history_raw" if method == "gate_scale_pending" else "history"
        ay = None if pd.isna(f["anchor_year"]) else int(f["anchor_year"])
        # last real closing score of this cell and round (None for fallbacks)
        real = (float(f["anchor_raw"])
                if src in ("same_round_l1", "same_round_older") else None)
        return dict(predicted=round(float(pred), 1), mode="HISTORY", method=method,
                    anchor_source=src, anchor_year=ay, basis_year=ay, basis_score=real,
                    history_count=int(f["history_count"]), target_year=T,
                    history_group=g, **self._interval(qkey, g, float(pred)))

    def _sibling(self, inst, prog, group, cat, rn, T):
        ratios = self._category_ratio(T)
        if cat not in ratios:
            return None, None
        for sib in ["UR", "OBC", "EWS", "SC", "ST"]:
            if sib == cat or sib not in ratios:
                continue
            f = self._features(inst, prog, group, sib, rn, T)
            if f["anchor_source"] == "none":
                continue
            base = f["es_anchor"] if f["es_available"] else f["anchor_raw"]
            return base / ratios[sib] * ratios[cat], "sibling_category_ratio"
        return None, None
