"""
update_fees_hostel.py
---------------------
Loads the 2026-27 M.Tech fee data of each NIT into the `nits` collection.

Source: the official / unofficial fee documents supplied by the project
owner (NITS FEE STRUCTURE, 2026-27). Every NIT carries a quality tag:
  src = (academic, hostel, mess) with
    "O" = official notice / circular / PDF,
    "A" = unofficial copy (chat screenshot or similar), verify it,
    None = value not available.
  estimated = True when semesters 2-4 were not printed and were
    estimated from the semester 1 figure or an existing-student sheet.

Fields per NIT (all INR):
  acad_gen    institute dues per semester, sems 1-4, UR/OBC/EWS
              (tuition + institute fees + non-refundable one-time fees)
  acad_sc_st  same for SC/ST (tuition waived)
  hostel      hostel rent / hostel charges per semester, sems 1-4
              (None = not found in the documents)
  mess_per_sem  mess advance per semester (a number, or a list of 4
              when sem 1 differs)
  deposits    refundable caution / security deposits (one time)

Not included: DASA / CIWG / SAARC fees, single-room supplements,
convocation fees paid in the final year, personal expenses.

Run once after editing:   python app/update_fees_hostel.py
"""

import asyncio
import os

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

load_dotenv()
MONGODB_URL   = os.getenv("MONGODB_URL", "mongodb://localhost:27017")
DATABASE_NAME = os.getenv("DATABASE_NAME", "ascent_db")

YEAR = "2026-27"

