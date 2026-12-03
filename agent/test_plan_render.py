import shutil
from pathlib import Path

import pytest

import media
import plan_render as pr


def plan(**sc):
    base = {"idx": 1, "motion": "pan_left", "transition_in": "flash", "crop": {"mode": "fill", "x": 0.2, "y": 0.3, "zoom": 1.6}}
    return {"scenes": [{"idx": 0}, {**base, **sc}]}


def test_only_user_set_fields_apply():
    assert pr.scene_overrides(plan(), 1) == {}  # sem user_set: o caminho atual (DNA) continua
    ov = pr.scene_overrides(plan(user_set=["crop", "motion"]), 1)
    assert ov == {"crop": {"x": 0.2, "y": 0.3, "zoom": 1.6}, "motion": "pan_left"}


def test_invalid_values_ignored_or_clamped():
    ov = pr.scene_overrides(plan(user_set=["crop", "motion", "transition_in"], motion="explode", transition_in="??", crop={"x": 5, "y": -1, "zoom": 9}), 1)
    assert ov == {"crop": {"x": 1.0, "y": 0.0, "zoom": 2.5}}
    assert pr.scene_overrides(None, 1) == {}


def test_transition_goes_to_previous_boundary():
    scenes = [{"idx": 0}, {"idx": 1}]
    out, lines = pr.boundary_transitions(plan(user_set=["transition_in"]), scenes, ["cut", "cut"])
    assert out == ["flash", "cut"] and lines


ff = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem ffmpeg")


@ff
def test_focus_changes_rendered_frame(tmp_path: Path):
    from PIL import Image
    img = tmp_path / "a.jpg"
    im = Image.new("RGB", (800, 400), (255, 0, 0))
    im.paste((0, 0, 255), (400, 0, 800, 400))  # esquerda vermelha, direita azul
    im.save(img)
    def frame(focus):
        out = tmp_path / f"c{focus and focus['x']}.mp4"
        media.scene_clip(img, 0.5, 180, 320, 10, "zoom_in", out, focus=focus)
        png = tmp_path / (out.stem + ".png")
        media.run(["ffmpeg", "-y", "-i", str(out), "-frames:v", "1", str(png)])
        return Image.open(png).convert("RGB").getpixel((90, 160))
    left, right = frame({"x": 0.0, "y": 0.5, "zoom": 1.0}), frame({"x": 1.0, "y": 0.5, "zoom": 1.0})
    assert left[0] > 150 and left[2] < 100   # foco à esquerda mostra vermelho
    assert right[2] > 150 and right[0] < 100  # foco à direita mostra azul


@ff
def test_final_mp4_loudness_measured(tmp_path: Path):
    v = tmp_path / "v.mp4"
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=gray:s=180x320:r=30:d=3", "-f", "lavfi", "-i", "sine=f=440:d=3",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(v)])
    wav = tmp_path / "voice.wav"
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=300:d=3", "-ar", "48000", str(wav)])
    out = tmp_path / "final.mp4"
    media.final_mix(v, wav, None, out, tmp_path, None, lufs=-14)
    rep = media.validate(out, 3.0, 180, 320, target_lufs=-14, fps=30)
    assert rep["ok"], rep
    assert rep["fps"] == 30
    assert abs(rep["loudness_lufs"] + 14) <= 2.0, rep
