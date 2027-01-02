"""Etapa 5 — substituição automática do vídeo reprovado pelo Gemini, limites, disjuntor e medições. Tudo offline."""
import pytest

pytest.importorskip("requests")
import verify_client as vc
import visual_checkpoint
import visuals
from visual_checkpoint import CandidateRejected, SelectionApi

JOB = {"id": "job-1", "payload": {}}


class Api:
    def __init__(self):
        self.created = []

    def call(self, action, **kw):
        assert action == "create_asset"
        self.created.append(kw["asset"])
        return {"id": f"asset-{len(self.created)}"}


class CP:
    def __init__(self, work, scene, verifier):
        self.work, self.scene, self.verifier, self.record = work, scene, verifier, {}

    def capture(self, path, asset=None, asset_id=None):
        self.record["asset"] = asset

    def save(self):
        pass


class Runner:
    def __init__(self, api, cfg=None):
        self.api, self.cfg, self.logs = api, cfg or {}, []

    def log(self, job, msg, level="info", step=None):
        self.logs.append(msg)


class FakeClient:
    """Dublê do VerifyClient: devolve as decisões finais (já do núcleo temporal) na ordem dada."""
    def __init__(self, decisions):
        self.decisions, self.calls, self.http_calls, self.halted, self.stats = list(decisions), [], 0, None, {}

    def verify_candidate(self, **kw):
        self.calls.append(kw)
        d = self.decisions.pop(0)
        self.http_calls += 1
        out = {"decision": d if isinstance(d, str) else "NEEDS_REVIEW", "http_calls": 1, "notes": [], "cached": False}
        if not isinstance(d, str):
            out["error"] = d
        return out


def scene(idx=2, **kw):
    return {"id": f"sc-{idx}", "idx": idx, "narration": "o astronauta prepara a alface", "visual_query": "astronauta alface", **kw}


def setup(tmp_path, monkeypatch, decisions, sc=None, prod=None, cfg=None):
    sc = sc or scene(_dna={"media_rule": "video_only"})
    prod = prod or {"id": "prod-1", "topic": "NASA", "settings": {"media_rule": "video_only"}}
    client = FakeClient(decisions)
    api = Api()
    base = Runner(api, cfg)
    cp = CP(tmp_path, sc, visuals._temporal_verifier(base, JOB, sc, prod, False, client))
    runner = Runner(SelectionApi(api, cp), cfg)
    served, photos = [], []

    def youtube_clip(runner, job, q, sc, out, used):
        n = len(served)
        out.write_bytes(b"video-%d" % n * 4000)
        served.append(f"vid{n}")
        return {"id": f"yt:vid{n}:1.0", "page": f"https://www.youtube.com/watch?v=vid{n}", "title": "t", "channel": "c",
                "selection": {"reason": "metadata_eligible_not_visual_approval", "visual_verified": False}}

    monkeypatch.setattr(visuals, "youtube_clip", youtube_clip)
    monkeypatch.setattr(visuals, "_video_ok", lambda p: True)
    monkeypatch.setattr(visuals, "scene_frame", lambda sc, prod: "16:9")
    monkeypatch.setattr(visuals.media, "duration", lambda p: 6.0)
    monkeypatch.setattr(visuals, "pick_web_image", lambda *a, **k: photos.append(1) or {"id": "photo"})
    pick = lambda: visuals._web_pick(runner, JOB, "astronauta alface", tmp_path, sc, prod, None, 4, visuals.UsedIntervals())
    return pick, sc, api, client, served, photos, runner


def test_approved_first_candidate_is_published_as_verified(tmp_path, monkeypatch):
    pick, sc, api, client, served, photos, _ = setup(tmp_path, monkeypatch, ["APPROVED"])
    assert pick()["id"] == "asset-1"
    assert len(served) == 1 and len(client.calls) == 1 and not photos
    assert api.created[0]["meta"]["selection"]["visual_verified"] is True
    assert sc["_verify_first"] == "APPROVED" and sc.get("_verify_rejected", 0) == 0


