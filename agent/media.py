"""Processamento local: Piper (voz), FFmpeg (cenas, legendas, mixagem, render) e validação."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import os

# PYTHONHASHSEED inválido no Windows faz qualquer Python filho (edge-tts, piper, demucs) quebrar ao iniciar.
# Força um valor válido e passa um ambiente explícito (env=) a TODO subprocesso, porque no Windows
# o filho pode herdar o bloco de ambiente do sistema em vez do os.environ.
os.environ["PYTHONHASHSEED"] = "random"


def safe_env() -> dict:
    return dict(os.environ, PYTHONHASHSEED="random", PYTHONIOENCODING="utf-8")


_orig_run, _orig_popen_init = subprocess.run, subprocess.Popen.__init__


def _run_safe(*a, **k):
    k["env"] = dict(k.get("env") or os.environ, PYTHONHASHSEED="random")
    return _orig_run(*a, **k)


def _popen_safe(self, *a, **k):
    k["env"] = dict(k.get("env") or os.environ, PYTHONHASHSEED="random")
    _orig_popen_init(self, *a, **k)


subprocess.run = _run_safe
subprocess.Popen.__init__ = _popen_safe

ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "3:4": (1080, 1440)}


class MediaError(RuntimeError):
    pass


def size_for(aspect: str, resolution: str = "1080p") -> tuple[int, int]:
    w, h = ASPECTS.get(aspect, ASPECTS["9:16"])
    if resolution == "720p":
        w, h = w * 2 // 3, h * 2 // 3
    return w - w % 2, h - h % 2


COLOR_GRADES = {
    "dark_cinematic": "eq=contrast=1.12:brightness=-0.04:saturation=0.9,vignette=PI/5",
    "high_contrast": "eq=contrast=1.25:saturation=1.1",
    "warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.08,eq=saturation=1.05",
    "cold": "colorbalance=rs=-0.06:bs=0.1,eq=contrast=1.05",
    "vintage": "curves=preset=vintage,vignette=PI/6",
    "vivid": "eq=saturation=1.35:contrast=1.08",
    # Filtros da Biblioteca (mesmos ids do painel)
    "sharp4k": "unsharp=5:5:1.0,eq=contrast=1.08:saturation=1.08",
    "noir": "hue=s=0,eq=contrast=1.3",
    "teal": "colorbalance=rs=-0.1:bs=0.12:rh=0.12:bh=-0.1,eq=saturation=1.2",
    "moody": "eq=brightness=-0.06:contrast=1.2:saturation=0.8",
    "bleach": "eq=saturation=0.45:contrast=1.35",
    "pop": "eq=saturation=1.55:contrast=1.06",
}


_GPU: list = []


def _gpu_encoder() -> str | None:
    """Detecta uma vez um encoder de GPU que funcione (Nvidia/AMD/Intel)."""
    if _GPU:
        return _GPU[0]
    found = None
    for enc in ("h264_nvenc", "h264_amf", "h264_qsv"):
        try:
            t = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                                "-c:v", enc, "-f", "null", "-"], capture_output=True, timeout=15)
            if t.returncode == 0:
                found = enc
                break
        except Exception:
            pass
    _GPU.append(found)
    return found


def _to_gpu(cmd: list[str], enc: str) -> list[str]:
    out, i = [], 0
    while i < len(cmd):
        a = cmd[i]
        if a == "-c:v" and i + 1 < len(cmd) and cmd[i + 1] == "libx264":
            out += ["-c:v", enc]; i += 2; continue
        if a == "-preset" and i + 1 < len(cmd):
            out += ["-preset", "p4"] if enc == "h264_nvenc" else []; i += 2; continue
        if a == "-crf" and i + 1 < len(cmd):
            q = cmd[i + 1]
            out += ["-cq", q, "-b:v", "0"] if enc == "h264_nvenc" else (["-qp_i", q, "-qp_p", q] if enc == "h264_amf" else ["-global_quality", q])
            i += 2; continue
        out.append(a); i += 1
    return out


def run(cmd: list[str], cwd: Path | None = None) -> str:
    # Render acelerado: troca libx264 pela GPU quando existir; se falhar, refaz na CPU.
    if cmd and Path(cmd[0]).name.startswith("ffmpeg") and "libx264" in cmd:
        enc = _gpu_encoder()
        if enc:
            g = subprocess.run(_to_gpu(cmd, enc), cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if g.returncode == 0:
                return g.stdout
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise MediaError(f"{Path(cmd[0]).name} falhou ({p.returncode}): {p.stderr[-1500:]}")
    return p.stdout


def require_tools() -> dict:
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    if missing:
        raise MediaError("Não encontrado no PATH: " + ", ".join(missing) + ". Rode install_windows.bat ou 'winget install Gyan.FFmpeg'.")
    return {"ffmpeg": run(["ffmpeg", "-version"]).splitlines()[0][:80]}


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate,duration,nb_frames,pix_fmt,time_base", "-of", "json", str(path)])
    return json.loads(out)


def duration(path: Path) -> float:
    return float(probe(path)["format"]["duration"])


def video_duration(path: Path) -> float:
    info = probe(path)
    stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    return float(stream.get("duration") or 0)


# ---------------- Narração (Piper local) ----------------

_SYMBOL_WORDS = {"%": " por cento", "&": " e ", "+": " mais ", "=": " igual a ", "R$": " reais "}


def clean_tts(text: str) -> str:
    """Deixa só texto falável: remove emojis, símbolos (§ ¶ * # _ etc.), rubricas entre ()/[] e espaços extras."""
    t = unicodedata.normalize("NFC", text or "")
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}", " ", t)  # rubricas: (pausa), [música]
    for k, v in _SYMBOL_WORDS.items():
        t = t.replace(k, v)
    keep = []
    for ch in t:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N") or ch in " .,!?;:'-\n":
            keep.append(ch)
        elif cat.startswith("Z") or ch in "\t\r":
            keep.append(" ")
        elif ch in "—–…":
            keep.append(", ")
        # emojis (So), modificadores, ZWJ (Cf), § ¶ * # _ / etc. são descartados
    t = "".join(keep).replace("\n", ". ")
    t = re.sub(r"\s*-\s+|\s+-\s*", ", ", t)
    t = re.sub(r"([.,!?;:])\1+", r"\1", t)
    t = re.sub(r"\s+([.,!?;:])", r"\1", t)
    t = re.sub(r"(^|[.!?]\s*)[,;:]\s*", r"\1", t)
    return re.sub(r"\s{2,}", " ", t).strip(" ,;:")


