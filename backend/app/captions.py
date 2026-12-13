"""Word-by-word animated captions as an .ass subtitle file (burned in by ffmpeg)."""
import re

from .models import Word

YELLOW = "&H0000E6FF&"  # ASS colours are BGR
WHITE = "&H00FFFFFF&"

# Caption looks. Colours are ASS &HAABBGGRR& (alpha 00 = solid).
STYLES = {
    "yellow": {"label": "Bold yellow", "text": WHITE, "highlight": YELLOW, "outline": "&H00000000&", "border": 1, "outline_w": 7, "pop": True},
    "brand": {"label": "Neon orange", "text": WHITE, "highlight": "&H001F8AFF&", "outline": "&H00401A0A&", "border": 1, "outline_w": 7, "pop": True},
    "green": {"label": "Green pop", "text": WHITE, "highlight": "&H006BE62E&", "outline": "&H00000000&", "border": 1, "outline_w": 8, "pop": True},
    "clean": {"label": "Clean white", "text": "&H00C8C8C8&", "highlight": WHITE, "outline": "&H00000000&", "border": 1, "outline_w": 4, "pop": False},
    "boxed": {"label": "Boxed", "text": WHITE, "highlight": YELLOW, "outline": "&H33000000&", "border": 3, "outline_w": 14, "pop": False},
}


def _ts(t: float) -> str:
    t = max(t, 0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    text = text.replace("\\", "").replace("{", "(").replace("}", ")")
    return text.upper()


def group_words(words: list[Word], max_words: int = 3, max_gap: float = 0.6, max_chars: int = 18) -> list[list[Word]]:
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        too_long = cur and len(" ".join(x.text for x in cur + [w])) > max_chars
        if cur and (len(cur) >= max_words or w.start - cur[-1].end > max_gap or too_long):
            groups.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?,;:]$", w.text):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def build_ass(words: list[Word], clip_start: float, clip_end: float, font: str,
              margin_v: int = 560, font_size: int = 86, style: str = "yellow", title: str | None = None,
              title_seconds: float = 3.5, credit: str | None = None) -> str:
    st = STYLES.get(style) or STYLES["yellow"]
    base = st["text"]
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{font_size},{base},{base},{st["outline"]},&H80000000&,-1,0,0,0,100,100,0,0,{st["border"]},{st["outline_w"]},{0 if st["border"] == 3 else 3},2,60,60,{margin_v},1
Style: Title,{font},62,&H00FFFFFF&,&H00FFFFFF&,&H26000000&,&H00000000&,-1,0,0,0,100,100,0,0,3,18,0,8,90,90,230,1
Style: Credit,{font},38,&H30FFFFFF&,&H30FFFFFF&,&H60000000&,&H00000000&,-1,0,0,0,100,100,0,0,1,3,0,2,60,60,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    clip_words = [Word(max(w.start, clip_start) - clip_start, min(w.end, clip_end) - clip_start, w.text)
                  for w in words if w.end > clip_start and w.start < clip_end]
    lines = []
    if title:
        t = title.replace("\\", "").replace("{", "(").replace("}", ")").strip()
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(min(title_seconds, clip_end - clip_start))},Title,,0,0,0,,{{\\fad(150,350)\\q0}}{t}")
    if credit:
        c = credit.replace("\\", "").replace("{", "(").replace("}", ")").strip()
        lines.append(f"Dialogue: 2,{_ts(0)},{_ts(clip_end - clip_start)},Credit,,0,0,0,,{c}")
    lines += caption_events(clip_words, style)
    return header + "\n".join(lines) + "\n"


def cap_style_line(font: str, font_size: int, margin_v: int, style: str = "yellow", name: str = "Cap") -> str:
    """The ASS Style line for word-by-word captions (bottom-centre, margin_v px from the bottom)."""
    st = STYLES.get(style) or STYLES["yellow"]
    base = st["text"]
    return (f"Style: {name},{font},{font_size},{base},{base},{st['outline']},&H80000000&,-1,0,0,0,100,100,0,0,"
            f"{st['border']},{st['outline_w']},{0 if st['border'] == 3 else 3},2,60,60,{margin_v},1")


def caption_events(clip_words: list[Word], style: str = "yellow", offset: float = 0.0, name: str = "Cap") -> list[str]:
    """Dialogue lines for words already relative to the clip (times shifted by offset)."""
    st = STYLES.get(style) or STYLES["yellow"]
    hl, base = st["highlight"], st["text"]
    pop_on = "\\fscx112\\fscy112" if st["pop"] else ""
    pop_off = "\\fscx100\\fscy100" if st["pop"] else ""
    lines = []
    for group in group_words(clip_words):
        g_end = group[-1].end + 0.15
        for i, w in enumerate(group):
            start = w.start
            end = group[i + 1].start if i + 1 < len(group) else g_end
            if end <= start:
                continue
            parts = []
            for j, x in enumerate(group):
                t = _clean(x.text)
                if j == i:
                    parts.append(f"{{\\c{hl}{pop_on}}}{t}{{\\c{base}{pop_off}}}")
                else:
                    parts.append(t)
            lines.append(f"Dialogue: 0,{_ts(start + offset)},{_ts(end + offset)},{name},,0,0,0,,{' '.join(parts)}")
    return lines
