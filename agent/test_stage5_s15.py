"""S1.5 — confiabilidade da Etapa 5: reserva concorrente de fotos e _master_clip no registro único de intervalos.
Sem rede externa e sem IA: buscas são dublês locais; os cortes do vídeo-mestre são FFmpeg real sobre um MP4 720p local."""
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import visuals
from test_visual_workers import Runner, context, local_images  # noqa: F401
from test_stage5_s1_guarantee import PAGE, forbidden, review, runner, seconds

LONG = "palavra " * 12  # 5,8 s de cena


# 1. Reserva concorrente de fotos ------------------------------------------------------------------------------

def test_only_one_of_many_workers_claims_the_same_photo():
    recent, gate = visuals._Recent(), threading.Barrier(8)

    def claim(owner):
        gate.wait(timeout=5)
        return recent.claim("foto", owner, 12)

    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(claim, range(8)))
    assert got.count(True) == 1
    assert recent.pending == {"foto": got.index(True)} and list(recent) == []


def test_failed_scene_releases_and_confirmed_stays_protected():
    recent = visuals._Recent()
    assert recent.claim("a", 0, 12) and recent.claim("b", 0, 12)
    assert not recent.claim("a", 1, 12)
    recent.abandon(0)                                   # cena 0 falhou antes de concluir
    assert recent.pending == {} and recent.claim("a", 1, 12)
    recent.confirm(1, "a")                              # cena 1 concluiu com a foto
    assert list(recent) == ["a"] and recent.pending == {}
    assert not recent.claim("a", 2, 12)
    recent.abandon(2)                                   # falha de outra cena não solta a foto confirmada
    assert list(recent) == ["a"] and not recent.claim("a", 3, 12)
    recent.abandon(1)                                   # a própria cena falhou depois (ex.: publicação): foto livre
    assert list(recent) == [] and recent.kept == {} and recent.claim("a", 3, 12)


def test_two_workers_never_download_the_same_photo(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": "unica", "url": url + "unica.jpg", "page": url, "text": q}])
    real_download, downloads, loser_done = visuals._download_image, [], threading.Event()

    def slow_download(c, tmp, *a, **k):
        downloads.append(c["id"])
        assert loser_done.wait(timeout=5), "o outro worker não foi recusado enquanto a foto estava reservada"
        return real_download(c, tmp, *a, **k)

    monkeypatch.setattr(visuals, "_download_image", slow_download)
    ctx, recent, run, gate = context(tmp_path, 2), visuals._Recent(), runner(), threading.Barrier(2)

    def pick(sc):
        gate.wait(timeout=5)
        got = visuals.pick_web_image(run, {}, "Pessoa0 foto arquivo", tmp_path, sc, ctx["prod"], recent, 4)
        if got is None:
            loser_done.set()
        return got

    with ThreadPoolExecutor(max_workers=2) as pool:
        got = list(pool.map(pick, ctx["scenes"]))
    assert downloads == ["unica"]
    assert [g is None for g in got].count(True) == 1 and len(run.api.assets) == 1
    winner = 0 if got[0] else 1
    assert recent.pending == {visuals._web_photo_key({"url": url + "unica.jpg"}): winner}          # reservada até a cena confirmar ou falhar


def test_failed_download_returns_the_photo(tmp_path, monkeypatch):
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": "quebrada", "url": "http://x/q.jpg", "page": "http://x", "text": q}])
    monkeypatch.setattr(visuals, "_download_image", lambda *a, **k: None)
    ctx, recent = context(tmp_path, 1), visuals._Recent()
    assert visuals.pick_web_image(runner(), {}, "Pessoa0 foto arquivo", tmp_path, ctx["scenes"][0], ctx["prod"], recent, 4) is None
    assert recent.pending == {} and recent.claim("quebrada", 9, 12)


def test_two_real_workers_one_photo_second_scene_goes_to_review(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": "unica", "url": url + "unica.jpg", "page": url, "text": q}])
    monkeypatch.setattr(visuals, "_web_pick", lambda runner_, job, q, work, sc, prod, recent, window, used:
                        visuals.pick_web_image(runner_, job, q, work, sc, prod, recent, window))
    run, ctx = runner(workers=2), context(tmp_path, 2)
    for sc in ctx["scenes"]:
        sc["narration"] = sc["visual_query"] = "Pessoa0 foto arquivo"
    review(run, ctx)
    states = sorted((sc["status"], sc["asset_id"] is not None) for sc in ctx["scenes"])
    assert states == [("needs_review", False), ("visual_ok", True)]
    assert len(run.api.assets) == 1                      # a mesma foto nunca foi registrada para as duas cenas


def test_manual_media_is_kept_without_search(tmp_path, monkeypatch):
    from PIL import Image
    run, ctx = runner(workers=2), context(tmp_path, 1)
    sc = ctx["scenes"][0]
    Image.new("RGB", (1080, 1920), "gray").save(tmp_path / "img_000.jpg", quality=95)
    sc.update(status="visual_ok", asset_id="manual-1")
    ctx["assets"] = [{"id": "manual-1", "kind": "image", "source": "upload", "local_path": str(tmp_path / "img_000.jpg")}]
    for name in ("web_images", "_web_pick", "pick_web_image", "_download_image", "_master_clip"):
        monkeypatch.setattr(visuals, name, forbidden)
    visuals.pick_visuals(run, {"id": "job"}, ctx)
    assert sc["status"] == "visual_ok" and sc["asset_id"] == "manual-1" and run.api.assets == []


# 2. _master_clip no registro único de intervalos --------------------------------------------------------------

@pytest.fixture(scope="module")
def master_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("master") / "master_0.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=32",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def master(master_file, shots):
    return {"path": master_file, "shots": [(master_file, a, b) for a, b in shots], "used": set(), "vid": "MASTERVID01",
            "title": "vídeos-mestres", "channel": "YouTube", "links": [PAGE], "auto": True, "subs": {}, "sources": {str(master_file): PAGE}}


def scene(i):
    return {"idx": i, "narration": LONG}


def test_master_clip_real_cuts_stay_inside_their_shots(tmp_path, master_file):
    m, reg, need = master(master_file, [(2.0, 9.0), (9.0, 12.0), (14.0, 21.5)]), visuals.UsedIntervals(), visuals._scene_secs(scene(0))
    cuts = [visuals._master_clip(runner(), {}, m, scene(i), tmp_path / f"vid_{i}.mp4", {}, reg) for i in range(3)]
    assert cuts[0] and cuts[1] and cuts[2] is None       # a tomada de 3 s não cobre 5,8 s: nunca é esticada nem invadida
    spans = sorted(reg.used(PAGE))
    assert spans == [(2.1, 7.9), (14.1, 19.9)]
    for i, (c, shot) in enumerate(zip(cuts[:2], [(2.0, 9.0), (14.0, 21.5)])):
        sel, real = c["selection"], seconds(tmp_path / f"vid_{i}.mp4")
        assert sel["visual_verified"] is False and sel["review_status"] == "pending"
        assert sel["shot"] == list(shot) and sel["source_key"] == visuals.UsedIntervals.key(PAGE) and c["page"] == PAGE
        assert 0 < real <= need + visuals.MASTER_FRAME
        assert shot[0] <= sel["interval"][0] and sel["interval"][0] + real <= shot[1]
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / f"vid_{i}.mp4"), "-f", "null", "-"], check=True)
    assert spans[0][1] + reg.GAP <= spans[1][0]          # sem sobreposição entre as duas cenas


