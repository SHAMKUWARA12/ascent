"""
ASCENT - Sentiment module (factor F3: student sentiment about each NIT)

What this module does
---------------------
1. Finds YouTube videos about one NIT (the video TITLE must name that
   NIT) and reads the top comments under them.
2. Cleans the comments: removes spam, advertisements, duplicates,
   admission questions and pure praise of the video.
3. Scores each comment with a multilingual transformer ensemble that
   understands English, Hindi and romanised Hinglish. The English-only
   VADER scorer stays as an automatic fallback.
4. Tags each comment with the topics it talks about (placements,
   campus life, faculty) and builds one score per topic.
5. Shrinks each score toward the all-NIT average according to how
   many comments it rests on, so an NIT with few comments cannot sit
   at the top or the bottom by chance (see finalize_scores).
6. Stores the measured scores, but by default ranks every NIT with the
   same neutral value (RANKING_POLICY), because the NIT differences
   were not reproducible when tested (sentiment_reliability.py).

Why a transformer ensemble
--------------------------
VADER is a word list for English. Most comments are Hinglish
("hostel bekar hai, placement mast hai"), which VADER cannot read.
On a Hinglish YouTube test set the author of the shae2977 model reports
weighted F1 0.67 for that model against 0.39 for VADER (self-reported
on the author's own test set). Published benchmarks agree that
transformers beat word lists and plain English BERT on Hinglish
(HingBERT paper, Nayak and Joshi 2022; Patil et al. 2023; SemEval-2020
Task 9, where BERT-like models and ensembles were the most successful).
Two models are averaged because published Hinglish models can fail
badly outside their training data (Rahul and Adebayo 2026), and
because an error of one model is then diluted by the other.

Public functions used by other files are unchanged:
get_sentiment_score, is_noise_post, filter_opinion_posts,
calculate_gate_difficulty. The nit_sentiment documents keep the same
fields (overall_score, placement_score, campus_score, faculty_score,
posts_analysed, label, sample_posts, ...) plus new evidence fields.
"""

import hashlib
import os
import re
import time
import unicodedata
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()

# ── Settings ───────────────────────────────────────────────

DEFAULT_MODELS = (
    "cardiffnlp/twitter-xlm-roberta-base-sentiment,"
    "shae2977/xlm-roberta-hinglish-sentiment-analysis"
)
# Comma separated Hugging Face model names. Set SENTIMENT_MODELS to
# change the ensemble, or SENTIMENT_BACKEND=vader to force VADER.
MODEL_NAMES = [
    m.strip()
    for m in os.getenv("SENTIMENT_MODELS", DEFAULT_MODELS).split(",")
    if m.strip()
]
FORCE_VADER = os.getenv("SENTIMENT_BACKEND", "").strip().lower() == "vader"
# Romanised Hinglish comments are scored only by these models. The other
# models are blind to them (cardiffnlp called 90% of 695 Hinglish
# comments neutral), so averaging them in would pull every Hinglish-heavy
# NIT toward the middle. English and Devanagari comments use all models.
HINGLISH_MODELS = [
    m.strip()
    for m in os.getenv(
        "SENTIMENT_HINGLISH_MODELS",
        "shae2977/xlm-roberta-hinglish-sentiment-analysis").split(",")
    if m.strip()
]

MAX_TOKENS = 128
BATCH_SIZE = 32

MAX_VIDEOS = 12          # videos used per NIT
MAX_PER_VIDEO = 60       # kept comments per video (one video cannot dominate)
COMMENTS_PER_CALL = 100  # commentThreads page size (1 quota unit)
SEARCH_RESULTS = 15      # results per search call (100 quota units)

SHRINK_K = 25            # a topic score counts as K extra comments at the prior
TOPIC_WEIGHTS = {"placement": 0.5, "campus": 0.3, "faculty": 0.2}
FALLBACK_SCORE = 6.0     # only used when no NIT has any comment on a topic
LOW_EVIDENCE_POSTS = 60  # fewer scored comments than this is flagged

SOURCE_LABEL = "YouTube comments"

