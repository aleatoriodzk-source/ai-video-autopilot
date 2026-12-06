"""Targeted Stage 5 recovery tests using real local images/FFmpeg and a local panel."""
import json
import subprocess
from collections import Counter

import pytest
from PIL import Image

import visuals
from agent import Runner as AgentRunner
from test_visual_workers import Runner, context
from visual_checkpoint import SceneCheckpoint, digest


def install_picker(monkeypatch, calls, fail=None):
    def pick(runner, job, q, work, sc, prod, *args):
        calls.append(sc["idx"])
        if fail and fail(sc):
            raise RuntimeError("scene offline")
        out = work / f"img_{sc['idx']:03d}.jpg"
        Image.new("RGB", (960, 720), "gray").save(out)
        aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "image",
                              "source": "web", "local_path": str(out)})["id"]
        return {"id": aid}
    monkeypatch.setattr(visuals, "_web_pick", pick)


def records(ctx):
    return {r["idx"]: r for p in ctx["work"].glob(".visual_checkpoints/*.json")
            for r in [json.loads(p.read_text())]}


def test_retry_only_failed_scene_preserves_bytes_and_mtime(tmp_path, monkeypatch):
    calls = []
    install_picker(monkeypatch, calls, lambda sc: sc["idx"] == 3)
    ctx, runner = context(tmp_path, 4), Runner()
    with pytest.raises(RuntimeError, match="Etapa 5 incompleta"):
        visuals.pick_visuals(runner, {"id": "job"}, ctx)
    saved = {p.name: (digest(p), p.stat().st_mtime_ns) for p in tmp_path.glob("img_[0-9][0-9][0-9].jpg")}
    assert len(saved) == 3
    assert records(ctx)[3]["state"] == "failed"
    assert "3/4 concluídas" in runner.updates[-1]["wait_reason"]
    install_picker(monkeypatch, calls)
    # A new process receives a fresh bundle (including generated scene IDs).
    fresh = context(tmp_path, 4)
    fresh["scenes"] = [dict(sc) for sc in ctx["scenes"]]
    visuals.pick_visuals(runner, {"id": "job"}, fresh)
    assert Counter(calls) == Counter({0: 1, 1: 1, 2: 1, 3: 2})
    assert all((digest(tmp_path / n), (tmp_path / n).stat().st_mtime_ns) == v for n, v in saved.items())
    assert records(fresh)[3]["attempts"] == 2
    assert all(r["state"] == "completed" for r in records(fresh).values())
    assert len(runner.api.assets) == 4
    visuals.pick_visuals(runner, {"id": "job"}, fresh)
    assert len(calls) == 5 and len(runner.api.assets) == 4


@pytest.mark.parametrize("action", ["create_asset", "update_scene"])
def test_resume_pending_publication_without_redownload(tmp_path, monkeypatch, action):
    calls = []
    install_picker(monkeypatch, calls)
    ctx, runner = context(tmp_path, 1), Runner()
    original = runner.api.call
    def offline(a, **kw):
        if a == action:
            raise RuntimeError("panel offline")
        return original(a, **kw)
    runner.api.call = offline
    with pytest.raises(RuntimeError, match="Etapa 5 incompleta"):
        visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert records(ctx)[0]["file"] == "img_000.jpg"
    runner.api.call = original
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert calls == [0]
    assert len(runner.api.assets) == 1
    assert runner.api.scenes["s0"]["status"] == "visual_ok"


def test_changed_scene_failed_replacement_keeps_old_file(tmp_path, monkeypatch):
    calls = []
    install_picker(monkeypatch, calls)
    ctx, runner = context(tmp_path, 2), Runner()
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    original = (tmp_path / "img_000.jpg").read_bytes()
    ctx["scenes"][0]["narration"] = "Changed narration"
    install_picker(monkeypatch, calls, lambda sc: sc["idx"] == 0)
    with pytest.raises(RuntimeError, match="Etapa 5 incompleta"):
        visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert (tmp_path / "img_000.jpg").read_bytes() == original
    assert Counter(calls) == Counter({0: 2, 1: 1})


def test_corrupt_file_reprocesses_only_affected_scene(tmp_path, monkeypatch):
    calls = []
    install_picker(monkeypatch, calls)
    ctx, runner = context(tmp_path, 2), Runner()
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    (tmp_path / "img_001.jpg").write_bytes(b"corrupt")
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert Counter(calls) == Counter({0: 1, 1: 2})
    assert visuals._img_ok(tmp_path / "img_001.jpg")


