"""Testes do benchmark de 8 cenários. Sem rede e sem Gemini: qualquer urlopen falha o teste."""
import io, json, subprocess, sys, urllib.error, urllib.request, zipfile
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import benchmark_8 as b

ROOT = Path(__file__).resolve().parents[2]

@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k): raise AssertionError("rede proibida nos testes")
    monkeypatch.setattr(urllib.request, "urlopen", boom)

@pytest.fixture(scope="module")
def video(tmp_path_factory):
    d = tmp_path_factory.mktemp("media"); f = d / "syn.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10", "-t", "8", "-pix_fmt", "yuv420p", str(f)], check=True)
    return d

CAT = {"syn": {"file": "syn.mp4", "source": "synthetic"}}
def scen(**kw):
    return {"n": 1, "id": "t1", "title": "t", "media": "syn", "window": [2, 6], "expected": ["APPROVED"], "request": b.REQUEST,
            "sampling": {"window": 4, "overview": 3}, "human_verified": False, "window_verified": False, **kw}

class Fake:
    """Dublê: nunca é contado como resposta real."""
    model = "fake"
    def __init__(self, answer=None, status=200): self.answer, self.status, self.calls, self.seen = answer, status, [], []
    def call(self, system, parts):
        self.seen.append(parts)
        rec = {"model": "fake", "http_status": self.status, "latency_ms": 12, "tokens_in": 100, "tokens_out": 20}
        self.calls.append(dict(rec))
        if self.status == 200: rec["text"] = json.dumps(self.answer(parts) if callable(self.answer) else self.answer)
        return rec

def answer(decision="APPROVED", ts=(), **kw):
    base = {"decision": decision, "confidence": "high", "action_visible_timestamps_s": list(ts), "visual_evidence": [{"timestamp_s": t, "observed": "x"} for t in ts],
            "reason": "r", "uncertainty": "gaps between frames", **{f: True for f in b.MATCH_FIELDS}}
    return {**base, **kw}

def refuted(decision="REJECTED", **kw):
    """Rejeição com o mínimo que o núcleo temporal exige: dimensão incompatível + 2 quadros da janela citados."""
    return answer(decision, **{"action_match": False, "visual_evidence": [{"timestamp_s": t, "observed": "x"} for t in (1.0, 2.0)], **kw})

def run(video, tmp_path, client, scenarios, mode="real", **kw):
    return b.run_all(mode, client, mdir=video, out_dir=tmp_path, scenarios=scenarios, catalog=CAT, save=False, **kw)

# ---- catálogo ----
def test_eight_scenarios_three_missing_none_human_verified():
    assert [s["id"][:2] for s in b.SCENARIOS] == [f"b{i}" for i in range(1, 9)] and len({s["id"] for s in b.SCENARIOS}) == 8
    assert [s["id"][:2] for s in b.SCENARIOS if not s["media"]] == ["b3", "b4", "b6"]
    assert all(s["human_verified"] is False and s["window_verified"] is False for s in b.SCENARIOS)
    assert all(set(s["expected"]) <= set(b.DECISIONS) and s["expected"] for s in b.SCENARIOS)
    by = {s["id"][:2]: s for s in b.SCENARIOS}
    assert by["b2"]["window"] == [10, 30] and by["b5"]["window"] == [40, 57] and by["b7"]["window"] == [10, 25] and by["b8"]["window"] == [35, 39]
    assert by["b1"]["media"] == "lettuce" and by["b5"]["expected"] == ["APPROVED"] and "APPROVED" not in by["b2"]["expected"] + by["b8"]["expected"]

# ---- contrato das decisões ----
def test_four_decisions_contract_and_invalid_goes_to_review():
    sent, inside = [1.0, 2.0, 3.0], {1.0: True, 2.0: True, 3.0: True}
    for d in ("REJECTED", "NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW"):
        assert b.guard(refuted(d), sent, inside)[0] == d
    assert b.guard(answer("APPROVED", (1.0, 2.0)), sent, inside) == ("APPROVED", [])
    for bad in (answer("MAYBE"), {"decision": "approved"}, None, []):
        final, notes = b.guard(bad, sent, inside)
        assert final == "NEEDS_REVIEW" and "contract_violation" in notes[0]

