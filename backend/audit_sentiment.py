"""
ASCENT - Sentiment audit (read-only).

Reads nit_sentiment and gate_difficulty from MongoDB and prints
the facts a panel will ask about the sentiment factor (F3):
how many posts each NIT score rests on, which scores are fallback
defaults, how wide the scores are, whether the stored sample posts
are about the NIT at all, and how much F3 moves the final result.

It does not write to the database or to any file.

Usage (from the backend folder):
    python audit_sentiment.py
"""

import re
from collections import Counter

from pymongo import MongoClient

MONGODB_URL = "mongodb://localhost:27017"
DATABASE_NAME = "ascent_db"
LOW_POSTS = 60          # fewer posts than this = weak evidence
F3_MAX = 15.0           # F3 is (score / 10) * 15

# Words that mark a comment about the video or channel, not the NIT.
VIDEO_TALK = re.compile(
    r"\b(video|vlog|channel|subscribe|subscribed|thanks? (bro|sir|bhai)|"
    r"nice video|great video|good video|keep it up|views?|like and share)\b",
    re.I,
)
# Page chrome that a scraper can pick up from a forum page.
PAGE_CHROME = re.compile(
    r"(sign ?up|log ?in|cookie|privacy policy|terms of (use|service)|"
    r"all rights reserved|copyright|advertisement|follow us|download the app)",
    re.I,
)
NOISE_WORDS = {"nit", "national", "institute", "of", "technology", "the", "and"}


def ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    r = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(x, y):
    if len(x) < 4:
        return None
    rx, ry = ranks(x), ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return None if den == 0 else num / den


def name_tokens(name):
    words = re.findall(r"[a-z]+", name.lower())
    return [w for w in words if w not in NOISE_WORDS and len(w) > 2]


def mentions_nit(text, name):
    low = text.lower()
    return any(t in low for t in name_tokens(name))


def pct(a, b):
    return "n/a" if b == 0 else f"{100 * a / b:.0f}%"


def measured(d, key):
    """Measured value if the document has one, else the app value."""
    return d.get("measured_" + key, d.get(key + "_score" if key != "overall"
                                           else "overall_score"))


