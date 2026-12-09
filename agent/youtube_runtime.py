"""Pinned, isolated yt-dlp runtime; publish only after offline health checks."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

VERSION = "2026.12.06"
EJS_VERSION = "0.9.0"
ROOT = Path(__file__).resolve().parent


def python_at(env: Path) -> Path:
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(args, timeout=180):
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
    if result.returncode:
        # Do not include credentials/cookies/URLs from extraction output in this installer log.
        raise RuntimeError(f"comando de manutenção falhou (código {result.returncode})")
    return result.stdout.strip()


def health(env: Path) -> bool:
    py = python_at(env)
    if not py.exists():
        return False
    try:
        result = run([str(py), "-c", "from importlib.metadata import version; import yt_dlp; "
                      "print(version('yt-dlp')); print(version('yt-dlp-ejs'))"], 20).splitlines()
        deno = env / ("Scripts/deno.exe" if os.name == "nt" else "bin/deno")
        return result == [VERSION, EJS_VERSION] and run([str(deno), "--version"], 20).startswith("deno ")
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return False


def prepare(root: Path = ROOT) -> Path:
    store = root / ".youtube-runtime"
    store.mkdir(exist_ok=True)
    pointer = store / "active.json"
    previous = None
    try:
        previous = json.loads(pointer.read_text(encoding="utf-8"))
        active = store / previous["directory"]
        if active.parent == store and health(active):
            return active
    except (OSError, ValueError, KeyError, TypeError):
        pass
    env = store / f"{VERSION}-{uuid.uuid4().hex[:10]}"
    log = store / "updates.jsonl"
    try:
        old = run([sys.executable, "-m", "yt_dlp", "--version"], 20)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        old = "ausente"
    record = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "python": sys.executable, "previous": previous or old, "target": VERSION}
    try:
        print(f"YouTube: Python {sys.executable}; yt-dlp anterior {old}; alvo {VERSION}", flush=True)
        run([sys.executable, "-m", "venv", str(env)])
        run([str(python_at(env)), "-m", "pip", "install", "--disable-pip-version-check",
             f"yt-dlp[default,deno]=={VERSION}"], 300)
        if not health(env):
            raise RuntimeError("yt-dlp/EJS/Deno não passaram na verificação local")
        data = {"directory": env.name, "version": VERSION, "ejs": EJS_VERSION}
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=store, delete=False) as f:
            json.dump(data, f)
            tmp = Path(f.name)
        os.replace(tmp, pointer)
        record["result"] = "activated"
        return env
    except Exception as exc:
        record["result"] = "failed_previous_preserved"
        raise RuntimeError("Atualização YouTube falhou; ambiente anterior preservado. "
                           "Agente interrompido antes de assumir tarefas.") from exc
    finally:
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def command(env: Path) -> list[str]:
    deno = env / ("Scripts/deno.exe" if os.name == "nt" else "bin/deno")
    return [str(python_at(env)), "-m", "yt_dlp", "--js-runtimes", f"deno:{deno}"]


if __name__ == "__main__":
    try:
        env = prepare()
        print(f"YouTube pronto: yt-dlp {VERSION}, EJS {EJS_VERSION}; runtime {env}")
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)