NIT_FEE_DATA = {
    "NITT": {
        "name": "NIT Trichy",
        "acad_gen": [95550, 35000, 65450, 35000],
        "acad_sc_st": [60550, 0, 30450, 0],
        "hostel": [28350, 28350, 28350, 28350],
        "mess_per_sem": 29700,
        "deposits": 9100,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "2026 admission batch table (annual fees are paid in sems 1 and 3; one- "
            "time fees 41,900 incl 9,100 refundable deposits). Hostel notice "
            "25.11.2026 for PG: establishment 10,650 + "
            "rent/electricity/water/service 17,700 per semester; mess advance "
            "29,700 per 6 months."
        ),
    },
    "NITRK": {
        "name": "NIT Rourkela",
        "acad_gen": [49500, 42000, 45000, 42000],
        "acad_sc_st": [14500, 7000, 10000, 7000],
        "hostel": [10000, 10000, 10000, 10000],
        "mess_per_sem": 30000,
        "deposits": 10000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "M.Tech 2026-27 table (printed totals 99,500 / 82,000 / 85,000 / 82,000 "
            "incl hostel + mess). Hostel = seat rent 5,000 + hall establishment "
            "5,000. Mess advance ~30,000 (approximate per document). Sem 1 includes "
            "5,000 emergency fund (corpus). Caution 10,000 refundable."
        ),
    },
    "NITK": {
        "name": "NIT Surathkal",
        "acad_gen": [68720, 42050, 58190, 39230],
        "acad_sc_st": [33720, 7050, 23190, 4230],
        "hostel": [22570, 21050, 21570, 21050],
        "mess_per_sem": 22000,
        "deposits": 7040,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Circular 24.06.2026 (sems 3-4 as printed for the 2025-26 batch; fees "
            "rise 5% a year). Hostel = rent incl water/electricity 9,260 (in "
            "academic table) + hostel office charges (establishment 8,100, "
            "maintenance 3,690, activities 520, admission 1,000 in sem 1) from "
            "circular 07.08.2026. Mess advance 22,000/sem. Security deposit 7,040 "
            "refundable."
        ),
    },
    "NITC": {
        "name": "NIT Calicut",
        "acad_gen": [95100, 43400, 56100, 43400],
        "acad_sc_st": [60100, 8400, 21100, 8400],
        "hostel": [35500, 25000, 25000, 25000],
        "mess_per_sem": [25000, 20000, 20000, 20000],
        "deposits": 35000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "M.Tech CCMT table: sem 1 total 1,15,100 less 20,000 refundable caution. Hostel per the UG hostel notice (no PG notice supplied): establishment 13,000 + seat rent 12,000 a semester, plus 10,500 one-time in sem 1. Mess advance 25,000 in sem 1, then 20,000 a semester. Refundable: caution 20,000 + hostel deposit 15,000."
        ),
    },
    "NITW": {
        "name": "NIT Warangal",
        "acad_gen": [77500, 35000, 50200, 35000],
        "acad_sc_st": [42500, 0, 15200, 0],
        "hostel": [31000, 0, 31000, 0],
        "mess_per_sem": 15000,
        "deposits": 0,
        "src": ("O", 'O', 'O'),
        "estimated": True,
        "note": (
            "PG fee structure 2026-27 (M.Tech row). Hostel and mess come from the "
            "M.Sc./M.Sc.(Tech) reporting notice (hostel 31,000 'in the odd "
            "semester', mess advance 15,000); a separate M.Tech hostel notice was "
            "not supplied. Convocation 2,500 + postal 200 collected in the final "
            "year (not included)."
        ),
    },
    "NITSLR": {
        "name": "NIT Silchar",
        "acad_gen": [60575, 41075, 41075, 41075],
        "acad_sc_st": [25575, 6075, 6075, 6075],
        "hostel": [5630, 4130, 4130, 4130],
        "mess_per_sem": 27000,
        "deposits": 20000,
        "src": ("O", 'O', 'O'),
        "estimated": True,
        "note": (
            "Notice gives semester 1 only (entry batch 2026-27). Sem 1 academic = "
            "Part I items 1-15 (60,575); hostel = seat 1,500 + light/water 1,000 + "
            "cable 130 + mess establishment 1,500 + BHM contribution 1,500. Sems "
            "2-4 ESTIMATED as tuition + recurring items (library, IT, transport, "
            "medical, exam, sports, insurance) and hostel 4,130. Mess advance "
            "27,000. Institute caution 10,000 + hostel caution 10,000 refundable."
        ),
    },
    "NITDGP": {
        "name": "NIT Durgapur",
        "acad_gen": [57100, 51600, 51600, 51600],
        "acad_sc_st": [22100, 16600, 16600, 16600],
        "hostel": [11500, 11500, 11500, 11500],
        "mess_per_sem": None,
        "deposits": 15000,
        "src": ("O", 'O', None),
        "estimated": False,
        "note": (
            "Office order 02.03.2026. Hostel rent 10,000 + establishment 1,500; "
            "hostel caution 5,000, institute caution 10,000. Mess 'as applicable'."
        ),
    },
    "NITH": {
        "name": "NIT Hamirpur",
        "acad_gen": [56100, 49600, 49600, 50100],
        "acad_sc_st": [21100, 14600, 14600, 15100],
        "hostel": [16000, 6200, 16000, 6200],
        "mess_per_sem": 32500,
        "deposits": 10000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Fee structure 'admitted 2023-24 and onwards' (still the current "
            "table). Hostel seat fee 6,000 sits inside the institute per-semester "
            "charges; hostel notice dated 13.07.2026 adds establishment/welfare "
            "funds in sem 1 and 3. Mess advance PG 30,000 (sem 1,3) and 35,000 (sem "
            "2,4). Caution 5,000 + mess security 5,000 refundable."
        ),
    },
    "NITD": {
        "name": "NIT Delhi",
        "acad_gen": [66700, 57000, 57000, 57000],
        "acad_sc_st": [31700, 22000, 22000, 22000],
        "hostel": [20000, 20000, 20000, 20000],
        "mess_per_sem": None,
        "deposits": 40000,
        "src": ("O", 'O', None),
        "estimated": True,
        "note": (
            "Document gives semester 1 only. Later semesters ESTIMATED as tuition "
            "35,000 + institute fees 22,000. Hostel non-AC 20,000 (AC 32,000). Mess "
            "caution 10,000; monthly mess not given."
        ),
    },
    "NITGOA": {
        "name": "NIT Goa",
        "acad_gen": [52500, 36000, 46500, 36000],
        "acad_sc_st": [17500, 1000, 11500, 1000],
        "hostel": [17500, 15000, 16000, 15000],
        "mess_per_sem": 21750,
        "deposits": 9000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Fee index 2026-27 (pages 8,9,12). Hostel = rent 6,000 + "
            "water/electricity 3,000 + establishment 6,000 (+1,000 activity in odd "
            "sems, +1,500 admission in sem 1). Mess advance 21,750/sem. Security "
            "deposit 4,000 + hostel caution 5,000 refundable."
        ),
    },
    "NITKKR": {
        "name": "NIT Kurukshetra",
        "acad_gen": [69000, 47600, 51900, 47600],
        "acad_sc_st": [34000, 12600, 16900, 12600],
        "hostel": [20400, 14400, 14400, 14400],
        "mess_per_sem": 30000,
        "deposits": 7500,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Session 2026-28. Hostel = seat rent 5,500 + triple-room usage 4,400 + "
            "electricity advance 4,500 (double room +3,300, single +6,600 per sem); "
            "one-time hostel development fund 6,000 in sem 1. Mess advance "
            "30,000/sem. Institute + library security 7,500 refundable. Academic "
            "part derived by removing hostel items from the printed totals."
        ),
    },
    "NITJ": {
        "name": "NIT Jalandhar",
        "acad_gen": [57000, 52000, 57000, 52000],
        "acad_sc_st": [22000, 17000, 22000, 17000],
        "hostel": [9000, 8500, 8500, 8500],
        "mess_per_sem": 25500,
        "deposits": 10000,
        "src": ("O", 'O', 'O'),
        "estimated": True,
        "note": (
            "Odd sem (Jul-Dec 2026) and even sem (Jan-Jun 2027) tables; sems 3 and "
            "4 ASSUMED equal to 1 and 2. Hostel part = hostler minus day-scholar "
            "charges (8,500/sem; +3,000 if single room). Mess advance 25,500/sem; "
            "mess caution 10,000 refundable."
        ),
    },
    "NITMN": {
        "name": "NIT Manipur",
        "acad_gen": [51400, 38900, 45400, 43900],
        "acad_sc_st": [16400, 3900, 10400, 8900],
        "hostel": [9000, 8000, 8000, 8000],
        "mess_per_sem": 30000,
        "deposits": 15000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Notification 11/06/2025 for 2025 M.Tech batch and onwards (latest "
            "supplied). Hostel rent 6,000 + light/water 2,000, one-time hostel "
            "admission 1,000. Mess 30,000/sem (settled to actual at year end). "
            "Caution 5,000 + hostel caution 10,000 refundable."
        ),
    },
    "NITM": {
        "name": "NIT Meghalaya",
        "acad_gen": [44750, 43500, 44750, 43500],
        "acad_sc_st": [9750, 8500, 9750, 8500],
        "hostel": [12000, 12000, 12000, 12000],
        "mess_per_sem": 25000,
        "deposits": None,
        "src": ("O", 'O', 'O'),
        "estimated": True,
        "note": (
            "Sheet is for EXISTING students, Autumn 2026 (04.05.2026); one-time "
            "admission fees and caution deposits for new entrants are not in it. "
            "Group medical premium 1,250 only in autumn semesters. Hostel seat rent "
            "7,500 + establishment 4,500. Mess advance 25,000/sem."
        ),
    },
    "NITMZ": {
        "name": "NIT Mizoram",
        "acad_gen": [72287, 62900, 66237, 62900],
        "acad_sc_st": [37287, 27900, 31237, 27900],
        "hostel": [10900, 2500, 4800, 2500],
        "mess_per_sem": 13000,
        "deposits": 5000,
        "src": ("A", 'A', 'A'),
        "estimated": True,
        "note": (
            "Both Mizoram files are AI-chat screenshots with '~' approximations, "
            "not official PDFs. Sem 1 includes about 6,050 one-time items of which "
            "an unspecified part (library deposit) is refundable."
        ),
    },
    "NITNGL": {
        "name": "NIT Nagaland",
        "acad_gen": [56450, 45250, 45250, 45250],
        "acad_sc_st": [21450, 10250, 10250, 10250],
        "hostel": [12000, 11000, 11000, 11000],
        "mess_per_sem": 21000,
        "deposits": 7000,
        "src": ("O", 'O', 'O'),
        "estimated": True,
        "note": (
            "Circular 03/08/2026 gives the 1st semester only; sems 2-4 ASSUMED "
            "equal to the recurring semester fees (45,250 gen / 10,250 SC-ST) and "
            "hostel 11,000. One-time fees 15,200 (4,000 refundable); hostel one- "
            "time 4,000 (3,000 refundable). Mess advance 21,000."
        ),
    },
    "NITPY": {
        "name": "NIT Puducherry",
        "acad_gen": [52310, 45360, 45360, 45360],
        "acad_sc_st": [17310, 10360, 10360, 10360],
        "hostel": [15000, 15000, 15000, 15000],
        "mess_per_sem": 19800,
        "deposits": 9500,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Fee structure 2026-27 (CCMT) + hostel circular 01.07.2026 (odd "
            "semester, M.Tech II year rows applied to all semesters). Hostel = "
            "establishment 9,000 (male; 6,000 female) + rent 6,000. Mess "
            "19,800/sem. Institute deposit 5,000 + library deposit 500 + hostel "
            "caution 4,000 refundable."
        ),
    },
    "NITRR": {
        "name": "NIT Raipur",
        "acad_gen": [74180, 43030, 44300, 47170],
        "acad_sc_st": [39180, 8030, 9300, 12170],
        "hostel": [9150, 9150, 9150, 9150],
        "mess_per_sem": 20000,
        "deposits": 11500,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Fee structure 16/04/2026 (sem 3 and 4 as printed for the previous "
            "batch; sem 4 uses 4,870 thesis fee as the note says for 2026 "
            "admittees). Hostel circular 19/06/2026 reads as ANNUAL (6,000 + 500 + "
            "5,800 + 6,000 = 18,300, halved per semester); mess advance 40,000/year "
            "in two instalments. Caution 10,000 + hostel caution 1,500 refundable."
        ),
    },
    "NITSKM": {
        "name": "NIT Sikkim",
        "acad_gen": [48215, 44045, 44045, 44045],
        "acad_sc_st": [13215, 9045, 9045, 9045],
        "hostel": [8750, 8250, 8250, 8250],
        "mess_per_sem": 21000,
        "deposits": 13000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Batch 2026-28. Sem 1 includes 4,170 non-refundable one-time fees. "
            "Hostel rent+electricity 7,500 + maintenance 750 (+500 admission in sem "
            "1). Mess food ~21,000/sem. Caution 5,000 + mess caution 5,000 + hostel "
            "caution 3,000 refundable."
        ),
    },
    "NITSR": {
        "name": "NIT Srinagar",
        "acad_gen": [50000, 45500, 45500, 45500],
        "acad_sc_st": [15000, 10500, 10500, 10500],
        "hostel": [10000, 8000, 8000, 8000],
        "mess_per_sem": [21000, 20000, 20000, 20000],
        "deposits": 12000,
        "src": ("O", 'A', 'A'),
        "estimated": False,
        "note": (
            "Fee notice for Autumn 2026 batch onwards. Sem 1 includes one-time 6,500 less 2,000 hostel/mess reserve funds, which are counted under hostel. Hostel rent 8,000 a semester; mess 20,000 a semester plus 1,000 registration in sem 1. Refundable: institute security deposit 12,000."
        ),
    },
    "NITUK": {
        "name": "NIT Uttarakhand",
        "acad_gen": [57912, 42800, 43950, 42800],
        "acad_sc_st": [22912, 7800, 8950, 7800],
        "hostel": [15757, 12357, 12357, 12357],
        "mess_per_sem": 24255,
        "deposits": 13500,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Sem 1 includes security services 12,862 (rises 10% a year); 'other "
            "hostel charges' 3,400 counted under hostel; book bank 500/sem added. "
            "Hostel seat rent 6,860 + electricity/water 4,287 + maintenance 1,210. "
            "Mess advance 24,255/sem (+5% a year). Refundable deposits 13,500."
        ),
    },
    "NITA": {
        "name": "NIT Agartala",
        "acad_gen": [47125, 44425, 40625, 42375],
        "acad_sc_st": [12125, 9425, 5625, 7375],
        "hostel": [8200, 6200, 6200, 6200],
        "mess_per_sem": 23445,
        "deposits": 15000,
        "src": ("A", 'A', 'A'),
        "estimated": False,
        "note": (
            "All Agartala figures come from AI-chat screenshots, not an official "
            "PDF."
        ),
    },
    "NITAR": {
        "name": "NIT Arunachal Pradesh",
        "acad_gen": [45100, 43500, 43500, 43500],
        "acad_sc_st": [10100, 8500, 8500, 8500],
        "hostel": [5000, 4000, 4000, 4000],
        "mess_per_sem": 18500,
        "deposits": 8000,
        "src": ("O", 'O', 'A'),
        "estimated": False,
        "note": (
            "Mess ~3,500-3,900/month x 5 months (AI summary). Hostel caution 3,000 "
            "+ institute caution 5,000 refundable."
        ),
    },
    "NITJSR": {
        "name": "NIT Jamshedpur",
        "acad_gen": [69000, 47000, 47000, 47000],
        "acad_sc_st": [34000, 12000, 12000, 12000],
        "hostel": [15000, 15000, 15000, 15000],
        "mess_per_sem": 25000,
        "deposits": 10000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Notice 16/07/2026 (2024 batch onwards). One-time 22,000 non-refundable "
            "+ 10,000 caution. Institute fees 12,000/sem. Hostel 15,000/sem. Mess "
            "advance 25,000 stated for Autumn semester; assumed each semester."
        ),
    },
    "MNIT": {
        "name": "MNIT Jaipur",
        "acad_gen": [56837, 54450, 55237, 55450],
        "acad_sc_st": [21837, 19450, 20237, 20450],
        "hostel": [15000, 12000, 12000, 12000],
        "mess_per_sem": 25000,
        "deposits": 27000,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "M.Tech full-time 2026-27. Sem 3 includes annual insurance 787; sem 4 "
            "includes alumni 1,000 (assumed pattern). Hostel: rent 6,000 + "
            "light/water 6,000, one-time admission 3,000. Mess advance 25,000/sem. "
            "Caution 15,000 + hostel caution 12,000 refundable."
        ),
    },
    "MANIT": {
        "name": "MANIT Bhopal",
        "acad_gen": [54500, 45900, 45900, 45900],
        "acad_sc_st": [19500, 10900, 10900, 10900],
        "hostel": [10500, 10500, 10500, 10500],
        "mess_per_sem": 16250,
        "deposits": 10000,
        "src": ("O", 'O', 'A'),
        "estimated": False,
        "note": (
            "M.Tech (CCMT) table, standard occupancy: hostel maintenance incl. electricity, water and sanitation 10,500 a semester (single occupancy adds 10,000). Mess 32,500 a year, paid to the hostel mess account. Refundable: institute caution 5,000 + hostel caution 5,000."
        ),
    },
    "MNNIT": {
        "name": "MNNIT Allahabad",
        "acad_gen": [54000, 54000, 54500, 54000],
        "acad_sc_st": [19000, 19000, 19500, 19000],
        "hostel": None,
        "mess_per_sem": 30000,
        "deposits": 3000,
        "src": ("A", None, 'O'),
        "estimated": False,
        "note": (
            "Mess: official notification 16/11/2026 (PG Rs 30,000 per semester). "
            "Academic fee from AI screenshot. No hostel rent given."
        ),
    },
    "SVNIT": {
        "name": "SVNIT Surat",
        "acad_gen": [69000, 50000, 50000, 59000],
        "acad_sc_st": [34000, 15000, 15000, 24000],
        "hostel": [14940, 8940, 14940, 8940],
        "mess_per_sem": 22500,
        "deposits": 7500,
        "src": ("O", 'O', 'O'),
        "estimated": False,
        "note": (
            "Fee structure 27/05/2026 (printed totals 80,000/50,000/56,000/59,000 "
            "include seat rent 6,000 in sems 1 and 3 and security deposit 5,000; "
            "those are moved to hostel/deposits). Hostel notice 26/05/2026 "
            "(multiple seating, M.Tech): amenities 9,000 + electricity 6,800 + "
            "activity 1,000 + water 1,080 per year (taken as annual). Mess advance "
            "22,500/sem. Caution 2,500 + security 5,000 refundable. Single room "
            "+10,000, double +3,000."
        ),
    },
    "VNIT": {
        "name": "VNIT Nagpur",
        "acad_gen": [54125, 41225, 41225, 46975],
        "acad_sc_st": [19125, 6225, 6225, 11975],
        "hostel": [19420, 19420, 19420, 19420],
        "mess_per_sem": 20000,
        "deposits": None,
        "src": ("A", 'A', 'A'),
        "estimated": True,
        "note": (
            "Nagpur files are AI-chat screenshots with '~' approximations, not "
            "official PDFs. Sem 1 includes 12,900 of one-time items of which "
            "refundable library/caution deposits are not separated. Hostel "
            "~38,840/year includes a refundable caution deposit."
        ),
    },
    "NITP": {
        "name": "NIT Patna",
        "acad_gen": [106750, 69750, 70550, 74250],
        "acad_sc_st": [44250, 7250, 8050, 11750],
        "hostel": [14000, 14000, 14000, 14000],
        "mess_per_sem": 20000,
        "deposits": 16000,
        "src": ("O", "O", "O"),
        "estimated": False,
        "note": (
            "Notification for the 2024-25 session onwards (tuition 62,500 a "
            "semester, waived for SC/ST). Semester 4 is the final semester "
            "(alumni 1,500 + convocation 3,000 added). Hostel = hostel fee "
            "12,000 + maintenance 2,000. Mess advance 20,000 a semester. "
            "Refundable: institute caution 10,000 + hostel security 6,000."
        ),
    },
    "NITAP": {
        "name": "NIT Andhra Pradesh",
        "acad_gen": [53600, 37900, 37900, 37900],
        "acad_sc_st": [18600, 2900, 2900, 2900],
        "hostel": [12000, 10000, 10000, 10000],
        "mess_per_sem": 19600,
        "deposits": 14000,
        "src": ("O", "O", "O"),
        "estimated": False,
        "note": (
            "PG (M.Tech) fee structure 2026-27. Sem 1 other fees 24,600 minus "
            "6,000 refundable caution. Hostel = accommodation 5,000 + service "
            "5,000 (+ mess admission fee 2,000 in sem 1). Mess advance 19,600 "
            "a semester. Refundable: caution 6,000 + hostel security 4,000 + "
            "mess security 4,000."
        ),
    },
}