def main():
    db = MongoClient(MONGODB_URL)[DATABASE_NAME]
    docs = list(db["nit_sentiment"].find({}, {"_id": 0}))
    gate = list(db["gate_difficulty"].find({}, {"_id": 0}))

    print("=" * 70)
    print(f"NIT sentiment records: {len(docs)}")
    print("=" * 70)
    if not docs:
        print("No records. Nothing to audit.")
        return

    docs.sort(key=lambda d: measured(d, "overall") or 0, reverse=True)
    print(f"{'code':<8}{'measured':>9}{'raw':>7}{'place':>7}{'campus':>7}"
          f"{'fac':>6}{'posts':>7}{'videos':>7}  flags")
    for d in docs:
        n = d.get("posts_analysed", 0)
        p, c, f = (measured(d, "placement"), measured(d, "campus"),
                   measured(d, "faculty"))
        tc = d.get("topic_counts") or {}
        flags = []
        if n == 0:
            flags.append("FALLBACK-DEFAULT")
        elif n < LOW_POSTS:
            flags.append(f"LOW(<{LOW_POSTS})")
        if d.get("low_evidence"):
            flags.append("LOW-EVIDENCE")
        thin = [t for t, v in tc.items() if v < 10]
        if thin:
            flags.append("THIN-TOPIC:" + ",".join(thin))
        print(f"{str(d.get('nit_code')):<8}{measured(d, 'overall'):>9}"
              f"{d.get('overall_score_raw', '-')!s:>7}"
              f"{p!s:>7}{c!s:>7}{f!s:>6}{n:>7}"
              f"{d.get('videos_used', '-')!s:>7}  {' '.join(flags)}")

    real = [d for d in docs if d.get("posts_analysed", 0) > 0]
    fallback = [d for d in docs if d.get("posts_analysed", 0) == 0]
    low = [d for d in real if d["posts_analysed"] < LOW_POSTS]
    scorers = Counter(d.get("scorer", "vader (old pipeline)") for d in docs)

    pol = Counter(d.get("ranking_policy", "measured (old pipeline)")
                  for d in docs)
    print(f"\nRanking policy: {dict(pol)}")
    app_vals = sorted({d["overall_score"] for d in docs})
    print(f"overall_score the app reads: {app_vals[:6]}"
          f"{' ...' if len(app_vals) > 6 else ''}")

    print("\n--- Evidence behind the scores ---")
    print(f"NITs with a fallback default (0 posts): {len(fallback)} of {len(docs)}")
    print(f"NITs with fewer than {LOW_POSTS} posts: {len(low)} of {len(real)} real")
    print(f"Scorer used: {dict(scorers)}")
    shifts = [abs(measured(d, "overall") - d["overall_score_raw"])
              for d in real if "overall_score_raw" in d]
    if shifts:
        print(f"Shrinkage moved overall by mean {sum(shifts)/len(shifts):.2f}, "
              f"max {max(shifts):.2f} points (thin NITs move most).")
    if real:
        counts = sorted(d["posts_analysed"] for d in real)
        print(f"Posts per NIT: min {counts[0]}, median "
              f"{counts[len(counts) // 2]}, max {counts[-1]}")

    print("\n--- Spread of scores ---")
    allv = [measured(d, "overall") for d in docs]
    realv = [measured(d, "overall") for d in real]
    appv = [d["overall_score"] for d in docs]
    print(f"Measured, all NITs : min {min(allv)}, max {max(allv)}, "
          f"range {max(allv) - min(allv):.1f} points out of 10")
    if realv:
        m = sum(realv) / len(realv)
        sd = (sum((v - m) ** 2 for v in realv) / len(realv)) ** 0.5
        print(f"Real only: min {min(realv)}, max {max(realv)}, "
              f"mean {m:.2f}, sd {sd:.2f}")
        print(f"In the app, F3 moves the final result by at most "
              f"{(max(appv) - min(appv)) / 10 * F3_MAX:.1f} marks of 100 "
              f"between best and worst NIT (F3 max is {F3_MAX:.0f}).")
        print(f"The measured scores alone would move it by "
              f"{(max(allv) - min(allv)) / 10 * F3_MAX:.1f} marks.")
        rho = spearman([d["posts_analysed"] for d in real], realv)
        if rho is not None:
            print(f"Rank correlation, posts vs score: {rho:+.2f} "
                  f"(far from 0 = score depends on how famous the NIT is)")

    print("\n--- Stored sample posts (up to 15 per NIT) ---")
    all_texts, src = [], Counter()
    tot = on_topic = video = chrome = pos = 0
    for d in real:
        for s in d.get("sample_posts", []):
            t = s.get("text", "")
            all_texts.append(t.strip().lower())
            src[s.get("source", "?")] += 1
            tot += 1
            on_topic += mentions_nit(t, d.get("nit_name", ""))
            video += bool(VIDEO_TALK.search(t))
            chrome += bool(PAGE_CHROME.search(t))
            pos += s.get("sentiment_score", 0) > 0.05
    print(f"Samples checked: {tot}  |  by source: {dict(src)}")
    print(f"Name the NIT in the text: {pct(on_topic, tot)} (comments under an NIT video need not name it)")
    print(f"Talk about the video/channel instead: {pct(video, tot)}")
    print(f"Look like website page text: {pct(chrome, tot)}")
    print(f"Scored positive (> 0.05): {pct(pos, tot)}")
    dup = Counter(all_texts)
    repeated = {t: n for t, n in dup.items() if n > 1 and t}
    print(f"Texts that appear more than once: {len(repeated)} "
          f"({sum(repeated.values())} samples)")
    for t, n in sorted(repeated.items(), key=lambda x: -x[1])[:3]:
        print(f"   x{n}: {t[:90]}")

    print("\n--- Five samples that do NOT name the NIT ---")
    shown = 0
    for d in real:
        for s in d.get("sample_posts", []):
            t = s.get("text", "")
            if not mentions_nit(t, d.get("nit_name", "")):
                print(f"[{d['nit_code']}] ({s.get('source')}, "
                      f"{s.get('sentiment_score')}) {t[:110]!r}")
                shown += 1
                if shown == 5:
                    break
        if shown == 5:
            break

    print("\n" + "=" * 70)
    print(f"GATE difficulty records: {len(gate)}")
    print("=" * 70)
    for g in sorted(gate, key=lambda x: x.get("year", 0)):
        print(f"GATE {g.get('year')}: difficulty {g.get('difficulty_score')} "
              f"({g.get('label')}), posts {g.get('posts_analysed')}, "
              f"source {g.get('source')}")
    print("Note: the 5 factors do not use the GATE difficulty score; in the "
          "files checked only phase3_backtest.py reads it.")


if __name__ == "__main__":
    main()
