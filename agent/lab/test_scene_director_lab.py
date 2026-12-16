"""Testes offline do laboratório (sem rede, sem IA): travas determinísticas e isolamento."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scene_director_lab as lab

SCENE = {"narration": "Tobey segura o trem", "subjects": ["Spider-Man"], "action": "stopping a train", "media_rule": "video_only", "duration_s": 5}
VID = {"id": "v1", "title": "t", "duration_s": 100, "kind": "video", "url": "x"}
IMG = {"id": "i1", "title": "t", "kind": "image", "path": "x.jpg"}
GOOD = {"candidate_id": "v1", "start_s": 10, "end_s": 16, "content_type": "live_action", "subjects": [{"name": "Spider-Man", "basis": "face_visible"}],
        "action_observed": "holds the train with webs", "action_timestamps": [11, 14]}
def val(scene=SCENE, **kw):
    return lab.validate_proposal(scene, {**GOOD, **kw}, {"v1": VID, "i1": IMG}, {"v1": [(5, 40)]}, {"v1": {11.0, 14.0, 30.0}, "i1": set()}, {})

class Fake:
    def __init__(self, script): self.script, self.n = script, 0
    def call(self, contents, **_):
        name, args = self.script[min(self.n, len(self.script) - 1)]; self.n += 1
        return {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": name, "args": args}}]}}]}

def test_valid_proposal_passes(): assert val() is None
def test_video_only_never_accepts_photo(): assert "video_only forbids photos" in val(candidate_id="i1")
def test_image_only_never_accepts_video(): assert "image_only forbids videos" in val({**SCENE, "media_rule": "image_only"})
def test_gameplay_and_reaction_rejected():
    assert val(content_type="gameplay") == "gameplay_hud_detected" and val(content_type="reaction") == "reaction_facecam_detected"
def test_uncited_or_invented_timestamps_rejected(): assert val(action_timestamps=[50, 60]) == "action_timestamps_not_among_frames_sent"
def test_frames_outside_interval_rejected(): assert val(start_s=25, end_s=31, action_timestamps=[11, 14]).startswith("need_2_seen_frames")
def test_interval_outside_inspected_window(): assert val(start_s=60, end_s=66) == "interval_outside_inspected_window"
def test_title_only_identity_rejected(): assert val(subjects=[{"name": "Spider-Man", "basis": "text_only"}]).startswith("subject_not_visually_supported")
def test_missing_second_subject_rejected(): assert val({**SCENE, "subjects": ["Doctor Strange", "Iron Man"]}).startswith("missing_subject")

def test_manual_lock_and_user_set_make_zero_calls(tmp_path):
    for flag in ("manual_lock", "user_set"):
        f = Fake([("escalate_review", {"reason": "x"})])
        assert lab.Director(f, tmp_path).run({**SCENE, flag: True})["decision"]["status"] == "skipped_manual_lock" and f.n == 0

def test_repeated_calls_stop_as_loop(tmp_path):
    r = lab.Director(Fake([("search_candidates", {"query": "a"})]), tmp_path, pool=[VID]).run(SCENE)
    assert r["decision"] == {"status": "needs_review", "reason": "loop_detected:duplicate_calls"} and r["budget_used"]["turns"] <= 3

def test_photo_proposal_in_video_only_ends_in_review(tmp_path):
    r = lab.Director(Fake([("propose_selection", {**GOOD, "candidate_id": "i1"})] + [("escalate_review", {"reason": "no video"})]), tmp_path, pool=[IMG]).run(SCENE)
    assert r["decision"]["status"] == "needs_review" and r["steps"][0]["result"]["accepted"] is False

def test_lab_is_not_wired_into_production():
    root = Path(__file__).parent.parent
    assert not [p.name for p in root.glob("*.py") if "scene_director_lab" in p.read_text(encoding="utf-8", errors="ignore")]
