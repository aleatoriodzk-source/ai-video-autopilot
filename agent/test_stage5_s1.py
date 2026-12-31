"""S1 da Etapa 5: checkpoint fiel à assinatura, sem foto emprestada, reuso por intervalo e deduplicação.
Sem rede, sem IA: buscas e downloads são dublês locais."""
import json
from pathlib import Path

import pytest
import selection_rules
import visuals
from selection_rules import canonical_source
from visual_checkpoint import SceneCheckpoint
from visuals import UsedIntervals
from test_visual_workers import Runner, context, local_images  # noqa: F401


def published(tmp_path, ctx, runner, name="img_000.jpg"):
    """Publica a cena 0 com journal, como uma execução anterior concluída."""
    cp = SceneCheckpoint(ctx, ctx["scenes"][0], lambda path: True)
    media = cp.stage / name
    media.write_bytes(b"midia local")
    cp.record["asset"] = {"kind": "image", "local_path": str(tmp_path / name)}
    cp.capture(media, asset_id="asset-old", asset=cp.record["asset"])
    return cp.finish(runner, {}, media)


# 1. Checkpoint ------------------------------------------------------------------------------------------------

def test_unchanged_scene_recovers_its_checkpoint(tmp_path):
    ctx, runner = context(tmp_path, 1), Runner()
    final = published(tmp_path, ctx, runner)
    cp = SceneCheckpoint(ctx, ctx["scenes"][0], lambda path: True)
    assert cp.discarded is None and cp.recover(ctx["assets"]) == final


@pytest.mark.parametrize("change", ["narration", "visual_query", "research", "plan_choice", "manual", "video_only_format"])
def test_checkpoint_with_other_signature_is_discarded(tmp_path, change):
    ctx, runner = context(tmp_path, 1), Runner()
    final = published(tmp_path, ctx, runner)
    sc = ctx["scenes"][0]
    ctx["assets"] = [{"id": "asset-old", "kind": "image", "local_path": str(final)}]
    if change in ("narration", "visual_query"):
        sc[change] = "outro personagem, outra ação"
    elif change == "research":
        ctx["prod"]["settings"]["scene_research"] = {"0": "nova pesquisa do editor"}
    elif change == "plan_choice":
        sc["_plan_choice"] = {"id": "B", "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA"}
    elif change == "manual":
        ctx["prod"]["settings"]["scene_media"] = {"0": "C:/midias/escolha.mp4"}
    else:
        ctx["prod"]["settings"]["format"] = "9:16"
    cp = SceneCheckpoint(ctx, sc, lambda path: True)
    # A cena continua publicada como visual_ok com o arquivo antigo no disco: mesmo assim não é adotada.
    assert sc["status"] == "visual_ok" and final.is_file()
    assert cp.discarded == "assinatura diferente da cena atual"
    assert cp.recover(ctx["assets"]) is None


def test_explicit_request_without_journal_is_not_adopted(tmp_path):
    ctx = context(tmp_path, 1)
    legacy = tmp_path / "img_000.jpg"
    legacy.write_bytes(b"antiga")
    ctx["scenes"][0].update(asset_id="old", status="visual_ok")
    assets = [{"id": "old", "kind": "image", "local_path": str(legacy)}]
    # Produção antiga, sem pedido explícito: continua pronta (não rebaixa cenas concluídas).
    assert SceneCheckpoint(ctx, ctx["scenes"][0], lambda path: True).recover(assets) == legacy
    (tmp_path / ".visual_checkpoints").exists() and [p.unlink() for p in (tmp_path / ".visual_checkpoints").iterdir()]
    ctx["prod"]["settings"]["scene_media"] = {"0": "C:/midias/escolha.mp4"}
    cp = SceneCheckpoint(ctx, ctx["scenes"][0], lambda path: True)
    assert cp.discarded == "pedido explícito sem registro" and cp.recover(assets) is None


def test_manual_choice_with_matching_checkpoint_is_protected(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 1), Runner()
    ctx["prod"]["settings"]["scene_media"] = {"0": "C:/midias/escolha.jpg"}
    final = published(tmp_path, ctx, runner)
    before = final.read_bytes()
    monkeypatch.setattr(visuals, "_img_ok", lambda path, *a, **k: True)
    monkeypatch.setattr(visuals, "_web_pick", lambda *a, **k: pytest.fail("escolha manual não pode ser pesquisada de novo"))
    monkeypatch.setattr(visuals, "_download", lambda *a, **k: pytest.fail("escolha manual não pode ser baixada de novo"))
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert final.read_bytes() == before and ctx["scenes"][0]["asset_id"] == "asset-old"