def test_no_approval_without_evidence():
    sent, inside = [1.0, 2.0, 9.0], {1.0: True, 2.0: True, 9.0: False}
    assert b.guard(answer("APPROVED", ()), sent, inside)[0] == "NEEDS_REVIEW"
    assert b.guard(answer("APPROVED", (1.0,)), sent, inside)[0] == "NEEDS_REVIEW"          # um quadro só
    assert b.guard(answer("APPROVED", (1.0, 9.0)), sent, inside)[0] == "NEEDS_REVIEW"      # 9.0 está fora da janela
    assert b.guard(answer("APPROVED", (1.0, 5.5)), sent, inside)[0] == "NEEDS_REVIEW"      # 5.5 nunca foi enviado
    assert b.guard(answer("APPROVED", (1.0, 2.0), action_match=None), sent, inside)[0] == "NEEDS_REVIEW"
    assert b.guard(answer("APPROVED", (1.0, 2.0), temporal_match=False), sent, inside)[0] == "NEEDS_REVIEW"
    final, notes = b.guard(refuted(uncertainty=""), sent, inside)
    assert b.guard(answer("REJECTED"), sent, inside)[0] == "NEEDS_REVIEW"                    # rejeição sem evidência (S2-A)
    assert final == "REJECTED" and "empty_uncertainty" in notes  # confiança/abstenção não é reescrita, só anotada

def test_judge_classes():
    assert b.judge("APPROVED", ["APPROVED"]) == "match"
    assert b.judge("APPROVED", ["REJECTED"]) == "false_positive"
    assert b.judge("APPROVED", ["NEEDS_REVIEW", "NEEDS_MORE_ANALYSIS"]) == "false_positive"
    assert b.judge("REJECTED", ["APPROVED"]) == "false_negative"
    assert b.judge("NEEDS_REVIEW", ["APPROVED"]) == "unjustified_abstention"   # abstenção não é sucesso automático
    assert b.judge("NEEDS_REVIEW", ["REJECTED"]) == "unjustified_abstention"
    assert b.judge("NEEDS_MORE_ANALYSIS", ["NEEDS_REVIEW", "NEEDS_MORE_ANALYSIS"]) == "match_justified_abstention"
    assert b.judge("REJECTED", ["NEEDS_REVIEW"]) == "overconfident_rejection"

# ---- timestamps ----
def test_sampling_is_directed_and_distributed_with_absolute_timestamps():
    plan = b.plan_times(scen(window=[40, 57], sampling={"window": 8, "overview": 4}), 64.9)
    ins = [t for t, i in plan if i]; out = [t for t, i in plan if not i]
    assert len(ins) >= 8 and all(40 <= t <= 57 for t in ins) and out and min(out) < 40 and max(out) > 57
    assert [t for t, _ in plan] == sorted({t for t, _ in plan})
    assert len(ins) == 8 and len(out) == 4
    assert sum(t < 40 for t in out) == 2 and sum(t > 57 for t in out) == 2
    whole = b.plan_times(scen(window=None, sampling={"window": 0, "overview": 12}), 203.4)
    assert len(whole) == 12 and all(i for _, i in whole) and whole[0][0] < 20 and whole[-1][0] > 180

def test_timestamps_sent_equal_extracted_and_are_labelled(video, tmp_path):
    fake = Fake(lambda parts: answer("REJECTED"))
    row = run(video, tmp_path, fake, [scen(expected=["REJECTED"])])["scenarios"][0]
    fr = row["frames"]
    assert fr["requested"] == fr["extracted"] and not fr["failed"] and len(fr["files"]) == len(fr["extracted"])
    labels = [p["text"] for p in fake.seen[0][1:] if "text" in p]
    assert [float(l.split("t=")[1].split("s")[0]) for l in labels] == fr["extracted"]
    assert sum("INSIDE" in l for l in labels) == len(fr["inside_window"]) >= 4 and any("OUTSIDE" in l for l in labels)
    assert sum("inlineData" in p for p in fake.seen[0]) == len(fr["extracted"])

