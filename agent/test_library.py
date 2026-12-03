import shutil
from pathlib import Path

import pytest

import fx
from agent import library_music_db


def test_music_db_from_library_clamped_and_default():
    assert library_music_db({"music_db": -22}, -20) == -22
    assert library_music_db({"music_db": 3}, -20) == -10
    assert library_music_db({}, -20) == -20
    assert library_music_db({"music_db": True}, -20) == -20


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg ausente")
def test_sfx_only_allowed_kinds(tmp_path, monkeypatch):
    used = []
    monkeypatch.setattr(fx, "make_sfx", lambda k, c: (used.append(k), fx.media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=d=0.2", str(tmp_path / f"{k}.wav")]), tmp_path / f"{k}.wav")[2])
    scenes = [{"sfx": "boom explosão"}, {"sfx": "whoosh"}, {"sfx": "riser"}]
    out = fx.sfx_track(scenes, [12.0, 12.0, 12.0], tmp_path, tmp_path / "s.wav", 36.0, allowed=["whoosh"])
    assert used == ["whoosh"] and out
    used.clear()
    assert fx.sfx_track(scenes, [12.0] * 3, tmp_path, tmp_path / "n.wav", 36.0, allowed=[]) is None and used == []
    used.clear()
    fx.sfx_track([{"sfx": ""}], [5.0], tmp_path, tmp_path / "h.wav", 5.0, allowed=["boom", "whoosh"])
    assert used == ["boom"]  # gancho troca impacto pelo grave permitido