def test_discard_is_logged_and_scene_reselected(tmp_path, monkeypatch, local_images):  # noqa: F811
    url, _ = local_images
    ctx, runner = context(tmp_path, 1), Runner()
    published(tmp_path, ctx, runner)
    ctx["scenes"][0]["narration"] = "Pessoa0 foto arquivo em outro momento"
    logs = []
    runner.log = lambda job, msg, *a, **k: logs.append(msg)
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": q, "url": url + "nova", "page": url, "text": q}])
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert any("checkpoint descartado" in m for m in logs)
    assert ctx["scenes"][0]["asset_id"] != "asset-old" and ctx["scenes"][0]["status"] == "visual_ok"


# 2. Fallback --------------------------------------------------------------------------------------------------

def test_scene_without_media_never_borrows_previous_photo(tmp_path, monkeypatch, local_images):  # noqa: F811
    url, _ = local_images
    ctx, runner = context(tmp_path, 2), Runner()
    runner.cfg = {**runner.cfg, "visual_workers": 1}
    for sc in ctx["scenes"]:
        sc.update(narration="Pessoa foto arquivo", visual_query="Pessoa foto arquivo")  # mesma busca nas duas cenas
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": q, "url": url, "page": url, "text": q}])
    original = visuals._download
    def download(link, out, **kw):
        if "001" in out.name:
            raise RuntimeError("falha de rede da cena 2")
        return original(link, out, **kw)
    monkeypatch.setattr(visuals, "_download", download)
    with pytest.raises(visuals.media.MediaError, match="aguardando revisão"):
        visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert runner.api.scenes["s0"]["status"] == "visual_ok"
    assert runner.api.scenes["s1"] == {"status": "needs_review", "asset_id": None}
    assert len(runner.api.assets) == 1 and not (tmp_path / "img_001.jpg").exists()
    assert not any("reaproveitada" in str(a.get("description")) for a in runner.api.assets)
    journal = json.loads(next(p for p in (tmp_path / ".visual_checkpoints").iterdir()
                              if json.loads(p.read_text())["idx"] == 1).read_text())
    assert journal["state"] == "failed" and journal["error"]


def test_source_has_no_photo_reuse_path():
    src = Path(visuals.__file__).read_text(encoding="utf-8")
    assert "recent_imgs" not in src and "reaproveitada (Ken Burns)" not in src


# 3. Reuso por intervalo ---------------------------------------------------------------------------------------

def test_same_video_serves_distinct_intervals_only():
    reg = UsedIntervals()
    assert reg.reserve("yt:AAAAAAAAAAA", 10, 14)
    assert reg.reserve("https://youtu.be/AAAAAAAAAAA?t=30", 30, 34)      # outro trecho do mesmo vídeo
    assert not reg.reserve("https://www.youtube.com/watch?v=AAAAAAAAAAA", 12, 16)  # cruza o primeiro
    assert not reg.reserve("yt:AAAAAAAAAAA", 14.2, 18)                    # colado demais (margem de 0,5 s)
    assert reg.reserve("yt:BBBBBBBBBBB", 10, 14)                          # outro vídeo, mesmo instante
    reg.block("yt:AAAAAAAAAAA")
    assert not reg.reserve("yt:AAAAAAAAAAA", 100, 104)
    assert reg.used("yt:AAAAAAAAAAA") == [(10.0, 14.0), (30.0, 34.0)]


def test_resume_seeds_intervals_of_published_scenes():
    reg = UsedIntervals()
    reg.seed("https://www.youtube.com/watch?v=AAAAAAAAAAA&t=40", 4)
    reg.seed("https://www.tiktok.com/@canal/video/123456", 4)  # instante desconhecido: fonte não é reutilizada
    assert not reg.free("yt:AAAAAAAAAAA", 41, 45) and reg.free("yt:AAAAAAAAAAA", 60, 64)
    assert reg.blocked("tt:123456")


def fake_youtube(monkeypatch, entries, slice_ok=True):
    calls = {"search": 0, "slice": [], "download": []}
    def ytdlp(args):
        if "--flat-playlist" in args:
            calls["search"] += 1
            return json.dumps({"entries": entries})
        calls["download"].append(args[-1])
        Path(args[args.index("-o") + 1]).write_bytes(b"v" * 30000)
        return ""
    def stream_slice(vid, start, secs, raw):
        calls["slice"].append((vid, start, secs))
        if slice_ok:
            raw.write_bytes(b"v" * 30000)
        return slice_ok
    monkeypatch.setattr(visuals, "_YT_CACHE", {})
    monkeypatch.setattr(visuals, "_yt_remember", lambda *a, **k: None)  # não grava cache de busca em disco
    monkeypatch.setattr(visuals, "_yt_searches", lambda *a, **k: ["ytsearch5:assunto"])
    monkeypatch.setattr(visuals, "_ytdlp", ytdlp)
    monkeypatch.setattr(visuals, "_stream_slice", stream_slice)
    monkeypatch.setattr(visuals, "_video_ok", lambda path: True)
    monkeypatch.setattr(visuals, "_best_window", lambda raw, need, documentary=False: 1.0)
    monkeypatch.setattr(visuals, "_run", lambda args: Path(args[-1]).write_bytes(b"c" * 30000))
    monkeypatch.setattr(selection_rules, "video_candidate_relevance",
                        lambda e, sc, q: {"ok": True, "status": "eligible", "score": 1, "reason": "teste"})
    return calls