# How the sentiment score enters the ranking (factor F3).
#   neutral  - every NIT gets NEUTRAL_SCORE. The measured scores are stored
#              and shown, but not used to rank. This is the default
#              because sentiment_reliability.py found the NIT differences
#              in YouTube comments are not reproducible (video-split
#              reliability 0.00 for the current method, 0.13 at best, on
#              6,231 comments; 0.5 is the minimum for ranking).
#   measured - the measured scores are used (set SENTIMENT_RANKING=measured
#              before `python run_sentiment.py score`).
RANKING_POLICY = os.getenv("SENTIMENT_RANKING", "neutral").strip().lower()
if RANKING_POLICY not in ("neutral", "measured"):
    RANKING_POLICY = "neutral"
NEUTRAL_SCORE = 6.0  # same value recommend.py uses when a NIT has no data
MEASURED_RELIABILITY = 0.0  # video-split, method A, 6 Dec 2026
RANKING_NOTE = (
    "Sentiment differences between NITs were not reproducible across "
    "videos (reliability about 0 on a 0-1 scale; 0.5 is the minimum for "
    "ranking), so every NIT gets the same neutral weight in the ranking. "
    "The measured score is shown for information only."
)


def now_utc():
    return datetime.now(timezone.utc)


# ── Text cleaning ──────────────────────────────────────────

_URL = re.compile(r"https?://\S+|www\.\S+", re.I)
_HANDLE = re.compile(r"@\w+")
_STAMP = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_REPEAT = re.compile(r"(.)\1{3,}")
_SPACES = re.compile(r"\s+")