def test_rejected_candidate_is_replaced_and_the_substitute_passes_the_same_check(tmp_path, monkeypatch):
    pick, sc, api, client, served, photos, runner = setup(tmp_path, monkeypatch, ["REJECTED", "APPROVED"])
    chosen = pick()
    assert served == ["vid0", "vid1"] and len(client.calls) == 2       # o substituto também foi verificado
    assert len(api.created) == 1 and chosen["key"] == "yt:vid1:1.0"     # o reprovado nunca foi publicado
    assert api.created[0]["source_url"].endswith("vid1") and api.created[0]["meta"]["selection"]["visual_verified"] is True
    assert sc["_rejected"] == ["vid0"] and sc["_verify_rejected"] == 1   # o vídeo reprovado não volta para a cena
    assert client.calls[0]["media_sha256"] != client.calls[1]["media_sha256"]
    assert any("buscando substituto" in m for m in runner.logs)


def test_all_candidates_rejected_stops_at_the_cap_without_photo_in_video_only(tmp_path, monkeypatch):
    pick, sc, api, client, served, photos, _ = setup(tmp_path, monkeypatch, ["REJECTED"] * 10)
    assert pick() is None
    assert len(served) == visuals.MAX_VERIFY_CANDIDATES == 3 and len(client.calls) == 3   # sem laço infinito
    assert api.created == [] and photos == []                                             # nada publicado, nenhuma foto


def test_cap_reached_means_no_more_verification_calls_for_the_scene(tmp_path, monkeypatch):
    pick, sc, api, client, served, photos, _ = setup(tmp_path, monkeypatch, ["REJECTED"] * 10)
    pick()
    out = CP(tmp_path, sc, None)
    sel = visuals._temporal_verifier(Runner(api), JOB, sc, {"id": "prod-1", "settings": {}}, False, client)(tmp_path / "vid_002.mp4", {})
    assert len(client.calls) == 3 and sel["visual_verified"] is False and sel["temporal"] == {"decision": "NEEDS_REVIEW", "notes": ["candidate_cap"]}
    assert out.verifier is None


@pytest.mark.parametrize("error", [{"code": "unavailable", "class": "upstream"}, {"code": "timeout", "class": "timeout"},
                                   {"code": "budget_calls", "class": "budget"}, {"code": "invalid_response", "class": "response"}])
def test_gemini_failure_or_budget_keeps_the_candidate_for_review_without_replacement(tmp_path, monkeypatch, error):
    pick, sc, api, client, served, photos, _ = setup(tmp_path, monkeypatch, [error, "APPROVED"])
    assert pick()["id"] == "asset-1"
    assert len(served) == 1 and len(client.calls) == 1                  # falha não dispara nova busca nem nova chamada
    selection = api.created[0]["meta"]["selection"]
    assert selection["visual_verified"] is False and selection["review_status"] == "pending"
    assert selection["temporal"]["decision"] == "NEEDS_REVIEW"


def test_mixed_channel_keeps_the_dna_photo_path_only_after_videos_run_out(tmp_path, monkeypatch):
    sc = scene(idx=2, _dna={"media_rule": "mixed"})
    prod = {"id": "prod-1", "topic": "NASA", "settings": {}}
    pick, sc, api, client, served, photos, _ = setup(tmp_path, monkeypatch, ["REJECTED"] * 10, sc, prod)
    assert pick() == {"id": "photo"}
    assert len(client.calls) == 3 and api.created == [] and photos == [1]


@pytest.mark.parametrize("protect", ["manual_lock", "user_set", "scene_media", "plan_choice", "image_only"])
def test_manual_choices_and_image_only_are_never_verified_or_replaced(tmp_path, protect):
    sc, prod, image_only = scene(), {"id": "prod-1", "settings": {}}, False
    if protect in ("manual_lock", "user_set"):
        prod["production_plan"] = {"scenes": [{"idx": 2, protect: True if protect == "manual_lock" else ["crop"]}]}
    elif protect == "scene_media":
        prod["settings"]["scene_media"] = {"2": "uploads/minha.mp4"}
    elif protect == "plan_choice":
        sc["_plan_choice"] = {"url": "https://www.youtube.com/watch?v=abc"}
    else:
        image_only = True
    client, api = FakeClient(["REJECTED"]), Api()
    assert visuals._temporal_verifier(Runner(api), JOB, sc, prod, image_only, client) is None
    f = tmp_path / "vid_002.mp4"
    f.write_bytes(b"x" * 100)
    SelectionApi(api, CP(tmp_path, sc, None)).call("create_asset", asset={"kind": "video", "local_path": str(f), "meta": {}})
    assert client.calls == [] and len(api.created) == 1 and "_verify_rejected" not in sc


