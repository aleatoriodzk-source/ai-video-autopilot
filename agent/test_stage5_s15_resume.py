"""Retomada S1.5: disco temporário, publicação e downloads locais, sem IA/rede externa."""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from PIL import Image
import visuals
from visual_checkpoint import SceneCheckpoint
from test_visual_workers import context, local_images  # noqa: F401
from test_stage5_s1_guarantee import runner, review


def published(ctx, selection=None, source="web"):
    sc = ctx["scenes"][0]
    path = ctx["work"] / "img_000.jpg"
    Image.new("RGB", (960, 720), "gray").save(path)
    asset = {"id": "published", "kind": "image", "source": source, "local_path": str(path),
             "source_url": "https://site.example/article", "description": "Pessoa0 foto arquivo",
             "meta": {"selection": selection or {}}}
    sc.update(status="visual_ok", asset_id=asset["id"])
    ctx["assets"] = [asset]
    cp = SceneCheckpoint(ctx, sc, visuals._img_ok)
    cp.capture(path, asset_id=asset["id"], asset=asset)
    return cp, path.read_bytes()


def route(monkeypatch, urls):
    monkeypatch.setattr(visuals, "web_images", lambda q: [
        {"id": "web:" + u, "url": u, "page": "https://site.example/article", "text": q} for u in urls])
    monkeypatch.setattr(visuals, "_web_pick", lambda r, j, q, w, sc, p, recent, window, used:
                        visuals.pick_web_image(r, j, q, w, sc, p, recent, window))


def test_resume_used_photo_never_repeats(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    ctx, run = context(tmp_path, 2), runner(workers=2)
    key = visuals._web_photo_key({"url": url + "a.jpg"})
    published(ctx, {"photo_key": key})
    route(monkeypatch, [url + "a.jpg?utm_source=another"])
    for sc in ctx["scenes"]: sc["narration"] = sc["visual_query"] = "Pessoa0 foto arquivo"
    # Restore matching signature after setting narration.
    cp = SceneCheckpoint(ctx, ctx["scenes"][0], visuals._img_ok)
    cp.capture(tmp_path / "img_000.jpg", asset_id="published", asset=ctx["assets"][0])
    review(run, ctx)
    assert ctx["scenes"][0]["asset_id"] == "published"
    assert ctx["scenes"][1]["status"] == "needs_review" and not run.api.assets


def test_different_photos_same_page_remain_available(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    ctx, run = context(tmp_path, 3), runner(workers=2)
    published(ctx, {"photo_key": visuals._web_photo_key({"url": url + "old.jpg"})})
    route(monkeypatch, [url + "a.jpg", url + "b.jpg"])
    visuals.pick_visuals(run, {"id": "job"}, ctx)
    keys = [a["meta"]["selection"]["photo_key"] for a in run.api.assets]
    assert len(keys) == len(set(keys)) == 2
    assert all(sc["status"] == "visual_ok" for sc in ctx["scenes"])


def test_two_workers_after_restore_only_one_claim():
    recent, gate = visuals._Recent(), threading.Barrier(2)
    cp = SimpleNamespace(record={"asset": {"kind": "image", "source": "web", "meta": {
        "selection": {"photo_key": "photo:site/old.jpg"}}}})
    visuals._restore_photo_history(recent, cp, [])
    def claim(owner):
        gate.wait(timeout=5)
        assert not recent.claim("photo:site/old.jpg", owner, 12)
        return recent.claim("photo:site/new.jpg", owner, 12)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(claim, [1, 2])).count(True) == 1
    recent.abandon(1); recent.abandon(2)
    assert not recent.pending and recent.claim("photo:site/new.jpg", 3, 12)
    assert not recent.claim("photo:site/old.jpg", 3, 12)


def test_failed_download_releases_canonical_reservation(tmp_path, monkeypatch):
    ctx, recent = context(tmp_path, 1), visuals._Recent()
    route(monkeypatch, ["https://site/a.jpg"])
    monkeypatch.setattr(visuals, "_download_image", lambda *a: None)
    assert visuals.pick_web_image(runner(), {}, "Pessoa0 foto arquivo", tmp_path,
                                  ctx["scenes"][0], ctx["prod"], recent, 4) is None
    assert not recent.pending and recent.claim("photo:site/a.jpg", 9, 12)


def test_manual_published_file_and_choice_unchanged(tmp_path, monkeypatch):
    ctx, run = context(tmp_path, 1), runner()
    _, before = published(ctx, source="upload")
    route(monkeypatch, [])
    visuals.pick_visuals(run, {"id": "job"}, ctx)
    assert (tmp_path / "img_000.jpg").read_bytes() == before
    assert ctx["scenes"][0]["asset_id"] == "published" and not run.api.assets


@pytest.mark.parametrize("selection, expected", [
    ({}, None),
    ({"download_url": "https://site/a.jpg", "download_source": "preview"}, None),
    ({"download_url": "https://site/a.jpg?utm_source=x", "download_source": "original"}, "photo:site/a.jpg"),
])
def test_legacy_checkpoint_never_guesses_from_generic_metadata(tmp_path, selection, expected):
    ctx, recent = context(tmp_path, 1), visuals._Recent()
    cp, before = published(ctx, selection)
    loaded = SceneCheckpoint(ctx, ctx["scenes"][0], visuals._img_ok)
    assert loaded.recover(ctx["assets"])
    visuals._restore_photo_history(recent, loaded, ctx["assets"])
    assert recent.restored == ({expected} if expected else set())
    assert recent.claim("photo:site/different.jpg", 1, 12)
    assert (tmp_path / "img_000.jpg").read_bytes() == before
