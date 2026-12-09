# ASCENT cutoff prediction v2: experiments, decision and methodology (Phases 2-9)

All numbers are from the run on the project laptop (Windows), stored in
`evaluation_v2.json`, `experiment_log_v2.json` and `model_v2/meta.json`. A Linux
run differed by at most about 0.2 MAE (thread scheduling in XGBoost and RF).

Phase 0-1 (audit, dataset v2): see `PHASE0_1_REPORT.md` and `DATA_DICTIONARY_v2.md`.

## Phase 2: features and leakage audit

Builder: `app/cutoff_v2/features.py` -> `panel_v2.csv` (7,453 rows, one per observed
closing score). Cell = (institute, programme, group, category); groups are never merged.

Rules:
- HISTORY features use CCMT years < T and GATE tables of T and earlier (GATE results come out before CCMT opens).
- LIVE features add only rounds of year T that finished before the target round. Round 1 never has LIVE data.
- Round ratios are medians over years < T, recomputed for every T (needs at least 30 pairs).
- Nothing is imputed inside the panel.
- `anchor_source` takes one of 4 values:
  - `same_round_l1`: last year, same round.
  - `same_round_older`: an older year, same round.
  - `round1_fallback`: an earlier Round 1 × round ratio.
  - `none`: no history for this cell.
- `es_available` = 0 when the anchor cannot be moved to year T's GATE scale. There is no 2021 GATE score table, so every 2022 target row has `es_available` = 0, and ES models train and test on 2023-2026 only.

### Old panel features (`ascent_panel.csv`) classified