def test_selection_api_never_publishes_a_rejected_video(tmp_path):
    sc, api = scene(), Api()
    f = tmp_path / "vid_002.mp4"
    f.write_bytes(b"x" * 100)
    rejected = lambda path, sel: {**sel, "visual_verified": False, "temporal": {"decision": "REJECTED"}}
    with pytest.raises(CandidateRejected):
        SelectionApi(api, CP(tmp_path, sc, rejected)).call("create_asset", asset={"kind": "video", "local_path": str(f), "meta": {}})
    assert api.created == [] and sc["_verify_rejected"] == 1


# ---- cliente real: disjuntor, orçamento e medições ---------------------------------------------------------------
class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def real_client(tmp_path, answers):
    sent = []

    def post(payload):
        sent.append(payload)
        return answers[min(len(sent), len(answers)) - 1](payload)

    return vc.VerifyClient("http://x", {}, tmp_path / "cache", post=post, extract=lambda m, t, out: out.write_bytes(b"\xff\xd8" + b"0" * 64)), sent


def ask(c, n):
    return c.verify_candidate(job_id="j", production_id="p", scene_idx=n, media_path="m.mp4", media_sha256=f"{n:064x}",
                              window=(0.0, 10.0), duration_s=10.0, request={"action": "x"})


def fail(code, klass, status=502):
    return lambda payload: Resp(status, {"ok": False, "error": {"code": code, "class": klass, "message": "m"}})


def test_breaker_opens_after_three_upstream_failures_and_stops_calling(tmp_path):
    c, sent = real_client(tmp_path, [fail("unavailable", "upstream")])
    results = [ask(c, n) for n in range(5)]
    assert len(sent) == vc.BREAKER_AFTER == 3 and c.halted["code"] == "circuit_open_local"
    assert {r["decision"] for r in results} == {"NEEDS_REVIEW"}
    assert results[4]["error"]["code"] == "circuit_open_local" and results[4]["http_calls"] == 0


def test_budget_block_halts_the_run_after_one_call(tmp_path):
    c, sent = real_client(tmp_path, [fail("budget_calls", "budget", 409)])
    results = [ask(c, n) for n in range(4)]
    assert len(sent) == 1 and c.halted["code"] == "budget_calls" and {r["decision"] for r in results} == {"NEEDS_REVIEW"}


def test_metrics_are_measured_from_the_run(tmp_path):
    proposal = {"decision": "REJECTED", "confidence": "high", "subject_match": False, "action_match": False, "context_match": False,
                "temporal_match": False, "dna_match": True, "action_visible_timestamps_s": [], "action_elsewhere_timestamps_s": [],
                "action_partial_timestamps_s": [], "visual_evidence": [], "uncertainty": ""}
    good = lambda p: Resp(200, {"ok": True, "model": p["model"], "prompt_version": p["prompt_version"], "phase": p["phase"],
                                "proposal": proposal, "usage": {"input_tokens": 1000, "output_tokens": 50}, "latency_ms": 5})
    c, sent = real_client(tmp_path, [good])
    ask(c, 1)
    ask(c, 1)  # mesmo arquivo e mesma janela: vem do cache, sem HTTP
    assert len(sent) == 1 and c.stats["cache_hits"] == 1 and c.stats["candidates"] == 2 and c.stats["tokens_in"] == 1000
    scenes = [{"_verify_n": 1, "_verify_first": "APPROVED", "_verify_last": "APPROVED"},
              {"_verify_n": 2, "_verify_first": "REJECTED", "_verify_last": "APPROVED"}, {}]
    m = visuals.stage5_metrics(scenes, {0: 10.0, 1: 30.0, 2: 5.0}, c, 31.0)
    assert (m["total_s"], m["scenes"], m["avg_scene_s"], m["candidates"], m["http_calls"]) == (31.0, 3, 15.0, 3, 1)
    assert (m["verified_scenes"], m["first_try_approved"], m["replaced"], m["tokens_in"], m["halted"]) == (2, 1, 1, 1000, None)
