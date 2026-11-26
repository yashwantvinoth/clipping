"""Word-by-word animated captions as an .ass subtitle file (burned in by ffmpeg)."""
import re

from .models import Word

YELLOW = "&H0000E6FF&"  # ASS colours are BGR
WHITE = "&H00FFFFFF&"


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
              margin_v: int = 560, font_size: int = 86) -> str:
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{font_size},{WHITE},{WHITE},&H00000000&,&H80000000&,-1,0,0,0,100,100,0,0,1,7,3,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    clip_words = [Word(max(w.start, clip_start) - clip_start, min(w.end, clip_end) - clip_start, w.text)
                  for w in words if w.end > clip_start and w.start < clip_end]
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
                    parts.append(f"{{\\c{YELLOW}\\fscx112\\fscy112}}{t}{{\\c{WHITE}\\fscx100\\fscy100}}")
                else:
                    parts.append(t)
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"
