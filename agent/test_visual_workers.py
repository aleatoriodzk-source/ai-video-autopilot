"""Real local HTTP downloads and scene publication; no external service credentials."""
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image
import visuals
from agent import Api

class Panel:
    def __init__(self):
        self.assets, self.scenes = [], {}
        self.lock = threading.Lock()
    def call(self, action, **kw):
        with self.lock:
            if action == "create_asset":
                aid = f"asset-{len(self.assets)}"
                self.assets.append(kw["asset"])
                return {"id": aid}
            if action == "update_scene":
                self.scenes[kw["scene_id"]] = kw["fields"]
                return {}
            if action == "upload_url":
                raise RuntimeError("local-only test")
        return {}

class Runner:
    cfg = {"visual_workers": 4, "master_video": False, "youtube_clips": False}
    def __init__(self):
        self.api = Panel()
        self.updates = []
    def update(self, job, **patch): self.updates.append(patch)
    def log(self, *args, **kw): pass

@pytest.fixture
def local_images():
    buf = io.BytesIO()
    Image.new("RGB", (960, 720), "gray").save(buf, format="JPEG")
    state = {"active": 0, "peak": 0}
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            try:
                time.sleep(0.08)
                self.send_response(200); self.end_headers(); self.wfile.write(buf.getvalue())
            finally:
                with lock: state["active"] -= 1
        def log_message(self, *args): pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    yield f"http://127.0.0.1:{server.server_port}/", state
    server.shutdown(); server.server_close(); thread.join()

def context(tmp_path, n=8):
    return {"settings": {"visuals": {"prefer": ["pexels"]}, "ai": {"allow_ai_images": False}}, "work": tmp_path,
            "prod": {"id": "production", "topic": "Personagem", "aspect": "16:9", "settings": {"image_only": True}},
            "w": 1280, "h": 720, "assets": [], "scenes": [{"id": f"s{i}", "idx": i, "narration": f"Pessoa{i} foto arquivo", "visual_query": f"Pessoa{i} foto arquivo"} for i in range(n)]}

def test_four_real_download_flows_keep_scene_order(tmp_path, monkeypatch, local_images):
    url, state = local_images
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": q, "url": url + q, "page": url, "text": q}])
    runner, ctx = Runner(), context(tmp_path)
    visuals.pick_visuals(runner, {"id": "job"}, ctx)
    assert state["peak"] == 4
    assert [s["idx"] for s in ctx["scenes"]] == list(range(8))
    assert len(runner.api.scenes) == 8
    for scene in ctx["scenes"]:
        assert runner.api.scenes[scene["id"]]["asset_id"] == scene["asset_id"]
        assert visuals._img_ok(tmp_path / f"img_{scene['idx']:03d}.jpg")
    assert not list(tmp_path.glob("*.download"))

def test_scene_failure_isolated_without_false_success(tmp_path, monkeypatch, local_images):
    url, _ = local_images
    ctx = context(tmp_path, 4)
    monkeypatch.setattr(visuals, "web_images", lambda q: [{"id": q, "url": url, "page": url, "text": q}])
    original = visuals._download
    def download(url, out, **kw):
        if "003" in out.name: raise RuntimeError("scene network failure")
        return original(url, out, **kw)
    monkeypatch.setattr(visuals, "_download", download)
    runner = Runner()
    # Busca esgotada: a cena fica needs_review sem mídia de outra cena e a produção para antes do render.
    with pytest.raises(visuals.media.MediaError, match="aguardando revisão"):
        visuals.pick_visuals(runner, {"id": "job"}, ctx)
    failed = runner.api.scenes["s3"]
    assert failed["status"] == "needs_review" and failed["asset_id"] is None
    assert not any("borrowed_from_scene" in (a.get("meta") or {}) for a in runner.api.assets)
    assert sum(1 for x in runner.api.scenes.values() if x.get("status") == "visual_ok") == 3

def test_compressed_documentary_photo_not_rejected_by_bytes(tmp_path):
    out = tmp_path / "archive.jpg"
    Image.new("RGB", (720, 480), "gray").save(out)
    assert out.stat().st_size < 25000
    assert visuals._img_ok(out)

def test_small_or_corrupt_photo_still_rejected(tmp_path):
    out = tmp_path / "small.jpg"; Image.new("RGB", (640, 360)).save(out)
    assert not visuals._img_ok(out)
    out.write_bytes(b"not an image" * 10000)
    assert not visuals._img_ok(out)

