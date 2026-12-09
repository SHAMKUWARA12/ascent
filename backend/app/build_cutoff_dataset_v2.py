"""
ASCENT - cutoff dataset v2 (Phase 1 of the cutoff-model rebuild).

Builds a clean, audited record table of CCMT closing scores for the 31 NITs
from the ORIGINAL parsed CCMT files, plus an explicit programme-vs-GATE-paper
eligibility table. Old files (ccmt_cutoffs_clean.json, ascent_panel.csv) are
NOT read and NOT changed.

RUN (from backend/):  python app/build_cutoff_dataset_v2.py
INPUT : data/raw/parsed/ccmt_20XX_final.json   (2021-2026, official OR-CR)
        data/raw/seat_mapping_2026.jsonl        (official CCMT programme vs
                                                 GATE paper mapping, 2026)
OUTPUT: data/processed/cutoff_v2/
        records_v2.csv            every NIT row, standardised, with source ref
        eligibility_v2.csv        programme x group x year eligibility
        training_scope_v2.csv     records used for the CS/DA cutoff model
        exclusions_v2.csv         records left out and why
        audit_v2.json             counts, duplicates, conflicts, summaries
Touches no database. Imputes nothing.
"""
import collections
import csv
import json
import os
import re

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(BASE, "data", "raw", "parsed")
MAP = os.path.join(BASE, "data", "raw", "seat_mapping_2026.jsonl")
OUT = os.path.join(BASE, "data", "processed", "cutoff_v2")
YEARS = range(2021, 2027)

ROUNDS = ["Round 1", "Round 2", "Round 3", "Special Round 1",
          "Special Round 2", "National Spot Round"]
ROUND_NO = {r: i + 1 for i, r in enumerate(ROUNDS)}

# Exact source spellings of the 31 NITs (32 strings: Andhra has two).
# Explicit list, no keyword matching, so no IIIT/IIEST/other row can enter.
NIT_NAMES = {
    "Dr. B R Ambedkar National Institute of Technology, Jalandhar": "NITJ",
    "Malaviya National Institute of Technology Jaipur": "MNIT",
    "Maulana Azad National Institute of Technology Bhopal": "MANIT",
    "Motilal Nehru National Institute of Technology Allahabad": "MNNIT",
    "National Institute of Technology  Agartala": "NITA",
    "National Institute of Technology Andhra Pradesh": "NITAP",
    "National Institute of Technology, Andhra Pradesh": "NITAP",
    "National Institute of Technology Arunachal Pradesh": "NITAR",
    "National Institute of Technology Calicut": "NITC",
    "National Institute of Technology Delhi": "NITD",
    "National Institute of Technology Durgapur": "NITDGP",
    "National Institute of Technology Goa": "NITGOA",
    "National Institute of Technology Hamirpur": "NITH",
    "National Institute of Technology Karnataka, Surathkal": "NITK",
    "National Institute of Technology Meghalaya": "NITM",
    "National Institute of Technology Mizoram": "NITMZ",
    "National Institute of Technology Nagaland": "NITNGL",
    "National Institute of Technology Patna": "NITP",
    "National Institute of Technology Puducherry": "NITPY",
    "National Institute of Technology Raipur": "NITRR",
    "National Institute of Technology Sikkim": "NITSKM",
    "National Institute of Technology Uttarakhand": "NITUK",
    "National Institute of Technology, Jamshedpur": "NITJSR",
    "National Institute of Technology, Kurukshetra": "NITKKR",
    "National Institute of Technology, Manipur": "NITMN",
    "National Institute of Technology, Rourkela": "NITRK",
    "National Institute of Technology, Silchar": "NITSLR",
    "National Institute of Technology, Srinagar": "NITSR",
    "National Institute of Technology, Tiruchirappalli": "NITT",
    "National Institute of Technology, Warangal": "NITW",
    "Sardar Vallabhbhai National Institute of Technology, Surat": "SVNIT",
    "Visvesvaraya National Institute of Technology, Nagpur": "VNIT",
}
CAT = {"OPEN": "UR", "OBC": "OBC", "OBC-NCL": "OBC", "EWS": "EWS",
       "SC": "SC", "ST": "ST"}                       # PwD rows are excluded

