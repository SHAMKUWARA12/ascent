"""
ASCENT - Compare sentiment scorers without hand-labelled data.

There is no ground-truth label for NIT comments, so this script does not
claim an accuracy number. It runs VADER, each transformer, and the
ensemble on the same comments and reports four checks that need no
labelling:

  1. Label mapping of every model (negative / neutral / positive).
  2. Share of negative / neutral / positive per scorer, split by
     language group. A scorer that calls almost every Hinglish comment
     neutral cannot read Hinglish.
  3. Cue test. Comments that carry only positive cues (e.g. "zabardast",
     thumbs-up) or only negative cues (e.g. "bakwas", thumbs-down)
     get an expected direction. Cue words that VADER's slang list
     already contains are left out so the test is not tilted to VADER.
     Cue comments are easier than average, so read it as a floor.
  4. Agreement between scorers (rank correlation) and the comments on
     which the ensemble and VADER disagree most, for a quick look.

Usage (from the backend folder):
    python eval_sentiment_models.py                 # the 464 stored samples
    python eval_sentiment_models.py --source posts --n 1500
    python eval_sentiment_models.py --models cardiffnlp/twitter-xlm-roberta-base-sentiment
"""

import argparse
import random
import re

from pymongo import MongoClient

import app.sentiment as sent

MONGODB_URL = "mongodb://localhost:27017"
DATABASE_NAME = "ascent_db"
BAND = 0.25   # |score| below this counts as neutral

POS_CUES = ["zabardast", "jabardast", "shandar", "lajawab", "kamaal",
            "badiya", "bahut accha", "bahut acha",
            "👍", "❤", "😍", "💯", "🥰", "😊"]
NEG_CUES = ["bakwas", "faltu", "ghatiya", "kharab", "bekaar", "bahut bura",
            "👎", "😡", "🤮", "😠", "🤬", "😤"]

_HINGLISH = {"hai", "hain", "nahi", "nhi", "ka", "ki", "ke", "bhai",
             "bhaiya", "kya", "toh", "aur", "mein", "me", "ko", "hota",
             "hoti", "bahut", "accha", "acha", "ab", "abhi", "yaar", "hi",
             "tha", "thi", "raha", "rahi", "liye", "bohot", "kaisa",
             "kaise", "lekin", "par", "sab", "log", "mast", "bekar", "bekaar",
             "achha", "bakwas", "zabardast", "khana", "padhai", "kharab",
             "badhiya", "badiya", "faltu", "ghatiya"}


