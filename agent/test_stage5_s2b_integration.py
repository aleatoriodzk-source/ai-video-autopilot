"""S2-B — integração offline da verificação temporal. Sem rede, sem IA e sem FFmpeg: o servidor e a extração de
quadros são dublês locais. A parte do servidor (classificação do provedor, orçamento persistente, vínculo
usuário/job/produção e endpoint real) é coberta em src/test/verify-media*.test.ts; aqui fica o lado do agente."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import temporal_verifier as tv
import verify_client as vc
import visual_checkpoint
import visuals

DUR = 64.898
JOB, PROD = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
WINDOW = (35.0, 39.0)
REQ = {"subject": "NASA", "action": "duas raquetes rebatem a esfera de água", "context": "estação espacial"}


class Resp:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


class Server:
    def __init__(self, answer):
        self.answer, self.calls, self.lock = answer, [], threading.Lock()

    def __call__(self, payload):
        with self.lock:
            self.calls.append(payload)
        r = self.answer(payload)
        if isinstance(r, BaseException):
            raise r
        return r


def prop(decision, visible=(), elsewhere=(), partial=(), evidence=None, **kw):
    cited = list(visible) + list(partial) if evidence is None else list(evidence)
    return {"decision": decision, "confidence": "high", **{f: True for f in tv.MATCH_FIELDS},
            "action_visible_timestamps_s": list(visible), "action_elsewhere_timestamps_s": list(elsewhere),
            "action_partial_timestamps_s": list(partial),
            "visual_evidence": [{"timestamp_s": t, "observation": "x"} for t in cited], "uncertainty": "", **kw}


def ok(payload, proposal):
    return Resp(200, {"ok": True, "model": payload["model"], "prompt_version": payload["prompt_version"], "phase": payload["phase"],
                      "proposal": proposal, "usage": {"input_tokens": 1500, "output_tokens": 120}, "latency_ms": 5})


def err(status, code, klass, **extra):
    return Resp(status, {"ok": False, "error": {"code": code, "class": klass, "message": "mensagem segura", **extra}})


def zones(payload):
    ins = [f["t"] for f in payload["frames"] if f["zone"] == tv.INSIDE]
    return ins, [f["t"] for f in payload["frames"] if f["zone"] == tv.OUTSIDE]


def approve(payload):
    return ok(payload, prop("APPROVED", visible=zones(payload)[0]))


def edge_then_reject(payload):
    """Principal: ação vista logo depois do fim da janela (borda não resolvida). Sonda: ação só do lado de fora."""
    ins, out = zones(payload)
    if payload["phase"] == "main":
        return ok(payload, prop("REJECTED", elsewhere=[min(t for t in out if t > WINDOW[1])], evidence=ins, action_match=False))
    return ok(payload, prop("REJECTED", elsewhere=out, evidence=ins, action_match=False))


def extract(media_path, t, out):
    Path(out).write_bytes(b"\xff\xd8" + b"0" * 200)


def client(tmp_path, answer, **kw):
    server = Server(answer)
    return vc.VerifyClient("http://local.invalid/api", {"Authorization": "Bearer t"}, tmp_path / "tv", post=server,
                           extract=kw.get("extract", extract)), server


def run(c, scene=0, window=WINDOW, sha="a" * 64):
    return c.verify_candidate(job_id=JOB, production_id=PROD, scene_idx=scene, media_path="origem.mp4", media_sha256=sha,
                              window=window, duration_s=DUR, request=REQ, dna={"media_rule": "video_only"})


def decisions(tmp_path):
    d = tmp_path / "tv" / "decisions"
    return sorted(d.glob("*.json")) if d.exists() else []


# ---- 1, 2: cache ----
def test_cache_hit_makes_no_http_call(tmp_path):
    c, server = client(tmp_path, approve)
    first = run(c)
    assert first["decision"] == "APPROVED" and first["http_calls"] == 1 and len(server.calls) == 1
    c2, server2 = client(tmp_path, lambda p: pytest.fail("não deveria chamar"))   # novo processo, mesmo disco
    again = run(c2)
    assert again["decision"] == "APPROVED" and again["cached"] and again["http_calls"] == 0 and server2.calls == []


def test_different_window_is_a_different_key_and_never_reuses_the_result(tmp_path):
    k = lambda w, **o: vc.decision_key("a" * 64, w, REQ, {}, o.get("prompt", vc.PROMPT_VERSION), o.get("model", vc.MODEL), o.get("phase", "main"))
    keys = {k(WINDOW), k((35.0, 39.001)), k((34.0, 39.0)), k(WINDOW, prompt="s2b-v2"), k(WINDOW, model="outro"), k(WINDOW, phase="border_probe")}
    assert len(keys) == 6 and k(WINDOW) == k((35.0, 39.0))
    c, server = client(tmp_path, approve)
    assert run(c)["decision"] == "APPROVED"
    other = run(c, window=(40.0, 50.0))            # mesma mídia e cena, outra janela: nada de aprovação emprestada
    assert not other["cached"] and other["decision"] == "NEEDS_REVIEW" and len(server.calls) == 1


# ---- 3: dois workers ----
def test_two_workers_share_one_http_call(tmp_path):
    def slow(payload):
        time.sleep(0.3)
        return approve(payload)
    c, server = client(tmp_path, slow)
    gate, out = threading.Barrier(2), []
    def worker():
        gate.wait()
        out.append(run(c))
    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(server.calls) == 1 and c.http_calls == 1
    assert [r["decision"] for r in out] == ["APPROVED", "APPROVED"] and sum(r["http_calls"] for r in out) == 1


# ---- 4, 5: sonda de borda e terceira chamada ----
def test_single_conditional_border_probe_then_third_call_is_blocked(tmp_path):
    c, server = client(tmp_path, edge_then_reject)
    r = run(c)
    assert r["phases"] == ["main", "border_probe"] and r["http_calls"] == 2 and r["decision"] == "REJECTED"
    assert [p["phase"] for p in server.calls] == ["main", "border_probe"]
    probe_in, probe_out = zones(server.calls[1])
    assert probe_out and all(WINDOW[0] <= t <= WINDOW[1] for t in probe_in) and all(t > WINDOW[1] for t in probe_out)
    for f in decisions(tmp_path):                  # mesmo sem cache, o candidato já gastou as duas chamadas
        f.unlink()
    again = run(c)
    assert again["decision"] == "NEEDS_REVIEW" and again["http_calls"] == 0 and len(server.calls) == 2
    assert again["error"]["code"] == "candidate_limit"


def test_no_probe_when_the_main_answer_is_conclusive(tmp_path):
    c, server = client(tmp_path, approve)
    assert run(c)["phases"] == ["main"] and len(server.calls) == 1


def test_probe_alone_never_approves_the_window(tmp_path):
    def answer(payload):
        return edge_then_reject(payload) if payload["phase"] == "main" else approve(payload)
    c, server = client(tmp_path, answer)
    r = run(c)
    assert len(server.calls) == 2 and r["decision"] == "NEEDS_REVIEW" and "approved_only_by_border_probe" in r["notes"]


# ---- 6, 7, 8, 9: erros do servidor chegam discriminados e viram revisão ----
ERRORS = [
    (429, "rate_rpm", "rate_limit"), (429, "rate_tpm", "rate_limit"), (429, "quota_daily", "quota"), (429, "circuit_open", "quota"),
    (401, "auth", "auth"), (403, "auth", "auth"), (503, "unavailable", "upstream"), (504, "timeout", "timeout"),
    (502, "invalid_json", "response"), (429, "budget_calls", "budget"), (429, "budget_tokens", "budget"),
    (429, "candidate_limit", "budget"), (403, "forbidden", "blocked"), (403, "not_authorized", "blocked"), (400, "invalid_payload", "request"),
]


@pytest.mark.parametrize("status,code,klass", ERRORS)
def test_server_errors_stay_distinct_and_become_review_without_retry(tmp_path, status, code, klass):
    c, server = client(tmp_path, lambda p: err(status, code, klass, retry_after_s=12))
    r = run(c)
    assert r["decision"] == "NEEDS_REVIEW" and len(server.calls) == 1 and r["http_calls"] == 1
    assert r["error"] == {"code": code, "class": klass, "message": "mensagem segura", "retry_after_s": 12}
    assert decisions(tmp_path) == []               # resposta transitória nunca vira resultado guardado
    assert vc.summary(r)["error"] == {"code": code, "class": klass}


def test_rpm_tpm_and_daily_quota_are_three_different_outcomes(tmp_path):
    seen = set()
    for n, (code, klass) in enumerate((("rate_rpm", "rate_limit"), ("rate_tpm", "rate_limit"), ("quota_daily", "quota"))):
        c, _ = client(tmp_path / str(n), lambda p, code=code, klass=klass: err(429, code, klass))
        e = run(c)["error"]
        seen.add((e["code"], e["class"]))
    assert seen == {("rate_rpm", "rate_limit"), ("rate_tpm", "rate_limit"), ("quota_daily", "quota")}


class ReadTimeout(Exception):
    pass


@pytest.mark.parametrize("answer,code", [
    (lambda p: ReadTimeout(), "timeout"),
    (lambda p: ConnectionError(), "transport"),
    (lambda p: Resp(200, ValueError("não é JSON")), "invalid_response"),
    (lambda p: Resp(200, {"ok": True, "error": {"code": "timeout", "class": "timeout", "message": "x"}}), "invalid_response"),
    (lambda p: Resp(200, {"ok": True}), "invalid_response"),
    (lambda p: Resp(503, {"ok": True, **approve(p).body}), "invalid_response"),
    (lambda p: Resp(200, {**approve(p).body, "model": "outro-modelo"}), "invalid_response"),
    (lambda p: Resp(200, {**approve(p).body, "proposal": None}), "invalid_response"),
    (lambda p: Resp(500, {"error": "texto"}), "invalid_response"),
])
def test_timeout_transport_and_out_of_contract_answers_never_approve(tmp_path, answer, code):
    c, server = client(tmp_path, answer)
    r = run(c)
    assert r["decision"] == "NEEDS_REVIEW" and r["error"]["code"] == code and len(server.calls) == 1
    assert decisions(tmp_path) == []
    assert run(c)["http_calls"] == 0 and len(server.calls) == 1     # a tentativa falha consumiu a vaga: sem nova chamada


def test_payload_limits_block_the_call_before_any_http(tmp_path):
    big = lambda media_path, t, out: Path(out).write_bytes(b"0" * (vc.MAX_FRAME_BYTES + 1))
    c, server = client(tmp_path, approve, extract=big)
    r = run(c)
    assert r["decision"] == "NEEDS_REVIEW" and r["error"]["code"] == "frame_extraction" and server.calls == []
    c, server = client(tmp_path / "b", approve)
    assert run(c, window=(50.0, 40.0))["decision"] == "NEEDS_REVIEW" and server.calls == []
    c, server = client(tmp_path / "c", approve)
    run(c)
    sent = server.calls[0]
    assert len(sent["frames"]) <= vc.MAX_FRAMES and all(len(f["data"]) < 280_000 for f in sent["frames"])


def test_request_carries_the_job_production_link_and_agent_credential(tmp_path):
    c, server = client(tmp_path, approve)
    run(c, scene=4)
    sent = server.calls[0]
    assert (sent["action"], sent["job_id"], sent["production_id"], sent["scene_idx"]) == ("verify_scene_media", JOB, PROD, 4)
    assert sent["window_s"] == list(WINDOW) and sent["duration_s"] == DUR and c.headers == {"Authorization": "Bearer t"}
    assert set(sent) == {"action", "job_id", "production_id", "scene_idx", "candidate_id", "phase", "window_s", "duration_s",
                         "prompt_version", "model", "request", "dna", "frames"}   # o servidor recusa chaves extras


# ---- 13: OUTSIDE nunca comprova ----
def test_outside_frames_never_approve(tmp_path):
    for n, make in enumerate((lambda i, o: prop("APPROVED", visible=o), lambda i, o: prop("APPROVED", visible=o, evidence=i),
                              lambda i, o: prop("APPROVED", visible=o + i[:1]), lambda i, o: prop("APPROVED", visible=[]))):
        c, _ = client(tmp_path / str(n), lambda p, make=make: ok(p, make(*zones(p))))
        assert run(c)["decision"] != "APPROVED"


# ---- integração com a Etapa 5 ----
class Runner:
    def __init__(self, cfg=None):
        self.cfg, self.logs = cfg or {}, []

    def log(self, job, msg, level="info", step=None):
        self.logs.append((msg, level))


SC = {"idx": 2, "visual_query": REQ["action"], "narration": "fala da cena"}
PR = {"id": PROD, "topic": "NASA", "settings": {}}


@pytest.fixture
def stage(tmp_path, monkeypatch):
    master, clip = tmp_path / "master_0.mp4", tmp_path / "vid_002.mp4"
    master.write_bytes(b"m" * 64)
    clip.write_bytes(b"c" * 64)
    monkeypatch.setattr(visuals, "_TEMPORAL_SOURCES", {})
    monkeypatch.setattr(visuals.media, "duration", lambda p: DUR if Path(p).name == "master_0.mp4" else 4.0)
    return master, clip


def hook(tmp_path, answer, sc=SC, prod=PR, image_only=False):
    seen = []
    c, server = client(tmp_path, answer, extract=lambda m, t, out: (seen.append(Path(m).name), extract(m, t, out)))
    return visuals._temporal_verifier(Runner(), {"id": JOB}, sc, prod, image_only, c), server, seen


def test_master_cut_is_verified_on_the_source_with_absolute_timestamps_and_a_real_probe(tmp_path, stage):
    master, clip = stage
    visuals._TEMPORAL_SOURCES[clip.name] = (str(master), [35.0, 39.0])
    verifier, server, seen = hook(tmp_path, edge_then_reject)
    sel = verifier(clip, {"interval": [35.0, 39.0], "reason": "master_clip_not_visual_approval"})
    main = server.calls[0]
    assert main["window_s"] == [35.0, 39.0] and main["duration_s"] == DUR and set(seen) == {"master_0.mp4"}
    ins, out = zones(main)
    assert len(ins) >= 2 and out and all(35.0 <= t <= 39.0 for t in ins) and not any(35.0 <= t <= 39.0 for t in out)
    assert [p["phase"] for p in server.calls] == ["main", "border_probe"]
    assert sel["visual_verified"] is False and sel["review_status"] == "pending"
    assert sel["temporal"]["decision"] == "REJECTED" and sel["temporal"]["scope"] == "source" and sel["reason"] == "master_clip_not_visual_approval"


def test_outside_evidence_on_the_source_never_approves_the_scene(tmp_path, stage):
    master, clip = stage
    visuals._TEMPORAL_SOURCES[clip.name] = (str(master), [35.0, 39.0])
    verifier, server, _ = hook(tmp_path, lambda p: ok(p, prop("APPROVED", visible=zones(p)[1])))
    sel = verifier(clip, {"interval": [35.0, 39.0]})
    assert sel["visual_verified"] is False and sel["temporal"]["decision"] != "APPROVED"


def test_clip_without_local_source_or_with_another_interval_has_no_outside_frames(tmp_path, stage):
    master, clip = stage
    visuals._TEMPORAL_SOURCES[clip.name] = (str(master), [10.0, 14.0])      # registro de outro corte: não vale
    verifier, server, seen = hook(tmp_path, approve)
    sel = verifier(clip, {"interval": [35.0, 39.0]})
    assert server.calls[0]["window_s"] == [0.0, 4.0] and zones(server.calls[0])[1] == [] and set(seen) == {"vid_002.mp4"}
    assert sel["visual_verified"] is True and sel["review_status"] == "approved" and sel["temporal"]["scope"] == "clip"


def test_errors_keep_the_scene_in_review(tmp_path, stage):
    _, clip = stage
    for n, answer in enumerate((lambda p: err(429, "quota_daily", "quota"), lambda p: ReadTimeout(), lambda p: Resp(200, ValueError()))):
        verifier, _, _ = hook(tmp_path / str(n), answer)
        sel = verifier(clip, {})
        assert sel["visual_verified"] is False and sel["review_status"] == "pending" and sel["temporal"]["decision"] == "NEEDS_REVIEW"


# ---- 11, 12: escolhas humanas e DNA ----
@pytest.mark.parametrize("sc,prod,why", [
    (SC, {**PR, "settings": {"scene_media": {"2": "C:/meu.mp4"}}}, "scene_media"),
    ({**SC, "_plan_choice": {"option": "B"}}, PR, "plan_choice"),
    ({**SC, "manual_lock": True}, PR, "manual_lock"),
    (SC, {**PR, "production_plan": {"scenes": [{"idx": 2, "manual_lock": True}]}}, "manual_lock"),
    (SC, {**PR, "production_plan": {"scenes": [{"idx": 2, "user_set": ["crop"]}]}}, "manual_lock"),
])
def test_manual_choices_never_go_through_automatic_verification(tmp_path, sc, prod, why):
    assert visuals.temporal_protected(sc, prod) == why
    verifier, server, _ = hook(tmp_path, approve, sc=sc, prod=prod)
    assert verifier is None and server.calls == []


def test_lock_on_another_scene_does_not_protect_this_one():
    assert visuals.temporal_protected(SC, {**PR, "production_plan": {"scenes": [{"idx": 3, "manual_lock": True}]}}) is None


class Checkpoint:
    def __init__(self, work, verifier=None):
        self.work, self.verifier, self.record, self.captured = work, verifier, {}, None
        self.scene = dict(SC)

    def capture(self, path, asset):
        self.captured = asset

    def save(self):
        pass


class Api:
    def __init__(self):
        self.assets = []

    def call(self, action, **kw):
        self.assets.append(kw.get("asset"))
        return {"id": "asset-1"}


def publish(tmp_path, verifier, kind, name):
    api = Api()
    sel_api = visual_checkpoint.SelectionApi(api, Checkpoint(tmp_path, verifier))
    sel_api.call("create_asset", asset={"kind": kind, "local_path": str(tmp_path / name), "meta": {"selection": {"reason": "r"}}})
    return api.assets[0]


def test_image_only_never_verifies_video_and_photos_are_never_sent(tmp_path, stage):
    verifier, server, _ = hook(tmp_path, approve, image_only=True)
    assert verifier is None
    calls = []
    photo = publish(tmp_path, lambda path, sel: calls.append(path) or sel, "image", "img_002.jpg")
    assert calls == [] and photo["kind"] == "image" and photo["meta"] == {"selection": {"reason": "r"}}


def test_video_only_rule_reaches_the_request_and_the_media_is_never_swapped(tmp_path, stage):
    _, clip = stage
    prod = {**PR, "settings": {"media_rule": "video_only"}}
    verifier, server, _ = hook(tmp_path, lambda p: ok(p, prop("REJECTED", evidence=zones(p)[0], action_match=False)), prod=prod)
    api, checkpoint = Api(), Checkpoint(tmp_path, verifier)
    selection_api = visual_checkpoint.SelectionApi(api, checkpoint)
    with pytest.raises(visual_checkpoint.CandidateRejected):
        selection_api.call("create_asset", asset={"kind": "video", "local_path": str(clip), "meta": {}})
    assert server.calls[0]["dna"] == {"media_rule": "video_only"}
    assert api.assets == [] and checkpoint.captured is None
    assert checkpoint.scene["_verify_rejected"] == 1
    substitute = tmp_path / "substitute.mp4"
    substitute.write_bytes(b"substitute" * 64)
    checkpoint.verifier, approved_server, _ = hook(tmp_path / "approved", approve, prod=prod)
    selection_api.call("create_asset", asset={"kind": "video", "local_path": str(substitute), "meta": {}})
    assert approved_server.calls[0]["dna"] == {"media_rule": "video_only"}
    assert len(api.assets) == 1
    asset = api.assets[0]
    assert asset["kind"] == "video" and Path(asset["local_path"]).name == substitute.name
    assert asset["meta"]["selection"]["visual_verified"] is True
    assert asset["meta"]["selection"]["temporal"]["decision"] == "APPROVED"


def test_verifier_crash_keeps_review_and_still_publishes(tmp_path):
    def boom(path, sel):
        raise RuntimeError("falhou")
    sel = publish(tmp_path, boom, "video", "vid_000.mp4")["meta"]["selection"]
    assert sel["visual_verified"] is False and sel["review_status"] == "pending" and sel["temporal"]["decision"] == "NEEDS_REVIEW"


# ---- 14: flag desligada ----
@pytest.mark.parametrize("cfg", [{}, {"temporal_verify": False}, {"temporal_verify": "true"}, {"temporal_verify": 1}, None])
def test_flag_off_keeps_the_previous_behaviour(tmp_path, cfg):
    runner = Runner(cfg)
    runner.cfg = cfg
    assert visuals.temporal_verify_enabled(runner) is False and visuals._temporal_client(runner, tmp_path) is None
    assert visuals._temporal_verifier(runner, {"id": JOB}, SC, PR, False, None) is None
    assert not (tmp_path / ".temporal_verify").exists()
    video = publish(tmp_path, None, "video", "vid_000.mp4")
    assert video["meta"]["selection"] == {"reason": "r", "visual_verified": False, "review_status": "pending"}


def test_flag_is_off_in_the_shipped_config():
    for f in Path(__file__).parent.glob("config*.json"):
        assert "temporal_verify" not in f.read_text(encoding="utf-8")


# ---- Etapa 5 real: quem liga a verificação e quando ela para de chamar ----
ON = {"ai": {"verify_media": True}}


@pytest.mark.parametrize("cfg,settings,job,expected", [
    ({}, ON, {"id": JOB}, True),                                   # dono ligou no servidor
    (None, ON, {"id": JOB, "payload": {}}, True),
    ({}, {"ai": {"verify_media": False}}, {"id": JOB}, False),     # dono desligou
    ({}, {"ai": {"verify_media": "true"}}, {"id": JOB}, False),    # só booleano vale
    ({}, {}, {"id": JOB}, False),
    ({"temporal_verify": False}, ON, {"id": JOB}, False),          # desligada neste PC
    ({}, ON, {"id": JOB, "payload": {"pilot_mode": True}}, False), # piloto controlado nunca chama IA
    ({"temporal_verify": True}, {}, {"id": JOB}, True),
])
def test_owner_setting_turns_the_real_flow_on_and_pilot_or_local_off_wins(tmp_path, cfg, settings, job, expected):
    runner = Runner(cfg)
    runner.cfg = cfg
    runner.api = type("A", (), {"url": "http://local.invalid/api", "_headers": {}})()
    assert visuals.temporal_verify_enabled(runner, settings, job) is expected
    assert (visuals._temporal_client(runner, tmp_path, settings, job) is not None) is expected


@pytest.mark.parametrize("code,klass", [("not_authorized", "blocked"), ("no_key", "auth"), ("auth", "auth"), ("quota_daily", "quota"),
                                        ("circuit_open", "quota"), ("budget_calls", "budget"), ("budget_tokens", "budget")])
def test_run_wide_block_stops_every_later_call(tmp_path, code, klass):
    c, server = client(tmp_path, lambda p: err(403, code, klass))
    first, second = run(c, scene=0), run(c, scene=1, sha="b" * 64)
    assert len(server.calls) == 1 and second["http_calls"] == 0
    assert first["decision"] == second["decision"] == "NEEDS_REVIEW" and second["error"]["code"] == code
    assert decisions(tmp_path) == []


def test_transient_errors_do_not_halt_the_next_scene(tmp_path):
    answers = iter([err(429, "rate_rpm", "rate_limit"), None])
    c, server = client(tmp_path, lambda p: next(answers) or approve(p))
    assert run(c, scene=0)["decision"] == "NEEDS_REVIEW"
    assert run(c, scene=1, sha="b" * 64)["decision"] == "APPROVED" and len(server.calls) == 2
