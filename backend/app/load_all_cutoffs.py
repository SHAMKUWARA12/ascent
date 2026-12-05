"""
ASCENT — Load CCMT cutoffs 2021-2026 into MongoDB (full rebuild)

Reads   backend/data/raw/parsed/ccmt_2021_final.json ... ccmt_2026_final.json
        (full-portal files, 9 fields per row, all institutes and branches)

Does    1. removes exact duplicate rows (the portal lists some rows twice)
        2. keeps only CSE/DA programmes at the 31 target NITs, using the SAME
           rules as process_cutoffs.py (classify_programme, normalise_institute_code)
        3. maps categories to UR / OBC / SC / ST / EWS
           PwD rows are NOT loaded (the app never looks them up; mixing them in
           would lower the closing score of the normal category)
        4. empties ccmt_cutoffs and inserts the clean records

Run from the backend folder:
    python app/load_all_cutoffs.py --dry-run     # counts only, database untouched
    python app/load_all_cutoffs.py               # rebuild ccmt_cutoffs

Back up first:
    mongodump --db ascent_db --collection ccmt_cutoffs --out backup_ccmt_cutoffs
"""

import asyncio
import json
import os
import sys
from collections import Counter, defaultdict

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from motor.motor_asyncio import AsyncIOMotorClient
from app.process_cutoffs import (
    classify_programme,
    normalise_institute_code,
    parse_score,
)

MONGODB_URL = "mongodb://localhost:27017"
DATABASE_NAME = "ascent_db"

YEARS = [2021, 2022, 2023, 2024, 2025, 2026]
RAW_DIR = os.path.join(BASE, "data", "raw", "parsed")
CLEAN_JSON = os.path.join(BASE, "data", "processed", "ccmt_cutoffs_clean.json")

CATEGORY_MAP = {
    "OPEN": "UR", "GEN": "UR", "GENERAL": "UR", "UR": "UR",
    "OBC-NCL": "OBC", "OBC": "OBC",
    "SC": "SC",
    "ST": "ST",
    "EWS": "EWS",
}

REQUIRED = ["round", "institute", "pg program", "group",
            "category", "max gate score", "min gate score"]


def load_year(year: int):
    path = os.path.join(RAW_DIR, f"ccmt_{year}_final.json")
    if not os.path.exists(path):
        print(f"  {year}: FILE MISSING -> {path}")
        return None
    with open(path, "r", encoding="utf-8") as f:
        rows = json.load(f)
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        print(f"  {year}: unexpected format in {path}")
        return None
    missing = [k for k in REQUIRED if k not in rows[0]]
    if missing:
        print(f"  {year}: missing fields {missing}")
        return None
    return rows


def build_records():
    all_records = []
    report = []

    for year in YEARS:
        rows = load_year(year)
        if rows is None:
            print("\nStopped: fix the file above and run again. "
                  "Database was NOT changed.")
            return None, None

        # 1. exact duplicates out; conflicting duplicates are only counted
        seen = {}
        exact_dups = 0
        conflicts = 0
        unique = []
        for r in rows:
            key = (r["round"], r["institute"], r["pg program"],
                   r["group"], r["category"])
            vals = (r["max gate score"], r["min gate score"])
            if key in seen:
                if seen[key] == vals:
                    exact_dups += 1
                else:
                    conflicts += 1
                    unique.append(r)       # keep both, report below
                continue
            seen[key] = vals
            unique.append(r)

        # 2-3. filter and normalise
        kept = 0
        not_nit = not_branch = pwd_or_other_cat = no_score = 0
        for r in unique:
            branch_code = classify_programme(r["pg program"])
            if branch_code is None:
                not_branch += 1
                continue
            institute_code = normalise_institute_code(r["institute"])
            if institute_code == "UNKNOWN":
                not_nit += 1
                continue
            category = CATEGORY_MAP.get(r["category"].upper().strip())
            if category is None:
                pwd_or_other_cat += 1
                continue
            min_score = parse_score(r["min gate score"])
            max_score = parse_score(r["max gate score"])
            if min_score is None or min_score <= 0:
                no_score += 1
                continue

            all_records.append({
                "year": year,
                "round": r["round"].strip(),
                "institute_code": institute_code,
                "institute_name": r["institute"].strip(),
                "programme_name": r["pg program"].strip(),
                "branch_code": branch_code,
                "group": r["group"].strip(),
                "category": category,
                "max_score": max_score,
                "min_score": min_score,
            })
            kept += 1

        report.append((year, len(rows), exact_dups, conflicts, not_branch,
                       not_nit, pwd_or_other_cat, no_score, kept))

    print(f"\n{'year':>4} {'rows':>6} {'dup':>5} {'conflict':>8} "
          f"{'non-CS/DA':>9} {'non-NIT':>8} {'PwD/other':>9} "
          f"{'no score':>8} {'KEPT':>6}")
    for row in report:
        print(f"{row[0]:>4} {row[1]:>6} {row[2]:>5} {row[3]:>8} "
              f"{row[4]:>9} {row[5]:>8} {row[6]:>9} {row[7]:>8} {row[8]:>6}")
    print(f"{'':>4} {'':>6} {'':>5} {'':>8} {'':>9} {'':>8} {'':>9} "
          f"{'TOTAL':>8} {len(all_records):>6}")

    if any(r[3] for r in report):
        print("\nNOTE: some rows share the same round/institute/programme/"
              "group/category but have different scores. Both were kept.")

    return all_records, report


def save_clean_json(records):
    os.makedirs(os.path.dirname(CLEAN_JSON), exist_ok=True)
    with open(CLEAN_JSON, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)
    print(f"\nClean copy saved: {CLEAN_JSON}")


async def save_to_mongodb(records):
    client = AsyncIOMotorClient(MONGODB_URL)
    db = client[DATABASE_NAME]

    before = await db["ccmt_cutoffs"].count_documents({})
    await db["ccmt_cutoffs"].delete_many({})
    result = await db["ccmt_cutoffs"].insert_many(records)
    print(f"\nccmt_cutoffs: removed {before}, inserted "
          f"{len(result.inserted_ids)}")

    print("\nPer-year counts in MongoDB:")
    for y in YEARS:
        n = await db["ccmt_cutoffs"].count_documents({"year": y})
        print(f"  {y}: {n}")
    client.close()


def main():
    dry = "--dry-run" in sys.argv
    print("=" * 60)
    print("ASCENT — load CCMT cutoffs 2021-2026" +
          ("  [DRY RUN]" if dry else ""))
    print("=" * 60)
    records, _ = build_records()
    if records is None:
        return
    save_clean_json(records)
    if dry:
        print("\nDry run: database untouched.")
        return
    asyncio.run(save_to_mongodb(records))
    print("\nDone. Restart the backend so it reads the new data.")


if __name__ == "__main__":
    main()