| Feature | Class | Note |
|---|---|---|
| l1, l2, l3, r1_l1, r1_l2, h_mean, h_std, h_n, mx_l1, gap_l1, mom1, ratio_l1 | Valid for HISTORY | years < T only; h_mean/h_std mix raw scores of different GATE years (replaced by ES-aligned versions) |
| nit_mom | Valid for HISTORY, dropped | averages over all programmes of the NIT, including non-CS ones |
| es, es_delta, es_logrank, es_t1_logrank | Valid for HISTORY, **inconsistent** | 100% missing in 2022, 0% in 2023-26; `anchor_es` silently fell back to raw scores in 2022 |
| anchor | Valid, **unflagged** | 13% of in-scope rows used an older Round 1 with no flag; now `anchor_source` |
| pool600, pool500, app_ratio | Valid timing, **not usable as model inputs** | one value per year; with 1-3 training years a model cannot learn them and extrapolates (shown below) |
| r1_cur | Valid only for LIVE | already empty for Round 1 |
| y_max (target round's opening score) | Invalid leakage if used | was stored, not used as a feature; excluded in v2 |
| in_scope, branch_code, fam | Replaced | keyword-based; v2 uses official eligibility and an explicit code-to-family table |

Missing shares in v2 (all years): prev_same_round 31%, prev2 51%, prev3 69%,
es_anchor 27%, es_hist_std 58%, LIVE columns 31% (Round 1 always empty).

### Reconciliation of rule baselines (v2 rows)

| Test year | HISTORY rows | Raw prev-year MAE | ES MAE | Round 1 ES MAE | LIVE rows | LIVE rule MAE |
|---|---|---|---|---|---|---|
| 2023 | 905 | 30.2 | 26.7 | 22.3 | 858 | 18.9 |
| 2024 | 1,325 | 73.5 | 25.2 | 20.3 | 1,132 | 14.7 |
| 2025 | 1,559 | 44.3 | 22.2 | 19.1 | 1,289 | 12.7 |
| 2026 | 1,628 | 22.8 | 17.0 | 18.0 | 1,446 | 11.2 |

Earlier CS/DA results (ES rule 28.0 / 20.2, Round 1 19.6 / 19.7, for 2025 / 2026) used
keyword scope and merged groups; on the cleaned v2 cells the same rule is better
(22.2 / 17.0; Round 1 19.1 / 18.0). Same conclusion: ES beats raw last year every year.

## Phase 3-5: experiments

Script: `app/cutoff_v2/experiments.py`. Evaluation: `app/cutoff_v2/evaluate.py`.

**Ensemble tested: Ridge + XGBoost + Random Forest.** The original proposal had a
TensorFlow/Keras neural network as the first member. TensorFlow does not load on the
project laptop (Windows DLL initialisation error 0x45A), so the network was replaced by a
regularised linear model (Ridge). Everything else follows the original plan.

**Folds:**

| Test year | Training years | Tuning |
|---|---|---|
| 2024 | 2023 | Cannot be tuned (one training year): defaults from the 2025 fold, equal weights, no shrinkage. |
| 2025 | 2023-24 | Tuned on 2024. |
| 2026 | 2023-25 | Tuned on 2025. 2026 is a **previously inspected development test**, not untouched. |

**Rules for every fold:**
- Hyperparameters, residual shrinkage (0 to 1) and ensemble weights (non-negative, summing to 1, grid step 0.05) are chosen on the inner validation year only.
- All methods are scored on identical rows.
- 95% confidence intervals come from 2,000 bootstrap resamples of NIT-programme clusters.

**Models:**
- Ridge: alpha 0.1-3,000, standardised inputs.
- XGBoost: depth 2-4, learning rate 0.03-0.06, 200-400 trees, min_child_weight 5-20, subsample 0.8, colsample 0.8, L2 5.
- Random Forest: depth 4-8, min leaf 10-60, max_features 0.33-0.6, 300 trees.
- Extra models: CatBoost, HistGradientBoosting.
- Statistical: mean of past years, exponential smoothing (alpha chosen on validation), per-cell AR / MA / ARMA / ARIMA (`arima_check.py`).

**Targets:**
- Direct closing score.
- Residual on the anchor: the ES anchor in HISTORY mode, the live rule in LIVE mode.

Inputs: the ES anchor and shift, raw anchor, anchor age, anchor log-rank, the last 3 same-round
scores, previous Round 1, ES history mean/std/count, ES trend, previous opening-closing gap,
category-to-UR ratio, round, group, category, family, paper pool, anchor source; plus in
LIVE mode the latest finished round, its score, the live rule, and the live-minus-ES gap.
Year-level GATE features (appeared ratio, pool ratios, DA appeared) are not inputs. They take
one value per year, so with 1-3 training years a model cannot learn them and extrapolates;
for example `da_appeared` is 0 in every 2023 training row and 39,210 in every 2024 test row.

### HISTORY mode (no round of the target year published; reference = ES anchor)

MAE (paired gain vs ES anchor, 95% CI), % within ±10:

| Method | 2024 (n 1,325) | 2025 (n 1,559) | 2026 (n 1,628) |
|---|---|---|---|
| Raw previous year | 73.5 (−48.3) 2.3% | 44.3 (−22.2) 7.5% | 22.8 (−5.7) 32.2% |
| **ES anchor (reference)** | **25.2** 26.9% | **22.2** 29.6% | **17.0** 39.0% |
| Mean of past years (ES) | 23.3 (+2.0 [0.7, 2.9]) | 24.7 (−2.6 [−3.6, −1.6]) | 18.5 (−1.5 [−2.8, −0.3]) |
| Exponential smoothing | 23.8 (+1.4 [−0.1, 2.7]) | 24.0 (−1.9 [−2.7, −1.1]) | 17.0 (0.0; alpha = 1) |
| Ridge residual | 31.6 (−6.4) | 22.6 (−0.5 [−1.2, 0.3]) | 18.8 (−1.8 [−2.4, −1.1]) |
| XGBoost residual | 33.4 (−8.2) | 24.2 (−2.0 [−2.9, −1.2]) | 19.0 (−2.0 [−3.2, −0.9]) |
| RF residual | 33.1 (−7.8) | 22.2 (0.0 [−0.5, 0.5]) | 18.6 (−1.6 [−2.2, −1.0]) |
| Ridge / XGB / RF direct | 114.8 / 60.8 / 88.1 | 31.2 / 27.2 / 30.4 | 21.6 / 17.1 / 17.1 |
| **Ridge+XGB+RF, equal, residual** | 32.5 (−7.3) | 22.8 (−0.7 [−1.4, −0.1]) | 17.7 (−0.7 [−1.3, −0.0]) |
| **Ridge+XGB+RF, weighted, residual** | 32.5 (−7.3) | 22.6 (−0.5 [−1.2, 0.3]) | 18.6 (−1.6 [−2.3, −0.9]) |
| Ridge+XGB+RF, direct (equal / weighted) | 87.5 / 87.5 | 27.5 / 27.2 | 17.1 / 17.8 |
| CatBoost / HistGB residual | 32.7 / 33.3 | 23.7 / 23.9 | 18.9 / 18.7 |
| Best shrunk residual (λ from validation) | — | λ = 0 for every model, so no change | XGB λ 0.25: 16.5 (+0.6 [0.3, 0.9]) |

- **Result:** no learned model beats the ES anchor in all three years. The ensemble is never significantly better and is significantly worse in 2024 and 2026.
- **Shrinkage:** validation picked λ = 0 for every model in 2025. In 2026 the best case is XGBoost at λ = 0.25, a gain of +0.6 that a 2025 user would not have chosen. That is not reliable enough to justify a trained model in production.
- **Weights:** the validation weights are unstable: Ridge 1.0 in the 2025 fold, RF 1.0 in the 2026 fold.
- **By round:** the ensemble is worse than the anchor in Rounds 1-3 in both 2025 and 2026 (for example Round 2 2026: 17.3 → 20.2).
- **Decision:** the ensemble is **rejected for HISTORY**.

**Per-cell ARIMA** (`arima_check_v2.json`):
- **Series length:** 2,035 cell series, at most 6 points each. Only 20% have all 6 years, and 2021 has rounds 1-3 only.
- **Test set:** cells with at least 4 prior years (428 cells in 2025, 732 in 2026).

| Method | MAE 2025 | MAE 2026 |
|---|---|---|
| AR(1) | 106.3 | 43.0 |
| MA(1) | 96.5 | 45.2 |
| ARMA(1,1) | 110.9 | 44.8 |
| ARIMA(0,1,1) | 68.4 | 24.8 |
| ARIMA(1,1,0) | 63.5 | 25.2 |
| **ES anchor (same cells)** | **16.7** | **15.2** |

- **Why ARIMA fails:** 4-5 points cannot identify AR/MA parameters, and a raw series does not see the year-level GATE difficulty change, which is the dominant signal.
- **Pooled smoothing:** exponential smoothing and the mean of past years are the pooled versions of the same idea. They also fail to beat the ES anchor consistently.
- **Decision:** rejected.

### LIVE mode (an earlier round of the target year is published; reference = live round-ratio rule)

| Method | 2024 (n 1,053, untuned) | 2025 (n 1,248) | 2026 (n 1,302) |
|---|---|---|---|
| ES anchor (ignores live data) | 26.5 | 22.9 | 16.8 |
| **Live round-ratio rule (reference)** | **14.4** 46.2% | **12.8** 51.4% | **11.1** 58.2% |
| Ridge residual | 16.6 (−2.2) | 12.4 (+0.4 [0.2, 0.7]) | 10.3 (+0.8 [0.5, 1.1]) |
| XGBoost residual | 19.4 (−4.9) | 11.9 (+0.9 [0.5, 1.4]) | 9.2 (+2.0 [1.7, 2.3]) |
| RF residual | 19.4 (−5.0) | 11.8 (+1.1 [0.8, 1.3]) | 9.7 (+1.5 [1.2, 1.7]) |
| **Ridge+XGB+RF, weighted, residual** | 18.0 (−3.5) | **12.4 (+0.4 [0.2, 0.7]) 52.7%** | **9.5 (+1.7 [1.4, 1.9]) 62.9%** |
| Ridge+XGB+RF, equal, residual | 18.0 (−3.5) | 11.8 (+1.1 [0.8, 1.4]) 56.1% | 9.4 (+1.7 [1.5, 2.0]) 64.0% |
| Ridge+XGB+RF, direct (equal / weighted) | 49.3 / 49.3 | 15.2 / 13.2 | 9.1 / 9.4 |
| CatBoost / HistGB residual | 19.0 / 19.3 | 11.7 / 12.0 | 9.4 / 9.4 |

- **Tuned folds:** the weighted residual ensemble beats the rule in both, with confidence intervals above zero. MAE falls 12.8 → 12.4 and 11.1 → 9.5, and the share within ±10 rises 51 → 53% and 58 → 63%.
- **Equal vs weighted:** equal weights did slightly better in both test years (+1.1 and +1.7). The weights are still taken from validation as the plan requires. The validation weights swing between folds (Ridge 1.0 in the 2025 fold; XGB 0.2 / RF 0.8 in the 2026 fold), so this choice is not settled.
- **Where it helps:** mostly Special Round 1 (2026: 19.1 → 12.4; 2025: 17.1 → 15.9) and Special Round 2 (8.8 → 7.6). Rounds 2-3 and the National Spot Round are about unchanged.
- **2024 fold:** the ensemble loses there (−3.5). That fold trains on a single year (2023) and cannot be tuned. A one-year model is unreliable, so production needs at least 2 training years (it has 4: 2023-2026).
- **Guard:** `train.py` adopts the ensemble only if it beats the rule on the newest validation year. Final fit, tuned on 2026 with models trained on 2023-25: rule 11.14, ensemble 8.97, so it is adopted. Final weights: Ridge 0.10, XGB 0.65, RF 0.25 (Ridge alpha 300; XGBoost 400 trees, depth 3, learning rate 0.06, min child weight 20; RF depth 8, min leaf 10, max features 0.6).

### Intervals (empirical |residual| quantiles from years < T, by history group)

| Mode | 80% coverage 2024 / 2025 / 2026 | 90% coverage | 80% width |
|---|---|---|---|
| HISTORY (ES anchor) | 81.0 / 85.2 / 90.0 | 92.0 / 93.3 / 95.7 | 71-85 |
| LIVE (rule residuals) | 90.1 / 84.7 / 86.8 | 95.8 / 92.6 / 93.3 | 45-62 |

Asymmetric quantiles under-covered in HISTORY (65.5% in 2024, 74.6% in 2026), so
symmetric |residual| quantiles were adopted. LIVE intervals use the rule's residuals,
which is conservative for the ensemble.

## Phase 6: selected methodology (outcome E: hybrid)

| Mode | Method | Why |
|---|---|---|
| HISTORY | Equivalent-score anchor per cell. Fallbacks: older same round (flagged), earlier Round 1 × round ratio, sibling category × category ratio, otherwise "no prediction". While the target year's GATE table is not out, the unmoved anchor with wider intervals (`gate_scale_pending`) | Best or tied in 2025 and 2026. No model or statistical method beat it consistently. |
| LIVE | Live round-ratio rule + weighted Ridge/XGBoost/RF residual correction, adopted only if it wins on the validation year | Significant gain in both tuned folds. Fails only when trained on one year. |
| Uncertainty | |residual| 80/90% quantiles by history group. Factor 1 sd = 80% half-width / 1.2816 | Coverage at or above nominal in 2024-2026 for 80%. |

The proposed weighted ensemble (with Ridge in place of the network):
- **HISTORY:** rejected. It is never significantly better and is worse in 2024 and 2026.
- **LIVE:** accepted, as a residual corrector on the live rule.

**How Factor 1 uses it:** see Phase 7b. The predicted closing score and its `sd`
feed `probability_from_zscore` unchanged; the 40/20/15/15/10 weights and F2-F5 do
not change.

## Phase 7: implementation

`app/cutoff_v2/`:

| File | Role |
|---|---|
| `gate_scale.py` | GATE CS rank conversion |
| `features.py` | point-in-time panel |
| `experiments.py` | all model experiments |
| `evaluate.py` | metrics, cluster-bootstrap confidence intervals, intervals |
| `arima_check.py` | per-cell statistical models |
| `train.py` | final fit; writes `model_v2/` |
| `predictor.py` | inference: HISTORY/LIVE, fallbacks, intervals |

Tests: `tests/test_cutoff_v2.py` (11 tests).

Dependencies:
- API (`requirements.txt`): numpy 2.5.4, scipy 1.18.1, pandas 3.1.1, scikit-learn 1.9.1, xgboost 3.4.1. joblib comes with scikit-learn.
- Experiments only (`requirements-scripts.txt`): catboost 1.2.10, statsmodels 0.15.0.

TensorFlow is not used. The trained Ridge and RF files need scikit-learn 1.9.1.

## Phase 7b: app integration

`app/cutoff_v2/service.py` connects the trained predictor to the app.

1. The app keys programmes by NIT + branch code. The service maps that key to every
   v2 programme at the NIT whose name `classify_programme` gives the same branch code.
2. It keeps only the groups that accept the student's GATE paper (`eligibility_v2.csv`,
   newest year). If the programme is known but no group accepts the paper, the
   programme is dropped for that student.