def clean_text(text: str) -> str:
    """Normalise a raw comment for scoring. Emoji are kept."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _URL.sub(" ", t)
    t = _HANDLE.sub(" ", t)
    t = _STAMP.sub(" ", t)
    t = _REPEAT.sub(r"\1\1", t)  # "sooooo" -> "soo"
    return _SPACES.sub(" ", t).strip()


def text_hash(text: str) -> str:
    """Hash of the comment with case, spaces and punctuation removed."""
    flat = re.sub(r"[\W_]+", "", clean_text(text).lower())
    return hashlib.sha1(flat.encode("utf-8")).hexdigest()


# ── Language group ─────────────────────────────────────────

_HINGLISH_WORDS = {
    "hai", "hain", "nahi", "nhi", "ka", "ki", "ke", "bhai", "bhaiya",
    "kya", "toh", "aur", "mein", "ko", "hota", "hoti", "bahut", "accha",
    "acha", "ab", "abhi", "yaar", "tha", "thi", "raha", "rahi", "liye",
    "bohot", "kaisa", "kaise", "lekin", "sab", "mast", "bekar", "bekaar",
    "achha", "bakwas", "zabardast", "khana", "padhai", "kharab",
    "badhiya", "badiya", "faltu", "ghatiya",
}


def language_group(text: str) -> str:
    """'devanagari', 'hinglish' (romanised Hindi mixed with English, at
    least two Hindi words) or 'english'. A simple word-list check."""
    letters = [c for c in text if c.isalpha()]
    if letters and sum("\u0900" <= c <= "\u097f" for c in letters) \
            / len(letters) >= 0.3:
        return "devanagari"
    words = re.findall(r"[a-z]+", text.lower())
    if sum(w in _HINGLISH_WORDS for w in words) >= 2:
        return "hinglish"
    return "english"


# ── Scorers ────────────────────────────────────────────────

_NEG, _NEU, _POS = 0, 1, 2


def map_labels(id2label: dict) -> dict:
    """Map a model's output index to 0 negative, 1 neutral, 2 positive.

    Names such as negative / neutral / positive are read directly.
    Names such as LABEL_0..LABEL_2 are taken in the order negative,
    neutral, positive (the order the model card of the Hinglish model
    states). Anything else raises ValueError so the model is skipped
    instead of silently scoring with swapped classes.
    """
    out = {}
    for idx, name in id2label.items():
        n = str(name).strip().lower()
        if n.startswith("neg"):
            k = _NEG
        elif n.startswith("neu"):
            k = _NEU
        elif n.startswith("pos"):
            k = _POS
        elif re.fullmatch(r"label_?\d+", n):
            k = int(re.sub(r"\D", "", n))
        else:
            raise ValueError(f"unknown label name {name!r}")
        out[int(idx)] = k
    if sorted(out.values()) != [0, 1, 2]:
        raise ValueError(f"labels do not cover neg/neu/pos: {id2label}")
    return out


def labels_are_assumed(id2label: dict) -> bool:
    return any(re.fullmatch(r"label_?\d+", str(v).strip().lower())
               for v in id2label.values())


class TransformerScorer:
    """One Hugging Face sequence-classification model (3 classes)."""

    def __init__(self, name: str):
        import torch
        from transformers import (AutoModelForSequenceClassification,
                                  AutoTokenizer)
        self.name = name
        self._torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(name)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            name).eval()
        cfg = self.model.config.id2label
        self.index_to_class = map_labels(cfg)
        self.assumed_labels = labels_are_assumed(cfg)

    def probs(self, texts):
        """Return (p_negative, p_neutral, p_positive) for each text."""
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        result = [None] * len(texts)
        for start in range(0, len(order), BATCH_SIZE):
            idx = order[start:start + BATCH_SIZE]
            enc = self.tokenizer([texts[i] for i in idx], padding=True,
                                 truncation=True, max_length=MAX_TOKENS,
                                 return_tensors="pt")
            with self._torch.no_grad():
                p = self._torch.softmax(self.model(**enc).logits, dim=-1)
            for i, row in zip(idx, p.tolist()):
                v = [0.0, 0.0, 0.0]
                for col, cls in self.index_to_class.items():
                    v[cls] = row[col]
                result[i] = tuple(v)
        return result

    def scores(self, texts):
        return [p[_POS] - p[_NEG] for p in self.probs(texts)]


_vader = None


def _vader_analyser():
    """VADER with Indian slang additions (single words only: VADER
    reads one word at a time, so multi-word entries never matched)."""
    global _vader
    if _vader is None:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        _vader = SentimentIntensityAnalyzer()
        _vader.lexicon.update({
            "🔥": 2.5, "📈": 1.8, "op": 2.0, "mast": 2.0, "badhiya": 2.0,
            "solid": 2.2, "worth": 1.5, "topnotch": 3.0, "waste": -2.5,
            "bekar": -2.0, "ganda": -2.0, "chalu": -1.0,
            "underrated": 1.5, "overrated": -1.5,
        })
    return _vader


class VaderScorer:
    name = "vader"

    def scores(self, texts):
        a = _vader_analyser()
        return [a.polarity_scores(t)["compound"] for t in texts]


class Ensemble:
    """Average of (p_positive - p_negative) over several scorers.

    With hinglish_names set, a romanised-Hinglish comment is scored only
    by those scorers (all scorers if none of them is loaded); every
    other comment is scored by all scorers."""

    def __init__(self, scorers, label, hinglish_names=None):
        self.scorers = scorers
        self.label = label
        self.hinglish_names = set(hinglish_names or [])

    def _routes(self, texts):
        """For each scorer, the indices of the texts it scores."""
        names = [getattr(s, "name", "") for s in self.scorers]
        route = (len(self.scorers) > 1 and
                 any(n in self.hinglish_names for n in names))
        groups = ([language_group(t) for t in texts] if route else None)
        use = []
        for name in names:
            if groups is None:
                use.append(list(range(len(texts))))
            else:
                ok = name in self.hinglish_names
                use.append([i for i, g in enumerate(groups)
                            if g != "hinglish" or ok])
        return use

    def combine(self, texts, full):
        """Average per-scorer score lists (each covering all texts)."""
        sets = [set(idx) for idx in self._routes(texts)]
        out = []
        for i in range(len(texts)):
            vals = [full[k][i] for k in range(len(self.scorers))
                    if i in sets[k]]
            out.append(sum(vals) / len(vals))
        return out

    def scores(self, texts):
        if not texts:
            return []
        use = self._routes(texts)
        total = [0.0] * len(texts)
        count = [0] * len(texts)
        for scorer, idx in zip(self.scorers, use):
            if not idx:
                continue
            for i, sc in zip(idx, scorer.scores([texts[i] for i in idx])):
                total[i] += sc
                count[i] += 1
        return [t / c for t, c in zip(total, count)]


_scorer = None
_cache = {}


def set_scorer(scorer):
    """Install a scorer (used by tests and by the evaluation script)."""
    global _scorer
    _scorer = scorer
    _cache.clear()


def get_scorer():
    """Load the transformer ensemble once. Falls back to VADER, and
    says so, if nothing can be loaded."""
    global _scorer
    if _scorer is not None:
        return _scorer
    if FORCE_VADER:
        _scorer = Ensemble([VaderScorer()], "vader (forced)")
        return _scorer
    loaded = []
    for name in MODEL_NAMES:
        try:
            loaded.append(TransformerScorer(name))
            print(f"  sentiment model loaded: {name}")
        except Exception as exc:  # missing library, no download, bad labels
            print(f"  WARNING: could not load {name}: {str(exc)[:150]}")
    if loaded:
        label = "ensemble: " + " + ".join(s.name for s in loaded)
        if len(loaded) > 1 and any(s.name in HINGLISH_MODELS
                                   for s in loaded):
            label += " (Hinglish: " + " + ".join(
                s.name for s in loaded if s.name in HINGLISH_MODELS) + " only)"
        _scorer = Ensemble(loaded, label, HINGLISH_MODELS)
    else:
        print("  WARNING: no transformer model available - using VADER "
              "(English only). Install torch and transformers.")
        _scorer = Ensemble([VaderScorer()], "vader (fallback)")
    return _scorer


def scorer_name() -> str:
    return get_scorer().label


def score_texts(texts):
    """Sentiment in -1..+1 for each text (cleaned first, cached)."""
    cleaned = [clean_text(t) for t in texts]
    todo = sorted({c for c in cleaned if c and c not in _cache})
    if todo:
        for c, s in zip(todo, get_scorer().scores(todo)):
            _cache[c] = round(float(s), 4)
    return [_cache.get(c, 0.0) for c in cleaned]


def get_sentiment_score(text: str) -> float:
    """Sentiment of one text, -1 (negative) to +1 (positive)."""
    return score_texts([text])[0]


# ── Comment filtering ──────────────────────────────────────
# Keep only comments that give an opinion about the NIT.

NOISE_PATTERNS = [
    r"\bpercentile\b", r"\brank\b", r"\bcutoff\b", r"\bcut off\b",
    r"\bair\b", r"\bmilega\b", r"\bmilegi\b", r"\bmil sakta\b",
    r"\bpossible hai\b", r"\bews\b.*\bhomestate\b",
    r"^\d+\.?\d*\s*(percentile|rank)",
    r"\bcsab\b", r"\bccmt\b", r"\bjosaa\b", r"\bcounsell?ing\b",
    r"\bwill i get\b", r"\bcan i get\b", r"\bshould i (take|join)\b",
    r"\bwhich is better\b", r"\bchances?\b", r"\bkya karu\b",
]

SPAM_PATTERNS = [
    r"https?://", r"www\.", r"\btelegram\b", r"\bwhats ?app\b",
    r"\bjoin (our|my|the)\b", r"\bsubscribe\b", r"\bfollow me\b",
    r"\bdm (me|for)\b", r"\bpromo\b", r"\bgiveaway\b",
    r"\bcollege (insider )?community\b", r"\bbook a (call|session)\b",
    r"\bguaranteed (admission|seat|placement)\b", r"\b\d{10}\b",
    r"\bcheck (out )?my\b",
]

VIDEO_TALK = re.compile(
    r"\b(video|vlog|channel|informative|thanks?|thank you|keep it up|"
    r"well explained|good content|next video|waiting for)\b", re.I)

QUESTION_CUES = re.compile(
    r"\b(kya|kaise|kaisa|kitna|kitne|kab|kahan|kaun|bhaiya|bhaiyya|"
    r"please|plz|pls|can (you|i)|how (is|do|are|can)|what|which|"
    r"is it|should|will i|safe)\b", re.I)

_NOISE_RE = [re.compile(p, re.I) for p in NOISE_PATTERNS]
_SPAM_RE = [re.compile(p, re.I) for p in SPAM_PATTERNS]


def is_spam(text: str) -> bool:
    return any(p.search(text) for p in _SPAM_RE)


def is_question_only(text: str) -> bool:
    t = text.strip()
    return t.endswith("?") and bool(QUESTION_CUES.search(t))


def is_noise_post(text: str) -> bool:
    """True if a comment carries no opinion about the NIT."""
    t = clean_text(text)
    low = t.lower()
    if len(low) < 12 or len(low.split()) < 3:
        return True
    if sum(c.isdigit() for c in low) / max(len(low), 1) > 0.15:
        return True
    if any(p.search(low) for p in _NOISE_RE):
        return True
    if is_spam(low) or is_question_only(t):
        return True
    # praise of the video itself, unless it also talks about the NIT
    if VIDEO_TALK.search(low) and not topics_of(low):
        return True
    return False


def filter_opinion_posts(posts: list) -> list:
    """Keep only comments likely to hold a real opinion."""
    return [p for p in posts if not is_noise_post(p)]


# ── Topics (English and Hinglish keywords) ─────────────────

_TOPIC_WORDS = {
    "placement": [
        "placement", "placements", "package", "packages", "lpa", "ctc",
        "job", "jobs", "recruit", "recruiter", "recruiters", "recruitment",
        "company", "companies", "internship", "intern", "offer", "offers",
        "salary", "naukri", "campus drive",
    ],
    "campus": [
        "campus", "hostel", "hostels", "mess", "food", "khana",
        "infrastructure", "facility", "facilities", "wifi", "library",
        "canteen", "ragging", "sports", "gym", "weather", "city",
        "location", "room", "rooms", "safe", "safety",
    ],
    "faculty": [
        "faculty", "professor", "professors", "prof", "profs", "teacher",
        "teachers", "teaching", "research", "phd", "academics", "academic",
        "curriculum", "course", "courses", "lab", "labs", "padhai",
        "padhate", "guide", "supervisor",
    ],
}
_TOPIC_RE = {
    topic: re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b",
                      re.I)
    for topic, words in _TOPIC_WORDS.items()
}


def topics_of(text: str) -> set:
    """Topics a comment talks about (it may talk about several)."""
    return {t for t, rx in _TOPIC_RE.items() if rx.search(text)}


# ── NIT names ──────────────────────────────────────────────

_NAME_NOISE = {"national", "institute", "of", "technology", "nit", "the",
               "and", "nits"}
_ALTERNATE_NAMES = {
    "tiruchirappalli": ["trichy", "tiruchi", "nitt"],
    "puducherry": ["pondicherry", "pondy", "karaikal", "nitpy"],
    "allahabad": ["prayagraj", "mnnit"],
    "jaipur": ["mnit"],
    "bhopal": ["manit"],
    "nagpur": ["vnit"],
    "surat": ["svnit"],
    "surathkal": ["nitk"],
    "calicut": ["kozhikode", "nitc"],
    "kurukshetra": ["nitkkr"],
    "durgapur": ["nitdgp"],
    "warangal": ["nitw"],
    "rourkela": ["nitrkl"],
    "jamshedpur": ["nitjsr"],
}
_NIT_WORD = re.compile(r"\bnits?\b|national institute of technology", re.I)


def nit_aliases(nit_name: str, nit_code: str = "") -> list:
    """Words that name this NIT, e.g. ['trichy', 'tiruchirappalli']."""
    words = [w for w in re.findall(r"[a-z]+", (nit_name or "").lower())
             if w not in _NAME_NOISE and len(w) > 2]
    # One-word names ('trichy') are used as they are. Two-word names
    # ('andhra pradesh') use the full phrase and the first word only,
    # because 'pradesh' alone would also match Uttar Pradesh.
    names = [" ".join(words), words[0]] if len(words) > 1 else list(words)
    for w in words:
        names.extend(_ALTERNATE_NAMES.get(w, []))
    code = (nit_code or "").lower()
    if len(code) >= 4:
        names.append(code)
    return sorted(set(names))


def video_is_about(aliases: list, title: str, channel: str = "") -> bool:
    """The video title (or channel) must name the NIT as a whole word,
    and a place name must come together with the word NIT. This keeps
    'IIT Delhi' out of NIT Delhi and 'Surat' out of 'Surathkal'."""
    text = f"{title} {channel}".lower()
    for a in aliases:
        if re.search(r"\b" + re.escape(a) + r"\b", text):
            is_code = a.startswith("nit") or a.endswith("nit")
            if is_code or _NIT_WORD.search(text):
                return True
    return False


# ── YouTube collection (official Data API) ─────────────────
# search.list costs 100 quota units, commentThreads.list 1 unit.
# The free quota is 10,000 units a day.

_youtube_quota_exhausted = False


def get_youtube_client():
    from googleapiclient.discovery import build
    return build("youtube", "v3", developerKey=os.getenv("YOUTUBE_API_KEY"))


def _is_quota_error(exc) -> bool:
    s = str(exc)
    return "quotaExceeded" in s or "rateLimitExceeded" in s


def search_nit_videos(youtube, nit_name, aliases, max_videos=MAX_VIDEOS):
    """Videos whose title names this NIT. Returns (videos, quota_hit)."""
    global _youtube_quota_exhausted
    queries = [
        f"{nit_name} campus hostel mess review",
        f"{nit_name} placements M.Tech review",
        f"{nit_name} alumni faculty honest review",
        f"{nit_name} student life vlog",
    ]
    videos, seen = [], set()
    for q in queries:
        if len(videos) >= max_videos:
            break
        try:
            res = youtube.search().list(
                q=q, part="snippet", type="video",
                maxResults=SEARCH_RESULTS, regionCode="IN").execute()
        except Exception as exc:
            if _is_quota_error(exc):
                _youtube_quota_exhausted = True
                return videos, True
            print(f"  YouTube search error for {q!r}: {str(exc)[:120]}")
            continue
        for item in res.get("items", []):
            vid = item["id"].get("videoId")
            sn = item.get("snippet", {})
            if not vid or vid in seen:
                continue
            seen.add(vid)
            if video_is_about(aliases, sn.get("title", ""),
                              sn.get("channelTitle", "")):
                videos.append({"id": vid, "title": sn.get("title", ""),
                               "channel": sn.get("channelTitle", "")})
            if len(videos) >= max_videos:
                break
    return videos, False


def fetch_video_comments(youtube, video_id, limit=COMMENTS_PER_CALL):
    """Top-level comments of a video. Returns (comments, quota_hit)."""
    global _youtube_quota_exhausted
    try:
        res = youtube.commentThreads().list(
            part="snippet", videoId=video_id, maxResults=limit,
            textFormat="plainText", order="relevance").execute()
    except Exception as exc:
        if _is_quota_error(exc):
            _youtube_quota_exhausted = True
            return [], True
        return [], False  # comments disabled or video removed
    out = []
    for item in res.get("items", []):
        sn = item["snippet"]["topLevelComment"]["snippet"]
        out.append({"text": sn.get("textDisplay", ""),
                    "like_count": sn.get("likeCount", 0),
                    "published_at": sn.get("publishedAt")})
    return out, False


def collect_nit_posts(nit_name, nit_code, youtube=None):
    """Collect, clean and de-duplicate comments for one NIT.

    Returns (posts, info). info["complete"] is False if the daily
    YouTube quota ran out, in which case nothing should be saved.
    Each post: nit_code, video_id, video_title, source, text,
    like_count, published_at, text_hash, fetched_at.
    """
    youtube = youtube or get_youtube_client()
    aliases = nit_aliases(nit_name, nit_code)
    videos, quota_hit = search_nit_videos(youtube, nit_name, aliases)
    posts, seen, raw_total = [], set(), 0
    for v in videos:
        if quota_hit:
            break
        comments, quota_hit = fetch_video_comments(youtube, v["id"])
        raw_total += len(comments)
        kept = 0
        for c in comments:
            if kept >= MAX_PER_VIDEO:
                break
            if is_noise_post(c["text"]):
                continue
            h = text_hash(c["text"])
            if h in seen:
                continue
            seen.add(h)
            kept += 1
            posts.append({
                "nit_code": nit_code, "video_id": v["id"],
                "video_title": v["title"], "source": SOURCE_LABEL,
                "text": clean_text(c["text"]),
                "like_count": c["like_count"],
                "published_at": c["published_at"],
                "text_hash": h, "fetched_at": now_utc(),
            })
        time.sleep(0.3)
    info = {"videos": len(videos), "raw_comments": raw_total,
            "kept": len(posts), "complete": not quota_hit}
    return posts, info


# ── Scoring one NIT, then all NITs together ────────────────

def _to_ten(x: float) -> float:
    return (x + 1) / 2 * 10  # -1..+1  ->  0..10


def summarise_nit(nit_code, nit_name, posts):
    """Raw (unshrunk) per-topic mean sentiment of one NIT, 0..10.

    A comment that talks about two topics counts in both. The
    'general' pool is every kept comment."""
    texts = [p["text"] for p in posts]
    scores = score_texts(texts)
    by_topic = {t: [] for t in TOPIC_WEIGHTS}
    for text, s in zip(texts, scores):
        for t in topics_of(text):
            by_topic[t].append(s)
    raw = {
        "nit_code": nit_code, "nit_name": nit_name,
        "posts_analysed": len(posts),
        "videos_used": len({p["video_id"] for p in posts}),
        "general": (_to_ten(sum(scores) / len(scores)) if scores else None),
        "topic_counts": {t: len(v) for t, v in by_topic.items()},
        "topic_raw": {t: (_to_ten(sum(v) / len(v)) if v else None)
                      for t, v in by_topic.items()},
        "scores": scores, "texts": texts,
        "video_titles": [p.get("video_title", "") for p in posts],
    }
    return raw


def _label(measured: float) -> str:
    """Label for the measured score. The scale is centred on 5 (neutral):
    the models score a mostly neutral comment set close to 5."""
    if measured >= 6.5:
        return "Positive"
    if measured >= 3.5:
        return "Mixed or neutral"
    return "Negative"


def finalize_scores(raws, k=SHRINK_K, policy=None):
    """Turn raw per-NIT summaries into nit_sentiment documents.

    policy 'neutral' (default, see RANKING_POLICY): overall_score and the
    three topic scores, which recommend.py and choice_filing.py read, are
    NEUTRAL_SCORE for every NIT. The measured values are kept in
    measured_overall, measured_placement, measured_campus and
    measured_faculty. policy 'measured': the app fields hold the measured
    values.

    Each topic score is pulled toward the all-NIT mean for that topic:
        shrunk = (n * score + k * prior) / (n + k)
    with n the number of comments on that topic. A topic with no
    comments gets exactly the prior. overall_score keeps the old
    meaning (0.5 placement + 0.3 campus + 0.2 faculty, out of 10), so
    recommend.py and choice_filing.py need no change.
    """
    prior = {}
    for t in TOPIC_WEIGHTS:
        vals = [r["topic_raw"][t] for r in raws
                if r["topic_raw"][t] is not None]
        prior[t] = sum(vals) / len(vals) if vals else FALLBACK_SCORE

    policy = policy or RANKING_POLICY
    name = scorer_name()
    docs = []
    for r in raws:
        shrunk, unshrunk = {}, {}
        for t in TOPIC_WEIGHTS:
            n, s = r["topic_counts"][t], r["topic_raw"][t]
            unshrunk[t] = s if s is not None else prior[t]
            shrunk[t] = ((n * s + k * prior[t]) / (n + k)
                         if s is not None else prior[t])
        overall = sum(TOPIC_WEIGHTS[t] * shrunk[t] for t in TOPIC_WEIGHTS)
        overall_raw = sum(TOPIC_WEIGHTS[t] * unshrunk[t]
                          for t in TOPIC_WEIGHTS)
        # evenly spaced sample of the comments for the audit
        n_all = len(r["texts"])
        step = max(1, n_all // 15)
        picks = list(range(0, n_all, step))[:15]
        neutral = policy == "neutral"
        docs.append({
            "nit_code": r["nit_code"], "nit_name": r["nit_name"],
            # fields the app reads for ranking
            "overall_score": (NEUTRAL_SCORE if neutral
                              else round(overall, 1)),
            "placement_score": (NEUTRAL_SCORE if neutral
                                else round(shrunk["placement"], 1)),
            "campus_score": (NEUTRAL_SCORE if neutral
                             else round(shrunk["campus"], 1)),
            "faculty_score": (NEUTRAL_SCORE if neutral
                              else round(shrunk["faculty"], 1)),
            # measured values (shown on the NIT page)
            "measured_overall": round(overall, 1),
            "measured_placement": round(shrunk["placement"], 1),
            "measured_campus": round(shrunk["campus"], 1),
            "measured_faculty": round(shrunk["faculty"], 1),
            "ranking_policy": policy,
            "used_in_ranking": not neutral,
            "ranking_note": RANKING_NOTE if neutral else "",
            "reliability_video_split": MEASURED_RELIABILITY,
            "posts_analysed": r["posts_analysed"],
            "label": _label(overall),
            "source": f"{SOURCE_LABEL}; {name}",
            "sample_posts": [{
                "text": r["texts"][i][:300], "source": SOURCE_LABEL,
                "sentiment_score": round(r["scores"][i], 3),
                "video_title": r["video_titles"][i][:120],
            } for i in picks],
            # new evidence fields
            "overall_score_raw": round(overall_raw, 2),
            "topic_counts": r["topic_counts"],
            "videos_used": r["videos_used"],
            "scorer": name,
            "shrinkage_k": k,
            "prior": {t: round(v, 2) for t, v in prior.items()},
            "low_evidence": r["posts_analysed"] < LOW_EVIDENCE_POSTS,
            "scored_at": now_utc(),
        })
    return docs


# ── GATE difficulty (kept as it was; not one of the 5 factors) ──
# The stored gate_difficulty documents already exist and were later
# extended with official qualifying cutoffs, so run_sentiment.py
# never recomputes them. The function below is kept for reference
# and now uses the same scorer and the same spam/noise filters.

def calculate_gate_difficulty(year: int, youtube=None) -> dict:
    """Difficulty proxy (0-10) from comment sentiment about a GATE
    year. This is a proxy, not a measured difficulty."""
    youtube = youtube or get_youtube_client()
    texts, seen = [], set()
    for q in (f"GATE {year} paper analysis difficulty",
              f"GATE CSE {year} was it tough or easy"):
        try:
            res = youtube.search().list(q=q, part="id", type="video",
                                        maxResults=5).execute()
        except Exception as exc:
            print(f"  YouTube search error: {str(exc)[:120]}")
            continue
        for item in res.get("items", []):
            comments, _ = fetch_video_comments(youtube, item["id"]["videoId"])
            for c in comments:
                h = text_hash(c["text"])
                if h not in seen and not is_noise_post(c["text"]):
                    seen.add(h)
                    texts.append(clean_text(c["text"]))
    if not texts:
        return {"year": year, "difficulty_score": 5.0, "label": "Moderate",
                "posts_analysed": 0, "source": "default", "sample_posts": []}
    scores = score_texts(texts)
    avg = sum(scores) / len(scores)
    difficulty = max(0.0, min(10.0, round((1 - avg) / 2 * 10, 1)))
    label = ("Very Hard" if difficulty >= 8 else "Hard" if difficulty >= 6.5
             else "Moderately Hard" if difficulty >= 5
             else "Moderate" if difficulty >= 3.5 else "Easy")
    return {"year": year, "difficulty_score": difficulty, "label": label,
            "posts_analysed": len(texts), "avg_sentiment": round(avg, 3),
            "source": f"{SOURCE_LABEL}; {scorer_name()}",
            "sample_posts": [{"text": t[:300], "source": SOURCE_LABEL,
                              "sentiment_score": round(scores[i], 3)}
                             for i, t in enumerate(texts[:15])]}