def test_video_exception_falls_back_to_hd_image_same_query(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 1), Runner()
    ctx["prod"]["settings"] = {"video_only": True}
    runner.cfg = {**runner.cfg, "youtube_clips": True}
    def offline(*args):
        raise RuntimeError("Requested format is not available")
    monkeypatch.setattr(visuals, "youtube_clip", offline)
    queries = []
    def images(q):
        queries.append(q)
        return [{"id": "photo", "url": "local", "page": None, "text": q}]
    monkeypatch.setattr(visuals, "web_images", images)
    monkeypatch.setattr(visuals, "_download", lambda url, out, **kwargs: Image.new("RGB", (720, 480), "gray").save(out))
    # video_only (booleano gravado na produção) nunca aceita foto
    assert visuals._web_pick(runner, {}, "Pessoa arquivo", tmp_path, ctx["scenes"][0], ctx["prod"], [], 4, set()) is None
    # canal misto mantém a foto HD de garantia
    ctx["prod"]["settings"] = {}
    chosen = visuals._web_pick(runner, {}, "Pessoa arquivo", tmp_path, ctx["scenes"][0], ctx["prod"], [], 4, set())
    assert chosen["id"] == "asset-0"
    # buscas partem da cena original e nunca abandonam a entidade
    assert queries[0] == ctx["scenes"][0]["visual_query"] and all("Pessoa0" in q for q in queries)
    assert visuals._img_ok(tmp_path / "img_000.jpg")


def test_ytdlp_formats_all_preserve_720p_and_include_muxed_streams():
    assert all("[height>=720]" in f for f in visuals.VIDEO_FORMAT.split("/"))
    assert "bv*[height>=720]" in visuals.VIDEO_FORMAT
    assert "b[height>=720]" in visuals.VIDEO_FORMAT.split("/")


def test_manual_media_uses_same_checkpoint_without_search(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 1), Runner()
    ctx["prod"]["settings"]["scene_media"] = {"0": "manual.jpg"}
    monkeypatch.setattr(visuals, "_download", lambda url, out: Image.new("RGB", (720, 480)).save(out))
    original = runner.api.call
    runner.api.call = lambda a, **kw: {"url": "local"} if a == "download_url" else original(a, **kw)
    monkeypatch.setattr(visuals, "_web_pick", lambda *a: pytest.fail("manual media must not search"))
    visuals.pick_visuals(runner, {}, ctx)
    visuals.pick_visuals(runner, {}, ctx)
    assert len(runner.api.assets) == 1
    assert records(ctx)[0]["attempts"] == 1


def test_real_video_recovery_validates_mp4_without_reencoding(tmp_path):
    ctx = context(tmp_path, 1)
    cp = SceneCheckpoint(ctx, ctx["scenes"][0], visuals._video_ok)
    video = cp.stage / "vid_000.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=gray:s=1280x720:d=0.4", "-c:v", "libx264", "-threads", "1", str(video)], check=True)
    cp.capture(video, asset_id="video-id")
    cp.finish(Runner(), {}, video)
    canonical = tmp_path / video.name
    assert visuals._video_ok(canonical)
    assert SceneCheckpoint(ctx, ctx["scenes"][0], visuals._video_ok).recover([]) == canonical


def test_trim_is_not_reapplied_on_stage_resume(tmp_path):
    ctx = context(tmp_path, 1)
    cp = SceneCheckpoint(ctx, ctx["scenes"][0], visuals._video_ok)
    video = cp.stage / "vid_000.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=1280x720:d=1.5", "-c:v", "libx264", "-threads", "1", str(video)], check=True)
    cp.capture(video, asset_id="video-id")
    cp.finish(Runner(), {}, video)
    runner = AgentRunner(Runner().api, {})
    runner._apply_scene_trim({}, ctx, {"0": {"in": 0.3}})
    canonical = tmp_path / "vid_000.mp4"
    saved = (digest(canonical), canonical.stat().st_mtime_ns)
    runner._apply_scene_trim({}, ctx, {"0": {"in": 0.3}})
    assert (digest(canonical), canonical.stat().st_mtime_ns) == saved
    assert SceneCheckpoint(ctx, ctx["scenes"][0], visuals._video_ok).recover([]) == canonical


