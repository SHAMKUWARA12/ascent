# ASCENT

ASCENT is a counselling support system for M.Tech admission through CCMT (Centralized Counselling for M.Tech). A student enters a GATE score, category and preferences. ASCENT ranks NIT programmes, shows the chance of admission for each, and builds choice-filing lists for the regular rounds, the special rounds and the National Spot Round.

It is a final-year M.Tech project at NIT Silchar (guide: Dr. Partha Pakray). It covers GATE Computer Science and Data Science and Artificial Intelligence programmes at 31 NITs. It does not cover other GATE papers or other institutes.

## How the ranking works

Every programme gets a score out of 100 from five factors:

| Factor | Points | Source |
| --- | --- | --- |
| 1. Admission probability | 40 | last year's Round 1 closing score, moved to this year's GATE scale, compared with the student's score |
| 2. NIRF rank | 20 | NIRF engineering ranking |
| 3. Student sentiment | 15 | public student opinion about placements, campus and faculty. It is a supporting perception signal, not a measure of institute quality. Until scores are loaded for an NIT, a neutral 6.0 is used |
| 4. Location | 15 | the student's preferred region |
| 5. Branch priority | 10 | the order of branches the student chose |

A flat home-state bonus of 5 points is added on top of the five factors. An optional CV bonus (branch and CGPA read from an uploaded CV) is also separate and can be switched off. The Safe, Target and Ambitious label depends on the admission probability only.

GATE score is the unit everywhere, because CCMT publishes closing scores. A GATE score is not worth the same in every year, so last year's closing score is converted to this year's scale through the GATE score-to-rank tables (the "equivalent score" rule).

Closing scores for later rounds come from `app/round_forecast.py`. It has two modes. LIVE uses this year's latest finished round. HISTORY uses the same round of the most recent year. Each forecast carries an 80 percent interval.

Evaluation uses a rolling origin with two test years, 2025 and 2026, and trains only on earlier years. The results are written by `app/ascent_eval.py` to `backend/data/processed/ascent_eval_results.json`.

## Folder layout

```
backend/
  app/
    main.py              FastAPI app, CORS, error handlers
    auth.py              password hashing, login tokens
    database.py          MongoDB connection
    cv_extractor.py      branch and CGPA from a CV PDF
    round_forecast.py    round-aware closing score forecast
    routes/              auth, profile, nits, recommend, choice_filing
    *.py (others)        data loading, scrapers, evaluation scripts
  data/                  raw and processed CCMT and GATE data
  tests/                 automated tests
  requirements*.txt
frontend/                React, Vite, Tailwind
```

## Run it locally

You need Python 3.12, Node.js and a MongoDB server on localhost.

Backend, from the `backend` folder:

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Open `backend/.env` and set `ASCENT_SECRET_KEY`. Make a key with `python -c "import secrets; print(secrets.token_hex(32))"`. Then start the API:

```
uvicorn app.main:app --reload
```

The API runs at http://localhost:8000 and its interactive documentation is at http://localhost:8000/docs.

Frontend, from the `frontend` folder:

```
npm install
npm run dev
```

The site runs at http://localhost:5173. To point it at another backend, set `VITE_API_URL` in `frontend/.env`.

Settings in `backend/.env`:

| Name | Meaning |
| --- | --- |
| `MONGODB_URL`, `DATABASE_NAME` | database location. Defaults are `mongodb://localhost:27017` and `ascent_db` |
| `ASCENT_SECRET_KEY` | signing key for login tokens. Changing it logs everyone out |
| `ASCENT_CORS_ORIGINS` | browser origins allowed to call the API, comma separated |
| `YOUTUBE_API_KEY` | only for the sentiment scripts |

Never commit `backend/.env`.

## Load the data

The database starts empty. Run these from the `backend` folder, in this order. Each script says in its first lines what it reads and writes.

```
python app/load_all_cutoffs.py --dry-run
python app/load_all_cutoffs.py
python app/generate_seed_nits.py
python app/nirf_scraper.py
python app/update_fees_hostel.py
```

`generate_seed_nits.py` rebuilds the `nits` collection, so run the scrapers after it, as its docstring says. The scripts need extra packages: `pip install -r requirements-scripts.txt`.

## Tests

From the `backend` folder:

```
pip install -r requirements-dev.txt
pytest
```

The tests use an in-memory stand-in for MongoDB, so they need no database. They cover the CV reader, signup and login, input validation, the probability and equivalent-score rules, the closing-score reference, the round forecast, and the answers when data is missing (empty database, no cutoff rows, bad sentiment records, database down).

## Known limits

- Fee figures are first-year 2026-27 values taken from NIT fee notices. Some come from unofficial copies and some later semesters are estimated, and each NIT record says which. NIT Patna and NIT Andhra Pradesh have no M.Tech fee document yet. Fees do not include refundable deposits, single-room supplements or DASA/CIWG fees.
- The probability bands in Factor 1 have not been calibrated against outcomes yet.
- The equivalent-score rule uses the GATE Computer Science tables. Its fit for Data Science and Artificial Intelligence candidates has not been tested.
- Sentiment (Factor 3) is being rebuilt. Until then every NIT without a stored score gets the neutral value.
- Seat matrix data is collected but not used in scoring.
