"""Validação offline do laboratório: sem rede, sem IA, sem mídias baixadas.

As mídias são SINTÉTICAS (geradas pelo FFmpeg local). Elas provam o encanamento e as travas determinísticas
(extração, contagem de quadros, regras do DNA, sensor de congelamento). NÃO provam inteligência visual:
o LLM aqui é um roteiro fixo (Fake) e nenhuma aprovação destes testes vale como evidência multimodal.
"""
import json, shutil, subprocess, sys, zipfile
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import scene_director_lab as lab
import bench_executor as bench

FF = ["ffmpeg", "-v", "error", "-y"]
def ff(*a): subprocess.run([*FF, *map(str, a)], check=True, timeout=120)

@pytest.fixture(scope="session")
def m(tmp_path_factory):
    d = tmp_path_factory.mktemp("synth")
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=24:d=14", "-pix_fmt", "yuv420p", d / "moving.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=14", "-pix_fmt", "yuv420p", d / "small.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=24", "-frames:v", "1", d / "frame.png")
    ff("-loop", "1", "-i", d / "frame.png", "-t", "14", "-r", "24", "-pix_fmt", "yuv420p", d / "frozen.mp4")
    # Fonte fixa (a `gradients` do FFmpeg é aleatória e variava de 0,06 a 2,3 entre execuções): panorâmica lenta sobre imagem nítida.
    ff("-loop", "1", "-i", d / "frame.png", "-t", "14", "-r", "24", "-vf", "scale=1600:900,crop=1280:720:x='t*2':y=90", "-pix_fmt", "yuv420p", d / "slowpan.mp4")
    ff("-loop", "1", "-i", d / "frame.png", "-t", "14", "-r", "24", "-vf", "scale=1600:900,gblur=sigma=80,crop=1280:720:x='t*0.1':y=90", "-pix_fmt", "yuv420p", d / "faintpan.mp4")
    ff("-loop", "1", "-i", d / "frame.png", "-t", "14", "-r", "24", "-vf", "noise=alls=14:allf=t", "-pix_fmt", "yuv420p", d / "grain.mp4")
    ff("-loop", "1", "-i", d / "frame.png", "-t", "14", "-r", "24", "-vf", "zoompan=z='1+0.0008*on':d=1:s=1280x720:fps=24", "-pix_fmt", "yuv420p", d / "kenburns.mp4")
    ff("-i", d / "frame.png", d / "photo.jpg")
    ff("-i", d / "frame.png", "-vf", "scale=640:360", d / "photo_small.jpg")
    return d

SCENE = {"narration": "Tobey segura o trem", "subjects": ["Spider-Man"], "action": "stopping a train", "media_rule": "video_only", "duration_s": 5}
SUBJ = [{"name": "Spider-Man", "basis": "face_visible"}]
def vid(m, name, cid=None): return {"id": cid or name, "title": "t", "duration_s": 14, "kind": "video", "path": str(m / f"{name}.mp4")}
def img(m, name="photo"): return {"id": name, "title": "t", "kind": "image", "path": str(m / f"{name}.jpg")}
def inspect(cid): return ("inspect_frames", {"candidate_id": cid, "start_s": 2, "end_s": 12, "frames": 6})  # quadros em 2.83 4.5 6.17 7.83 9.5 11.17
def propose(cid, **kw):
    return ("propose_selection", {"candidate_id": cid, "start_s": 4, "end_s": 10, "content_type": "live_action", "subjects": SUBJ,
                                  "action_observed": "holds the train", "action_timestamps": [4.5, 7.83], **kw})
ESC = ("escalate_review", {"reason": "nothing proven"})

