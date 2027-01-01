"""Microcorreção da S1: os dois caminhos de garantia da Etapa 5 (foto e tomada do vídeo-mestre).
Sem rede e sem IA: buscas são dublês locais; os cortes do vídeo-mestre são FFmpeg real sobre um MP4 720p local."""
import io
import json
import subprocess

import pytest
from PIL import Image
import visuals
from test_visual_workers import Panel, Runner, context, local_images  # noqa: F401

PAGE = "https://www.youtube.com/watch?v=MASTERVID01"
LONG = "palavra " * 12  # fala de 12 palavras = 5,8 s de cena


def forbidden(*args, **kwargs):
    pytest.fail("busca ou download que não podia acontecer")


def runner(workers=1, **cfg):
    r = Runner()
    r.cfg = {**r.cfg, "visual_workers": workers, **cfg}
    r.logs = []
    r.log = lambda job, msg, *a, **k: r.logs.append(msg)
    return r


def review(run, ctx):
    with pytest.raises(visuals.media.MediaError, match="revisão"):
        visuals.pick_visuals(run, {"id": "job"}, ctx)


def seconds(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return float(out.stdout.strip())


# 1 e 2. Foto de garantia --------------------------------------------------------------------------------------

def test_guarantee_never_repeats_photo_refused_by_history(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": "unica", "url": url + "unica.jpg", "page": url, "text": q}])
    run, ctx = runner(), context(tmp_path, 2)
    for sc in ctx["scenes"]:
        sc["narration"] = sc["visual_query"] = "Pessoa0 foto arquivo"
    review(run, ctx)
    first, second = ctx["scenes"]
    assert first["status"] == "visual_ok" and first["asset_id"]
    # A única foto já serviu a cena 1: a garantia não a aceita de novo, a cena 2 fica sem mídia e em revisão.
    assert second["status"] == "needs_review" and second["asset_id"] is None
    assert len(run.api.assets) == 1
    assert not (tmp_path / "img_001.jpg").exists()
    journal = json.loads(next(p for p in tmp_path.rglob("*.json") if json.loads(p.read_text()).get("scene_id") == "s1").read_text())
    assert journal["state"] == "failed" and "nenhuma mídia adequada" in journal["error"]


def test_guarantee_photo_is_only_a_candidate(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": "foto", "url": url + "foto.jpg", "page": url, "text": q}])
    monkeypatch.setattr(visuals, "_web_pick", lambda *a, **k: None)  # a busca normal não achou nada
    run, ctx = runner(), context(tmp_path, 1)
    review(run, ctx)
    sc = ctx["scenes"][0]
    selection = run.api.assets[0]["meta"]["selection"]
    assert sc["status"] == "needs_review" and sc["asset_id"] == "asset-0"
    assert selection["visual_verified"] is False and selection["review_status"] == "pending" and selection["guarantee"] is True
    assert any("candidata de garantia" in m for m in run.logs)


def test_strict_search_still_approves_and_strict_false_marks_candidate(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": "foto", "url": url + "foto.jpg", "page": url, "text": q}])
    ctx, metas = context(tmp_path, 1), []
    for strict in (True, False):
        run = runner()
        visuals.pick_web_image(run, {}, "Pessoa0 foto arquivo", tmp_path, ctx["scenes"][0], ctx["prod"], visuals._Recent(), 4, strict=strict)
        metas.append(run.api.assets[0]["meta"]["selection"])
    assert "visual_verified" not in metas[0] and metas[1]["visual_verified"] is False


# 3, 4 e 5. Tomada do vídeo-mestre -----------------------------------------------------------------------------

def test_master_shot_must_cover_the_scene_inside_its_own_limits():
    m = {"shots": [(10.0, 13.0), (13.6, 19.8), (20.0, 29.0)], "used": set()}
    assert visuals.free_master_shot(m, 5.8) == (20.0, 29.0)
    assert visuals.free_master_shot(m, 5.8) == (13.6, 19.8)
    assert visuals.free_master_shot(m, 5.8) is None  # a de 3 s não cobre 5,8 s: nunca é esticada para a vizinha
    assert (10.0, 13.0) not in m["used"]


def test_master_shot_refused_by_interval_control_is_not_spent():
    m = {"shots": [(0.0, 9.0), (20.0, 27.0)], "used": set()}
    assert visuals.free_master_shot(m, 5.0, lambda p: p[0] != 0.0) == (20.0, 27.0)
    assert m["used"] == {(20.0, 27.0)}


@pytest.fixture(scope="module")
def master_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("master") / "master_0.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=32",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def master_run(tmp_path, monkeypatch, master_file, n, shots):
    master = {"path": master_file, "shots": [(master_file, a, b) for a, b in shots], "used": set(), "vid": "MASTERVID01",
              "title": "vídeos-mestres", "channel": "YouTube", "links": [PAGE], "auto": True, "subs": {}, "sources": {str(master_file): PAGE}}
    made = []

    class Spy(visuals.UsedIntervals):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(visuals, "UsedIntervals", Spy)
    monkeypatch.setattr(visuals, "_master_pack", lambda *a, **k: master)
    monkeypatch.setattr(visuals, "_master_clip", lambda *a, **k: None)  # seleção normal do mestre não achou trecho
    monkeypatch.setattr(visuals, "_web_pick", lambda *a, **k: None)
    monkeypatch.setattr(visuals, "pick_web_image", forbidden)           # video_only: nenhuma foto
    run, ctx = runner(), context(tmp_path, n)
    ctx["prod"]["settings"] = {"video_only": True, "source_urls": [PAGE]}
    ctx["prod"]["topic"] = "Pessoa0"
    for sc in ctx["scenes"]:
        sc["narration"], sc["visual_query"] = LONG, "Pessoa0 cena"
    review(run, ctx)
    return run, ctx, made[0]


def test_master_guarantee_stays_inside_shot_and_registers_intervals(tmp_path, monkeypatch, master_file):
    # Mesmo desenho do teste real: tomada de 3 s (10–13) colada a outra (13,6–19,8) e uma longa (20–29).
    run, ctx, used = master_run(tmp_path, monkeypatch, master_file, 2, [(10.0, 13.0), (13.6, 19.8), (20.0, 29.0)])
    need = visuals._scene_secs(ctx["scenes"][0])
    spans = sorted(used.spans["yt:MASTERVID01"])
    assert spans == [(13.7, pytest.approx(13.7 + need)), (20.1, pytest.approx(20.1 + need))]
    assert spans[0][1] <= spans[1][0]  # nenhum segundo repetido entre as duas cenas
    shots = {13.7: (13.6, 19.8), 20.1: (20.0, 29.0)}
    for sc in ctx["scenes"]:
        asset = next(a for a in run.api.assets if a["local_path"].endswith(f"vid_{sc['idx']:03d}.mp4"))
        sel = asset["meta"]["selection"]
        start, end = sel["interval"]
        real = seconds(tmp_path / f"vid_{sc['idx']:03d}.mp4")
        assert sc["status"] == "needs_review" and sc["asset_id"]          # candidata, nunca aprovação automática
        assert sel["visual_verified"] is False and sel["source_key"] == "yt:MASTERVID01"
        assert asset["source_url"] == f"{PAGE}&t={int(start)}"
        assert need - 0.1 <= real <= need + visuals.MASTER_FRAME           # duração real = intervalo permitido
        assert shots[start][0] <= start and end <= shots[start][1]          # não sai da própria tomada
        assert sel["shot"] == list(shots[start])


def test_master_guarantee_without_fitting_shot_goes_to_review_without_media(tmp_path, monkeypatch, master_file):
    run, ctx, used = master_run(tmp_path, monkeypatch, master_file, 2, [(10.0, 13.0), (20.0, 29.0)])
    done = [sc for sc in ctx["scenes"] if sc["asset_id"]]
    empty = [sc for sc in ctx["scenes"] if not sc["asset_id"]]
    assert len(done) == 1 and len(empty) == 1 and empty[0]["status"] == "needs_review"
    assert len(used.spans["yt:MASTERVID01"]) == 1 and len(run.api.assets) == 1
    assert not (tmp_path / f"vid_{empty[0]['idx']:03d}.mp4").exists()


# 6. Controles manuais ------------------------------------------------------------------------------------------

def test_manual_photo_stays_approved_without_search(tmp_path, monkeypatch):
    class ManualPanel(Panel):
        def call(self, action, **kw):
            return {"url": "local://manual"} if action == "download_url" else super().call(action, **kw)

    def download(url, target, *a, **k):
        buf = io.BytesIO()
        Image.new("RGB", (1280, 720), "gray").save(buf, format="JPEG")
        target.write_bytes(buf.getvalue())

    run, ctx = runner(), context(tmp_path, 1)
    run.api = ManualPanel()
    ctx["prod"]["settings"]["scene_media"] = {"0": "manual/escolha.jpg"}
    monkeypatch.setattr(visuals, "_download", download)
    for name in ("web_images", "_web_pick", "pick_web_image", "free_master_shot"):
        monkeypatch.setattr(visuals, name, forbidden)
    visuals.pick_visuals(run, {"id": "job"}, ctx)
    sc = ctx["scenes"][0]
    assert sc["status"] == "visual_ok" and sc["asset_id"] == "asset-0"
    assert run.api.assets[0]["source"] == "upload" and run.api.assets[0]["storage_path"] == "manual/escolha.jpg"