def test_model_citing_unsent_timestamp_is_flagged(video, tmp_path):
    row = run(video, tmp_path, Fake(answer("APPROVED", (2.5, 77.0))), [scen()])["scenarios"][0]
    assert row["model_decision"] == "APPROVED" and row["final_decision"] == "NEEDS_REVIEW"
    assert any("timestamps_not_among_frames_sent" in n for n in row["guard_notes"]) and row["judgement"] == "unjustified_abstention"

# ---- real × simulado × ausente ----
def test_simulated_answer_is_never_reported_as_real(video, tmp_path):
    rep = run(video, tmp_path, Fake(lambda parts: answer("REJECTED")), [scen(expected=["REJECTED"])])
    row, s = rep["scenarios"][0], rep["summary"]
    assert row["status"] == "executed_simulated" and row["real"] is False
    assert s["real_http_calls"] == 0 and "executed_real" not in s["by_status"] and s["match"] == []

def test_dry_mode_and_missing_media_never_call_or_decide(video, tmp_path):
    fake = Fake(answer("APPROVED", (2.5, 3.5)))
    rep = run(video, tmp_path, fake, [scen(), scen(id="t2", media=None, missing_reason="x"), scen(id="t3", media="gone")], mode="dry")
    assert fake.calls == [] and [r["status"] for r in rep["scenarios"]] == ["not_executed", "media_missing", "media_missing"]
    assert all(r["final_decision"] is None and r["judgement"] is None for r in rep["scenarios"])
    rep = b.run_all("real", fake, mdir=video, out_dir=tmp_path, scenarios=[scen(id="t3", media="gone")], catalog={"gone": {"file": "nope.mp4"}}, save=False)
    assert fake.calls == [] and rep["scenarios"][0]["status"] == "media_missing"
    for catalog in ({}, CAT):
        rep = b.run_all("real", fake, mdir=video, out_dir=tmp_path, scenarios=[scen(id="t3", media="gone")], catalog=catalog, save=False)
        row = rep["scenarios"][0]
        assert row["status"] == "media_missing" and row["missing_reason"] == "mídia ausente no catálogo"
        assert row["real"] is False and all(row[k] is None for k in ("model_decision", "final_decision", "judgement", "call"))
        assert fake.calls == []

def test_hash_mismatch_blocks_scenario(video, tmp_path):
    fake = Fake(answer())
    rep = b.run_all("real", fake, mdir=video, out_dir=tmp_path, scenarios=[scen()], catalog={"syn": {"file": "syn.mp4", "sha256": "0" * 64}}, save=False)
    assert rep["scenarios"][0]["status"] == "media_invalid" and fake.calls == []

def test_manual_lock_and_user_set_are_preserved(video, tmp_path):
    fake = Fake(answer())
    rep = run(video, tmp_path, fake, [scen(manual_lock=True), scen(id="t2", user_set=["crop"])])
    assert fake.calls == [] and all(r["status"] == "skipped_manual_lock" and r["final_decision"] is None for r in rep["scenarios"])

def test_human_flags_are_never_promoted(video, tmp_path):
    rep = run(video, tmp_path, Fake(answer("APPROVED", (2.5, 3.5))), [scen()])
    assert rep["scenarios"][0]["final_decision"] == "APPROVED"
    assert rep["scenarios"][0]["human_verified"] is False and rep["scenarios"][0]["window_verified"] is False
    assert rep["summary"]["human_verified_scenarios"] == 0

