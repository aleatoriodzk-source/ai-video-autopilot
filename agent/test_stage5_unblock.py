"""Etapa 5 destravada: nomes vs contexto, fotos horizontais adaptadas, miniatura ampliada, cancelamento."""
import subprocess, threading, time
from pathlib import Path
import pytest
from selection_rules import name_phrases, scene_context
import visuals


def test_club_novel_and_weapon_are_context_not_person():
    assert name_phrases("Leon Goretzka Schalke")[0] == "Leon Goretzka"
    assert name_phrases("Betty Faria Pecado Capital") == ["Betty Faria", "Pecado Capital"]
    assert name_phrases("Thor Stormbreaker") == ["Thor"]
    assert "Mjolnir" not in name_phrases("Thor segurando Mjolnir")


def test_objects_and_places_never_become_actors():
    ctx = scene_context({"visual_query": "Fachada Estúdios Globo", "narration": "Francisco Cuoco gravava ali"})
    assert ctx["names"] == []


def _img(path, w, h):
    from PIL import Image
    Image.new("RGB", (w, h), (120, 80, 40)).save(path)


def test_landscape_photo_becomes_vertical_instead_of_deleted(tmp_path):
    p = tmp_path / "a.jpg"; _img(p, 1600, 900)
    assert visuals._verticalize(p, 1080, 1920)
    assert visuals._img_dims(p) == (1080, 1920)


def test_sharp_thumbnail_is_upscaled_but_tiny_rejected(tmp_path):
    ok, tiny = tmp_path / "ok.jpg", tmp_path / "tiny.jpg"
    _img(ok, 640, 420); _img(tiny, 300, 200)
    assert visuals._upscale_preview(ok) and visuals._img_ok(ok)
    assert not visuals._upscale_preview(tiny)


def test_cancel_kills_running_child_process():
    visuals.CANCEL.clear()
    err = {}

    def work():
        try:
            visuals._subprocess(["sleep", "30"], timeout=60)
        except Exception as e:
            err["e"] = e
    t = threading.Thread(target=work); t.start()
    for _ in range(50):
        if visuals._PROCS:
            break
        time.sleep(0.05)
    t0 = time.time()
    visuals.CANCEL.set(); visuals.kill_children(); t.join(5)
    assert not t.is_alive() and time.time() - t0 < 5
    assert isinstance(err.get("e"), visuals.Cancelled)
    with pytest.raises(visuals.Cancelled):
        visuals._subprocess(["true"])
    visuals.CANCEL.clear()


def test_exhausted_search_marks_review_without_borrowing(tmp_path, monkeypatch):
    """Cena sem mídia aprovada fica needs_review sem mídia de outra cena; a produção para antes do render."""
    import pytest
    from test_visual_workers import context, Runner
    from PIL import Image
    ctx = context(tmp_path, 3)
    def fake_pick(runner, job, q, work, sc, prod, recent, window, *a, **k):
        if sc["idx"] == 1:
            return None
        out = work / f"img_{sc['idx']:03d}.jpg"
        Image.new("RGB", (1080, 1920), "gray").save(out)
        aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "image", "source": "web", "local_path": str(out), "description": q})["id"]
        return {"id": aid, "key": str(sc["idx"])}
    monkeypatch.setattr(visuals, "pick_web_image", fake_pick)
    monkeypatch.setattr(visuals, "_web_pick", lambda *a, **k: fake_pick(*a[:8]))
    runner = Runner()
    with pytest.raises(visuals.media.MediaError):
        visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert runner.api.scenes["s1"]["status"] == "needs_review" and runner.api.scenes["s1"]["asset_id"] is None
    assert len(runner.api.assets) == 2