def piper_tts(text: str, voice_path: Path, out_wav: Path, length_scale=1.0, noise_scale=0.667, sentence_silence=0.3) -> None:
    if not voice_path.exists():
        raise MediaError(f"Voz Piper não encontrada: {voice_path}. Rode install_windows.bat para baixá-la.")
    text = clean_tts(text)
    # evita silêncios de 400ms: pontos entre frases muito curtas viram vírgulas
    text = re.sub(r"(\b\w+(?:\s+\w+){0,3})\.\s+(?=[a-zà-ú])", r"\1, ", text)
    if not text:
        raise MediaError("narração ficou vazia depois da limpeza de símbolos")
    cmd = [sys.executable, "-m", "piper", "-m", str(voice_path), "-f", str(out_wav),
           "--length-scale", str(length_scale), "--noise-scale", str(noise_scale), "--sentence-silence", str(sentence_silence)]
    p = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8")
    if p.returncode != 0 or not out_wav.exists():
        raise MediaError(f"Piper falhou: {p.stderr[-800:]}")


def edge_tts(text: str, voice: str, out_wav: Path, rate: str = "+0%") -> None:
    """Voz neural gratuita da Microsoft (precisa de internet). Gera MP3 e converte para WAV."""
    text = clean_tts(text)
    if not text:
        raise MediaError("narração ficou vazia depois da limpeza de símbolos")
    mp3 = out_wav.with_suffix(".mp3")
    cmd = [sys.executable, "-m", "edge_tts", "--voice", voice, f"--rate={rate}", "--text", text, "--write-media", str(mp3)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0 or not mp3.exists() or mp3.stat().st_size < 500:
        raise MediaError(f"edge-tts falhou: {p.stderr[-400:]}")
    run(["ffmpeg", "-y", "-i", str(mp3), "-ar", "48000", "-ac", "1", str(out_wav)])


def scene_audio(raw_wav: Path, out_wav: Path, pause_ms: int) -> float:
    """Converte para 48 kHz e adiciona a pausa ao fim da cena. Retorna a duração final."""
    pad = min(max(0, pause_ms), 60) / 1000  # ritmo de Shorts: quase sem respiro entre cenas
    # Corta o silêncio do começo e do fim da fala e encurta pausas internas longas (>0,25 s).
    trim = ("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.03,"
            "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse,"
            "silenceremove=stop_periods=-1:stop_duration=0.25:stop_threshold=-45dB")
    try:
        run(["ffmpeg", "-y", "-i", str(raw_wav), "-af", f"{trim},apad=pad_dur={pad:.3f}", "-ar", "48000", "-ac", "1", str(out_wav)])
        if duration(out_wav) < 0.3:
            raise MediaError("áudio vazio após corte")
    except MediaError:
        run(["ffmpeg", "-y", "-i", str(raw_wav), "-af", f"apad=pad_dur={pad:.3f}", "-ar", "48000", "-ac", "1", str(out_wav)])
    return duration(out_wav)


# ---------------- Legendas (.ass) ----------------

def chunk_words(text: str, max_words: int = 3) -> list[str]:
    words = text.split()
    return [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]


def word_timings(text: str, speech_s: float, start: float = 0.0, max_words: int = 3) -> list[dict]:
    """Distribui os blocos de legenda proporcionalmente ao nº de caracteres (estimativa sem alinhamento acústico)."""
    chunks = chunk_words(text, max_words)
    total = sum(len(c) for c in chunks) or 1
    t, out = start, []
    for c in chunks:
        d = speech_s * len(c) / total
        out.append({"text": c, "start": round(t, 3), "end": round(t + d, 3)})
        t += d
    return out


def speech_spans(wav: Path, threshold_db: int = -38, min_silence: float = 0.12) -> list[tuple[float, float]]:
    """Trechos com fala de verdade no WAV (via silencedetect)."""
    total = duration(wav)
    p = subprocess.run(["ffmpeg", "-i", str(wav), "-af", f"silencedetect=n={threshold_db}dB:d={min_silence}", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", p.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", p.stderr)]
    spans, cur = [], 0.0
    for i, s in enumerate(starts):
        if s - cur > 0.05:
            spans.append((cur, s))
        cur = ends[i] if i < len(ends) else total
    if total - cur > 0.05:
        spans.append((cur, total))
    return spans or [(0.0, total)]


def aligned_timings(text: str, wav: Path, start: float = 0.0, max_words: int = 3) -> list[dict]:
    """Legenda sincronizada com a fala real: distribui os blocos só dentro dos trechos com voz,
    então as pausas não empurram a legenda para fora do tempo."""
    chunks = chunk_words(text, max_words)
    if not chunks:
        return []
    try:
        spans = speech_spans(wav)
    except Exception:
        return word_timings(text, duration(wav), start, max_words)
    voiced = sum(b - a for a, b in spans) or 1.0
    total_chars = sum(len(c) for c in chunks) or 1

    def to_time(frac: float) -> float:  # posição na fala (0-1) -> segundo real no arquivo
        target, acc = frac * voiced, 0.0
        for a, b in spans:
            if acc + (b - a) >= target:
                return a + (target - acc)
            acc += b - a
        return spans[-1][1]

    out, done = [], 0
    for c in chunks:
        s, done = to_time(done / total_chars), done + len(c)
        e = to_time(done / total_chars)
        out.append({"text": c, "start": round(start + s, 3), "end": round(start + max(e, s + 0.15), 3)})
    return out


def _ts(s: float) -> str:
    cs = int(round(s * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _esc(t: str) -> str:
    return re.sub(r"[{}\\]", "", t).replace("\n", " ")


CAPTION_STYLES = {
    # cor principal, cor de destaque (palavra-chave), contorno — formato ASS &HBBGGRR
    "neon": ("&H00FFFFFF", "&H0000FF39", "&H00000000"),
    "hormozi": ("&H00FFFFFF", "&H0000D7FF", "&H00000000"),
    "red": ("&H00FFFFFF", "&H002C2CFF", "&H00000000"),
    "clean": ("&H00FFFFFF", "&H00FFFFFF", "&H00202020"),
    "karaoke": ("&H00FFFFFF", "&H0000C8FF", "&H00000000"),
    "box": ("&H00FFFFFF", "&H0000D7FF", "&H00000000"),
}


# Presets CapCut da Biblioteca: (estilo base, fonte, cor principal, destaque)
LIB_CAPTIONS = {
    "capcut-bebas": ("hormozi", "Bebas Neue", "#FFFFFF", "#FFE600"),
    "capcut-anton": ("hormozi", "Anton", "#FFFFFF", "#FF2E2E"),
    "capcut-italic": ("hormozi", "Montserrat", "#FFFFFF", "#00E5FF"),
    "capcut-archivo": ("hormozi", "Archivo Black", "#FFFFFF", "#7CFF4F"),
    "capcut-oswald": ("box", "Oswald", "#F5F5F5", "#FFB300"),
    "dossie": ("box", "Oswald", "#FFFFFF", "#FF3B3B"),
    "minimal": ("clean", "Montserrat", "#FFFFFF", "#FFFFFF"),
}
FONTS_DIR = Path(__file__).parent / "fonts"


def _ass_color(hx: str, default: str) -> str:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", (hx or "").strip())
    if not m:
        return default
    v = m.group(1)
    return f"&H00{v[4:6]}{v[2:4]}{v[0:2]}".upper()


def write_ass(cues: list[dict], w: int, h: int, out: Path, font: str = "Arial Black", style: str = "hormozi", clone: dict | None = None) -> None:
    """Legenda estilo TikTok: zona segura inferior (não cobre rostos), caixa alta, 1-3 palavras, pulso de entrada e palavra-chave colorida.
    Com `clone`, usa cores, posição, caixa alta e animação medidas no vídeo de referência."""
    lib = LIB_CAPTIONS.get(style)
    if lib:
        style, font = lib[0], lib[1]
    elif font == "Arial Black":
        font = "Anton"  # fonte TTF profissional embarcada em vez do Arial Black genérico
    main, hi, outline = CAPTION_STYLES.get(style, CAPTION_STYLES["hormozi"])
    if lib:
        main, hi = _ass_color(lib[2], main), _ass_color(lib[3], hi)
    vertical = h > w
    fs = int(h * (0.046 if vertical else 0.06))  # menor: não cobre a cena
    align, margin_v = (2, int(h * 0.20)) if vertical else (2, int(h * 0.08))
    upper, anim = True, ("karaoke" if style == "karaoke" else "pop")
    border, back = 1, "&H96000000"
    if style == "box":
        border, back = 3, "&H50000000"
    if clone:
        main = _ass_color(clone.get("text_hex"), main)
        hi = _ass_color(clone.get("highlight_hex"), hi)
        outline = _ass_color(clone.get("outline_hex"), outline)
        bp = float(clone.get("bottom_percent", 24))
        margin_v = int(h * min(90, max(5, bp)) / 100)
        upper = bool(clone.get("uppercase", True))
        anim = clone.get("animation") or "pop"
        font = clone.get("font") or font
        if clone.get("font_size"):
            fs = max(12, int(float(clone["font_size"]) * h / 1920))
        if clone.get("font_weight") == "regular":
            font = "Montserrat"
        words_per_block = max(1, min(12, int(clone.get("words_per_block") or 3)))
        regrouped = []
        for cue in cues:
            words = cue["text"].split()
            for start in range(0, len(words), words_per_block):
                end = min(len(words), start + words_per_block)
                span = cue["end"] - cue["start"]
                regrouped.append({"text": " ".join(words[start:end]), "start": cue["start"] + span * start / len(words), "end": cue["start"] + span * end / len(words)})
        cues = regrouped
    from selection_rules import contrast_highlight
    if not clone or not clone.get("highlight_hex"):
        hi = contrast_highlight(main, hi)  # explicit reference colors stay intact
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{fs},{(hi if anim == "karaoke" else main)},{main},{outline},{back},1,0,0,0,100,100,1,0,{border},{max(4, fs // 9)},2,{align},60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for n, c in enumerate(cues):
        if c["end"] <= c["start"]:
            continue
        words = (_esc(c["text"]).upper() if upper else _esc(c["text"])).split()
        if not words:
            continue
        if anim == "karaoke":
            # Karaokê: cada palavra acende na cor de destaque no momento em que é falada (\\kf em centésimos).
            span = max(1, int(round((c["end"] - c["start"]) * 100)))
            tot = sum(len(x) + 2 for x in words)
            parts, used = [], 0
            for i, wd in enumerate(words):
                d = span - used if i == len(words) - 1 else max(8, int(span * (len(wd) + 2) / tot))
                used += d
                parts.append("{\\kf" + str(d) + "}" + wd)
            pop = "{\\fad(30,30)\\fscx85\\fscy85\\t(0,80,\\fscx105\\fscy105)\\t(80,140,\\fscx100\\fscy100)}"
            lines.append(f"Dialogue: 0,{_ts(c['start'])},{_ts(c['end'])},Main,,0,0,0,,{pop}{' '.join(parts)}")
            continue
        # destaca a palavra mais longa do bloco (geralmente a palavra-chave)
        k = max(range(len(words)), key=lambda i: len(words[i]))
        words[k] = "{\\c" + hi + "&}" + words[k] + "{\\c" + main + "&}"
        pulse = "{\\fad(40,30)\\fscx70\\fscy70\\t(0,90,\\fscx112\\fscy112)\\t(90,160,\\fscx100\\fscy100)}"
        if anim == "fade":
            pulse = "{\\fad(120,80)}"
        elif anim == "static":
            pulse = ""
        lines.append(f"Dialogue: 0,{_ts(c['start'])},{_ts(c['end'])},Main,,0,0,0,,{pulse}{' '.join(words)}")
    out.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ---------------- Imagens e cenas ----------------

def text_card(text: str, w: int, h: int, out: Path) -> None:
    """Fundo neutro quando não há imagem disponível (a legenda é aplicada depois)."""
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x1d1f26:s={w}x{h}", "-vf", "vignette", "-frames:v", "1", str(out)])


MOTIONS = {
    "zoom_in": ("min(zoom+{r},1.25)", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*0.2"),
    "zoom_out": ("if(eq(on,0),1.25,max(zoom-{r},1.0))", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*0.2"),
    "pan_left": ("1.15", "(iw-iw/zoom)*(1-on/{n})", "(ih-ih/zoom)*0.2"),
    "pan_right": ("1.15", "(iw-iw/zoom)*on/{n}", "(ih-ih/zoom)*0.2"),
}


def white_background(image: Path) -> bool:
    """True quando a imagem é recorte/produto com fundo branco (bordas quase brancas)."""
    try:
        import cv2
        import numpy as np
        im = cv2.imread(str(image))
        if im is None:
            return False
        b = max(4, min(im.shape[:2]) // 20)
        edges = np.concatenate([im[:b].reshape(-1, 3), im[-b:].reshape(-1, 3), im[:, :b].reshape(-1, 3), im[:, -b:].reshape(-1, 3)])
        return float((edges.min(axis=1) > 225).mean()) > 0.6
    except Exception:
        return False


def frame_box(w: int, h: int, frame: str) -> tuple[int, int]:
    """Tamanho da cena principal (proporção `frame`) dentro da tela vertical."""
    r = FRAME_RATIOS[frame]
    if r >= 1:
        # Horizontais/quadradas ocupam a largura toda e pelo menos 50% da altura (corta as laterais, foco no personagem).
        fw, fh = w, max(int(w / r), int(h * 0.5))
    else:
        fw = int(h * 0.82 * r)
        fh = int(fw / r)
    return fw - fw % 2, fh - fh % 2


def scene_clip(image: Path, dur: float, w: int, h: int, fps: int, motion: str, out: Path, crf: int = 20, frame: str | None = None,
               focus: dict | None = None, motion_amount: float | None = None) -> None:
    """focus = enquadramento do editor {x, y (0-1), zoom (1-2.5)}; None = enquadramento automático."""
    if frame in ("16:9", "1:1", "3:4") and h > w:
        # Foto na proporção da referência: Ken Burns na caixa menor e fundo desfocado da própria foto (sem barra preta).
        fw, fh = frame_box(w, h, frame)
        tmp = out.with_name(out.stem + "_fg.mp4")
        scene_clip(image, dur, fw, fh, fps, motion, tmp, crf, focus=focus, motion_amount=motion_amount)
        n = max(1, int(round(dur * fps)))
        run(["ffmpeg", "-y", "-i", str(tmp), "-vf", f"{framed_filter(fw, fh, w, h, frame, None)},format=yuv420p,setsar=1",
             "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-an", str(out)])
        tmp.unlink(missing_ok=True)
        return
    n = max(1, int(round(dur * fps)))
    if motion == "parallax" and not focus and not white_background(image):
        # V4: Parallax 2.5D leve — fundo desfocado desliza para um lado, foto principal aproxima e desliza para o outro.
        fw, fh = int(w * 0.86) // 2 * 2, int(h * 0.86) // 2 * 2
        fc = (f"[0:v]split[a][b];"
              f"[a]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},boxblur=20:2,"
              f"zoompan=z='1.25':x='(iw-iw/zoom)*on/{n}':y='(ih-ih/zoom)/2':d={n}:s={w}x{h}:fps={fps},eq=brightness=-0.08[bg];"
              f"[b]scale={fw * 2}:{fh * 2}:force_original_aspect_ratio=increase,crop={fw * 2}:{fh * 2}:(iw-ow)/2:(ih-oh)*0.2,"
              f"zoompan=z='1+0.12*on/{n}':x='(iw-iw/zoom)*(1-on/{n})':y='(ih-ih/zoom)/2':d={n}:s={fw}x{fh}:fps={fps}[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
        run(["ffmpeg", "-y", "-i", str(image), "-filter_complex", fc, "-map", "[v]", "-frames:v", str(n), "-r", str(fps),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-an", str(out)])
        return
    z, x, y = MOTIONS.get(motion or "zoom_in", MOTIONS["zoom_in"])
    amount = min(.35, max(.01, motion_amount)) if motion_amount is not None else .25
    if motion_amount is not None:
        z = z.replace("1.25", f"{1+amount:.6f}").replace("1.15", f"{1+amount:.6f}")
    rate = amount / n
    z, x, y = (s.format(r=f"{rate:.6f}", n=n) for s in (z, x, y))
    if white_background(image):
        # Nada de tela branca: o branco vira escuro e a figura fica centralizada sobre fundo cinematográfico.
        base = (f"scale={int(w * 1.7)}:{int(h * 1.7)}:force_original_aspect_ratio=decrease,"
                f"colorkey=0xFFFFFF:0.12:0.08,pad={w * 2}:{h * 2}:(ow-iw)/2:(oh-ih)/2:color=0x0d0e12,format=yuv420p,vignette,")
    else:
        fz, fx_, fy = (focus["zoom"], focus["x"], focus["y"]) if focus else (1.0, 0.5, 0.2)
        sw2, sh2 = int(w * 2 * fz) // 2 * 2, int(h * 2 * fz) // 2 * 2
        base = f"scale={sw2}:{sh2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2}:(iw-ow)*{fx_:.4f}:(ih-oh)*{fy:.4f},"
    vf = (base +
          f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={w}x{h}:fps={fps},format=yuv420p")
    run(["ffmpeg", "-y", "-i", str(image), "-vf", vf, "-frames:v", str(n), "-r", str(fps),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-an", str(out)])


def subject_center_x(src: Path, dur: float) -> float | None:
    """Posição horizontal (0-1) dos rostos/personagens no trecho. Usa OpenCV se instalado; senão None."""
    # Qualquer falha do OpenCV (instalação incompleta, sem detector de rosto, vídeo ilegível)
    # NUNCA trava o vídeo: devolve None e o corte usa o quadro inteiro com fundo desfocado.
    cap = None
    try:
        import cv2
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if casc.empty():
            return None
        cap = cv2.VideoCapture(str(src))
        xs, wsum = [], 0.0
        prof = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_profileface.xml")
        upper = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_upperbody.xml")
        for t in (0.1, 0.3, 0.5, 0.7, 0.9):
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, dur * t) * 1000)
            ok, fr = cap.read()
            if not ok:
                continue
            g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            mn = (g.shape[1] // 24, g.shape[1] // 24)
            faces = list(casc.detectMultiScale(g, 1.1, 4, minSize=mn))
            if not faces and not prof.empty():
                faces = list(prof.detectMultiScale(g, 1.1, 4, minSize=mn)) + [
                    (g.shape[1] - x - fw, y, fw, fh) for (x, y, fw, fh) in prof.detectMultiScale(cv2.flip(g, 1), 1.1, 4, minSize=mn)]
            if not faces and not upper.empty():
                # máscara/capacete (ex.: Homem-Aranha): rosto não é achado, mas tronco e ombros sim
                faces = list(upper.detectMultiScale(g, 1.1, 3, minSize=(g.shape[1] // 10, g.shape[1] // 10)))
            for (x, y, fw, fh) in faces:
                a = float(fw * fh)
                xs.append((x + fw / 2) / g.shape[1] * a)
                wsum += a
        return sum(xs) / wsum if wsum else None
    except Exception:
        return None
    finally:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass


FRAME_RATIOS = {"16:9": 16 / 9, "1:1": 1.0, "3:4": 3 / 4, "9:16": 9 / 16}


def framed_filter(sw: int, sh: int, w: int, h: int, frame: str, cx: float | None) -> str:
    """Cena principal na proporção pedida (16:9, 1:1, 3:4), centralizada sobre o próprio vídeo ampliado e desfocado.
    Nunca barra preta: o fundo é o próprio vídeo desfocado, mesma cor."""
    fw, fh = frame_box(w, h, frame)
    r = fw / fh
    src_r = sw / max(1, sh)
    if src_r > r:  # corta as laterais, mantendo o personagem
        sw2 = round(fh * src_r)
        sw2 += sw2 % 2
        x = int(min(max((cx if cx is not None else 0.5) * sw2 - fw / 2, 0), sw2 - fw))
        fg = f"scale={sw2}:{fh},crop={fw}:{fh}:{x}:0"
    else:
        # fonte mais alta: corta mais embaixo e preserva a cabeça (terço superior)
        fg = f"scale={fw}:-2,crop={fw}:{fh}:0:(ih-{fh})*0.25"
    return (f"split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=28:3[bg];"
            f"[b]{fg}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")


def reframe_filter(sw: int, sh: int, w: int, h: int, cx: float | None, frame: str | None = None) -> str:
    """Smart crop: centraliza no personagem; se não achar, mostra o quadro inteiro sobre fundo desfocado.
    Com `frame` (16:9, 1:1, 3:4), aplica a proporção aprendida da referência para aquela cena."""
    if frame in ("16:9", "1:1", "3:4") and h > w:
        return framed_filter(sw, sh, w, h, frame, cx)
    src_r, dst_r = sw / max(1, sh), w / h
    if src_r <= dst_r * 1.15:
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    if cx is None and h > w and src_r > 1.2:
        # sem rosto detectado: não corta cabeça — quadro 1:1 no centro com fundo desfocado
        return framed_filter(sw, sh, w, h, "1:1", None)
    # Tela cheia sempre: amplia e corta no personagem (ou no centro da ação) — nunca a tira minúscula no meio.
    sw2 = round(h * src_r)
    sw2 += sw2 % 2
    x = int(min(max((cx if cx is not None else 0.5) * sw2 - w / 2, 0), sw2 - w))
    return f"scale={sw2}:{h},crop={w}:{h}:{x}:0"


MIN_PIECE_S = 0.8


def split_plan(dur: float, cut_s: float, total: float) -> tuple[list[float], str]:
    """Planos de uma cena de vídeo: pedaços de cut_s e um pedaço final com o resto (>= MIN_PIECE_S; senão o resto
    se junta ao anterior). Só a imagem é dividida — a narração da cena e sua duração não mudam.
    Devolve (durações, motivo)."""
    if not cut_s or cut_s <= 0:
        return [dur], "sem duração-alvo de plano"
    if dur < cut_s + MIN_PIECE_S:
        return [dur], f"cena de {dur:.2f}s menor que alvo {cut_s:.2f}s + mínimo {MIN_PIECE_S}s"
    if total and total < 2 * MIN_PIECE_S:
        return [dur], f"fonte de {total:.2f}s curta demais para planos distintos"
    pieces, left = [], dur
    while left >= cut_s + MIN_PIECE_S:
        pieces.append(cut_s)
        left -= cut_s
    if left >= MIN_PIECE_S:
        pieces.append(left)
    else:
        pieces[-1] += left
    s = sum(pieces[:-1])
    pieces[-1] = round(dur - s, 4)  # soma exata = duração da narração
    return pieces, f"{len(pieces)} planos (alvo {cut_s:.2f}s)"


def video_clip(src: Path, dur: float, w: int, h: int, fps: int, out: Path, crf: int = 20, cut_s: float = 0, frame: str | None = None,
               focus: dict | None = None) -> tuple[list[float], str]:
    """Corta/repete o trecho para a duração da cena, mantendo o personagem no quadro (smart crop).
    Com cut_s, faz cortes secos dentro da cena (pedaços de pontos diferentes do trecho) no ritmo da referência."""
    total = duration(src) or dur
    pieces, why = split_plan(dur, cut_s, total)
    if len(pieces) > 1:
        # quadros inteiros por pedaço, somando exatamente os quadros da cena (sem deriva de sincronia)
        n_total = max(1, int(round(dur * fps)))
        frames, acc = [], 0
        for i, p in enumerate(pieces):
            n = n_total - acc if i == len(pieces) - 1 else int(round(p * fps))
            frames.append(n)
            acc += n
        parts, k = [], len(pieces)
        for i, n in enumerate(frames):
            part = out.with_name(f"{out.stem}_p{i}.mp4")
            each = n / fps
            off = max(0.0, (total - each)) * i / max(1, k - 1)
            _video_part(src, off, each, w, h, fps, part, crf, total, frame, focus=focus)
            parts.append(part)
        concat(parts, out, out.parent, audio=False)
        for p in parts:
            p.unlink(missing_ok=True)
        return [n / fps for n in frames], why
    _video_part(src, 0, dur, w, h, fps, out, crf, total, frame, ramp=dur >= 2.5 and total >= dur * 1.05, focus=focus)
    return pieces, why


def detect_black_bars(src: Path, start: float, sw: int, sh: int):
    """Tarjas pretas de cinema já gravadas no vídeo: mede com cropdetect e devolve (w, h, x, y) para cortar."""
    try:
        p = subprocess.run(["ffmpeg", "-ss", f"{max(0.0, start):.2f}", "-i", str(src), "-t", "3", "-vf", "cropdetect=24:2:0", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=40)
        found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", p.stderr)
        if not found:
            return None
        cw, ch, x, y = map(int, found[-1])
        # só corta se tirar pelo menos 4% da altura ou largura (tarja de verdade) e sobrar imagem útil
        if ch < sh * 0.4 or cw < sw * 0.4 or (sh - ch < sh * 0.04 and sw - cw < sw * 0.04):
            return None
        return cw - cw % 2, ch - ch % 2, x, y
    except Exception:
        return None


def _anti_reuse(seed: str, w: int, h: int) -> str:
    """V7: micro-variação invisível por clipe (zoom 2-4%, deslocamento, cor e grão sutis) contra 'conteúdo reutilizado'."""
    import hashlib
    b = hashlib.md5(seed.encode()).digest()
    z = 1.02 + b[0] / 255 * 0.02
    zw, zh = int(w * z) // 2 * 2, int(h * z) // 2 * 2
    ox, oy = int((zw - w) * b[1] / 255), int((zh - h) * b[2] / 255)
    br, sat = (b[3] / 255 - 0.5) * 0.03, 1 + (b[4] / 255 - 0.5) * 0.06
    return f"scale={zw}:{zh},crop={w}:{h}:{ox}:{oy},eq=brightness={br:.3f}:saturation={sat:.3f},noise=alls=3:allf=t,"


def _video_part(src: Path, start: float, dur: float, w: int, h: int, fps: int, out: Path, crf: int, total: float, frame: str | None = None, ramp: bool = False,
               focus: dict | None = None) -> None:
    n = max(1, int(round(dur * fps)))
    # V4 Speed Ramp: 70% da cena a 1.15x e o clímax final a 0.65x — mesma duração total, voz continua em sincronia.
    sp = f"setpts='if(lt(T,{dur * 0.805:.3f}),T/1.15,{dur * 0.7:.3f}+(T-{dur * 0.805:.3f})/0.65)/TB'," if ramp else ""
    try:
        st = next(x for x in probe(src)["streams"] if x.get("codec_type") == "video")
        sw, sh = int(st["width"]), int(st["height"])
    except Exception:
        sw, sh = w, h
    crop = detect_black_bars(src, start, sw, sh)
    pre = ""
    if crop:
        cw, ch, cxo, cyo = crop
        pre = f"crop={cw}:{ch}:{cxo}:{cyo},"
        sw, sh = cw, ch
    if focus and focus["zoom"] > 1.001:
        # Zoom do editor: recorta a região escolhida antes do smart crop.
        z = focus["zoom"]
        zw, zh = int(sw / z) // 2 * 2, int(sh / z) // 2 * 2
        pre += f"crop={zw}:{zh}:{int((sw - zw) * focus['x'])}:{int((sh - zh) * focus['y'])},"
        sw, sh = zw, zh
    if focus:
        cx = focus["x"]  # foco escolhido pelo usuário vence a detecção automática
    else:
        cx = subject_center_x(src, total) if sw / max(1, sh) > (w / h) * 1.15 else None
    vf = f"setpts=PTS-STARTPTS,{sp}{pre}{reframe_filter(sw, sh, w, h, cx, frame)},{_anti_reuse(out.stem, w, h)}fps={fps},format=yuv420p,setsar=1"
    run(["ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", str(src), "-vf", vf + ",tpad=stop_mode=clone:stop_duration=60", "-frames:v", str(n), "-r", str(fps),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-an", str(out)])


def concat(files: list[Path], out: Path, workdir: Path, audio: bool) -> None:
    lst = workdir / (out.stem + "_list.txt")
    lst.write_text("".join(f"file '{f.resolve().as_posix()}'\n" for f in files), encoding="utf-8")
    codec = ["-c:a", "pcm_s16le"] if audio else ["-c", "copy"]
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), *codec, str(out)])


def final_mix(video: Path, voice: Path, subs_name: str | None, out: Path, workdir: Path, music: Path | None,
              music_db: float = -20, lufs: float = -16, crf: int = 20, sfx: Path | None = None, grade: str | None = None) -> None:
    """Queima legendas, normaliza a voz, aplica ducking na música e soma a faixa de efeitos sonoros."""
    target = duration(voice)
    video_s = video_duration(video)
    # Never hide a broken assembly by dropping voice or freezing tens of seconds.
    if abs(video_s - target) > .1:
        raise MediaError(f"sincronia: vídeo {video_s:.3f}s / narração {target:.3f}s; montagem deve ser refeita")
    inputs = ["-i", str(video), "-i", str(voice)]
    fd = ""
    if subs_name and FONTS_DIR.exists():
        try:
            import shutil
            shutil.copytree(FONTS_DIR, workdir / "fonts", dirs_exist_ok=True)
            fd = ":fontsdir=fonts"
        except OSError:
            fd = ""
    g = f"{grade}," if grade else ""
    sync = f"setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=0.1,trim=duration={target:.9f},"
    vf = f"[0:v]{sync}{g}subtitles={subs_name}{fd}[v]" if subs_name else f"[0:v]{sync}{grade or 'null'}[v]"
    af = f"[1:a]loudnorm=I={lufs}:TP=-1.5:LRA=11"
    mix, n = [], 2
    if music and music.exists():
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        af += f",asplit=2[vo][sc];[{n}:a]volume={music_db}dB[m];[m][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[md]"
        mix, n = ["[vo]", "[md]"], n + 1
    else:
        af += "[vo]"
        mix = ["[vo]"]
    if sfx and sfx.exists():
        inputs += ["-i", str(sfx)]
        mix.append(f"[{n}:a]")
    af += f";{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0[am]" if len(mix) > 1 else ";[vo]anull[am]"
    # Música e SFX somam volume à voz: normaliza a mistura inteira no alvo (ex.: -14 LUFS), ainda na passada só de áudio.
    af += f";[am]loudnorm=I={lufs}:TP=-1.5:LRA=11[a]"
    # Áudio em passada separada: no FFmpeg 8, loudnorm no mesmo grafo que o vídeo perdia ~3 s de áudio
    # (buraco nos timestamps AAC, medido no MP4 final). Mixar para WAV e depois juntar não perde nada.
    mixed = workdir / f"{Path(out.name).stem}_mix.wav"
    a_in = inputs[2:]  # voz, música (opcional) e SFX, sem o vídeo
    af_a = af.replace("[1:a]", "[0:a]", 1)
    for k in range(2, n + 1):
        af_a = af_a.replace(f"[{k}:a]", f"[{k - 1}:a]")
    run(["ffmpeg", "-y", *a_in, "-filter_complex", af_a, "-map", "[a]", "-ar", "48000", "-c:a", "pcm_s16le", str(mixed)])
    if abs(duration(mixed) - target) > .05:
        raise MediaError("sincronia: mixagem alterou a duração da narração")
    run(["ffmpeg", "-y", "-i", str(video), "-i", str(mixed), "-filter_complex", vf, "-map", "[v]", "-map", "1:a",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{target:.9f}", "-movflags", "+faststart", out.name], cwd=workdir)
    if abs(video_duration(out) - target) > .1 or abs(duration(out) - target) > .1:
        raise MediaError("sincronia: duração do MP4 final incompatível com a narração")
    mixed.unlink(missing_ok=True)


def measure_lufs(path: Path) -> float | None:
    """Loudness integrada (LUFS, EBU R128) medida no arquivo final, não no plano."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True, env=safe_env())
    m = re.findall(r"I:\s+(-?[\d.]+)\s+LUFS", p.stderr)
    return float(m[-1]) if m else None


def validate(out: Path, expected_s: float, w: int, h: int, target_lufs: float | None = None, fps: int | None = None) -> dict:
    issues: list[str] = []
    if not out.exists() or out.stat().st_size < 10_000:
        return {"ok": False, "issues": ["arquivo final ausente ou vazio"]}
    info = probe(out)
    kinds = [s.get("codec_type") for s in info.get("streams", [])]
    if "video" not in kinds:
        issues.append("sem trilha de vídeo")
    if "audio" not in kinds:
        issues.append("sem trilha de áudio")
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), {})
    if (v.get("width"), v.get("height")) != (w, h):
        issues.append(f"proporção incorreta: {v.get('width')}x{v.get('height')} (esperado {w}x{h})")
    d = float(info["format"]["duration"])
    if abs(d - expected_s) > max(1.0, expected_s * 0.05):
        issues.append(f"duração {d:.1f}s difere do esperado {expected_s:.1f}s")
    # Verifica se o arquivo decodifica do início ao fim.
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "null", "-"], capture_output=True, text=True)
    if p.stderr.strip():
        issues.append("erros de decodificação: " + p.stderr[:300])
    rep = {"duration_s": round(d, 2), "size_bytes": out.stat().st_size, "resolution": f"{v.get('width')}x{v.get('height')}"}
    try:
        num, den = (v.get("avg_frame_rate") or "0/1").split("/")
        rep["fps"] = round(float(num) / float(den), 2) if float(den) else None
    except ValueError:
        rep["fps"] = None
    if fps and rep["fps"] and abs(rep["fps"] - fps) > 0.5:
        issues.append(f"fps {rep['fps']} difere do esperado {fps}")
    if target_lufs is not None and "audio" in kinds:
        lu = measure_lufs(out)
        rep["loudness_lufs"] = lu
        rep["target_lufs"] = target_lufs
        # Aviso, não reprovação: um volume um pouco fora do alvo não justifica refazer o vídeo.
        if lu is None:
            rep["warnings"] = ["não consegui medir o volume do vídeo final"]
        elif abs(lu - target_lufs) > 2.0:
            rep["warnings"] = [f"volume final {lu:.1f} LUFS longe do alvo {target_lufs:.0f} LUFS"]
    return {"ok": not issues, "issues": issues, **rep}
