"""Pick the best clip-worthy moments from a transcript.

No paid AI needed: each possible clip (a run of whole sentences between the min and
max length) is scored on things that tend to make short-form clips perform:

* a hook in the opening line (questions, bold claims, "nobody tells you...", numbers)
* not starting mid-thought ("and", "but", "so" openers are penalised)
* fast, dense speech (no dead air)
* louder / more energetic audio than the rest of the video
* ending on a complete sentence
* a length close to the sweet spot

The top-scoring clips that don't overlap are returned.
"""
import re

import numpy as np

from .models import Moment, Word

HOOK_PATTERNS = [
    r"\bwhy\b", r"\bhow (to|i|you|we)\b", r"\bsecret", r"\bnobody\b", r"\bno one\b", r"\bnever\b",
    r"\bmistakes?\b", r"\btruth\b", r"\bactually\b", r"\bcrazy\b", r"\binsane\b", r"\bbiggest\b",
    r"\bbest\b", r"\bworst\b", r"\bstop\b", r"\bmoney\b", r"\bmillions?\b", r"\bbillions?\b",
    r"\bhere'?s (the|what|why|how)\b", r"\bthe reason\b", r"\bif you\b", r"\byou need\b",
    r"\byou have to\b", r"\bdon'?t\b", r"\bnumber one\b", r"\bthe problem\b", r"\bwhat if\b",
    r"\bi was\b", r"\bthe moment\b", r"\bchanged my life\b", r"\bnobody talks about\b",
    r"\bimagine\b", r"\bwrong\b", r"\bsurpris", r"\bshock", r"\bthe key\b", r"\bthe only\b",
    r"\bkill", r"\bdie[ds]?\b", r"\bfail", r"\brich\b", r"\bbroke\b", r"\blie[sd]?\b",
]
HOOK_RE = [re.compile(p, re.I) for p in HOOK_PATTERNS]
WEAK_OPENERS = {"and", "but", "so", "because", "or", "which", "then", "also", "um", "uh", "like", "yeah"}
SENTENCE_END = re.compile(r"[.!?…]['\")\]]*$")
NUMBER_RE = re.compile(r"\b\d[\d,.%$]*\b|\$\d")


def split_sentences(words: list[Word], max_gap: float = 1.2, max_len: float = 20.0) -> list[list[Word]]:
    sentences: list[list[Word]] = []
    cur: list[Word] = []
    for i, w in enumerate(words):
        if cur and (w.start - cur[-1].end > max_gap or w.end - cur[0].start > max_len):
            sentences.append(cur)
            cur = []
        cur.append(w)
        if SENTENCE_END.search(w.text):
            sentences.append(cur)
            cur = []
    if cur:
        sentences.append(cur)
    return sentences


def _text(ws: list[Word]) -> str:
    return " ".join(w.text for w in ws).strip()


def _title(first_sentence: str, limit: int = 80) -> str:
    t = first_sentence.strip().strip("\"'")
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0] + "…"
    return t[:1].upper() + t[1:] if t else "Clip"


def _hook_score(sentence: str) -> float:
    hits = sum(1 for r in HOOK_RE if r.search(sentence))
    score = min(hits, 3) * 1.2
    if "?" in sentence:
        score += 1.0
    if NUMBER_RE.search(sentence):
        score += 0.5
    first = re.sub(r"[^a-z']", "", sentence.split(" ", 1)[0].lower()) if sentence else ""
    if first in WEAK_OPENERS:
        score -= 2.0
    return score


def score_window(sents: list[list[Word]], loud: np.ndarray | None, loud_mean: float, loud_std: float,
                 hop: float, target: float) -> float:
    words = [w for s in sents for w in s]
    start, end = words[0].start, words[-1].end
    dur = max(end - start, 0.1)
    first = _text(sents[0])
    body = _text(words)

    score = _hook_score(first)
    # Hook-y lines later in the clip help a little too.
    score += 0.3 * sum(min(_hook_score(_text(s)), 2) for s in sents[1:3] if _hook_score(_text(s)) > 0)

    wps = len(words) / dur
    score += min(wps / 3.0, 1.2) * 2.0  # speech density (~3 words/sec is lively)

    speech = sum(w.end - w.start for w in words)
    score -= max(0.0, 0.55 - speech / dur) * 4  # penalise dead air

    if loud is not None and loud_std > 1e-6:
        a, b = int(start / hop), max(int(end / hop), int(start / hop) + 1)
        seg = loud[a:b]
        if seg.size:
            z = (float(np.percentile(seg, 75)) - loud_mean) / loud_std
            score += float(np.clip(z, -1.5, 2.0)) * 0.8

    score += min(body.count("!"), 3) * 0.3
    if SENTENCE_END.search(words[-1].text):
        score += 0.6
    score -= abs(dur - target) / target * 1.0
    return score


def find_moments(words: list[Word], count: int = 5, min_len: float = 20, max_len: float = 60,
                 loud: np.ndarray | None = None, hop: float = 0.5, video_duration: float | None = None) -> list[Moment]:
    if not words:
        return fallback_moments(loud, hop, count, min_len, max_len, video_duration)

    sents = split_sentences(words)
    target = min_len + (max_len - min_len) * 0.45
    loud_mean = float(loud.mean()) if loud is not None and loud.size else 0.0
    loud_std = float(loud.std()) if loud is not None and loud.size else 0.0

    candidates: list[Moment] = []
    for i in range(len(sents)):
        for j in range(i, len(sents)):
            start, end = sents[i][0].start, sents[j][-1].end
            dur = end - start
            if dur > max_len:
                break
            if dur < min_len:
                continue
            window = sents[i:j + 1]
            s = score_window(window, loud, loud_mean, loud_std, hop, target)
            candidates.append(Moment(start, end, s, _text([w for x in window for w in x]), _title(_text(sents[i]))))

    if not candidates:
        # Very short video or long monologue sentences: just use fixed windows on word times.
        return fallback_moments(loud, hop, count, min_len, max_len, video_duration or words[-1].end)

    candidates.sort(key=lambda m: m.score, reverse=True)
    picked: list[Moment] = []
    for m in candidates:
        if all(m.end + 2 <= p.start or m.start >= p.end + 2 for p in picked):
            picked.append(m)
            if len(picked) >= count:
                break
    return picked


def fallback_moments(loud: np.ndarray | None, hop: float, count: int, min_len: float, max_len: float,
                     duration: float | None) -> list[Moment]:
    """No speech found: pick the most energetic fixed-length windows."""
    length = (min_len + max_len) / 2
    if duration is None:
        duration = (loud.size * hop) if loud is not None else 0
    if duration <= 0:
        return []
    if duration <= length:
        return [Moment(0, duration, 0, "", "Clip 1")]
    step = length / 2
    starts = np.arange(0, duration - length + 0.01, step)
    scored = []
    for s in starts:
        e = s + length
        if loud is not None and loud.size:
            seg = loud[int(s / hop):int(e / hop)]
            sc = float(seg.mean()) if seg.size else -100
        else:
            sc = 0
        scored.append(Moment(float(s), float(e), sc, "", ""))
    scored.sort(key=lambda m: m.score, reverse=True)
    picked: list[Moment] = []
    for m in scored:
        if all(m.end <= p.start or m.start >= p.end for p in picked):
            picked.append(m)
            if len(picked) >= count:
                break
    picked.sort(key=lambda m: m.start)
    for i, m in enumerate(picked):
        m.title = f"Clip {i + 1}"
    return picked
