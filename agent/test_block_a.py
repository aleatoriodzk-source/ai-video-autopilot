"""Regression: 15 actual encoded scenes, audio tail and fail-closed synchronization."""
from pathlib import Path
import json
import subprocess

import numpy as np
import pytest
import fx
import media


def pcm(path):
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(p.stdout, dtype=np.float32)


def test_fifteen_scenes_and_audio_tail(tmp_path):
    # Same mismatch as production: stored scene duration is 160 ms shorter than WAV.
    stored = [4.298, 4.232, 5.268, 5.44, 4.747, 5.062, 4.467, 4.354, 4.896, 4.916, 4.512, 4.457, 5.071, 4.742, 4.278]
    durs = [d + .16 for d in stored]
    clips, voices, colors = [], [], []
    for i, (d, actual) in enumerate(zip(durs, stored)):
        color = ((i % 5) * 45 + 25, (i // 5) * 70 + 25, 150)
        colors.append(color)
        clip, voice = tmp_path / f"clip_{i}.mp4", tmp_path / f"voice_{i}.wav"
        media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x{color[0]:02x}{color[1]:02x}{color[2]:02x}:s=96x160:r=30:d={actual}", "-f", "lavfi", "-i", f"testsrc2=s=32x32:r=30:d={actual}", "-filter_complex", "[0:v][1:v]overlay=x=32:y=50[v]", "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)])
        media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=f={300+i*40}:d={d}", "-ar", "48000", str(voice)])
        clips.append(clip)
        voices.append(voice)
    video, voice, final = [tmp_path / n for n in ("video.mp4", "voice.wav", "final.mp4")]
    timing = fx.transitions(clips, durs, ["cut", "flash", "zoom", "fade", "cut"] * 3, video, 30, 23)
    assert abs(timing["overlap_s"] - 2.5) < .001
    assert timing["overlap_s"] == timing["handle_s"]
    media.concat(voices, voice, tmp_path, audio=True)
    media.write_ass([{"start": sum(durs)-1, "end": sum(durs), "text": "ULTIMA CENA"}], 96, 160, tmp_path / "subs.ass")
    media.final_mix(video, voice, "subs.ass", final, tmp_path, None, lufs=-14)
    assert abs(media.duration(final)-sum(durs)) < .1
    starts = np.cumsum([0] + durs)
    def frame(t):
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(final), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
        return np.frombuffer(p.stdout, dtype=np.uint8).reshape(160, 96, 3)
    for i, color in enumerate(colors):
        image = frame(starts[i]+1)
        assert np.max(np.abs(image[:30].mean(axis=(0, 1))-color)) < 8, (i, "scene missing")
        assert np.abs(image[50:82, 32:64].astype(float)-frame(starts[i]+2)[50:82, 32:64]).mean() > .5, (i, "frozen scene")
    assert np.max(np.abs(frame(sum(durs)-.08)[:30].mean(axis=(0, 1))-colors[-1])) < 8
    black = subprocess.run(["ffmpeg", "-v", "info", "-i", str(final), "-vf", "blackdetect=d=0.1:pix_th=0.08", "-an", "-f", "null", "-"], capture_output=True, text=True, check=True)
    assert "black_start" not in black.stderr
    assert abs(media.video_duration(final)-sum(durs)) < .1
    x = pcm(final)
    assert abs(len(x)/48000-sum(durs)) < .1
    for i in range(15):
        seg = x[int((starts[i]+1)*48000):int((starts[i]+2)*48000)]
        assert abs(np.argmax(abs(np.fft.rfft(seg)))-(300+i*40)) <= 2
    # Last spoken segment and last displayed scene survive muxing.
    seg = x[int((sum(durs)-.5)*48000):int((sum(durs)-.1)*48000)]
    freq = np.fft.rfftfreq(len(seg), 1/48000)[np.argmax(abs(np.fft.rfft(seg)))]
    assert abs(freq-860) < 4
    print(json.dumps({**timing, "voice_s": media.duration(voice), "final_s": media.duration(final), "scenes_verified": 15, "tail_hz": float(freq)}))


def test_reference_caption_appears_at_requested_position(tmp_path):
    from style_apply import resolve_plan
    from test_style_apply import prof, T
    p = prof()
    p["captions"] = {k: T(v) for k, v in {"font": "Bebas Neue", "font_size": 120, "position": "center", "words_per_line": 2, "animation": "static", "text_hex": "#FFFFFF", "highlight_hex": "#FFFFFF", "outline_hex": "#000000"}.items()}
    cap = resolve_plan(p, {}, [{"idx": 0}])["caption"]["value"]
    video, voice, final = [tmp_path / n for n in ("v.mp4", "a.wav", "caption.mp4")]
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x304070:s=360x640:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)])
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=d=2", str(voice)])
    media.write_ass([{"start": 0, "end": 2, "text": "ALFA BETA GAMA DELTA"}], 360, 640, tmp_path / "subs.ass", clone=cap["clone"])
    media.final_mix(video, voice, "subs.ass", final, tmp_path, None)
    def image(path, t=1.5):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
        return np.frombuffer(r.stdout, dtype=np.uint8).reshape(640, 360, 3).astype(float)
    delta = abs(image(final)-image(video)).sum(2)
    rows = np.flatnonzero((delta > 90).sum(1) > 10)
    assert rows.size and abs(rows[-1] - 640*.55) < 40, rows
    import pytesseract
    from PIL import Image
    text = pytesseract.image_to_string(Image.fromarray(image(final).astype(np.uint8)).crop((0, 290, 360, 380)), config="--psm 7")
    assert "GAMA" in text.upper() and "DELTA" in text.upper(), text


def test_mix_rejects_truncated_video(tmp_path):
    video, voice = tmp_path / "v.mp4", tmp_path / "a.wav"
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=96x160:r=30:d=1", str(video)])
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=d=4", str(voice)])
    with pytest.raises(media.MediaError, match="sincronia"):
        media.final_mix(video, voice, None, tmp_path / "final.mp4", tmp_path, None)


def test_expected_profile_failure_and_legacy_compatibility():
    from style_apply import require_profile
    require_profile({"style_profiles": None}, {"required": False})
    with pytest.raises(media.MediaError, match="DNA"):
        require_profile({"style_profiles": None}, {"required": True})


def test_manual_crop_change_invalidates_clip(tmp_path):
    from agent import Runner
    from test_e2e_style import FakeApi
    from PIL import Image
    source = Image.new("RGB", (320, 160), (230, 30, 30))
    source.paste((30, 30, 230), (160, 0, 320, 160))
    source.save(tmp_path / "img_000.jpg")
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=d=1", str(tmp_path / "voice_000.wav")])
    ctx = {"work": tmp_path, "w": 96, "h": 160, "settings": {"export": {"fps": 30, "crf": 23}}, "prod": {"settings": {}}, "scenes": [{"idx": 0, "duration_s": .84}], "production_plan": {"scenes": [{"idx": 0, "user_set": ["crop"], "crop": {"x": 0, "y": .5, "zoom": 1}}]}}
    runner = Runner(FakeApi(tmp_path), {"render_threads": 1})
    runner.step_scenes({"id": "test"}, ctx)
    before = (tmp_path / "clip_000.mp4").read_bytes()
    ctx["production_plan"]["scenes"][0]["crop"]["x"] = 1
    runner.step_scenes({"id": "test"}, ctx)
    assert before != (tmp_path / "clip_000.mp4").read_bytes()
    assert abs(media.video_duration(tmp_path / "clip_000.mp4")-1) < .04