def test_agent_job_retry_runs_only_failed_scene_end_to_end(tmp_path, monkeypatch):
    import agent
    from test_visual_workers import Panel
    ctx = context(tmp_path / "production", 4)
    ctx["work"].mkdir()
    ctx["prod"]["mode"] = "automatic"
    ctx["settings"]["export"] = {"resolution": "720p"}
    job = {"id": "job", "production_id": "production", "type": "produce", "status": "running"}
    class JobPanel(Panel):
        def call(self, action, **kw):
            if action == "heartbeat":
                return {"settings": ctx["settings"]}
            if action == "update_job":
                job.update(kw["patch"])
                return {"job": dict(job)}
            return super().call(action, **kw)
    runner = AgentRunner(JobPanel(), {"work_dir": str(tmp_path), "master_video": False, "visual_workers": 4})
    monkeypatch.setattr(runner, "load_cookies", lambda: None)
    monkeypatch.setattr(agent, "STEPS", ["visuals"])
    calls = []
    install_picker(monkeypatch, calls, lambda sc: sc["idx"] == 3)
    bundle = {"production": ctx["prod"], "scenes": ctx["scenes"], "assets": []}
    runner.run(job, bundle)
    assert job["status"] == "queued"
    assert "visuals" not in job.get("completed_steps", [])
    install_picker(monkeypatch, calls)
    runner.run(job, bundle)
    assert job["status"] == "done"
    assert job["completed_steps"] == ["visuals"]
    assert Counter(calls) == Counter({0: 1, 1: 1, 2: 1, 3: 2})


def test_reference_slicer_preserves_successful_scenes_on_retry(tmp_path, monkeypatch):
    import slicer
    ctx, runner = context(tmp_path, 3), Runner()
    ref = {"id": "reference", "urls": ["storage:reference.mp4"]}
    ctx["prod"]["settings"]["source_mode"] = "reference"
    ctx["source_reference"] = ref
    monkeypatch.setattr(slicer, "fetch_video", lambda *a, **kw: tmp_path / "base.mp4")
    monkeypatch.setattr(slicer, "scene_cuts", lambda *a: [2.0])
    monkeypatch.setattr(slicer.media, "duration", lambda *a: 4.0)
    monkeypatch.setattr(visuals, "_video_ok", lambda p: p.exists() and p.read_bytes() == b"valid video")
    original = runner.api.call
    runner.api.call = lambda a, **kw: {"match": {"pick": [[0], [1], [0]]}} if a == "ai_match_shots" else original(a, **kw)
    calls, failed = [], {1}
    def encode(args):
        from pathlib import Path
        path = Path(args[-1])
        if path.suffix == ".jpg":
            Image.new("RGB", (360, 240)).save(path)
        else:
            idx = int(path.stem.split("_")[1])
            calls.append(idx)
            if idx in failed:
                raise RuntimeError("isolated encoder failure")
            path.write_bytes(b"valid video")
    monkeypatch.setattr(slicer.media, "run", encode)
    with pytest.raises(RuntimeError, match="Etapa 5 incompleta"):
        slicer.slice_from_reference(runner, {"id": "job"}, ctx, ref)
    saved = {p.name: p.stat().st_mtime_ns for p in tmp_path.glob("vid_*.mp4")}
    assert len(saved) == 2
    failed.clear()
    assert slicer.slice_from_reference(runner, {"id": "job"}, ctx, ref)
    assert Counter(calls) == Counter({0: 1, 1: 2, 2: 1})
    assert all((tmp_path / name).stat().st_mtime_ns == stamp for name, stamp in saved.items())


def test_cleanup_does_not_delete_checkpointed_production(tmp_path, monkeypatch):
    import agent
    folder = tmp_path / "work" / "production"
    (folder / ".visual_checkpoints").mkdir(parents=True)
    file = folder / "img_000.jpg"
    file.write_bytes(b"preserve")
    monkeypatch.setattr(agent.time, "time", lambda: file.stat().st_mtime + 48 * 3600)
    agent.cleanup({"cleanup_hours": 24, "work_dir": str(tmp_path / "work"),
                   "cache_dir": str(tmp_path / "cache"), "output_dir": str(tmp_path / "output")})
    assert file.read_bytes() == b"preserve"


def test_lost_asset_response_reconciles_unique_persisted_registration(tmp_path, monkeypatch):
    calls = []
    install_picker(monkeypatch, calls)
    ctx, runner = context(tmp_path, 1), Runner()
    original = runner.api.call
    def lost(action, **kw):
        if action == "create_asset":
            original(action, **kw)
            raise RuntimeError("response lost after acceptance")
        return original(action, **kw)
    runner.api.call = lost
    with pytest.raises(RuntimeError, match="Etapa 5 incompleta"):
        visuals.pick_visuals(runner, {}, ctx)
    ctx["assets"] = [{**runner.api.assets[0], "id": "asset-0"}]
    runner.api.call = original
    visuals.pick_visuals(runner, {}, ctx)
    assert calls == [0]
    assert len(runner.api.assets) == 1
    assert ctx["scenes"][0]["asset_id"] == "asset-0"