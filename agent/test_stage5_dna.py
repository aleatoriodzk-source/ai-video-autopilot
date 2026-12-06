import visuals


class Api:
    def __init__(self): self.assets = []
    def call(self, action, **kw):
        self.assets.append(kw.get("asset")); return {"id": "a"}


class Runner:
    cfg = {"youtube_clips": True, "tiktok_clips": True}
    def __init__(self): self.api, self.logs = Api(), []
    def log(self, job, msg, *a, **k): self.logs.append(msg)


def _run(monkeypatch, tmp_path, settings, dna):
    calls = {"img": 0}
    monkeypatch.setattr(visuals, "youtube_clip", lambda *a, **k: None)
    def img(*a, **k):
        calls["img"] += 1; return {"id": "photo"}
    monkeypatch.setattr(visuals, "pick_web_image", img)
    sc = {"idx": 2, "narration": "Flash corre", "_dna": dna}
    prod = {"id": "p", "topic": "Flash", "aspect": "9:16", "settings": settings}
    r = visuals._web_pick(Runner(), {"id": "j"}, "Flash running", tmp_path, sc, prod, [], 3, set())
    return r, calls["img"]


def test_video_only_from_plan_never_calls_photo(monkeypatch, tmp_path):
    r, n = _run(monkeypatch, tmp_path, {}, {"media_rule": "video_only"})
    assert r is None and n == 0


def test_video_only_even_when_query_says_foto(monkeypatch, tmp_path):
    monkeypatch.setattr(visuals, "youtube_clip", lambda *a, **k: None)
    called = []
    monkeypatch.setattr(visuals, "pick_web_image", lambda *a, **k: called.append(1))
    sc = {"idx": 1, "_dna": {"media_rule": "video_only"}}
    prod = {"id": "p", "topic": "x", "aspect": "9:16", "settings": {"image_only": True}}
    assert visuals._web_pick(Runner(), {}, "foto arquivo jornal", tmp_path, sc, prod, [], 3, set()) is None and not called


def test_mixed_keeps_photo_fallback(monkeypatch, tmp_path):
    r, n = _run(monkeypatch, tmp_path, {}, {"media_rule": "mixed"})
    assert r == {"id": "photo"} and n == 1


def test_image_only_keeps_photo_path(monkeypatch, tmp_path):
    r, n = _run(monkeypatch, tmp_path, {"image_only": True}, {"media_rule": "image_only"})
    assert r == {"id": "photo"} and n == 1


def test_dna_reaches_scene_from_plan():
    assert visuals.dna_video_only({"_dna": {"media_rule": "video_only"}}, {"settings": {}})
    assert not visuals.dna_video_only({"_dna": {"media_rule": "mixed"}}, {"settings": {}})
