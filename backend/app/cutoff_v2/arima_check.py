"""
ASCENT cutoff v2 - can per-cell AR / MA / ARMA / ARIMA forecast closing scores?

RUN (from backend/):  python -m app.cutoff_v2.arima_check
OUTPUT: data/processed/cutoff_v2/arima_check_v2.json

Series = one cell (institute, programme, group, category, round), one value
per year. For test year T only years < T are used. Scores are moved to the
raw scores (the standard per-series use). Compared with the equivalent-score anchor on the same cells.
"""
import json
import os
import warnings

import numpy as np
import pandas as pd

from app.cutoff_v2.gate_scale import move

warnings.filterwarnings("ignore")
BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(BASE, "data", "processed", "cutoff_v2")


def main():
    from statsmodels.tsa.arima.model import ARIMA
    d = pd.read_csv(os.path.join(DIR, "training_scope_v2.csv"))
    P = pd.read_csv(os.path.join(DIR, "panel_v2.csv")).set_index("record_id")
    key = ["institute_code", "programme_std", "group", "category", "round_no"]
    S = d.groupby(key).apply(lambda g: dict(zip(g["year"], g["closing_score"]))).to_dict()
    lengths = pd.Series({k: len(v) for k, v in S.items()})
    out = dict(series=int(len(lengths)),
               length_distribution={int(k): int(v) for k, v in lengths.value_counts().sort_index().items()},
               note="Years per cell series, 2021-2026 (max 6; 2021 has rounds 1-3 only).")
    ids = d.set_index(key + ["year"])["record_id"].to_dict()
    for T in (2025, 2026):
        rows = []
        for k, v in S.items():
            if T not in v:
                continue
            hist = [(y, v[y]) for y in sorted(v) if y < T]
            if len(hist) < 4:
                continue
            raw = np.array([s for _, s in hist], float)
            r = dict(actual=v[T], es_anchor=P.loc[ids[k + (T,)], "es_anchor"],
                     raw_last=raw[-1], n=len(hist))
            for name, order in {"AR(1)": (1, 0, 0), "MA(1)": (0, 0, 1),
                                "ARMA(1,1)": (1, 0, 1), "ARIMA(0,1,1)": (0, 1, 1),
                                "ARIMA(1,1,0)": (1, 1, 0)}.items():
                try:
                    r[name] = float(ARIMA(raw, order=order).fit().forecast(1)[0])
                except Exception:
                    r[name] = np.nan
            rows.append(r)
        R = pd.DataFrame(rows).dropna(subset=["es_anchor"])
        mae = {c: round(float((R[c] - R["actual"]).abs().mean()), 2)
               for c in R.columns if c not in ("actual", "n")}
        out[str(T)] = dict(cells_with_4plus_prior_years=int(len(R)), mae=mae,
                           failed_fits={c: int(R[c].isna().sum()) for c in R.columns
                                        if c.startswith(("AR", "MA"))})
    json.dump(out, open(os.path.join(DIR, "arima_check_v2.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
