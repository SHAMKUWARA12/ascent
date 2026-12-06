"""
ASCENT - Sentiment Pipeline Runner

Two steps, both safe to repeat:

  python run_sentiment.py collect   # needs the YouTube API key
  python run_sentiment.py score     # needs no network after collect
  python run_sentiment.py           # collect, then score if every NIT is done

collect  Finds videos whose title names each NIT, reads their top
         comments, removes spam, duplicates, questions and video
         praise, and stores every kept comment in the sentiment_posts
         collection. A NIT is marked done only when all its searches
         finished, so a day's YouTube quota (about 24 NITs) can end
         the run and the next run carries on where it stopped.

score    When every NIT is done, scores all stored comments with the
         multilingual transformer ensemble, shrinks each score toward
         the all-NIT mean by comment count, and replaces nit_sentiment
         for all NITs in one go (so VADER-era and new scores are never
         mixed). The old documents are copied once to
         nit_sentiment_vader_backup first.

Changing the model later needs only `score` again: the comments are
already stored, so no YouTube quota is used.

Ranking policy: by default every NIT gets the same neutral sentiment
value in the ranking (overall_score = 6.0) and the measured scores are
stored in measured_* fields for display. To rank with the measured
scores instead, set SENTIMENT_RANKING=measured before `score`
(PowerShell: $env:SENTIMENT_RANKING="measured").

Options:
  --limit N      collect at most N NITs in this run
  --redo A,B     forget the stored comments of these NIT codes first
"""

import argparse
import asyncio

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo.errors import BulkWriteError

import app.sentiment as sent

MONGODB_URL = "mongodb://localhost:27017"
DATABASE_NAME = "ascent_db"
GATE_YEARS = [2024, 2025, 2026]


async def get_all_nits(db):
    nits = await db["nits"].find(
        {}, {"_id": 0, "nit_code": 1, "name": 1}).to_list(length=100)
    return [{"code": n["nit_code"], "name": n["name"]} for n in nits]


async def ensure_indexes(db):
    await db["sentiment_posts"].create_index(
        [("nit_code", 1), ("text_hash", 1)], unique=True)
    await db["sentiment_collection"].create_index("nit_code", unique=True)


async def gate_step(db):
    """GATE difficulty documents already exist (and carry the official
    qualifying cutoffs), so they are never recomputed here."""
    existing = await db["gate_difficulty"].count_documents({})
    if existing:
        print(f"GATE difficulty has {existing} records - left untouched")
        return
    for year in GATE_YEARS:
        print(f"Analysing GATE {year}...")
        result = sent.calculate_gate_difficulty(year)
        await db["gate_difficulty"].insert_one(result)


async def collect(db, nits, limit=None):
    done = {d["nit_code"] for d in await db["sentiment_collection"].find(
        {"status": "done"}, {"nit_code": 1}).to_list(length=200)}
    todo = [n for n in nits if n["code"] not in done]
    print(f"Collection: {len(done)} NITs done, {len(todo)} to go")
    if limit:
        todo = todo[:limit]
    processed = 0
    for nit in todo:
        print(f"\nCollecting {nit['name']} ({nit['code']})...")
        posts, info = sent.collect_nit_posts(nit["name"], nit["code"])
        if not info["complete"]:
            print("  YouTube daily quota used up - stopping. "
                  "Run again after the quota resets (about once a day). "
                  "Nothing was saved for this NIT.")
            break
        await db["sentiment_posts"].delete_many({"nit_code": nit["code"]})
        if posts:
            try:
                await db["sentiment_posts"].insert_many(posts, ordered=False)
            except BulkWriteError:
                pass  # duplicate comments are skipped by the unique index
        await db["sentiment_collection"].replace_one(
            {"nit_code": nit["code"]},
            {"nit_code": nit["code"], "status": "done",
             "videos": info["videos"], "raw_comments": info["raw_comments"],
             "kept": len(posts), "collected_at": sent.now_utc()},
            upsert=True)
        print(f"  videos {info['videos']}, raw comments "
              f"{info['raw_comments']}, kept {len(posts)}")
        processed += 1
    return processed


async def score(db, nits):
    done = {d["nit_code"] for d in await db["sentiment_collection"].find(
        {"status": "done"}, {"nit_code": 1}).to_list(length=200)}
    missing = [n["code"] for n in nits if n["code"] not in done]
    if missing:
        print(f"Not scoring yet: {len(missing)} NITs have no stored "
              f"comments: {', '.join(missing)}\nRun `collect` again.")
        return False

    print(f"\nLoading the scorer ({', '.join(sent.MODEL_NAMES)})...")
    print(f"Scorer in use: {sent.scorer_name()}")

    raws = []
    for nit in nits:
        posts = await db["sentiment_posts"].find(
            {"nit_code": nit["code"]}, {"_id": 0}).to_list(length=20000)
        raws.append(sent.summarise_nit(nit["code"], nit["name"], posts))
        print(f"  scored {nit['code']}: {len(posts)} comments")

    docs = sent.finalize_scores(raws)

    backup = db["nit_sentiment_vader_backup"]
    if await backup.count_documents({}) == 0:
        old = await db["nit_sentiment"].find({}, {"_id": 0}).to_list(length=100)
        if old:
            await backup.insert_many(old)
            print(f"Backed up {len(old)} old documents to "
                  "nit_sentiment_vader_backup")
    for doc in docs:
        await db["nit_sentiment"].replace_one(
            {"nit_code": doc["nit_code"]}, doc, upsert=True)

    docs.sort(key=lambda d: d["measured_overall"], reverse=True)
    print(f"\n{'code':<8}{'measured':>9}{'raw':>7}{'place':>7}{'campus':>7}"
          f"{'fac':>6}{'posts':>7}  note")
    for d in docs:
        note = "LOW EVIDENCE" if d["low_evidence"] else ""
        print(f"{d['nit_code']:<8}{d['measured_overall']:>9}"
              f"{d['overall_score_raw']:>7}{d['measured_placement']:>7}"
              f"{d['measured_campus']:>7}{d['measured_faculty']:>6}"
              f"{d['posts_analysed']:>7}  {note}")
    policy = docs[0]["ranking_policy"]
    if policy == "neutral":
        print(f"\nRanking policy: neutral. overall_score = "
              f"{docs[0]['overall_score']} for every NIT; the measured "
              "scores above are for display only.")
    else:
        print("\nRanking policy: measured. The scores above are used in "
              "the ranking.")
    print(f"Wrote {len(docs)} nit_sentiment documents. "
          "Run `python audit_sentiment.py` to check them.")
    return True


async def run(mode, limit, redo):
    client = AsyncIOMotorClient(MONGODB_URL)
    db = client[DATABASE_NAME]
    try:
        await ensure_indexes(db)
        nits = await get_all_nits(db)
        print(f"Found {len(nits)} NITs\n")
        if redo:
            for code in redo:
                await db["sentiment_posts"].delete_many({"nit_code": code})
                await db["sentiment_collection"].delete_many(
                    {"nit_code": code})
                print(f"Forgot stored comments of {code}")
        if mode in ("collect", "all"):
            await gate_step(db)
            await collect(db, nits, limit)
        if mode in ("score", "all"):
            await score(db, nits)
    finally:
        client.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("mode", nargs="?", default="all",
                    choices=["collect", "score", "all"])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--redo", type=lambda s: [c for c in s.split(",") if c],
                    default=[])
    args = ap.parse_args()
    asyncio.run(run(args.mode, args.limit, args.redo))