3. It predicts each remaining cell and uses the one with the lowest predicted cutoff
   (the most reachable eligible group).
4. Year and mode: Factor 1 uses Round 1 of the next counselling year (HISTORY). A round
   not yet published in the newest data year is forecast for that year (LIVE when an
   earlier round of it is published).

| Where | What uses v2 |
|---|---|
| `app/routes/recommend.py` (`score_nit_programme`) | Factor 1 for `/recommend` and the Part 1 list; the round forecast for the Part 2 (Special Round 1) and Part 3 (National Spot Round) lists |
| `app/routes/choice_filing.py` (`/advisor`) | Probability and forecast card for the target in the next round |

- **Fallback:** when v2 has no cell with history for a programme, or `ASCENT_CUTOFF_V2=0`,
  or the v2 files or packages are missing, the old method runs (`round_forecast.py`,
  `get_closing_reference`). The app never fails because of v2.
- **Response fields:** unchanged in shape, so the frontend needs no change. New fields:
  `cutoff_model` (`v2` / `legacy`), `cutoff_model_method`, `forecast_round`.
- **New data:** put `ccmt_<year>_final.json` in `data/raw/parsed` and run
  `python app/build_cutoff_dataset_v2.py`. The service reloads by itself when
  `training_scope_v2.csv` changes. Retrain the LIVE ensemble once a year (features, train).