# Branch family per official 2026 programme code (explicit, not regex).
FAMILY = {
    "XG": "CSE", "XS": "CSE", "XE": "CSE", "AI": "AI", "XA": "AI", "ZY": "AI_DS",
    "E3": "AI_DS", "2X": "AI_ML", "A3": "AI_ML", "5P": "ROBOTICS_AI",
    "S2": "DATA_SCIENCE", "2B": "DATA_SCIENCE", "QQ": "DATA_SCIENCE",
    "CD": "DATA_SCIENCE", "DT": "DATA_ANALYTICS", "DF": "DATA_ANALYTICS",
    "IV": "DATA_ANALYTICS", "XF": "SECURITY", "CQ": "SECURITY",
    "IS": "SECURITY", "A6": "SECURITY", "SH": "SECURITY", "P3": "SECURITY",
    "BR": "SECURITY", "IT": "IT", "SE": "SOFTWARE", "1Y": "MATH_COMPUTING",
    "SJ": "MATH_COMPUTING", "5O": "PROCESS_AI",
}


# Used ONLY to flag excluded programmes that deserve an official check.
# It never decides eligibility.
CS_DA_NAME_HINT = re.compile(r"comput|data|artificial|intelligen|cyber|secur|"
                             r"information|software|machine learn|analytic")


def norm_prog(p):
    p = re.sub(r"\s*\((?:MC)\)\s*$", "", p.strip())     # 'Mathematics & Computing (MC)'
    p = re.sub(r"^M\.?Tech\.?\s+(in\s+)?", "", p, flags=re.I)
    p = p.replace("&", "and")
    return re.sub(r"\s+", " ", p).strip().lower()


def norm_group(g):
    m = re.match(r"^(?:Group|G)\s*(\d+)$", g.strip())
    return f"G{m.group(1)}" if m else None


def paper_code(s):
    m = re.search(r"\(([A-Z]{2})\)\s*$", s.strip())
    return m.group(1) if m else s.strip()


