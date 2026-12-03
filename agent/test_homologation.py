"""Bloco 6 — homologação multinicho: monta MP4 final real (fotos + vídeo + transições + legenda + música + filtro)
para 3 perfis e mede o ARQUIVO PRONTO (resolução, fps, duração, -14 LUFS, zero tela preta, legenda queimada)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import fx
import media

ff = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente")

PROFILES = {
    # nicho, (w, h), cenas (tipo, duração), transições, filtro de cor
    "esportes_short": ((216, 384), [("video", 1.2), ("photo", 1.0), ("photo_wide", 1.0), ("photo", 0.8)], ["cut", "flash", "zoom", "cut"], None),
    "curiosidades_longo": ((384, 216), [("photo", 1.2), ("video", 1.2), ("photo", 1.0)], ["fade", "fade", "cut"], "eq=saturation=1.2"),
    "historias_short": ((216, 384), [("photo", 1.0), ("photo_wide", 1.0), ("photo", 1.0)], ["fade", "cut", "cut"], "hue=s=0"),
}


def _photo(p: Path, w: int, h: int, color):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), color)
    ImageDraw.Draw(im).ellipse((w // 4, h // 4, 3 * w // 4, 3 * h // 4), fill=(240, 220, 180))
    im.save(p)


def _black_ranges(mp4: Path) -> list[str]:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(mp4), "-vf", "blackdetect=d=0.3:pix_th=0.08", "-an", "-f", "null", "-"],
                       capture_output=True, text=True)
    return re.findall(r"black_start:\S+ black_end:\S+", p.stderr)


def _render(tmp: Path, name: str):
    (w, h), scenes, trans, grade = PROFILES[name]
    clips, durs = [], []
    for i, (kind, d) in enumerate(scenes):
        out = tmp / f"{name}_{i}.mp4"
        if kind == "video":
            src = tmp / f"src{i}.mp4"
            media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)])
            media.video_clip(src, d, w, h, 30, out)
        else:
            img = tmp / f"img{i}.jpg"
            _photo(img, 1280 if kind == "photo_wide" else 720, 720 if kind == "photo_wide" else 1280, (40 + 50 * i, 90, 150))
            media.scene_clip(img, d, w, h, 30, "zoom_in", out)
        clips.append(out)
        durs.append(d)
    video = tmp / f"{name}_v.mp4"
    fx.transitions(clips, durs, trans, video, 30, 23)
    total = sum(durs)
    voice = tmp / f"{name}_voice.wav"
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=f=220:d={total}", "-ar", "48000", str(voice)])
    music = tmp / f"{name}_music.wav"
    media.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=660:d=2", "-ar", "48000", str(music)])
    subs = f"{name}.ass"
    media.write_ass([{"start": 0.0, "end": total, "text": "TESTE DE LEGENDA"}], w, h, tmp / subs)
    final = tmp / f"{name}_final.mp4"
    media.final_mix(video, voice, subs, final, tmp, music, music_db=-20, lufs=-14, grade=grade)
    return final, total, w, h


@ff
@pytest.mark.parametrize("name", list(PROFILES))
def test_final_mp4_per_niche(tmp_path: Path, name: str):
    final, total, w, h = _render(tmp_path, name)
    rep = media.validate(final, total, w, h, target_lufs=-14, fps=30)
    assert rep["ok"], rep
    assert rep["resolution"] == f"{w}x{h}" and rep["fps"] == 30
    assert abs(rep["loudness_lufs"] + 14) <= 2.0, rep
    assert _black_ranges(final) == [], "tela preta no MP4 final"
    # Legenda queimada de verdade: o mesmo vídeo sem legenda difere na faixa da legenda.
    plain = tmp_path / f"{name}_plain.mp4"
    media.final_mix(tmp_path / f"{name}_v.mp4", tmp_path / f"{name}_voice.wav", None, plain, tmp_path, None, lufs=-14,
                    grade=PROFILES[name][3])
    def px(p):
        png = tmp_path / (p.stem + ".png")
        media.run(["ffmpeg", "-y", "-ss", "0.5", "-i", str(p), "-frames:v", "1", "-vf", "format=gray", str(png)])
        return png.read_bytes()
    assert px(final) != px(plain), "legenda não apareceu no MP4"