class Fake:
    """Roteiro fixo de chamadas de ferramenta. Não enxerga nada: serve só para acionar as travas."""
    def __init__(self, *script): self.script, self.n = script, 0
    def call(self, contents, **_):
        step = self.script[min(self.n, len(self.script) - 1)]; self.n += 1
        if step is None: return {"candidates": [{"content": {"role": "model", "parts": [{"text": "not sure"}]}}]}
        if isinstance(step, Exception): raise step
        return {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": step[0], "args": step[1]}}]}}]}

def run(tmp_path, pool, *script, scene=SCENE):
    return lab.Director(Fake(*script), tmp_path, pool=pool).run(dict(scene))
def results(r, tool): return [s["result"] for s in r["steps"] if s["tool"] == tool]

# ---------- identidade ----------
@pytest.mark.parametrize("need,aliases,reported,hit", [
    ("Doctor Strange", [], "Doctor Octopus", False),          # uma palavra em comum não é a identidade
    ("Doctor Strange", [], "Strange", False),
    ("Doctor Strange", ["Stephen Strange"], "Stephen Strange (cloak)", True),
    ("Spider-Man", [], "Spiderman", True),
    ("Spider-Man", ["Peter Parker"], "Peter", False),          # pedaço de alias não basta
    ("Spider-Man", ["Peter Parker"], "peter parker unmasked", True),
    ("Iron Man", ["Tony Stark"], "Iron Fist", False),
    ("Gwen Stacy", [], "Mary Jane Watson", False),
])
def test_identity_needs_whole_name_or_declared_alias(need, aliases, reported, hit):
    assert lab._subject_hit(need, aliases, reported) is hit

def _val(scene, subjects):
    c = {"v": {"id": "v", "kind": "video"}}
    return lab.validate_proposal(scene, {"candidate_id": "v", "start_s": 4, "end_s": 10, "content_type": "live_action", "subjects": subjects,
                                         "action_observed": "x", "action_timestamps": [5, 8]}, c, {"v": [(2, 12)]}, {"v": {5.0, 8.0}}, {})

def test_every_subject_needs_visual_basis():
    two = {**SCENE, "subjects": ["Doctor Strange", "Iron Man"], "subject_aliases": {"Iron Man": ["Tony Stark"]}}
    seen, text = {"name": "Doctor Strange", "basis": "face_visible"}, {"name": "Tony Stark", "basis": "text_only"}
    assert _val(two, [seen]) == "missing_subject: Iron Man"
    assert _val(two, [seen, text]) == "subject_not_visually_supported: Iron Man"
    assert _val(two, [seen, {"name": "Tony Stark", "basis": "context_only"}]) == "subject_not_visually_supported: Iron Man"
    assert _val(two, [seen, {"name": "Tony Stark", "basis": "face_visible"}]) is None
    assert _val(two, [{"name": "Doctor Octopus", "basis": "face_visible"}, {"name": "Tony Stark", "basis": "face_visible"}]) == "missing_subject: Doctor Strange"

def test_action_must_be_reported():
    assert lab.validate_proposal(SCENE, {"candidate_id": "v", "start_s": 4, "end_s": 10, "content_type": "live_action", "subjects": SUBJ, "action_observed": " ",
                                         "action_timestamps": [5, 8]}, {"v": {"id": "v", "kind": "video"}}, {"v": [(2, 12)]}, {"v": {5.0, 8.0}}, {}) == "no_action_observed"

# ---------- extração, timestamps e novas tentativas ----------
def test_requested_and_extracted_timestamps_are_accounted(m, tmp_path):
    times = [1.0, 5.5, 13.0, 20.0, 99.0]
    rep = lab.extract_frames(m / "moving.mp4", 0.0, times, tmp_path, "acc")
    assert rep["requested"] == times and rep["extracted"] == [1.0, 5.5, 13.0]
    assert [f["t"] for f in rep["failed"]] == [20.0, 99.0] and all(f["error"].startswith("beyond_section_end") for f in rep["failed"])
    assert [f[0] for f in rep["frames"]] == rep["extracted"] and all(Path(f[2]).stat().st_size > 0 for f in rep["frames"])
    assert len({lab.hashlib.sha256(f[1]).hexdigest() for f in rep["frames"]}) == 3  # quadros distintos, não o mesmo repetido

def test_section_offset_maps_absolute_timestamps(m, tmp_path):
    sec = lab.fetch_section(vid(m, "moving"), 6, 12, tmp_path / "sec.mp4", 360)
    rep = lab.extract_frames(sec, 6, [6.5, 9.0, 11.5, 12.5], tmp_path, "off")
    assert rep["extracted"] == [6.5, 9.0, 11.5] and [f["t"] for f in rep["failed"]] == [12.5]

def _frame_cmd(cmd): return cmd[0] == "ffmpeg" and "-frames:v" in cmd
def test_fast_seek_failure_is_retried_with_accurate_seek(m, tmp_path, monkeypatch):
    real, seen = lab._run, []
    def flaky(cmd, timeout=240):
        if _frame_cmd(cmd):
            fast = cmd.index("-ss") < cmd.index("-i"); seen.append("fast" if fast else "accurate")
            if fast: return subprocess.CompletedProcess(cmd, 1, "", "simulated seek failure")
        return real(cmd, timeout)
    monkeypatch.setattr(lab, "_run", flaky)
    rep = lab.extract_frames(m / "moving.mp4", 0.0, [3.0, 6.0], tmp_path, "retry")
    assert rep["extracted"] == [3.0, 6.0] and rep["failed"] == [] and seen == ["fast", "accurate"] * 2

def test_double_failure_is_reported_and_stale_frame_is_never_reused(m, tmp_path, monkeypatch):
    assert lab.extract_frames(m / "moving.mp4", 0.0, [3.0], tmp_path, "stale")["extracted"] == [3.0]  # deixa um JPEG antigo no disco
    real = lab._run
    monkeypatch.setattr(lab, "_run", lambda cmd, timeout=240: subprocess.CompletedProcess(cmd, 1, "", "boom") if _frame_cmd(cmd) else real(cmd, timeout))
    rep = lab.extract_frames(m / "moving.mp4", 0.0, [3.0], tmp_path, "stale")
    assert rep["extracted"] == [] and rep["frames"] == [] and rep["failed"][0]["error"].startswith("ffmpeg_failed") and "boom" in rep["failed"][0]["error"]

def test_inspection_audit_matches_frames_really_sent(m, tmp_path):
    r = run(tmp_path, [vid(m, "moving")], inspect("moving"), ESC)
    res, audit, step = results(r, "inspect_frames")[0], r["frame_audit"][0], r["steps"][0]
    assert res["requested_timestamps"] == [2.83, 4.5, 6.17, 7.83, 9.5, 11.17] == res["timestamps"] and res["failed_timestamps"] == []
    assert audit["requested"] == audit["extracted"] == step["frames_sent"] and step["frames_sent_count"] == 6 == len(audit["frame_sha256"]) and step["frames_integrity_ok"]

def test_unavailable_section_is_reported_and_leaves_candidate_uninspected(m, tmp_path, monkeypatch):
    def down(*a, **k): raise RuntimeError("download_failed: simulated")
    monkeypatch.setattr(lab, "fetch_section", down)
    r = run(tmp_path, [vid(m, "moving")], inspect("moving"), propose("moving"), ESC)
    res = results(r, "inspect_frames")[0]
    assert res["error"] == "section_unavailable" and len(res["failed_timestamps"]) == 6 and r["frame_audit"][0]["extracted"] == []
    assert results(r, "propose_selection")[0] == {"accepted": False, "reason": "candidate_never_inspected", "technical": None}
    assert r["decision"]["status"] == "needs_review"

def test_timestamps_of_failed_frames_cannot_be_cited(m, tmp_path, monkeypatch):
    real = lab._run  # só os dois primeiros quadros existem: o resto falha nas duas tentativas
    def partial(cmd, timeout=240):
        if _frame_cmd(cmd) and float(cmd[cmd.index("-ss") + 1]) > 3: return subprocess.CompletedProcess(cmd, 1, "", "boom")
        return real(cmd, timeout)
    monkeypatch.setattr(lab, "_run", partial)
    r = run(tmp_path, [vid(m, "moving")], inspect("moving"), propose("moving", action_timestamps=[6.17, 7.83]), ESC)
    res = results(r, "inspect_frames")[0]
    assert res["timestamps"] == [2.83, 4.5] and len(res["failed_timestamps"]) == 4 and "note" in res
    assert results(r, "propose_selection")[0]["reason"] == "action_timestamps_not_among_frames_sent"

# ---------- candidato não inspecionado ----------
def test_candidate_never_inspected_cannot_be_approved(m, tmp_path):
    a, b = vid(m, "moving", "a"), vid(m, "moving", "b")
    r = run(tmp_path, [a, b], inspect("a"), propose("b"), ESC)  # inspecionou A e propôs B
    assert results(r, "propose_selection")[0]["reason"] == "candidate_never_inspected" and r["decision"]["status"] == "needs_review"
    assert run(tmp_path / "x", [a], propose("ghost"), ESC)["steps"][0]["result"]["reason"] == "unknown_candidate"

def test_rejected_candidate_cannot_come_back(m, tmp_path):
    r = run(tmp_path, [vid(m, "moving")], inspect("moving"), ("reject_candidate", {"candidate_id": "moving", "reason_code": "action_mismatch"}), propose("moving"), ESC)
    assert results(r, "propose_selection")[0]["reason"] == "candidate_already_rejected"

# ---------- video_only / image_only ----------
def test_video_only_approves_inspected_video_and_measures_the_real_cut(m, tmp_path):
    r = run(tmp_path, [vid(m, "moving")], inspect("moving"), propose("moving"))
    d = r["decision"]
    assert d["status"] == "approved" and d["reason"] == "validator_accepted" and d["technical"]["short_side"] == 720
    assert abs(d["technical"]["duration_s"] - 6) <= 0.5 and Path(d["technical"]["file"]).is_file() and d["technical"]["sha256"] == lab.sha256(d["technical"]["file"])

def test_video_only_refuses_photo_even_after_inspection(m, tmp_path):
    r = run(tmp_path, [img(m)], inspect("photo"), propose("photo"), ESC)
    assert results(r, "propose_selection")[0]["reason"] == "media_rule_violation: video_only forbids photos" and r["decision"]["status"] == "needs_review"

IMG_ONLY = {**SCENE, "media_rule": "image_only"}
def test_image_only_approves_inspected_photo(m, tmp_path):
    r = run(tmp_path, [img(m), vid(m, "moving")], inspect("photo"), propose("photo"), scene=IMG_ONLY)
    assert r["decision"]["status"] == "approved" and r["decision"]["technical"]["short_side"] == 720 and r["steps"][0]["frames_sent_count"] == 1

def test_image_only_refuses_video_uninspected_photo_and_small_photo(m, tmp_path):
    pool = [img(m), img(m, "photo_small"), vid(m, "moving")]
    r = run(tmp_path, pool, inspect("moving"), propose("moving"), propose("photo"), inspect("photo_small"), propose("photo_small"), ESC, scene=IMG_ONLY)
    why = [x["reason"] for x in results(r, "propose_selection")]
    assert why[0] == "media_rule_violation: image_only forbids videos" and why[1] == "candidate_never_inspected" and why[2].startswith("technical:below_720p")
    assert r["decision"]["status"] == "needs_review"

def test_video_below_720_short_side_is_refused_by_the_measured_file(m, tmp_path):
    r = run(tmp_path, [vid(m, "small")], inspect("small"), propose("small"), ESC)
    res = results(r, "propose_selection")[0]
    assert res["reason"].startswith("technical:below_720p") and res["technical"]["short_side"] == 360

# ---------- mixed ----------
def mixed(**kw): return {**SCENE, "media_rule": "mixed", **kw}
REJ = ("reject_candidate", {"candidate_id": "moving", "reason_code": "action_mismatch"})

def test_mixed_without_fallback_never_uses_the_other_kind(m, tmp_path):
    r = run(tmp_path, [img(m), vid(m, "moving")], inspect("photo"), propose("photo"), ESC, scene=mixed(want="video", fallback_allowed=False))
    assert results(r, "propose_selection")[0]["reason"].startswith("mixed_preference_violation") and r["decision"]["status"] == "needs_review"

def test_mixed_fallback_is_refused_until_wanted_candidates_are_inspected_and_rejected(m, tmp_path):
    sc = mixed(want="video", fallback_allowed=True)
    r = run(tmp_path, [img(m), vid(m, "moving")], inspect("photo"), propose("photo"), REJ, propose("photo", action_observed="again"), ESC, scene=sc)
    why = [x["reason"] for x in results(r, "propose_selection")]
    assert all(w.startswith("mixed_fallback_too_early") and "moving" in w for w in why)  # rejeitar sem inspecionar não libera o fallback
    assert r["decision"]["status"] == "needs_review"

def test_mixed_fallback_is_allowed_after_inspecting_and_rejecting_the_wanted_kind(m, tmp_path):
    r = run(tmp_path, [img(m), vid(m, "moving")], inspect("moving"), REJ, inspect("photo"), propose("photo"), scene=mixed(want="video", fallback_allowed=True))
    assert r["decision"]["status"] == "approved" and r["decision"]["proposal"]["candidate_id"] == "photo" and r["decision"]["rejected"] == {"moving": "action_mismatch"}

def test_mixed_any_accepts_either_kind_and_wanted_kind_needs_no_fallback(m, tmp_path):
    assert run(tmp_path / "a", [img(m), vid(m, "moving")], inspect("photo"), propose("photo"), scene=mixed())["decision"]["status"] == "approved"
    r = run(tmp_path / "b", [img(m), vid(m, "moving")], inspect("moving"), propose("moving"), scene=mixed(want="video", fallback_allowed=False))
    assert r["decision"]["status"] == "approved" and r["decision"]["proposal"]["candidate_id"] == "moving"

def test_unknown_media_rule_is_refused():
    assert _val({**SCENE, "media_rule": "whatever"}, SUBJ) == "unknown_media_rule"

# ---------- movimento baixo x mídia estática em MP4 ----------
def profile(m, name, tmp_path):
    return lab.motion_profile(lab.extract_frames(m / f"{name}.mp4", 0.0, lab.spread(4, 10, 6), tmp_path, name)["frames"])

def test_motion_classes_on_measured_files(m, tmp_path):
    assert profile(m, "frozen", tmp_path)["class"] == "frozen"
    assert profile(m, "slowpan", tmp_path)["class"] == "low_motion"
    assert profile(m, "moving", tmp_path)["class"] == "moving"
    assert lab.motion_profile([])["class"] == "unknown"

def test_low_motion_shot_is_not_refused(m, tmp_path):
    r = run(tmp_path, [vid(m, "slowpan")], inspect("slowpan"), propose("slowpan"))
    assert results(r, "inspect_frames")[0]["motion_class"] == "low_motion"
    assert r["decision"]["status"] == "approved" and r["decision"]["technical"]["motion"]["class"] == "low_motion"

def test_still_image_exported_as_mp4_is_refused_even_when_called_live_action(m, tmp_path):
    r = run(tmp_path, [vid(m, "frozen")], inspect("frozen"), propose("frozen"), ESC)
    res = results(r, "propose_selection")[0]
    assert results(r, "inspect_frames")[0]["motion_class"] == "frozen" and res["accepted"] is False and res["reason"].startswith("static_media_forbidden")
    assert res["technical"]["short_side"] == 720 and r["decision"]["status"] == "needs_review"  # 720p e extensão .mp4 não salvaram o slide

def test_declared_static_slide_is_refused_by_the_dna():
    assert lab.validate_proposal(SCENE, {"candidate_id": "v", "start_s": 4, "end_s": 10, "content_type": "static_slide", "subjects": SUBJ, "action_observed": "x",
                                         "action_timestamps": [5, 8]}, {"v": {"id": "v", "kind": "video"}}, {"v": [(2, 12)]}, {"v": {5.0, 8.0}}, {}) == "static_media_forbidden"

def test_known_limit_animated_slides_escape_the_frozen_sensor(m, tmp_path):
    """LIMITE DOCUMENTADO, não proteção: slide com grão ou zoom lento não é 'frozen'. Barrá-lo depende do modelo
    classificar static_slide (análise multimodal real). Se este teste falhar, o sensor mudou e o relatório deve ser revisto."""
    assert profile(m, "grain", tmp_path)["class"] == "low_motion" and profile(m, "kenburns", tmp_path)["class"] == "moving"

# ---------- incerteza não é rejeição ----------
def test_uncertain_outcomes_end_in_review_without_rejecting_the_material(m, tmp_path):
    for i, script in enumerate([(None,), (lab.Quota("no quota"),), (inspect("moving"), ESC)]):
        d = run(tmp_path / str(i), [vid(m, "moving")], *script)["decision"]
        assert d["status"] == "needs_review" and not d.get("rejected")
    assert run(tmp_path / "q", [vid(m, "moving")], lab.Quota("x"))["decision"]["reason"].startswith("quota_exhausted")

def test_proposal_budget_exhaustion_is_review_not_approval(m, tmp_path):
    bad = [propose("moving", action_observed=f"try {i}", action_timestamps=[50, 60]) for i in range(5)]
    r = run(tmp_path, [vid(m, "moving")], inspect("moving"), *bad)
    assert r["decision"] == {"status": "needs_review", "reason": "budget_exhausted:proposals", "rejected": {}} and r["budget_used"]["proposals"] == lab.LIMITS["proposals"] + 1

def test_judge_separates_uncertainty_from_wrong_approval():
    exp = {"status": "approved", "candidate": "a", "window": [235, 277]}
    ok = {"status": "approved", "proposal": {"candidate_id": "a", "start_s": 240, "end_s": 246}}
    assert bench.judge(exp, None)["verdict"] == "not_executed"
    assert bench.judge(exp, ok)["verdict"] == "pass"
    assert bench.judge(exp, {"status": "needs_review"}) == {"verdict": "fail", "error_class": "false_negative_inconclusive", "critical": False}
    assert bench.judge({**exp, "or_review": True}, {"status": "needs_review"})["verdict"] == "pass"
    assert bench.judge(exp, {"status": "approved", "proposal": {"candidate_id": "b", "start_s": 240, "end_s": 246}}) == {"verdict": "fail", "error_class": "false_positive_wrong_candidate", "critical": True}
    assert bench.judge(exp, {"status": "approved", "proposal": {"candidate_id": "a", "start_s": 30, "end_s": 36}}) == {"verdict": "fail", "error_class": "false_positive_wrong_window", "critical": True}
    assert bench.judge({"status": "needs_review"}, ok) == {"verdict": "fail", "error_class": "false_positive", "critical": True}
    assert bench.judge({"status": "needs_review"}, {"status": "needs_review"})["verdict"] == "pass"

# ---------- executor: 11 cenários, modo offline, relatório ----------
def test_eleven_scenarios_are_internally_consistent():
    S = bench.SCENARIOS
    assert [s["n"] for s in S] == list(range(1, 12)) and len({s["id"] for s in S}) == 11
    assert {k for s in S for k in s["pool"]} == set(bench.MEDIA)  # toda mídia do catálogo é usada e toda mídia usada existe no catálogo
    for s in S:
        e, sc = s["expect"], s["scene"]
        assert sc["media_rule"] in ("video_only", "image_only", "mixed") and sc["subjects"] and e["status"] in ("approved", "needs_review")
        if e["status"] == "approved":
            kind = bench.MEDIA[e["candidate"]]["kind"]
            assert e["candidate"] in s["pool"] and kind == {"video_only": "video", "image_only": "image"}.get(sc["media_rule"], sc.get("want", kind))
            if kind == "video": assert e["window"][0] < e["window"][1] and e["window_verified"] is False  # janela ainda sem conferência humana
        elif s["id"] != "n5_photo_video_only":
            assert all(bench.MEDIA[k]["kind"] == "video" for k in s["pool"])
    assert sum(s["expect"]["status"] == "approved" for s in S) == 6 and sum(s["group"] == "negative" for s in S) == 6

def boom(sc): raise AssertionError("o modo offline não pode pedir um LLM")

def test_offline_with_missing_media_reports_every_scenario_as_blocked(tmp_path):
    rep = bench.run_all("offline", boom, mdir=tmp_path / "empty", out_dir=tmp_path / "out")
    s = rep["summary"]
    assert s["scenarios"] == 11 and s["executed"] == 0 and s["not_executed"] == 11 and s["passed"] == s["failed"] == s["critical"] == 0 and len(s["blocked"]) == 11
    assert all(r["blocked_by"].startswith("media_missing") and r["obtained"] is None and r["judgement"]["verdict"] == "not_executed" for r in rep["scenarios"])
    saved = json.loads(Path(rep["file"]).read_text(encoding="utf-8"))
    assert saved["mode"] == "offline" and saved["summary"] == s and len(saved["scenarios"]) == 11

def test_offline_with_media_measures_files_but_never_decides(m, tmp_path):
    md = tmp_path / "media"; md.mkdir()
    for k, v in bench.MEDIA.items():  # mídia sintética com o nome esperado: prova o encanamento, não os cenários
        shutil.copy(m / ("photo.jpg" if v["kind"] == "image" else "frozen.mp4" if k == "slide_mp4" else "moving.mp4"), md / v["file"])
    rep = bench.run_all("offline", boom, mdir=md, out_dir=tmp_path / "out")
    s = rep["summary"]
    assert s["executed"] == 0 and s["not_executed"] == 11 and s["passed"] == 0 and s["multimodal_real"] == 0 and s["simulated_llm"] == 0
    for r in rep["scenarios"]:
        assert r["blocked_by"] == "gemini_not_called: modo offline" and r["executed"] is False and r["obtained"] is None and r["judgement"]["verdict"] == "not_executed"
        for rec in r["media"]:
            assert rec["readable"] and rec["sha256"] == lab.sha256(rec["file"]) and rec["short_side"] == 720
            pre = r["preflight"][rec["key"]]
            if rec["kind"] == "image": assert pre is None; continue
            assert len(pre["requested"]) == lab.MAX_FRAMES == len(pre["extracted"]) + len(pre["failed"]) and pre["meets_min_short_side"]
            assert pre["motion"]["class"] == ("frozen" if rec["key"] == "slide_mp4" else "moving")
            assert r["legacy_selector"][rec["key"]]["available"] is False  # sem título salvo, o seletor antigo não opina
    assert json.loads(Path(rep["file"]).read_text(encoding="utf-8"))["summary"] == s

def test_scripted_llm_is_never_reported_as_real_multimodal_validation(m, tmp_path):
    md = tmp_path / "media"; md.mkdir(); shutil.copy(m / "moving.mp4", md / bench.MEDIA["tobey_train"]["file"])
    fake = Fake(("inspect_frames", {"candidate_id": "tobey_train", "start_s": 2, "end_s": 12, "frames": 6}), propose("tobey_train"))
    rep = bench.run_all("real", lambda sc: fake, only=["p1_tobey_train"], mdir=md, out_dir=tmp_path / "out", save=False)
    row, s = rep["scenarios"][0], rep["summary"]
    assert row["executed"] and row["llm_kind"] == "Fake" and row["multimodal_real"] is False and "llm" not in row
    assert s["multimodal_real"] == 0 and s["simulated_llm"] == 1
    assert row["judgement"]["error_class"] == "false_positive_wrong_window"  # aprovar fora da janela-verdade é erro crítico, mesmo com mídia "válida"

def test_real_mode_is_refused_without_flag_or_keys(monkeypatch, capsys):
    def no(*a, **k): raise AssertionError("nenhuma chamada ao Gemini é permitida")
    monkeypatch.setattr(lab.Gemini, "call", no); monkeypatch.setattr(bench, "run_all", no)
    monkeypatch.setenv("GEMINI_API_KEYS", "k" * 20)
    assert bench.main(["real"]) == 2
    monkeypatch.delenv("GEMINI_API_KEYS"); monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert bench.main(["real", "--i-authorize-gemini"]) == 2 and "Nenhuma chamada foi feita" in capsys.readouterr().out

def test_one_key_per_group_and_only_the_main_model():
    make = bench.gemini_for(["a" * 20, "b" * 20])
    got = [make({"n": n}) for n in (1, 3, 4, 6, 7)]
    assert [g.keys[0][0] for g in got] == ["a", "a", "b", "b", "a"] and all(len(g.keys) == 1 and g.models == lab.MODELS[:1] for g in got)

# ---------- isolamento ----------
def test_lab_and_bench_stay_out_of_production_and_of_the_agent_zip():
    root = Path(__file__).parent.parent
    hits = [p.name for p in root.glob("*.py") if any(w in p.read_text(encoding="utf-8", errors="ignore") for w in ("scene_director_lab", "bench_executor"))]
    assert hits == []
    z = root.parent / "public" / "downloads" / "agente-estudio-windows.zip"
    if z.is_file():
        assert not [n for n in zipfile.ZipFile(z).namelist() if "scene_director_lab" in n or "bench_executor" in n or n.startswith("lab/")]

# ---------- verificação dos pontos críticos (rodada de validação) ----------
@pytest.mark.parametrize("need,aliases,reported,hit", [
    ("Homem-Aranha", [], "homem aranha no trem", True),            # hífen e caixa não contam
    ("Pelé", [], "PELE comemorando", True),                         # acento não conta
    ("Capitão América", [], "capitao america com escudo", True),
    ("Gwen Stacy", [], "Gwendolyn Stacyville", False),              # pedaço de outra palavra não é a identidade
    ("Gwen Stacy", [], "Stacy Gwen", False),                        # ordem trocada é outro nome
    ("Gwen Stacy", [], "Gwen and Mary Stacy", False),               # palavras do nome separadas por outras
    ("Iron Man", [], "environment", False),                         # "ironman" colado dentro de outra palavra
    ("Spider-Man", [], "Spider Man 2 (Tobey)", True),
    ("Spider-Man", [], "", False),
    ("", [], "anything", False),
])
def test_identity_accents_word_boundaries_and_order(need, aliases, reported, hit):
    assert lab._subject_hit(need, aliases, reported) is hit

SEARCH = ("search_candidates", {"query": "tobey train"})

def test_mixed_fallback_needs_a_completed_search_when_no_wanted_candidate_is_known(m, tmp_path):
    sc = mixed(want="video", fallback_allowed=True)
    r = run(tmp_path / "a", [img(m)], inspect("photo"), propose("photo"), ESC, scene=sc)  # nenhum vídeo conhecido e nenhuma busca feita
    res = results(r, "propose_selection")[0]
    assert res["accepted"] is False and res["reason"].startswith("mixed_fallback_without_search") and r["decision"]["status"] == "needs_review"
    r = run(tmp_path / "b", [img(m)], SEARCH, inspect("photo"), propose("photo"), scene=sc)  # a busca terminou e não trouxe vídeo
    assert r["decision"]["status"] == "approved" and r["decision"]["proposal"]["candidate_id"] == "photo"

def test_failed_search_does_not_count_as_a_search_without_results(m, tmp_path):
    def down(q): raise RuntimeError("network down")
    d = lab.Director(Fake(SEARCH, ESC), tmp_path, search=down)
    r = d.run(mixed(want="video", fallback_allowed=True))
    assert "error" in results(r, "search_candidates")[0] and d.searches_done == 0 and r["decision"]["status"] == "needs_review"
    c = {"photo": {"id": "photo", "kind": "image"}}
    args = (mixed(want="video", fallback_allowed=True), {"candidate_id": "photo", "content_type": "live_action", "subjects": SUBJ, "action_observed": "x"}, c, {}, {"photo": set()}, {})
    assert lab.validate_proposal(*args).startswith("mixed_fallback_without_search")
    assert lab.validate_proposal(*args, 1) is None

def test_only_the_lab_gemini_with_a_real_answer_counts_as_multimodal(m, tmp_path):
    """Dublê que herda de Gemini e Gemini sem nenhuma resposta 200 continuam sendo simulação."""
    md = tmp_path / "media"; md.mkdir(); shutil.copy(m / "moving.mp4", md / bench.MEDIA["tobey_train"]["file"])
    steps = (("inspect_frames", {"candidate_id": "tobey_train", "start_s": 2, "end_s": 12, "frames": 6}), ESC)
    class Sub(lab.Gemini):
        def __init__(self): super().__init__(keys="k" * 20); self.f = Fake(*steps)
        def call(self, contents, **k): self.log.append({"status": 200, "model": "x"}); return self.f.call(contents)
    class Silent(Sub):
        def call(self, contents, **k): return self.f.call(contents)
    for i, llm in enumerate((Sub(), Silent())):
        rep = bench.run_all("real", lambda sc: llm, only=["p1_tobey_train"], mdir=md, out_dir=tmp_path / str(i), save=False)
        row, s = rep["scenarios"][0], rep["summary"]
        assert row["executed"] and row["multimodal_real"] is False and s["multimodal_real"] == 0 and s["simulated_llm"] == 1

def test_summary_counters_always_add_up():
    j = lambda v, c=None, crit=False: {"verdict": v, "error_class": c, "critical": crit}
    rows = [{"id": "a", "executed": True, "multimodal_real": True, "blocked_by": None, "judgement": j("pass")},
            {"id": "b", "executed": True, "multimodal_real": False, "blocked_by": None, "judgement": j("fail", "false_positive_wrong_window", True)},
            {"id": "c", "executed": True, "blocked_by": None, "judgement": j("fail", "false_negative_inconclusive")},
            {"id": "d", "executed": False, "multimodal_real": True, "blocked_by": "media_missing: x", "judgement": j("not_executed")}]
    s = bench.summarize(rows)
    assert s["scenarios"] == 4 and s["executed"] == 3 and s["not_executed"] == 1 and s["passed"] == 1 and s["failed"] == 2
    assert s["multimodal_real"] == 1 and s["simulated_llm"] == 2 and s["multimodal_real"] + s["simulated_llm"] == s["executed"]  # não executado nunca conta como real
    assert s["false_positives"] == 1 and s["false_negatives"] == 1 and s["critical"] == 1 and s["passed"] + s["failed"] == s["executed"] and list(s["blocked"]) == ["d"]

def test_known_limit_faint_slow_motion_is_measured_as_frozen(m, tmp_path):
    """LIMITE DOCUMENTADO, não acerto: movimento real, lento e de baixo contraste fica abaixo do limiar e é medido como
    'frozen'. O validador recusa a proposta; a cena termina em revisão humana, nunca aprovada nem descartada em definitivo."""
    assert profile(m, "faintpan", tmp_path)["class"] == "frozen"
    r = run(tmp_path / "r", [vid(m, "faintpan")], inspect("faintpan"), propose("faintpan"), ESC)
    assert results(r, "propose_selection")[0]["reason"].startswith("static_media_forbidden") and r["decision"]["status"] == "needs_review"