def test_master_clip_two_real_workers_get_distinct_intervals(tmp_path, master_file):
    m, reg = master(master_file, [(0.0, 15.0), (16.0, 31.0)]), visuals.UsedIntervals()
    with ThreadPoolExecutor(max_workers=2) as pool:
        cuts = list(pool.map(lambda i: visuals._master_clip(runner(), {}, m, scene(i), tmp_path / f"vid_{i}.mp4", {}, reg), range(2)))
    assert all(cuts)
    (a1, b1), (a2, b2) = sorted(reg.used(PAGE))
    assert b1 + reg.GAP <= a2 and all(seconds(tmp_path / f"vid_{i}.mp4") <= 5.8 + visuals.MASTER_FRAME for i in range(2))


def test_master_clip_respects_intervals_taken_by_other_paths(tmp_path, master_file):
    m, reg = master(master_file, [(2.0, 9.0), (14.0, 21.5)]), visuals.UsedIntervals()
    assert reg.reserve(PAGE, 3.0, 6.0)                   # trecho já usado por outra cena (YouTube/garantia)
    cut = visuals._master_clip(runner(), {}, m, scene(0), tmp_path / "vid_0.mp4", {}, reg)
    assert cut["selection"]["interval"][0] == 14.1
    assert not reg.reserve(PAGE, 15.0, 18.0)             # e o trecho do _master_clip bloqueia os outros caminhos
    assert visuals.free_master_shot(m, 5.8, lambda p: reg.reserve(PAGE, p[-2] + 0.1, p[-2] + 5.9)) is None


def test_master_clip_releases_interval_when_extraction_fails(tmp_path, master_file, monkeypatch):
    m, reg, run = master(master_file, [(2.0, 9.0)]), visuals.UsedIntervals(), runner()
    monkeypatch.setattr(visuals, "_subprocess", lambda args, **kw: None)          # FFmpeg não gera arquivo
    assert visuals._master_clip(run, {}, m, scene(0), tmp_path / "vid_0.mp4", {}, reg) is None
    assert reg.used(PAGE) == [] and any("descartada" in x for x in run.logs)

    def crash(args, **kw):
        raise visuals.Cancelled("pausado")

    m2 = master(master_file, [(2.0, 9.0)])
    monkeypatch.setattr(visuals, "_subprocess", crash)
    with pytest.raises(visuals.Cancelled):
        visuals._master_clip(run, {}, m2, scene(0), tmp_path / "vid_1.mp4", {}, reg)
    assert reg.used(PAGE) == []


def test_master_clip_rejects_file_longer_than_the_window(tmp_path, master_file, monkeypatch):
    m, reg, real = master(master_file, [(2.0, 9.0)]), visuals.UsedIntervals(), visuals._subprocess

    def too_long(args, **kw):                             # simula um corte que ignora o fim pedido
        if args[0] == "ffmpeg" and "-t" in args:
            args = [*args]
            args[args.index("-t") + 1] = "9.00"
        return real(args, **kw)

    monkeypatch.setattr(visuals, "_subprocess", too_long)
    assert visuals._master_clip(runner(), {}, m, scene(0), tmp_path / "vid_0.mp4", {}, reg) is None
    assert reg.used(PAGE) == [] and not (tmp_path / "vid_0.mp4").exists()