DISCLAIMER = "Verify the fees on the official NIT website."

INCLUDES = (
    "Institute dues (tuition + institute fees + one-time fees) and hostel "
    "charges. Mess advance is shown separately."
)
EXCLUDES = (
    "Refundable deposits, single-room supplement, DASA / CIWG / SAARC "
    "fees, final-year convocation fee, personal expenses."
)


def _quality(d):
    """Return 'official', 'mixed' or 'unofficial' from the src tuple."""
    flags = [s for s in d["src"] if s is not None]
    if all(s == "O" for s in flags):
        return "official"
    if all(s == "A" for s in flags):
        return "unofficial"
    return "mixed"


def build_fee_structure(d):
    """Turn one raw entry into the fee_structure document."""
    gen, sc = d["acad_gen"], d["acad_sc_st"]
    hostel  = d["hostel"]
    hostel_known = hostel is not None
    h1 = sum(hostel[:2]) if hostel_known else 0
    h2 = sum(hostel[2:]) if hostel_known else 0
    mess_raw = d["mess_per_sem"]
    if isinstance(mess_raw, (list, tuple)):
        mess_year1 = sum(mess_raw[:2])
    else:
        mess_year1 = 2 * (mess_raw or 0)
    return {
        # Year-1 / year-2 institute dues, per category.
        "annual_approx_general_obc_ews": sum(gen[:2]),
        "annual_approx_sc_st":           sum(sc[:2]),
        "year2_general_obc_ews":         sum(gen[2:]),
        "year2_sc_st":                   sum(sc[2:]),
        # Per-semester average of year 1 (used by older screens).
        "per_semester_general_obc_ews":  sum(gen[:2]) // 2,
        "per_semester_sc_st":            sum(sc[:2]) // 2,
        # Hostel and mess.
        "hostel_per_semester":           h1 // 2,
        "hostel_year1":                  h1,
        "hostel_year2":                  h2,
        "hostel_known":                  hostel_known,
        "mess_per_semester":             mess_year1 // 2,
        "mess_year1":                    mess_year1,
        "mess_known":                    d["mess_per_sem"] is not None,
        "refundable_deposits":           d["deposits"] or 0,
        # Provenance.
        "data_quality":                  _quality(d),
        "estimated":                     d["estimated"],
        "note":                          d["note"],
        "disclaimer":                    DISCLAIMER,
        "currency":                      "INR",
        "year":                          YEAR,
        "includes":                      INCLUDES,
        "excludes":                      EXCLUDES,
    }


