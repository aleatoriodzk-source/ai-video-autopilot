"""Bloco 3: qualidade técnica não equivale a relevância semântica."""
from pathlib import Path
from types import SimpleNamespace
import visuals


def _window(monkeypatch, ys, ds, lo, hi, need=2):
    text = "\n".join(f"lavfi.signalstats.{k}={v}" for k, values in
                     (("YAVG", ys), ("YDIF", ds), ("YMIN", lo), ("YMAX", hi)) for v in values)
    monkeypatch.setattr(visuals, "_subprocess", lambda *a, **kw: SimpleNamespace(stderr=text, returncode=0))
    return visuals._best_window(Path("fixture.mp4"), need)


def test_cinematic_darkness_with_detail_is_preserved(monkeypatch):
    assert _window(monkeypatch, [17]*8, [.05]*8, [16]*8, [60]*8) == 0


def test_low_motion_is_not_a_frozen_frame(monkeypatch):
    assert _window(monkeypatch, [80]*8, [.02]*8, [20]*8, [150]*8) == 0


def test_real_black_is_rejected(monkeypatch):
    assert _window(monkeypatch, [16]*8, [.02]*8, [16]*8, [16]*8) is None


def test_frozen_image_is_rejected(monkeypatch):
    assert _window(monkeypatch, [80]*8, [0]*8, [20]*8, [150]*8) is None


def test_short_clip_cannot_fill_full_scene(monkeypatch):
    assert _window(monkeypatch, [80]*4, [2]*4, [20]*4, [150]*4) is None


def test_chooses_valid_window_after_black_intro(monkeypatch):
    assert _window(monkeypatch, [16]*8+[80]*8, [0]*8+[2]*8,
                   [16]*8+[20]*8, [16]*8+[150]*8) >= 1.5