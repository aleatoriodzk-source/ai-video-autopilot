"""VoiceStudio local: aberto com a voz, fechado e erro no meio — o vídeo nunca para."""
from pathlib import Path
from types import SimpleNamespace
import pytest
import requests
import voice as vc
import media


def test_closed_program_returns_none(monkeypatch):
    def boom(*a, **k): raise requests.ConnectionError("recusado")
    monkeypatch.setattr(requests, "get", boom)
    assert vc.voicestudio_voices() is None and not vc.voicestudio_ok()


def test_open_program_matches_voice_by_name(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: SimpleNamespace(ok=True, json=lambda: {"voices": [{"voice_id": "v9", "name": "Odisseu"}]}))
    voices = vc.voicestudio_voices()
    assert vc.voicestudio_match(voices, "odisseu") == "v9"
    assert vc.voicestudio_match(voices, "Outra") is None


def test_error_mid_video_raises_media_error_for_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(requests, "post", lambda *a, **k: SimpleNamespace(ok=False, status_code=500, text="falhou", content=b""))
    with pytest.raises(media.MediaError):
        vc.voicestudio_tts("oi", "v9", tmp_path / "a.wav")