async def update_fees():
    client = AsyncIOMotorClient(MONGODB_URL)
    db = client[DATABASE_NAME]

    nits = await db["nits"].find(
        {}, {"_id": 0, "nit_code": 1, "name": 1}
    ).to_list(100)

    updated, no_data = 0, []

    for nit in nits:
        code = nit["nit_code"]

        if code not in NIT_FEE_DATA:
            no_data.append(code)
            continue

        fs = build_fee_structure(NIT_FEE_DATA[code])
        await db["nits"].update_one(
            {"nit_code": code},
            {"$set": {
                "has_hostel": True,
                "hostel_per_semester": fs["hostel_per_semester"],
                "fee_structure": fs,
            }},
        )
        updated += 1
        flag = " (estimated)" if fs["estimated"] else ""
        print(f"  OK  {code} ({nit['name']}): "
              f"yr1 UR Rs{fs['annual_approx_general_obc_ews']:,} | "
              f"SC/ST Rs{fs['annual_approx_sc_st']:,} | "
              f"hostel Rs{fs['hostel_year1']:,} | "
              f"mess Rs{fs['mess_year1']:,} | "
              f"{fs['data_quality']}{flag}")

    print("=" * 60)
    print(f"Updated: {updated} / {len(nits)} NITs")
    if no_data:
        print(f"No fee data for: {no_data}")
    print("=" * 60)

    client.close()


if __name__ == "__main__":
    asyncio.run(update_fees())
