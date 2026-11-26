"""Work out how to turn a wide video into a 9:16 vertical one.

Faces are detected a couple of times per second; the crop window follows the main
face smoothly. If there are no faces (gameplay, slides, b-roll...), the clip uses a
"fit" layout instead: the full frame centred over a blurred, zoomed copy of itself.
"""
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

OUT_W, OUT_H = 1080, 1920


@dataclass
class Layout:
    mode: str  # "crop" | "fit" | "scale"
    crop_w: int = 0
    crop_h: int = 0
    keyframes: list[tuple[float, int]] = field(default_factory=list)  # (t relative to clip, x)


_cascades = None


def _load_cascades():
    global _cascades
    if _cascades is None:
        base = Path(cv2.data.haarcascades)
        _cascades = (
            cv2.CascadeClassifier(str(base / "haarcascade_frontalface_default.xml")),
            cv2.CascadeClassifier(str(base / "haarcascade_profileface.xml")),
        )
    return _cascades


def detect_face_x(frame: np.ndarray) -> float | None:
    """Return the horizontal centre (0..1) of the biggest face, or None."""
    h, w = frame.shape[:2]
    scale = 480 / w if w > 480 else 1.0
    small = cv2.resize(frame, (int(w * scale), int(h * scale))) if scale != 1.0 else frame
    gray = cv2.equalizeHist(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
    min_size = (max(24, small.shape[1] // 20),) * 2
    frontal, profile = _load_cascades()
    faces = list(frontal.detectMultiScale(gray, 1.1, 5, minSize=min_size))
    if not faces:
        faces = list(profile.detectMultiScale(gray, 1.1, 5, minSize=min_size))
        if not faces:
            flipped = cv2.flip(gray, 1)
            faces = [(gray.shape[1] - x - fw, y, fw, fh)
                     for (x, y, fw, fh) in profile.detectMultiScale(flipped, 1.1, 5, minSize=min_size)]
    if not faces:
        return None
    x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
    return (x + fw / 2) / small.shape[1]


def track_faces(video: Path, start: float, end: float, sample_fps: float = 2.0) -> list[tuple[float, float | None]]:
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    step = max(int(round(fps / sample_fps)), 1)
    total = int((end - start) * fps)
    samples: list[tuple[float, float | None]] = []
    for i in range(total):
        if i % step == 0:
            ok, frame = cap.read()
            if not ok:
                break
            samples.append((i / fps, detect_face_x(frame)))
        elif not cap.grab():
            break
    cap.release()
    return samples


def plan_layout(samples: list[tuple[float, float | None]], src_w: int, src_h: int,
                min_face_ratio: float = 0.3) -> Layout:
    if src_w / src_h <= OUT_W / OUT_H + 0.01:
        return Layout("scale")  # already vertical (or narrower)

    crop_w = int(round(src_h * OUT_W / OUT_H)) // 2 * 2
    crop_h = src_h // 2 * 2
    found = [(t, x) for t, x in samples if x is not None]
    if not samples or len(found) / len(samples) < min_face_ratio:
        return Layout("fit")

    # Fill gaps by holding the nearest detection, then smooth.
    xs = np.array([np.nan if x is None else x for _, x in samples], dtype=float)
    ts = np.array([t for t, _ in samples], dtype=float)
    idx = np.where(~np.isnan(xs))[0]
    xs = np.interp(np.arange(len(xs)), idx, xs[idx])
    k = 5
    padded = np.pad(xs, (k // 2, k // 2), mode="edge")
    xs = np.array([np.median(padded[i:i + k]) for i in range(len(xs))])

    # Dead zone: only move the camera when the subject moves noticeably.
    dead = 0.06
    steady = [xs[0]]
    for x in xs[1:]:
        steady.append(x if abs(x - steady[-1]) > dead else steady[-1])
    # Gentle easing so the moves aren't jumpy.
    eased = [steady[0]]
    for x in steady[1:]:
        eased.append(eased[-1] + (x - eased[-1]) * 0.5)

    max_x = src_w - crop_w
    keyframes: list[tuple[float, int]] = []
    for t, cx in zip(ts, eased):
        x = int(round(min(max(cx * src_w - crop_w / 2, 0), max_x)))
        if keyframes and abs(keyframes[-1][1] - x) < 4:
            continue
        keyframes.append((float(t), x))
    # Collapse to at most ~1 keyframe per 1.5s to keep the ffmpeg expression small.
    thinned: list[tuple[float, int]] = []
    for kf in keyframes:
        if not thinned or kf[0] - thinned[-1][0] >= 1.5:
            thinned.append(kf)
    return Layout("crop", crop_w, crop_h, thinned)


def crop_x_expr(keyframes: list[tuple[float, int]]) -> str:
    """Piecewise-linear ffmpeg expression for the crop's x position over time t."""
    if not keyframes:
        return "0"
    if len(keyframes) == 1:
        return str(keyframes[0][1])
    move = 0.4  # seconds to glide from one position to the next
    expr = str(keyframes[-1][1])
    for (t0, x0), (t1, x1) in reversed(list(zip(keyframes, keyframes[1:]))):
        a = max(t1 - move, t0)
        glide = f"{x0}+({x1 - x0})*(t-{a:.3f})/{max(t1 - a, 0.001):.3f}"
        expr = f"if(lt(t,{a:.3f}),{x0},if(lt(t,{t1:.3f}),{glide},{expr}))"
    return expr
