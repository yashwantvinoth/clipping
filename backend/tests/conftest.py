import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def wide_video(tmp_path_factory) -> Path:
    """A 40s 1280x720 test video with a tone, so the whole render path can run offline."""
    p = tmp_path_factory.mktemp("media") / "wide.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=40",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=40",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(p),
    ], check=True, capture_output=True)
    return p


def fake_words(n_sentences: int = 30) -> list:
    from app.models import Word

    lines = [
        "Here's the secret nobody tells you about making money online.",
        "And then we went to the store.",
        "Um so yeah that was that.",
        "Why do most people fail in their first year?",
        "The biggest mistake is quitting too early.",
        "It was a normal day.",
        "We talked for a while about nothing.",
    ]
    words, t = [], 0.0
    for i in range(n_sentences):
        for w in lines[i % len(lines)].split():
            words.append(Word(t, t + 0.3, w))
            t += 0.34
        t += 0.6
    return words