# ---- API: erros, limites, tokens, latência ----
def test_api_error_stops_run_without_retry(video, tmp_path):
    fake = Fake(status=429)
    rep = run(video, tmp_path, fake, [scen(), scen(id="t2"), scen(id="t3")])
    assert len(fake.calls) == 1 and rep["stopped"] and "429" in rep["stopped"]
    assert [r["status"] for r in rep["scenarios"]] == ["error", "not_executed", "not_executed"]
    assert rep["scenarios"][1]["blocked_by"].startswith("run_stopped") and all(r["final_decision"] is None for r in rep["scenarios"])

def test_call_cap_is_hard(video, tmp_path):
    fake = Fake(lambda parts: answer("REJECTED"))
    rep = run(video, tmp_path, fake, [scen(id=f"t{i}", expected=["REJECTED"]) for i in range(4)], max_calls=2)
    assert len(fake.calls) == 2 and [r.get("blocked_by") for r in rep["scenarios"][2:]] == ["call_cap_reached"] * 2
    assert b.MAX_REAL_CALLS == 5

def test_invalid_json_is_error_not_decision(video, tmp_path):
    class Garbage(Fake):
        def call(self, system, parts):
            rec = super().call(system, parts); rec["text"] = "not json"; return rec
    row = run(video, tmp_path, Garbage(answer()), [scen()])["scenarios"][0]
    assert row["status"] == "error" and row["final_decision"] is None and "invalid_json" in row["error"]

def test_tokens_and_latency_are_recorded(video, tmp_path):
    rep = run(video, tmp_path, Fake(lambda parts: answer("REJECTED")), [scen(expected=["REJECTED"]), scen(id="t2", expected=["REJECTED"])])
    s = rep["summary"]
    assert s["http_calls"] == 2 and s["tokens_in"] == 200 and s["tokens_out"] == 40 and s["latency_ms_total"] == 24
    assert s["latency_ms_by_scenario"] == {"t1": 12, "t2": 12} and rep["retries"] == 0

def test_gemini_once_makes_one_attempt_per_call(monkeypatch):
    hits = []
    def http_429(req, timeout=None):
        hits.append(timeout); raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {}, io.BytesIO(b'{"error":"quota","retryDelay":"1s"}'))
    monkeypatch.setattr(urllib.request, "urlopen", http_429)
    c = b.GeminiOnce(key="k1-aaaaaaaaaaaa,k2-bbbbbbbbbbbb")
    rec = c.call("s", [{"text": "x"}])
    assert hits == [b.TIMEOUT_S] and rec["http_status"] == 429 and len(c.calls) == 1 and c.key == "k1-aaaaaaaaaaaa"
    def down(req, timeout=None): hits.append("net"); raise TimeoutError("slow")
    monkeypatch.setattr(urllib.request, "urlopen", down)
    assert c.call("s", [{"text": "x"}])["http_status"] == -1 and hits.count("net") == 1

def test_real_mode_refused_without_authorization(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "k" * 30)
    assert b.main(["real"]) == 2 and "Nenhuma chamada foi feita" in capsys.readouterr().out
    monkeypatch.delenv("GEMINI_API_KEY")
    assert b.main(["real", "--i-authorize-gemini"]) == 2

# ---- isolamento ----
def test_isolated_from_production_and_zip():
    src = (Path(b.__file__)).read_text(encoding="utf-8")
    for mod in ("visuals", "selection_rules", "agent", "slicer", "production_plan"):
        assert f"import {mod}" not in src and f"from {mod}" not in src
    for f in (ROOT / "agent").glob("*.py"):
        assert "benchmark_8" not in f.read_text(encoding="utf-8", errors="ignore"), f.name
    z = ROOT / "public/downloads/agente-estudio-windows.zip"
    if z.is_file():
        assert not any("benchmark_8" in n or n.startswith("lab/") for n in zipfile.ZipFile(z).namelist())

