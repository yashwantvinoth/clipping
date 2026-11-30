"""Optional "Smart clips": Claude reads the transcript, picks the best moments and writes titles.

Only used when you add an Anthropic API key in Settings. Otherwise the free built-in scorer is used.
A typical hour-long video costs a few cents.
"""
import json

import anthropic

from . import settings
from .models import Moment, Word
from .moments import _text, split_sentences

SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                    "title": {"type": "string"},
                    "caption": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "virality": {"type": "integer"},
                },
                "required": ["start_line", "end_line", "title", "caption", "hashtags", "virality"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clips"],
    "additionalProperties": False,
}

SYSTEM = """You are an expert short-form video editor who finds the most viral moments in long videos \
for TikTok, YouTube Shorts and Instagram Reels.

A great clip:
- opens with a strong hook in its first sentence (a bold claim, a question, a surprising fact, tension)
- makes sense on its own without the rest of the video
- delivers one complete idea, story or punchline and ends cleanly
- has energy and emotion, not filler or small talk

For each clip write:
- title: a short, curiosity-driven hook (max 70 characters), no clickbait lies, no emojis
- caption: one or two sentences for the post description that make people want to watch
- hashtags: 3 to 5 relevant hashtags without the # sign
- virality: your estimate from 1 to 100"""

FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1")


class AIError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.get("anthropic_api_key")) and bool(settings.get("ai_enabled"))


def pick_moments(words: list[Word], count: int, min_len: float, max_len: float,
                 video_title: str | None = None) -> list[Moment]:
    sents = split_sentences(words)
    if not sents:
        raise AIError("No speech to analyse")
    lines = "\n".join(f"[{i}] {s[0].start:.1f}-{s[-1].end:.1f}s: {_text(s)}" for i, s in enumerate(sents))
    prompt = (
        f"Video title: {video_title or 'unknown'}\n\n"
        f"Pick the {count} best clips. Each clip is a run of consecutive transcript lines, from start_line to end_line "
        f"(inclusive), and must last between {min_len:.0f} and {max_len:.0f} seconds (use the timestamps). "
        f"Clips must not overlap. Order them from best to worst.\n\nTranscript (line number, time, text):\n{lines}"
    )
    model = settings.get("ai_model") or "claude-opus-5-5"
    kwargs = {}
    if model in FALLBACK_MODELS:  # retry on a fallback model if this one declines
        kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    client = anthropic.Anthropic(api_key=settings.get("anthropic_api_key"), timeout=300, max_retries=2)
    try:
        resp = client.beta.messages.create(
            model=model, max_tokens=16000, system=SYSTEM, messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}}, **kwargs)
    except anthropic.AuthenticationError as e:
        raise AIError("The Anthropic API key was rejected. Check it in Settings.") from e
    except anthropic.RateLimitError as e:
        raise AIError("Anthropic rate limit reached; used the built-in picker this time.") from e
    except anthropic.APIStatusError as e:
        raise AIError(f"Anthropic API error ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AIError("Couldn't reach the Anthropic API.") from e
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise AIError(f"Claude stopped early ({resp.stop_reason}).")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except ValueError as e:
        raise AIError("Claude's answer wasn't valid JSON.") from e

    picked: list[Moment] = []
    for c in data.get("clips", []):
        a, b = int(c["start_line"]), int(c["end_line"])
        if not (0 <= a <= b < len(sents)):
            continue
        start, end = sents[a][0].start, sents[b][-1].end
        # Nudge to fit the length limits by dropping/adding whole lines.
        while end - start > max_len * 1.1 and b > a:
            b -= 1
            end = sents[b][-1].end
        while end - start < min_len * 0.85 and b + 1 < len(sents):
            b += 1
            end = sents[b][-1].end
        if end - start < min_len * 0.6 or any(not (end + 1 <= p.start or start >= p.end + 1) for p in picked):
            continue
        tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in c.get("hashtags", [])[:6])
        m = Moment(start, end, float(c.get("virality", 50)), _text([w for s in sents[a:b + 1] for w in s]),
                   c["title"].strip()[:100] or "Clip")
        m.caption = f"{c.get('caption', '').strip()}\n\n{tags}".strip()
        picked.append(m)
        if len(picked) >= count:
            break
    if not picked:
        raise AIError("Claude didn't return any usable clips.")
    return picked