- **GATE table not yet out:** until the target year's GATE score table is in
  `data/raw/gate/gate_cs_da_2021_2026.json`, predictions use the unmoved last-year cutoff
  with the wider interval (sd ≈ 51). After it is added, the equivalent score and the
  narrower interval (sd ≈ 23) apply automatically.

**Integration test results** (project data, test students):

| Check | Result |
|---|---|
| Test suite | 104 passed (includes `tests/test_cutoff_v2_integration.py`, 9 tests, one a real-data `/recommend` call) |
| `/recommend`, CS student, score 600 | 200 OK; 67 programmes, 66 from v2, 1 old method (no eligible v2 cell) |
| Choice lists Parts 1 / 2 / 3, CS student | 200 OK; 51 / 58 / 62 entries |
| `/advisor`, rounds 0 / 1 / 4 / 6 | 200 OK; forecast card from v2 for rounds 1 and 4 |
| `/recommend`, DA student | 46 programmes (old method: 67). The 21 removed accept no DA paper in any group. |
| Buckets, CS student | Safe 17 / Target 26 / Ambitious 24 (old method: 24 / 19 / 24), because of the honest wider interval while the GATE 2027 table is not published |

## Phase 8: cleanup (done)

Deleted after review: `app/phase3_backtest.py`, `data/processed/phase3_backtest_results.json`,
`data/processed/phase3_model.pkl`, `data/processed/phase3_comparison.json`,
`data/raw/seat_mapping_probe.html` and `.json`, `model_v2/live_nn.keras`, the superseded
Phase 2 draft (`app/build_cutoff_features_v2.py`, `features_v2.csv`, `FEATURE_AUDIT_v2.md`),
two extra virtual environments (`tf_legacy`, `tf_test`) and caches.

