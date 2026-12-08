"""Bloco 3: qualidade técnica não equivale a relevância semântica."""
from pathlib import Path
from types import SimpleNamespace
import visuals
from selection_rules import contextual_entities, video_candidate_relevance


def test_alias_requires_universe():
    assert "logan" in contextual_entities("Wolverine", "Marvel X-Men")
    assert contextual_entities("Wolverine", "documentary") == ["Wolverine"]


def test_real_names_not_expanded_or_substring_matched():
    assert contextual_entities("Victor Hunter", "anime") == ["Victor Hunter"]
    assert not video_candidate_relevance({"title": "Victor Hunterson signing"},
        {"visual_query": "Victor Hunter signing"}, "Victor Hunter signing")["ok"]


def _thor(title):
    return video_candidate_relevance({"title": title},
        {"visual_query": "Thor fighting", "_topic": "Marvel"}, "Thor fighting")


def test_alias_with_universe_and_action_is_only_metadata_eligible():
    result = _thor("God of Thunder Marvel fighting")
    assert result["ok"]
    assert result["visual_verified"] is False


def test_alias_alone_cannot_approve():
    assert _thor("God of Thunder")["ok"] is False


def test_wrong_universe_rejected():
    assert _thor("Thor DC fighting")["reason"] == "universe_or_work_mismatch"


def test_missing_action_rejected():
    assert _thor("Thor Marvel portrait")["reason"] == "action_mismatch"


def test_object_context_required():
    assert not video_candidate_relevance({"title": "Thor Marvel holding shield"},
        {"visual_query": "Thor holding Stormbreaker", "_topic": "Marvel"},
        "Thor holding Stormbreaker")["ok"]


def test_all_incompatible_candidates_stop_before_download(tmp_path, monkeypatch):
    monkeypatch.setattr(visuals, "_yt_searches", lambda *a: ["fixture"])
    monkeypatch.setitem(visuals._YT_CACHE, "fixture", [{"id": "bad", "title": "Thor DC fighting", "duration": 20}])
    def no_download(*a, **kw):
        raise AssertionError("irrelevant candidate downloaded")
    monkeypatch.setattr(visuals, "_ytdlp", no_download)
    runner = SimpleNamespace(log=lambda *a: None)
    assert visuals.youtube_clip(runner, {}, "Thor fighting", {"visual_query": "Thor fighting", "_topic": "Marvel"},
        tmp_path / "clip.mp4", set()) is None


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