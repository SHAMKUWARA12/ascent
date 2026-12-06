"""
ASCENT - Is the sentiment factor (F3) reproducible? (read-only)

F3 would be useless if the NIT scores were mostly noise. There is no
ground truth to compare with, but there is a label-free test:

  Split each NIT's stored comments into two halves, score each half
  on its own, and check whether the two halves rank the 31 NITs the
  same way. If they do, the scores measure something stable about the
  NIT. If they do not, the differences between NITs are chance.

Two ways of splitting are used:
  * by comment  - random halves of comments;
  * by video    - random halves of videos. Comments under one video
                  share the video's mood and the vlogger's audience, so
                  this split is the stricter one and the one to quote.

The reliability printed is the Spearman rank correlation between the two
halves, stepped up to full length with the Spearman-Brown formula
2r / (1 + r). About 0.7 or more is good, 0.5 to 0.7 is moderate, below
0.5 the NIT ordering is mostly noise.

Five ways of turning comments into a score are compared. 'all' averages
every comment, including the neutral ones; 'opinion' averages only
comments the models call clearly positive or negative (|score| > 0.25).
K is the shrinkage strength (see sentiment.finalize_scores).

Nothing is written to MongoDB or to any file. It needs the stored
comments (run_sentiment.py collect) and the sentiment models, and takes
about 5 to 10 minutes on a CPU.

Usage (from the backend folder):
    python sentiment_reliability.py
"""

import random

from pymongo import MongoClient

import app.sentiment as sent

MONGODB_URL = "mongodb://localhost:27017"
DATABASE_NAME = "ascent_db"
BAND = 0.25
SPLITS = 100
TOPICS = list(sent.TOPIC_WEIGHTS)

METHODS = [
    ("A  all comments, K=25 (current)", "all", 25),
    ("B  all comments, K=10", "all", 10),
    ("C  all comments, no shrinkage", "all", 0),
    ("D  opinion only, K=10", "opinion", 10),
    ("E  opinion only, no shrinkage", "opinion", 0),
]


def to_ten(x):
    return (x + 1) / 2 * 10


def spearman(x, y):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r, i = [0.0] * len(v), 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    rx, ry = ranks(x), ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx)
           * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else float("nan")


def overall_scores(nits, mode, k):
    """nits: {code: list of (score, topics, video)}. Returns {code: 0..10}.

    Same recipe as sentiment.finalize_scores: per-topic mean, pulled toward
    the all-NIT mean of that topic by k comments, weighted 0.5/0.3/0.2."""
    raw, cnt = {}, {}
    for code, items in nits.items():
        for t in TOPICS:
            vals = [s for s, tp, _ in items if t in tp
                    and (mode == "all" or abs(s) > BAND)]
            cnt[code, t] = len(vals)
            raw[code, t] = to_ten(sum(vals) / len(vals)) if vals else None
    prior = {}
    for t in TOPICS:
        v = [raw[c, t] for c in nits if raw[c, t] is not None]
        prior[t] = sum(v) / len(v) if v else sent.FALLBACK_SCORE
    out = {}
    for code in nits:
        total = 0.0
        for t in TOPICS:
            s, n = raw[code, t], cnt[code, t]
            val = prior[t] if s is None else (n * s + k * prior[t]) / (n + k)
            total += sent.TOPIC_WEIGHTS[t] * val
        out[code] = total
    return out


def split_half(nits, by, rng):
    a, b = {}, {}
    for code, items in nits.items():
        if by == "video":
            vids = sorted({v for _, _, v in items})
            rng.shuffle(vids)
            half = set(vids[:len(vids) // 2])
            a[code] = [x for x in items if x[2] in half]
            b[code] = [x for x in items if x[2] not in half]
        else:
            idx = list(range(len(items)))
            rng.shuffle(idx)
            h = len(idx) // 2
            a[code] = [items[i] for i in idx[:h]]
            b[code] = [items[i] for i in idx[h:]]
    return a, b


def reliability(nits, mode, k, by, splits=SPLITS, seed=0):
    rng = random.Random(seed)
    rs = []
    for _ in range(splits):
        a, b = split_half(nits, by, rng)
        sa, sb = overall_scores(a, mode, k), overall_scores(b, mode, k)
        codes = sorted(nits)
        r = spearman([sa[c] for c in codes], [sb[c] for c in codes])
        if r == r:  # not NaN
            rs.append(r)
    if not rs:
        return float("nan")
    r = sum(rs) / len(rs)
    return 2 * r / (1 + r) if r > -1 else float("nan")


def verdict(r):
    if r != r:
        return "n/a"
    return "good" if r >= 0.7 else "moderate" if r >= 0.5 else "weak"


def sd(vals):
    m = sum(vals) / len(vals)
    return (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5


def build(posts, scores):
    nits = {}
    for p, s in zip(posts, scores):
        nits.setdefault(p["nit_code"], []).append(
            (s, sent.topics_of(p["text"]), p.get("video_id", "")))
    return nits


def report(nits):
    allitems = [x for v in nits.values() for x in v]
    n = len(allitems)
    neutral = sum(abs(s) <= BAND for s, _, _ in allitems)
    tagged = sum(bool(tp) for _, tp, _ in allitems)
    print(f"\nComments: {n} over {len(nits)} NITs")
    print(f"Neutral (|score| <= {BAND}): {100 * neutral / n:.0f}%   "
          f"mention a topic: {100 * tagged / n:.0f}%")
    for t in TOPICS:
        c = sorted(sum(t in tp for _, tp, _ in v) for v in nits.values())
        print(f"  {t:<10} comments per NIT: min {c[0]}, "
              f"median {c[len(c) // 2]}, max {c[-1]}")

    print(f"\n{'method':<36}{'sd of NIT':>10}{'comment-split':>15}"
          f"{'video-split':>13}   verdict (video split)")
    print(f"{'':<36}{'scores':>10}{'reliability':>15}{'reliability':>13}")
    for name, mode, k in METHODS:
        full = overall_scores(nits, mode, k)
        rc = reliability(nits, mode, k, "comment")
        rv = reliability(nits, mode, k, "video")
        print(f"{name:<36}{sd(list(full.values())):>10.2f}{rc:>15.2f}"
              f"{rv:>13.2f}   {verdict(rv)}")
    print("\nsd of NIT scores is on the 0-10 scale. F3 = score / 10 * 15, so "
          "one point of score is 1.5 marks of the 100.")
    print("Quote the video-split column. The comment-split can look good "
          "even when the NIT difference is only the mood of a few videos, "
          "because both halves then contain comments from the same videos.")
    print("A method with high reliability but a tiny sd still separates "
          "NITs only slightly.")


def main():
    db = MongoClient(MONGODB_URL)[DATABASE_NAME]
    posts = list(db["sentiment_posts"].find(
        {}, {"_id": 0, "nit_code": 1, "video_id": 1, "text": 1}))
    if not posts:
        print("No stored comments. Run `python run_sentiment.py collect`.")
        return
    print(f"Scoring {len(posts)} comments with {sent.scorer_name()}")
    print("This takes several minutes...")
    scores = sent.score_texts([p["text"] for p in posts])
    report(build(posts, scores))


if __name__ == "__main__":
    main()