def language_group(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    if letters and sum("ऀ" <= c <= "ॿ" for c in letters) \
            / len(letters) >= 0.3:
        return "devanagari"
    words = re.findall(r"[a-z]+", text.lower())
    if sum(w in _HINGLISH for w in words) >= 2:
        return "hinglish"
    return "english"


def klass(score: float) -> str:
    return "pos" if score > BAND else "neg" if score < -BAND else "neu"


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


def cue_items(texts):
    """Indices of comments with only positive or only negative cues."""
    out = {"pos": [], "neg": []}
    for i, t in enumerate(texts):
        low = t.lower()
        p = any(c in low for c in POS_CUES)
        n = any(c in low for c in NEG_CUES)
        if p and not n:
            out["pos"].append(i)
        elif n and not p:
            out["neg"].append(i)
    return out


def analyse(texts, scores, show=12):
    """scores: dict scorer name -> list of floats (same order as texts)."""
    names = list(scores)
    groups = [language_group(t) for t in texts]

    print("\n== Share of comments called negative / neutral / positive ==")
    print(f"(neutral = score between -{BAND} and +{BAND})")
    for g in ("hinglish", "devanagari", "english", "all"):
        idx = [i for i, x in enumerate(groups) if g == "all" or x == g]
        if not idx:
            continue
        print(f"\n{g} ({len(idx)} comments)")
        for n in names:
            c = {"neg": 0, "neu": 0, "pos": 0}
            for i in idx:
                c[klass(scores[n][i])] += 1
            print(f"  {n[:48]:<48} neg {100*c['neg']/len(idx):>3.0f}%  "
                  f"neu {100*c['neu']/len(idx):>3.0f}%  "
                  f"pos {100*c['pos']/len(idx):>3.0f}%")

    cues = cue_items(texts)
    print("\n== Cue test (expected direction from emoji / Hinglish words) ==")
    print(f"positive-cue comments: {len(cues['pos'])}, "
          f"negative-cue comments: {len(cues['neg'])}")
    if len(cues["pos"]) + len(cues["neg"]) < 20:
        print("Too few cue comments for a stable number; read as a hint.")
    for n in names:
        right = wrong = neutral = 0
        for want, idx in (("pos", cues["pos"]), ("neg", cues["neg"])):
            for i in idx:
                k = klass(scores[n][i])
                if k == want:
                    right += 1
                elif k == "neu":
                    neutral += 1
                else:
                    wrong += 1
        tot = right + wrong + neutral
        if tot:
            print(f"  {n[:48]:<48} right {100*right/tot:>3.0f}%  "
                  f"neutral {100*neutral/tot:>3.0f}%  "
                  f"wrong way {100*wrong/tot:>3.0f}%")

    if len(names) > 1:
        print("\n== Agreement (Spearman rank correlation) ==")
        for a in range(len(names)):
            for b in range(a + 1, len(names)):
                print(f"  {names[a][:30]:<30} vs {names[b][:30]:<30} "
                      f"{spearman(scores[names[a]], scores[names[b]]):+.2f}")

    ens = next((n for n in names if n.startswith("ensemble")), None)
    vad = "vader" if "vader" in scores else None
    if ens and vad:
        gap = sorted(range(len(texts)),
                     key=lambda i: -abs(scores[ens][i] - scores[vad][i]))
        print(f"\n== {show} comments where ensemble and VADER disagree most ==")
        for i in gap[:show]:
            print(f"  ens {scores[ens][i]:+.2f}  vader {scores[vad][i]:+.2f}"
                  f"  [{groups[i]}] {texts[i][:100]!r}")


def load_texts(source, n):
    db = MongoClient(MONGODB_URL)[DATABASE_NAME]
    if source == "posts":
        docs = list(db["sentiment_posts"].find({}, {"_id": 0, "text": 1}))
        texts = [d["text"] for d in docs]
    else:
        texts = [s["text"] for d in db["nit_sentiment"].find({}, {"_id": 0})
                 for s in d.get("sample_posts", [])]
    texts = [sent.clean_text(t) for t in texts]
    texts = sorted({t for t in texts if len(t) >= 8})
    random.Random(0).shuffle(texts)
    return texts[:n]


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--source", choices=["samples", "posts"],
                    default="samples")
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--models", default=",".join(sent.MODEL_NAMES))
    args = ap.parse_args()

    texts = load_texts(args.source, args.n)
    print(f"Comments loaded: {len(texts)} (source: {args.source})")
    if not texts:
        print("Nothing to evaluate.")
        return

    scores = {"vader": sent.VaderScorer().scores(texts)}
    loaded = []
    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        try:
            m = sent.TransformerScorer(name)
        except Exception as exc:
            print(f"Could not load {name}: {str(exc)[:150]}")
            continue
        flag = " (order ASSUMED neg,neu,pos - check the cue test)" \
            if m.assumed_labels else ""
        print(f"Loaded {name}: index -> class {m.index_to_class}{flag}")
        loaded.append(m)
        scores[name] = m.scores(texts)
    if len(loaded) > 1:
        scores["ensemble: " + " + ".join(m.name.split("/")[-1]
                                         for m in loaded)] = [
            sum(c) / len(c) for c in zip(*(scores[m.name] for m in loaded))]
    if not loaded:
        print("No transformer loaded. Install torch and transformers first.")
    analyse(texts, scores)


if __name__ == "__main__":
    main()
