# ASCENT model selection results (CS/DA programmes, CCMT 2022-2026)

Scope: only CS, data science, AI, IT and cyber programmes, the programmes the app serves. All numbers are mean absolute error (MAE) in GATE score points of the predicted closing score. Test years are 2025 and 2026. Training rows come only from earlier years. The rule tests also cover 2023 and 2024 because they need no training.

## Result in one table (Round 1, CS/DA programmes)

| Method | 2025 | 2026 |
|---|---|---|
| Last year's closing score (baseline) | 37.2 | 20.7 |
| Equivalent score from GATE rank tables (no training) | 19.6 | 19.7 |
| Tree models on 4 to 25 features (range over models and feature counts) | 20.0 to 30.1 | 19.7 to 25.2 |

Equivalent score means: take last year's cutoff, find its GATE rank in last year's score table, then read the score at that same rank in this year's table. It needs no training.

2025 gain over baseline: 17.6 points (95% interval 14.7 to 20.2). 2026 gain: 1.0 point (interval -0.7 to 2.6), not significant. The gain is large when the GATE candidate pool shifts (CS appeared: 75,679 in 2023, 123,967 in 2024, 170,825 in 2025) and near zero in a stable year. In 2024 the baseline error was 68.9 and the rule 23.1.

## What was found

1. Rank-space equivalent score is the best Round 1 predictor tested. Tree models did not beat it in Round 1. In 2026 they were 3.5 points worse (interval 1.3 to 5.7).
2. Four features are enough for any model: es_delta, ratio_l1, h_std, h_mean. Going from 4 to 25 features changed MAE by less than the year-to-year noise. Two features were clearly worse.
3. Training on all programmes hurt CS/DA accuracy. Training on CS/DA rows only was better.
4. Using one previous-year GATE table works better than averaging three years of tables (2025: 19.6 vs 38.3 MAE). Using the DA table for AI and data science programmes made it worse.
5. After Round 1 is published, rounds 2 and 3 are predicted by this year's Round 1 score times a ratio (half last year's ratio for the same cell, half the median ratio for that round). Rounds 2 and 3 MAE: 15.2 (2025) and 9.3 (2026) against 24.1 and 19.3 for the pre-counselling rule. Rounds 4 and later stay hard (about 25).
6. Probabilities from the rule with a per-round spread taken from the previous year are calibrated: Safe bucket admitted 94% (2025) and 98% (2026) against 95% and 97% predicted. Brier score 0.084 and 0.065 against 0.131 and 0.074 for the baseline.

## Limits

- Two test years only for the trained models.
- Reserved categories are weaker: SC in 2026 had error 25.3 against 21.5 for the baseline.
- GATE tables for 2022 were read from scanned pages. There is no 2021 rank table, so equivalent scores start in 2023 rows.
- Seat counts, NIRF history and sentiment history are not in this table because they do not exist for past years.
- The CS paper table is used for every CS/DA programme. Programmes that also accept other papers are approximated.
