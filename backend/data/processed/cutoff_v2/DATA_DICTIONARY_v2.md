# Cutoff dataset v2: data dictionary

Built by `app/build_cutoff_dataset_v2.py` from `data/raw/parsed/ccmt_20XX_final.json`
(2021-2026) and `data/raw/seat_mapping_2026.jsonl`. Nothing is imputed.

## records_v2.csv / training_scope_v2.csv / exclusions_v2.csv (one row = one OR-CR row)

| Column | Meaning |
|---|---|
| record_id | `<year>-<row index in source file>`; unique |
| year | Counselling year |
| round | Source round label (Round 1-3, Special Round 1-2, National Spot Round) |
| round_no | 1-6 in that order; 2021 has only 1-3 |
| institute_code | App NIT code (NITJ, MNIT, ...). Set from an explicit list of the 32 exact source spellings of the 31 NITs |
| institute | Source institute name, unchanged |
| programme_raw | Source programme name, unchanged |
| programme_std | Lower-case, `&`->`and`, spaces collapsed, leading `M.Tech (in)` and trailing `(MC)` removed. Used only to match the same programme across years and to the 2026 mapping |
| programme_code | Official CCMT 2026 programme code (XG, AI, S2, ...) when the programme matches the 2026 mapping; blank otherwise |
| branch_family | Family from an explicit code-to-family table (CSE, AI, AI_DS, AI_ML, DATA_SCIENCE, DATA_ANALYTICS, SECURITY, IT, SOFTWARE, MATH_COMPUTING, ROBOTICS_AI) |
| group_raw / group | Source label / normalised `G1..G6` |
| category_raw / category | Source label / UR, OBC, EWS, SC, ST (OPEN->UR, OBC-NCL->OBC). PwD has no standard value and is excluded |
| opening_score | Source `max gate score`. Never an input for the same round |
| closing_score | Source `min gate score`. **Target** |
| paper_pool | Papers accepted by this programme+group: CS_ONLY, CS_DA, DA_ONLY, MULTI_PAPER (CS and/or DA plus other papers), NO_CS_DA. DA dropped for years before 2024 |
| eligibility_status | official (2026), inferred_from_2026_same_programme (2021-2025), unknown_no_official_record, unknown_group_not_in_2026_mapping |
| duplicate_of | record_id of the kept twin for exact duplicates; blank otherwise |
| source_file / source_index / source_sno | Exact source reference |
| exclusion_reason | (exclusions file only) why the row is not in the training scope |

## eligibility_v2.csv (one row = year x institute x programme x group)

`year, institute_code, institute, department, programme_code, raw_programme_name,
standard_programme_name, group, eligible_gate_papers, qualifying_degrees, accepts_cs,
accepts_da, paper_pool, eligibility_status, eligibility_source`

The GATE paper of each allotted candidate is **not** in OR-CR. It is unknown for every
row. Eligibility is stored per programme+group only. No OR-CR row is duplicated into CS
and DA copies.

## programme_summary_v2.csv
Rows, first/last year, years present, rounds, categories and groups per programme in
the training scope (split by paper_pool where it changes in 2024).

## audit_v2.json
Raw counts, NIT filter counts, duplicate and conflict log, exclusion reasons, and
year x round, category, family, paper-pool, group and institute summaries.