def load_mapping():
    """{(inst_code, norm_prog): {'code', 'name', 'dept', 'ccmt_inst',
    'groups': {G1: {'papers': set, 'degrees': set}}}}"""
    out = {}
    for line in open(MAP, encoding="utf-8"):
        r = json.loads(line)
        inst_name = r["tables"][0][1][1].strip()
        ic = NIT_NAMES.get(inst_name)
        if ic is None:
            raise SystemExit(f"mapping institute not in NIT list: {inst_name}")
        name = re.sub(r"\s*\([0-9A-Z]{2}\)$", "", r["prog"][1]).strip()
        k = (ic, norm_prog(name))
        e = out.setdefault(k, dict(code=r["prog"][0], name=name,
                                   dept=r["dept"][1], ccmt_inst=r["inst"][0],
                                   groups={}))
        for t in r["tables"]:
            for x in t[1:]:
                if len(x) < 7:
                    continue
                g = norm_group(x[4])
                gg = e["groups"].setdefault(g, dict(papers=set(), degrees=set()))
                gg["papers"].add(paper_code(x[6]))
                gg["degrees"].add(x[5].strip())
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    mapping = load_mapping()

    # ---------- 1. read every raw row, keep a source reference -----------
    raw_total, recs = 0, []
    by_year_raw = collections.Counter()
    non_nit = collections.Counter()
    for y in YEARS:
        fn = f"ccmt_{y}_final.json"
        for i, r in enumerate(json.load(open(os.path.join(RAW, fn), encoding="utf-8"))):
            raw_total += 1
            by_year_raw[y] += 1
            ic = NIT_NAMES.get(r["institute"])
            if ic is None:
                non_nit[r["institute"]] += 1
                continue
            recs.append(dict(
                record_id=f"{y}-{i:05d}", year=int(r["year"]), round=r["round"],
                round_no=ROUND_NO.get(r["round"]), institute_code=ic,
                institute=r["institute"], programme_raw=r["pg program"].strip(),
                programme_std=norm_prog(r["pg program"]),
                group_raw=r["group"].strip(), group=norm_group(r["group"]),
                category_raw=r["category"].strip(),
                category=CAT.get(r["category"].strip()),
                opening_score=int(r["max gate score"]),
                closing_score=int(r["min gate score"]),
                source_file=fn, source_index=i, source_sno=r.get("sno.")))

    # ---------- 2. duplicates and conflicts ------------------------------
    key = lambda r: (r["year"], r["round"], r["institute_code"], r["programme_std"],
                     r["group"], r["category_raw"])
    groups = collections.defaultdict(list)
    for r in recs:
        groups[key(r)].append(r)
    dup_log, conflicts = [], []
    for k, v in groups.items():
        for r in v:
            r["duplicate_of"] = ""
        if len(v) == 1:
            continue
        scores = {(r["opening_score"], r["closing_score"]) for r in v}
        if len(scores) == 1:
            for r in v[1:]:
                r["duplicate_of"] = v[0]["record_id"]
            dup_log.append(dict(key=list(k), records=[r["record_id"] for r in v],
                                exact=True, resolution="kept first, others marked duplicate"))
        else:
            conflicts.append(dict(key=list(k), records=[
                dict(id=r["record_id"], open=r["opening_score"],
                     close=r["closing_score"]) for r in v],
                resolution="UNRESOLVED - all excluded from training"))
            for r in v:
                r["duplicate_of"] = "CONFLICT"

    # ---------- 3. eligibility per (year, institute, programme, group) ----
    elig = {}
    for r in recs:
        k = (r["year"], r["institute_code"], r["programme_std"], r["group"])
        if k in elig:
            continue
        m = mapping.get((r["institute_code"], r["programme_std"]))
        e = dict(year=r["year"], institute_code=r["institute_code"],
                 institute=r["institute"], department="", programme_code="",
                 raw_programme_name=r["programme_raw"],
                 standard_programme_name=r["programme_std"], group=r["group"],
                 eligible_gate_papers="", qualifying_degrees="",
                 accepts_cs=0, accepts_da=0, paper_pool="",
                 eligibility_status="", eligibility_source="")
        if m is None:
            e["eligibility_status"] = "unknown_no_official_record"
            e["eligibility_source"] = "programme not in seat_mapping_2026.jsonl"
        else:
            e.update(department=m["dept"], programme_code=m["code"])
            gm = m["groups"].get(r["group"])
            if gm is None:
                e["eligibility_status"] = "unknown_group_not_in_2026_mapping"
                e["eligibility_source"] = "seat_mapping_2026.jsonl has other groups"
            else:
                papers = set(gm["papers"])
                if r["year"] < 2024:
                    papers.discard("DA")              # DA paper began in 2024
                e["eligible_gate_papers"] = "|".join(sorted(papers))
                e["qualifying_degrees"] = " | ".join(sorted(gm["degrees"]))
                e["accepts_cs"] = int("CS" in papers)
                e["accepts_da"] = int("DA" in papers)
                other = papers - {"CS", "DA"}
                e["paper_pool"] = ("CS_ONLY" if papers == {"CS"} else
                                   "DA_ONLY" if papers == {"DA"} else
                                   "CS_DA" if papers == {"CS", "DA"} else
                                   "MULTI_PAPER" if papers & {"CS", "DA"} else
                                   "NO_CS_DA")
                if r["year"] == 2026:
                    e["eligibility_status"] = "official"
                    e["eligibility_source"] = "CCMT seat mapping 2026"
                else:
                    e["eligibility_status"] = "inferred_from_2026_same_programme"
                    e["eligibility_source"] = ("CCMT seat mapping 2026; same institute, "
                                               "same programme name and group"
                                               + ("; DA removed (no DA paper before 2024)"
                                                  if r["year"] < 2024 else ""))
        elig[k] = e

    # ---------- 4. training scope and exclusions --------------------------
    scope, excl = [], []
    for r in recs:
        e = elig[(r["year"], r["institute_code"], r["programme_std"], r["group"])]
        r["programme_code"] = e["programme_code"]
        r["branch_family"] = FAMILY.get(e["programme_code"], "")
        r["paper_pool"] = e["paper_pool"]
        r["eligibility_status"] = e["eligibility_status"]
        reason = None
        if r["duplicate_of"] == "CONFLICT":
            reason = "conflicting duplicate (unresolved)"
        elif r["duplicate_of"]:
            reason = "exact duplicate (2025 Special Round 2 block scraped twice)"
        elif r["category"] is None:
            reason = f"category {r['category_raw']} out of scope (PwD)"
        elif r["round_no"] is None:
            reason = f"unknown round label {r['round']}"
        elif r["group"] is None:
            reason = f"unparseable group {r['group_raw']}"
        elif e["eligibility_status"].startswith("unknown"):
            reason = e["eligibility_status"]
            if (e["eligibility_status"] == "unknown_no_official_record"
                    and CS_DA_NAME_HINT.search(r["programme_raw"].lower())):
                reason += " (name suggests computing; needs official check)"
        elif not (e["accepts_cs"] or e["accepts_da"]):
            reason = "programme/group accepts neither GATE CS nor DA"
        (excl if reason else scope).append(r)
        if reason:
            r["exclusion_reason"] = reason

    # ---------- 5. write --------------------------------------------------
    rec_cols = ["record_id", "year", "round", "round_no", "institute_code", "institute",
                "programme_raw", "programme_std", "programme_code", "branch_family",
                "group_raw", "group", "category_raw", "category", "opening_score",
                "closing_score", "paper_pool", "eligibility_status", "duplicate_of",
                "source_file", "source_index", "source_sno"]

    def write(name, rows, cols):
        with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    write("records_v2.csv", recs, rec_cols)
    write("training_scope_v2.csv", scope, rec_cols)
    write("exclusions_v2.csv", excl, rec_cols + ["exclusion_reason"])
    el = sorted(elig.values(), key=lambda e: (e["year"], e["institute_code"],
                                               e["standard_programme_name"], e["group"] or ""))
    write("eligibility_v2.csv", el, list(el[0].keys()))

    C = collections.Counter
    tab = lambda rows, f: {str(k): v for k, v in sorted(C(f(r) for r in rows).items(),
                                                         key=lambda x: str(x[0]))}
    audit = dict(
        raw_records=raw_total, raw_by_year=dict(by_year_raw),
        non_nit_records=sum(non_nit.values()), non_nit_institutes=len(non_nit),
        nit_records=len(recs), nit_institutes=len({r["institute_code"] for r in recs}),
        exact_duplicate_rows=sum(1 for r in recs if r["duplicate_of"] not in ("", "CONFLICT")),
        duplicate_groups=dup_log[:5], duplicate_group_count=len(dup_log),
        duplicate_by_year_round=tab([r for r in recs if r["duplicate_of"] not in ("", "CONFLICT")],
                                    lambda r: (r["year"], r["round"])),
        conflicts=conflicts,
        training_records=len(scope),
        exclusion_reasons=tab(excl, lambda r: r["exclusion_reason"]),
        scope_by_year_round=tab(scope, lambda r: (r["year"], r["round"])),
        scope_by_category=tab(scope, lambda r: r["category"]),
        scope_by_family=tab(scope, lambda r: r["branch_family"]),
        scope_by_paper_pool=tab(scope, lambda r: r["paper_pool"]),
        scope_by_group=tab(scope, lambda r: r["group"]),
        scope_by_institute=tab(scope, lambda r: r["institute_code"]),
        scope_programmes=len({(r["institute_code"], r["programme_std"]) for r in scope}),
        eligibility_status_counts=tab(el, lambda e: (e["year"], e["eligibility_status"])),
        unknown_eligibility_programmes=sorted({(e["institute_code"], e["raw_programme_name"],
                                                e["eligibility_status"])
                                               for e in el if e["eligibility_status"].startswith("unknown")}),
    )
    # programme-wise summary (training scope)
    ps = collections.defaultdict(lambda: dict(rows=0, years=set(), rounds=set(),
                                              categories=set(), groups=set()))
    for r in scope:
        p = ps[(r["institute_code"], r["programme_code"], r["programme_raw"],
                r["branch_family"], r["paper_pool"])]
        p["rows"] += 1
        p["years"].add(r["year"])
        p["rounds"].add(r["round_no"])
        p["categories"].add(r["category"])
        p["groups"].add(r["group"])
    with open(os.path.join(OUT, "programme_summary_v2.csv"), "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["institute_code", "programme_code", "programme", "branch_family",
                     "paper_pool", "rows", "first_year", "last_year", "n_years",
                     "rounds", "categories", "groups"])
        for k, p in sorted(ps.items()):
            w.writerow(list(k) + [p["rows"], min(p["years"]), max(p["years"]),
                                  len(p["years"]), " ".join(map(str, sorted(p["rounds"]))),
                                  " ".join(sorted(p["categories"])),
                                  " ".join(sorted(p["groups"]))])
    json.dump(audit, open(os.path.join(OUT, "audit_v2.json"), "w", encoding="utf-8"),
              indent=1, default=list)
    print(f"raw {raw_total} | NIT {len(recs)} | training scope {len(scope)} | "
          f"excluded {len(excl)} | conflicts {len(conflicts)}")


if __name__ == "__main__":
    main()