def test_two_scenes_reuse_one_long_video_in_distinct_intervals(tmp_path, monkeypatch):
    calls = fake_youtube(monkeypatch, [{"id": "AAAAAAAAAAA", "title": "Assunto real", "duration": 300}])
    reg, runner, got = UsedIntervals(), Runner(), []
    for idx in range(3):
        sc = {"idx": idx, "narration": "assunto", "visual_query": "assunto", "_topic": "assunto"}
        got.append(visuals.youtube_clip(runner, {}, "assunto", sc, tmp_path / f"vid_{idx:03d}.mp4", reg))
    assert all(got), "o vídeo não pode ser banido depois da primeira cena"
    spans = sorted(tuple(c["interval"]) for c in got)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), spans
    assert sorted(reg.used("yt:AAAAAAAAAAA")) == [(float(a), float(b)) for a, b in spans]
    assert len(calls["slice"]) == 3 and not reg.busy


def test_unprocessed_candidates_are_not_banned(tmp_path, monkeypatch):
    entries = [{"id": f"{c}" * 11, "title": "Assunto real", "duration": 300} for c in "ABCDE"]
    fake_youtube(monkeypatch, entries)
    reg = UsedIntervals()
    sc = {"idx": 0, "narration": "assunto", "visual_query": "assunto", "_topic": "assunto"}
    first = visuals.youtube_clip(Runner(), {}, "assunto", sc, tmp_path / "vid_000.mp4", reg)
    used = {k: v for k, v in reg.spans.items() if v}
    assert list(used) == [canonical_source(first["id"])] and not reg.dead and not reg.busy


# 4. Deduplicação ----------------------------------------------------------------------------------------------

def test_failed_source_is_not_processed_again_by_other_scenes(tmp_path, monkeypatch):
    calls = fake_youtube(monkeypatch, [{"id": "AAAAAAAAAAA", "title": "Assunto real", "duration": 300}], slice_ok=False)
    monkeypatch.setattr(visuals, "_ytdlp", lambda args, real=visuals._ytdlp: real(args) if "--flat-playlist" in args
                        else (calls["download"].append(args[-1]), (_ for _ in ()).throw(RuntimeError("HTTP 403")))[1])
    reg = UsedIntervals()
    for idx in range(3):
        sc = {"idx": idx, "narration": "assunto", "visual_query": "assunto", "_topic": "assunto"}
        assert visuals.youtube_clip(Runner(), {}, "assunto", sc, tmp_path / f"vid_{idx:03d}.mp4", reg) is None
    assert len(calls["download"]) == 1 and len(calls["slice"]) == 1
    assert reg.blocked("yt:AAAAAAAAAAA") and not reg.used("yt:AAAAAAAAAAA")


def test_canonical_source_merges_address_variants():
    yt = {canonical_source(u) for u in ("https://www.youtube.com/watch?v=AAAAAAAAAAA&t=10", "https://youtu.be/AAAAAAAAAAA?si=x",
                                        "https://youtube.com/shorts/AAAAAAAAAAA", "yt:AAAAAAAAAAA:12.5", "yt:AAAAAAAAAAA")}
    assert yt == {"yt:AAAAAAAAAAA"}
    assert canonical_source("https://www.tiktok.com/@a/video/987?lang=pt") == "tt:987" == canonical_source("tt:987:3.0")
    assert canonical_source("https://WWW.Site.com/foto.jpg?utm_source=x&w=800") == canonical_source("https://site.com/foto.jpg?w=800")
    assert canonical_source("https://site.com/a.jpg") != canonical_source("https://site.com/b.jpg")


def test_duplicate_image_candidates_are_evaluated_once(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(visuals, "web_images", lambda q: [
        {"id": f"{q}-1", "url": "https://www.site.com/foto.jpg?utm_source=a", "page": "https://site.com", "text": q},
        {"id": f"{q}-2", "url": "https://site.com/foto.jpg", "page": "https://site.com", "text": q}])
    monkeypatch.setattr(selection_rules, "relevance", lambda c, ctx, cat: seen.append(c["url"]) or {"ok": False, "reason": "teste"})
    monkeypatch.setattr(visuals, "_download", lambda *a, **k: pytest.fail("candidato recusado não é baixado"))
    ctx = context(tmp_path, 1)
    try:
        visuals.pick_web_image(Runner(), {}, "Pessoa0 foto arquivo", tmp_path, ctx["scenes"][0], ctx["prod"], visuals._Recent(), 4)
    except Exception:
        pass
    assert len(seen) == 1