# ---- S2-A: núcleo temporal compartilhado (respostas RECONSTRUÍDAS, não são as respostas reais do piloto) ----
DUR = {"paddles": 64.898167, "lettuce": 203.392}
FROZEN = {"b1": (None, ["REJECTED"], {"window": 0, "overview": 12}), "b2": ([10, 30], ["NEEDS_MORE_ANALYSIS", "REJECTED"], {"window": 8, "overview": 6}),
          "b5": ([40, 57], ["APPROVED"], {"window": 8, "overview": 4}), "b7": ([10, 25], ["REJECTED"], {"window": 8, "overview": 4}),
          "b8": ([35, 39], ["NEEDS_REVIEW", "NEEDS_MORE_ANALYSIS"], {"window": 8, "overview": 4})}

def case(key):
    sc = next(s for s in b.SCENARIOS if s["id"].startswith(key)); d = DUR[sc["media"]]
    plan = b.plan_times(sc, d); ins = [t for t, i in plan if i]; out = [t for t, i in plan if not i]
    return sc, d, plan, ins, out

def decide(key, resp):
    sc, d, plan, _, _ = case(key)
    final, notes = b.guard(resp, [t for t, _ in plan], dict(plan), sc["window"], d)
    return final, notes, b.judge(final, sc["expected"])

def test_ground_truth_of_the_five_preserved_cases_is_unchanged():
    for key, (window, expected, sampling) in FROZEN.items():
        sc = case(key)[0]
        assert (sc["window"], sc["expected"], sc["sampling"]) == (window, expected, sampling), key

def test_benchmark_and_core_share_planning_and_validator(monkeypatch):
    sc, d, plan, _, _ = case("b8")
    assert plan == [(s["t"], s["zone"] == "INSIDE") for s in b.tv.plan_samples([35, 39], d, 8, 4)]
    seen = []
    monkeypatch.setattr(b.tv, "verify", lambda *a: seen.append(a) or {"decision": "NEEDS_REVIEW", "notes": ["core"]})
    assert b.guard({}, [1.0], {1.0: True}) == ("NEEDS_REVIEW", ["core"]) and len(seen) == 1

def test_preserved_cases_keep_their_outcome_with_the_shared_validator():
    _, _, _, ins, _ = case("b1")
    assert decide("b1", refuted(visual_evidence=[{"timestamp_s": t} for t in ins[:3]]))[::2] == ("REJECTED", "match")
    for key in ("b2", "b7"):   # a ação aparece longe, depois de um quadro externo sem ação: rejeição segura
        _, _, _, ins, out = case(key)
        final, _, cls = decide(key, refuted(visual_evidence=[{"timestamp_s": t} for t in ins], action_elsewhere_timestamps_s=[out[-1]]))
        assert (final, cls) == ("REJECTED", "match"), key
    _, _, _, ins, out = case("b5")
    assert decide("b5", answer("APPROVED", ins[:3]))[::2] == ("APPROVED", "match")
    assert decide("b5", answer("APPROVED", out))[0] == "NEEDS_REVIEW"                       # só quadros OUTSIDE

def test_b8_confident_rejection_at_the_window_edge_becomes_more_analysis():
    sc, d, plan, ins, out = case("b8")
    after = min(t for t in out if t > 39)
    ev = [{"timestamp_s": t} for t in ins]
    final, notes, cls = decide("b8", refuted(visual_evidence=ev, action_elsewhere_timestamps_s=[after]))
    assert (final, cls) == ("NEEDS_MORE_ANALYSIS", "match_justified_abstention") and any("ambiguous_transition" in n for n in notes)
    final, _, cls = decide("b8", refuted(visual_evidence=ev, action_partial_timestamps_s=ins[-2:]))   # uma raquete + esfera
    assert (final, cls) == ("NEEDS_MORE_ANALYSIS", "match_justified_abstention")
    assert decide("b8", answer("APPROVED", [after]))[0] != "APPROVED"
    probed = b.plan_times({**sc, "sampling": {**sc["sampling"], "border": ["end"]}}, d)
    assert (39.0, True) in probed and (39.5, False) in probed and (38.5, True) in probed