Kept as research evidence: `app/build_training_table.py` + `ascent_panel.csv`,
`app/ascent_eval.py` + `ascent_eval_results.json`, `app/phase3_final.py` +
`phase3_final_results.json`, `app/f1_backtest.py` + `f1_backtest_results.json`.
Kept as production fallback: `ccmt_cutoffs_clean.json`, `process_cutoffs.py`,
`load_all_cutoffs.py`, `round_forecast.py`. Still to inspect:
`app/update_gate_difficulty_official.py`.

## Phase 9: reproducibility

```
cd backend
pip install -r requirements-scripts.txt
python app/build_cutoff_dataset_v2.py        # Phase 1 dataset + eligibility + audit
python -m app.cutoff_v2.features             # Phase 2 panel
python -m app.cutoff_v2.experiments          # Phases 3-5 (about 10 min on 2 CPUs)
python -m app.cutoff_v2.evaluate             # Phase 4 tables
python -m app.cutoff_v2.arima_check          # Phase 5 statistical check
python -m app.cutoff_v2.train                # final LIVE ensemble -> model_v2/
pytest
```

### Methodology text for the guide

ASCENT first proposed a weighted ensemble of a neural network, XGBoost and a random forest
to predict CCMT closing GATE scores. The network could not run on the project machine
(TensorFlow fails to load on Windows), so it was replaced by a regularised linear model
(Ridge), giving a Ridge + XGBoost + Random Forest ensemble.

