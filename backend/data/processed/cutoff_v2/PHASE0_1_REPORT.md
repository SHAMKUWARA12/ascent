# ASCENT cutoff rebuild: Phase 0 (audit) and Phase 1 (dataset v2)

## Files found and read
Raw: `data/raw/parsed/ccmt_2021..2026_final.json`, `data/raw/gate/gate_cs_da_2021_2026.json`,
`data/raw/seat_mapping_2026.jsonl` (+ probe). Processed: `ccmt_cutoffs_clean.json`,
`ascent_panel.csv`, `ascent_eval_results.json`, `phase3_final_results.json`,
`phase3_backtest_results.json`, `phase3_comparison.json`, `f1_backtest_results.json`,
`phase3_model.pkl` (not loaded). Code: `build_training_table.py`, `ascent_eval.py`,
`phase3_final.py`, `phase3_backtest.py`, `process_cutoffs.py`, `load_all_cutoffs.py`,
`parse_ccmt_2026_json.py`, `seat_mapping_scraper.py`, `round_forecast.py`,
`routes/recommend.py`, `routes/choice_filing.py`, `f1_backtest.py`.
Not found: any official programme-paper mapping for 2021-2025; any seat matrix before 2026.

## Phase 0: what exists
| Part | What it is | Used by app |
|---|---|---|
| Data store | `ccmt_cutoffs_clean.json` -> MongoDB `ccmt_cutoffs`; key = (institute, branch_code, category, round); programmes picked by keyword (`classify_programme`) | Yes |
| Production F1 | `recommend.get_closing_reference`: last year's Round 1 **minimum over all groups and programmes sharing a branch_code**, moved to this year's GATE CS scale (equivalent score); z-score step mapping, spread 20 (40 for one-year cells) | Yes |
| Round forecast | `round_forecast.py`: LIVE = latest finished round x blended round ratio; HISTORY = last year's same round moved to the GATE scale | Yes (Round Advisor, Part 2/3 lists) |
| Regression experiments | `phase3_final.py` (Ridge/RF/HistGBM/ensemble on delta, all NIT programmes); `ascent_eval.py` (3 tree models on 4 features, CS/DA, x0.5) | No |
| Ranking | F1 40, F2 20, F3 15, F4 15, F5 10, +5 home | Yes, separate from the cutoff model |

The NN + XGBoost + RF ensemble has **never been run**.

## Problems found in the existing data
1. **Groups and programmes merged in production.** 490 (year, round, institute, branch_code, category) cells in `ccmt_cutoffs_clean.json` hold more than one row (different groups or programmes with the same branch_code). F1 takes the minimum, so a G2/G3 cutoff (often a non-CS paper) can become the CS reference.
2. **Keyword scope.** 9 programmes in the old data have no official CS/DA eligibility record (MANIT Agile SE, MNNIT SE 2021, NITA CSE 2021, NITD "CSE (Analytics)" 2021-25, NITP Information Security 2021, NITSKM CSE 2021-22, NITSR Comm. & IT 2021, NITUK AI 2021-22, SVNIT Computer Engineering 2021); 1 non-CS/DA programme is included (NITDGP "AI and Data Analytics in Process Engg", official papers BT/CH/ES/ME/MT/PE/XE).
3. **Non-CS groups inside in-scope programmes.** e.g. MANIT AI G2, NITW AI G3/G4 accept no CS/DA paper; the old panel kept 235 non-G1 rows without checking.
4. **Inconsistent anchor (as suspected).** In `ascent_panel.csv` `es` is 100% missing for 2022 and 0% for 2023-2026, so 2022 rows use the raw score where later years use the equivalent score.
5. **Unflagged anchor fallback.** 857 of 6,477 in-scope panel rows (13%) take Round 1 of an earlier year as the anchor for a later round, with no flag.
6. **Duplicates.** 703 exact duplicate rows, all in 2025 Special Round 2 (block scraped twice). The old builder dropped them; no conflicting duplicates exist.
7. **Scraper coverage.** `seat_mapping_2026.jsonl` only covers programmes that the keyword test picked, so "not in mapping" does not prove "not eligible".

## Phase 1: dataset v2
| Step | Rows |
|---|---|
| Raw OR-CR rows 2021-2026 | 56,065 |
| After NIT filter (explicit 32-name list, 31 NITs) | 43,615 |
| Exact duplicates removed (2025 SR2) | -703 |
| PwD categories excluded | -391 |
| No official eligibility record | -34,911 (1,313 of them have computing-like names, listed for an official check) |
| Group not in 2026 mapping (NITT CSE G2, 2021-24) | -68 |
| Programme/group accepts neither CS nor DA | -89 |
| **Training scope** | **7,453 rows, 69 programmes, 31 NITs** |
| Conflicting duplicates | 0 |

Scope by year: 2021 564 (R1-R3 only), 2022 892, 2023 1,134, 2024 1,437, 2025 1,614, 2026 1,812.
Paper pool: CS_ONLY 3,409, CS_DA 2,369, MULTI_PAPER 1,667, DA_ONLY 8.
Groups: G1 7,210, G2 173, G3 70.

## Limitations
- Official eligibility exists for 2026 only. 2021-2025 eligibility is inferred (same institute, same programme name, same group), with DA removed before 2024. Status is recorded per row.
- OR-CR never states the paper of the admitted candidate, so CS and DA observations cannot be separated; `paper_pool` is the only signal.
- Programme renames are **not** merged (e.g. NITUK "Artificial Intelligence" 2021-22 vs "AI and ML" 2023+). The only name rule that joins years is removing a leading "M.Tech in" (NITSKM AIML 2023 vs 2024+).
