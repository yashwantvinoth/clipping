import numpy as np

from app.moments import find_moments, split_sentences
from tests.conftest import fake_words


def test_split_sentences():
    sents = split_sentences(fake_words(3))
    assert len(sents) == 3
    assert sents[0][-1].text.endswith(".")


def test_moments_respect_length_and_no_overlap():
    words = fake_words(60)
    ms = find_moments(words, count=4, min_len=15, max_len=30)
    assert 1 <= len(ms) <= 4
    for m in ms:
        assert 15 <= m.duration <= 30
    ms_sorted = sorted(ms, key=lambda m: m.start)
    for a, b in zip(ms_sorted, ms_sorted[1:]):
        assert a.end <= b.start


def test_moments_prefer_hooks():
    ms = find_moments(fake_words(60), count=3, min_len=10, max_len=20)
    first_words = [m.text.split()[0].lower() for m in ms]
    assert not any(w in ("and", "um") for w in first_words)
    assert any(m.title.startswith(("Here's", "Why", "The biggest")) for m in ms)


def test_fallback_without_speech():
    loud = np.random.default_rng(0).normal(-30, 3, 400).astype(np.float32)
    loud[200:240] = -5  # a loud part at 100-120s
    ms = find_moments([], count=2, min_len=20, max_len=40, loud=loud, hop=0.5, video_duration=200)
    assert len(ms) == 2
    assert any(m.start <= 110 <= m.end for m in ms)