Before modelling, the cutoff data was rebuilt from the official OR-CR files for 2021-2026:
- **Rebuild steps:** the 31 NITs were matched by exact name, and programme eligibility for GATE CS and DA was taken from the official CCMT 2026 mapping, per group. Exact duplicates were logged and removed, and every exclusion was recorded. This gave 7,453 observations of 69 programmes.
- **Validation design:** features were built point-in-time and evaluated with rolling-origin validation. Hyperparameters, shrinkage and ensemble weights were chosen only on an inner validation year.
- **Paired significance:** each method was compared with the baseline through confidence intervals bootstrapped over NIT-programme clusters.

Two forecasting situations were separated: before counselling (HISTORY) and during
counselling once earlier rounds are published (LIVE). Before counselling, converting last
year's closing score to the new year's GATE scale through the published score-to-rank
tables (the equivalent score) cut MAE from 44.3 to 22.2 (2025) and from 22.8 to 17.0
(2026). No learned model, including the ensemble, improved on it consistently. Per-cell
ARIMA models were not viable with at most six annual points per series, with MAE 2-6 times
worse. During counselling, the ensemble trained to correct a round-ratio rule reduced MAE
from 12.8 to 12.4 (2025) and from 11.1 to 9.5 (2026), with both gains significant and the
largest in Special Round 1. It is therefore used in LIVE mode only. The final predictor
is integrated into the app's admission-probability factor (Factor 1), the round-wise
choice lists and the Round Advisor, with the earlier method as an automatic fallback.

Prediction intervals from empirical residual quantiles reached at least the nominal 80%
coverage in every test year. The main limitations:
- six years of data, with only four usable for equivalent-score training;
- official eligibility for 2026 only;
- unknown GATE paper of admitted candidates;
- 2026 was inspected during development;
- validation-learned ensemble weights vary between years.