def test_shared_web_cache_single_fetch(monkeypatch):
    calls = []
    def fetch(q):
        calls.append(q); time.sleep(0.03); return [{"id": q}]
    monkeypatch.setattr(visuals, "_WEB_CACHE", {})
    monkeypatch.setattr(visuals, "_web_images_raw", fetch)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(visuals.web_images, ["same"] * 4))
    assert calls == ["same"]
    assert results == [[{"id": "same"}]] * 4

def test_api_session_is_thread_local():
    api = Api("http://localhost", "test-token")
    barrier = threading.Barrier(4)
    def session(_):
        value = api.s
        barrier.wait()
        assert api.s is value
        return id(value)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(session, range(4)))) == 4

def test_ffmpeg_limit_is_two(monkeypatch):
    state = {"active": 0, "peak": 0}; lock = threading.Lock()
    def run(args):
        with lock:
            state["active"] += 1; state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.03)
        with lock: state["active"] -= 1
    monkeypatch.setattr(visuals.media, "run", run)
    with ThreadPoolExecutor(max_workers=4) as pool: list(pool.map(visuals._run, [["ffmpeg"]] * 4))
    assert state["peak"] == 2

def test_documentary_static_window_preserves_black_rejection(tmp_path, monkeypatch):
    class Result: pass
    result = Result()
    def stats(luma):
        result.stderr = "\n".join(f"signalstats.YAVG={luma}\nsignalstats.YDIF=0.0" for _ in range(16))
    monkeypatch.setattr(visuals, "_subprocess", lambda *a, **k: result)
    stats(100)
    assert visuals._best_window(tmp_path / "photo.mp4", 2) is None
    # eaf4fa4 intentionally rejects exact freezing in every niche; do not restore the old bypass.
    assert visuals._best_window(tmp_path / "photo.mp4", 2, documentary=True) is None
    stats(0)
    assert visuals._best_window(tmp_path / "black.mp4", 2, documentary=True) is None

def test_master_reserves_different_shots_without_serial_encoding(tmp_path, monkeypatch):
    source = tmp_path / "master_0.mp4"
    shots = [(source, i * 10.0, (i + 1) * 10.0) for i in range(8)]
    master = {"shots": shots, "used": set(), "user": True, "links": ["local"], "subs": {}}
    barrier = threading.Barrier(2)
    starts = []
    def encode(args, **kw):
        starts.append(args[args.index("-ss") + 1])
        barrier.wait(timeout=5)
        from pathlib import Path
        Path(args[-1]).write_bytes(b"test" * 6000)
    monkeypatch.setattr(visuals, "_subprocess", encode)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda i: visuals._master_clip(Runner(), {}, master, {"idx": i, "narration": "Pessoa arquivo"}, tmp_path / f"vid_{i}.mp4", {}), range(2)))
    assert all(results)
    assert len(set(starts)) == 2

def test_ytdlp_cookie_copy_and_single_timeout_budget(tmp_path, monkeypatch):
    import analyzer
    from pathlib import Path
    from types import SimpleNamespace
    cookie = tmp_path / "account.txt"
    cookie.write_text("local test cookie")
    monkeypatch.setattr(analyzer, "COOKIES", {"youtube": cookie})
    monkeypatch.setattr(analyzer, "_self_update", lambda: None)
    calls = []
    def execute(cmd, **kw):
        calls.append(kw["timeout"])
        if "--cookies" in cmd:
            copy = Path(cmd[cmd.index("--cookies") + 1])
            assert copy != cookie
            copy.write_text("modified private invocation")
            return SimpleNamespace(returncode=1, stdout="", stderr="cookie failed")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")
    monkeypatch.setattr(analyzer.subprocess, "run", execute)
    assert analyzer._ytdlp(["--flat-playlist", "-J", "ytsearch1:test"], timeout=7) == "ok"
    assert len(calls) == 2 and 0 < calls[1] <= calls[0] <= 7
    assert cookie.read_text() == "local test cookie"

@pytest.mark.parametrize("height,expected", [(480, False), (720, True)])
def test_video_resolution_floor(tmp_path, monkeypatch, height, expected):
    from types import SimpleNamespace
    monkeypatch.setattr(visuals, "_subprocess", lambda *a, **kw: SimpleNamespace(returncode=0, stdout=json.dumps({"streams": [{"height": height}]})))
    assert visuals._video_ok(tmp_path / "video.mp4") is expected
