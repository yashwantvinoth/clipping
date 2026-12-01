import json
import subprocess

from app.captions import build_ass, group_words
from app.media import probe_video
from app.reframe import Layout, crop_x_expr, plan_layout, track_faces
from app.render import render_clip
from tests.conftest import fake_words


def test_plan_layout_modes():
    assert plan_layout([], 1080, 1920).mode == "scale"
    assert plan_layout([(0, None)] * 10, 1920, 1080).mode == "fit"
    samples = [(i * 0.5, 0.3 if i < 10 else 0.7) for i in range(20)]
    lay = plan_layout(samples, 1920, 1080)
    assert lay.mode == "crop" and lay.crop_w == 608 and lay.crop_h == 1080
    xs = [x for _, x in lay.keyframes]
    assert xs[0] < xs[-1]
    assert all(0 <= x <= 1920 - 608 for x in xs)


def test_crop_expr():
    assert crop_x_expr([(0, 100)]) == "100"
    e = crop_x_expr([(0, 100), (2, 300), (5, 50)])
    assert e.startswith("if(lt(t,") and e.count("if(") == 4


def test_captions():
    words = fake_words(3)
    groups = group_words(words)
    assert all(len(g) <= 3 for g in groups)
    ass = build_ass(words, 1.0, 8.0, "DejaVu Sans")
    assert "PlayResY: 1920" in ass
    assert ass.count("Dialogue:") > 5
    assert "\\c&H0000E6FF&" in ass


def _out_dims(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", str(p)],
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    return d["streams"][0]["width"], d["streams"][0]["height"], float(d["format"]["duration"])


def test_render_all_layouts(wide_video, tmp_path):
    meta = probe_video(wide_video)
    assert meta["width"] == 1280 and meta["has_audio"]
    samples = track_faces(wide_video, 5, 10)
    assert len(samples) >= 9  # ~2 per second
    words = fake_words(5)
    layouts = {
        "crop": Layout("crop", 404, 720, [(0, 0), (2, 400), (4, 876)]),
        "fit": Layout("fit"),
    }
    for name, lay in layouts.items():
        ass = build_ass(words, 2, 10, "DejaVu Sans")
        out, thumb = render_clip(wide_video, tmp_path, f"clip0{len(name)}", 2, 10, lay,
                                 meta["width"], meta["height"], ass, True)
        w, h, dur = _out_dims(out)
        assert (w, h) == (1080, 1920)
        assert 7.5 <= dur <= 8.5
        assert thumb.stat().st_size > 1000
        assert not (tmp_path / "captions.ass").exists()


def test_transcribe_passes_samples_not_path(wide_video, tmp_path, monkeypatch):
    """faster-whisper must get audio samples (not a file path) so it never decodes through PyAV."""
    import numpy as np

    from app import transcribe
    from app.media import extract_audio
    wav = tmp_path / "a.wav"
    extract_audio(wide_video, wav)
    audio = transcribe.load_wav(wav)
    assert audio.dtype == np.float32 and abs(len(audio) / 16000 - 40) < 0.5 and float(np.abs(audio).max()) <= 1.0

    class Info:
        duration = 40.0
        language = "en"

    class FakeModel:
        def transcribe(self, audio, **kw):
            assert isinstance(audio, np.ndarray), "expected samples"
            assert kw["word_timestamps"] is True
            return iter([]), Info()

    monkeypatch.setattr(transcribe, "_get_model", lambda: FakeModel())
    words, _ = transcribe.transcribe(wav, lambda f: None)
    assert words == []
