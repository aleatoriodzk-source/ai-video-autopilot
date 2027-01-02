"""Cliente da verificação temporal (S2-B). Prepara quadros, consulta o cache e faz no máximo UMA solicitação HTTP por
fase (main + uma border_probe por candidato), sem retry. O servidor devolve apenas a PROPOSTA do avaliador; a decisão
final é sempre de temporal_verifier.verify(). Qualquer erro, limite ou resposta fora do contrato vira NEEDS_REVIEW.

Dois caches separados em disco:
  frames/     quadros extraídos, por (sha256 da mídia, timestamp em ms, largura)
  decisions/  propostas válidas, por (sha256 da mídia, janela em ms, pedido, DNA, versão do prompt, modelo, fase)
Respostas transitórias (erro, cota, timeout) nunca são gravadas como resultado. calls/ guarda as tentativas por
candidato para que o limite de duas chamadas valha também depois de uma retomada.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import temporal_verifier as tv

PROMPT_VERSION = "s2b-v1"
MODEL = "gemini-3.5-flash-lite"
HTTP_TIMEOUT = 35          # o servidor encerra a chamada ao provedor em 30 s
MAX_CALLS = 2              # por candidato: main + uma border_probe
PHASES = ("main", "border_probe")
MAX_FRAMES = 12
MAX_FRAME_BYTES = 200_000
FRAME_WIDTH = 512
# Bloqueios que não mudam dentro da mesma execução: depois de um deles o cliente para de chamar o servidor.
HALT_CODES = {"not_authorized", "forbidden", "no_key", "auth", "quota_daily", "circuit_open", "budget_calls", "budget_tokens"}
# Disjuntor local: falhas seguidas do provedor suspendem a verificação até o fim da execução (sem novas tentativas).
UPSTREAM_CODES = {"unavailable", "timeout", "transport"}
BREAKER_AFTER = 3
_SUCCESS_KEYS = {"ok", "model", "prompt_version", "phase", "proposal", "usage", "latency_ms"}


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _ms(x) -> int:
    return int(round(float(x) * 1000))


def decision_key(media_sha256, window, request, dna, prompt_version, model, phase) -> str:
    """Janela, pedido, DNA, versão do prompt, modelo ou fase diferentes = chave diferente (nunca reaproveita)."""
    return _sha({"media": media_sha256, "window_ms": [_ms(window[0]), _ms(window[1])], "request": _sha(request),
                 "dna": _sha(dna), "prompt": prompt_version, "model": model, "phase": phase})


def _error(code, klass, message, **extra):
    return {"code": code, "class": klass, "message": message, **extra}


def parse_response(status, body, sent):
    """Contrato discriminado. Devolve (sucesso, None) ou (None, erro). Ausente, incompleto ou ambíguo = recusado."""
    bad = _error("invalid_response", "response", f"resposta fora do contrato (HTTP {status})")
    if not isinstance(body, dict) or not isinstance(body.get("ok"), bool):
        return None, bad
    if body["ok"] is False:
        e = body.get("error")
        if set(body) != {"ok", "error"} or not isinstance(e, dict) or not all(isinstance(e.get(k), str) and e[k] for k in ("code", "class", "message")):
            return None, bad
        out = _error(e["code"][:40], e["class"][:40], e["message"][:300])
        retry = e.get("retry_after_s")
        if isinstance(retry, (int, float)) and not isinstance(retry, bool) and retry >= 0:
            out["retry_after_s"] = retry
        return None, out
    if status != 200 or set(body) != _SUCCESS_KEYS or "error" in body:
        return None, bad
    usage = body["usage"]
    if (not isinstance(body["proposal"], dict) or not isinstance(usage, dict)
            or any(body[k] != sent[k] for k in ("model", "prompt_version", "phase"))
            or not all(isinstance(usage.get(k), int) and not isinstance(usage.get(k), bool) for k in ("input_tokens", "output_tokens"))):
        return None, bad
    return body, None


def ffmpeg_frame(media_path, t, out, width=FRAME_WIDTH, slots=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, float(t)):.3f}", "-i", str(media_path), "-frames:v", "1",
           "-vf", f"scale={width}:-2", "-q:v", "6", str(out)]
    if slots is None:
        subprocess.run(cmd, check=True, timeout=60)
    else:
        with slots:
            subprocess.run(cmd, check=True, timeout=60)


class _Flight:
    def __init__(self):
        self.done, self.result = threading.Event(), None


class VerifyClient:
    def __init__(self, url, headers, cache_dir, post=None, extract=None, slots=None):
        self.url, self.headers = url, dict(headers or {})
        self.root = Path(cache_dir)
        self.post = post or self._http_post
        self.extract = extract or (lambda media_path, t, out: ffmpeg_frame(media_path, t, out, slots=slots))
        self._lock = threading.Lock()
        self._flights: dict[str, _Flight] = {}
        self.http_calls = 0
        self.halted = None  # erro que vale para a execução inteira: nenhuma outra solicitação sai depois dele
        self._upstream_fails = 0
        self.stats = {"seconds": 0.0, "candidates": 0, "cache_hits": 0, "tokens_in": 0, "tokens_out": 0, "decisions": {}}

    # ---- transporte: uma tentativa, sem retry -------------------------------------------------
    def _http_post(self, payload):
        import requests  # sessão nova por chamada: workers nunca compartilham requests.Session
        return requests.post(self.url, json=payload, headers=self.headers, timeout=HTTP_TIMEOUT)

    def _send(self, payload):
        with self._lock:
            self.http_calls += 1
        try:
            r = self.post(payload)
        except Exception as e:  # noqa: BLE001 — qualquer falha de transporte é revisão, nunca nova tentativa
            timeout = "timeout" in type(e).__name__.lower() or isinstance(e, TimeoutError)
            return None, _error("timeout" if timeout else "transport", "timeout" if timeout else "upstream", type(e).__name__)
        try:
            body = r.json()
        except Exception:  # noqa: BLE001
            body = None
        return parse_response(getattr(r, "status_code", 0), body, payload)

    # ---- arquivos -------------------------------------------------------------------------------
    def _write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def _read(self, path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def frame(self, media_path, media_sha256, t):
        """Quadro em data URL, vindo do cache de quadros ou extraído agora."""
        path = self.root / "frames" / f"{media_sha256}_{_ms(t)}_{FRAME_WIDTH}.jpg"
        if not path.is_file() or path.stat().st_size == 0:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.tmp.jpg")
            self.extract(media_path, t, tmp)
            if not tmp.is_file() or tmp.stat().st_size == 0:
                tmp.unlink(missing_ok=True)
                raise RuntimeError("quadro vazio")
            os.replace(tmp, path)
        raw = path.read_bytes()
        if len(raw) > MAX_FRAME_BYTES:
            raise RuntimeError("quadro acima de 200 KB")
        return "data:image/jpeg;base64," + base64.b64encode(raw).decode()

    def _calls_path(self, cand):
        return self.root / "calls" / f"{cand}.json"

    # ---- uma fase ---------------------------------------------------------------------------------
    def _phase(self, phase, samples, c):
        """Devolve {"proposal", "error", "cached", "http"}. No máximo uma solicitação HTTP por (candidato, fase)."""
        key = decision_key(c["media_sha256"], c["window"], c["request"], c["dna"], PROMPT_VERSION, c["model"], phase)
        with self._lock:
            flight = self._flights.get(key)
            owner = flight is None
            if owner:
                flight = self._flights[key] = _Flight()
        if not owner:
            flight.done.wait()
            return {**flight.result, "http": False, "shared": True}
        try:
            flight.result = self._phase_owner(key, phase, samples, c)
        except BaseException:
            flight.result = {"proposal": None, "error": _error("client_failure", "local", "falha interna do cliente"), "cached": False, "http": False}
            raise
        finally:
            with self._lock:
                self._flights.pop(key, None)
            flight.done.set()
        return flight.result

    def _phase_owner(self, key, phase, samples, c):
        fail = lambda e: {"proposal": None, "error": e, "cached": False, "http": False}
        cache = self.root / "decisions" / f"{key}.json"
        hit = self._read(cache)
        if hit and hit.get("key") == key and isinstance(hit.get("proposal"), dict):
            return {"proposal": hit["proposal"], "error": None, "cached": True, "http": False}
        if self.halted:  # sem autorização, chave, cota ou orçamento: não gasta mais nenhuma chamada nesta execução
            return fail(dict(self.halted))
        if len(samples) > MAX_FRAMES or sum(s["zone"] == tv.INSIDE for s in samples) < tv.MIN_INSIDE:
            return fail(_error("invalid_samples", "local", "amostras fora do limite"))
        try:
            frames = [{"t": s["t"], "zone": s["zone"], "data": self.frame(c["media_path"], c["media_sha256"], s["t"])} for s in samples]
        except Exception as e:  # noqa: BLE001 — sem quadros não há chamada nem consumo
            return fail(_error("frame_extraction", "local", type(e).__name__))
        cand = _sha([c["production_id"], c["scene_idx"], c["media_sha256"]])[:32]
        with self._lock:  # tentativa registrada ANTES da chamada: falha também consome (igual ao servidor)
            used = self._read(self._calls_path(cand)) or {}
            done = [p for p in PHASES if used.get(p)]
            if len(done) >= MAX_CALLS or phase in done or (phase == "border_probe" and "main" not in done):
                return fail(_error("candidate_limit", "budget", "limite de chamadas do candidato"))
            self._write(self._calls_path(cand), {**used, phase: 1})
        payload = {"action": "verify_scene_media", "job_id": c["job_id"], "production_id": c["production_id"],
                   "scene_idx": c["scene_idx"], "candidate_id": c["media_sha256"], "phase": phase,
                   "window_s": [c["window"][0], c["window"][1]], "duration_s": c["duration_s"],
                   "prompt_version": PROMPT_VERSION, "model": c["model"], "request": c["request"], "dna": c["dna"], "frames": frames}
        ok, err = self._send(payload)
        with self._lock:
            if err and err.get("code") in UPSTREAM_CODES:
                self._upstream_fails += 1
                if self._upstream_fails >= BREAKER_AFTER and not self.halted:
                    self.halted = _error("circuit_open_local", "upstream", "Gemini indisponível: verificação suspensa nesta execução")
            elif not err:
                self._upstream_fails = 0
                self.stats["tokens_in"] += ok["usage"]["input_tokens"]
                self.stats["tokens_out"] += ok["usage"]["output_tokens"]
        if err and err.get("code") in HALT_CODES:
            self.halted = {k: err.get(k) for k in ("code", "class", "message")}
        if err:
            return {"proposal": None, "error": err, "cached": False, "http": True}
        self._write(cache, {"key": key, "proposal": ok["proposal"], "model": ok["model"], "prompt_version": ok["prompt_version"],
                            "phase": phase, "usage": ok["usage"]})
        return {"proposal": ok["proposal"], "error": None, "cached": False, "http": True}

    # ---- candidato ----------------------------------------------------------------------------------
    def verify_candidate(self, **kw):
        """Mesma decisão de _verify, com a medição do tempo gasto, das decisões e dos acertos de cache."""
        t0 = time.monotonic()
        out = self._verify(**kw)
        with self._lock:
            st = self.stats
            st["seconds"] += time.monotonic() - t0
            st["candidates"] += 1
            st["cache_hits"] += 1 if out.get("cached") and not out.get("http_calls") else 0
            st["decisions"][out["decision"]] = st["decisions"].get(out["decision"], 0) + 1
        return out

    def _verify(self, *, job_id, production_id, scene_idx, media_path, media_sha256, window, duration_s,
                request, dna=None, model=MODEL):
        """Decisão final: APPROVED, REJECTED ou NEEDS_REVIEW (NEEDS_MORE_ANALYSIS sem orçamento vira revisão)."""
        out = {"decision": "NEEDS_REVIEW", "confidence": "low", "notes": [], "evidence": None, "dimensions": None, "coverage": None,
               "phases": [], "http_calls": 0, "cached": False, "error": None, "model": model, "prompt_version": PROMPT_VERSION,
               "media_sha256": media_sha256, "window_s": None}
        try:
            window = (float(window[0]), float(window[1]))
            duration_s = float(duration_s)
            samples = tv.plan_samples(window, duration_s, inside_n=8, outside_n=4, cap=8)[:MAX_FRAMES]
        except (TypeError, ValueError, IndexError) as e:
            out["notes"].append(f"invalid_window: {e}")
            return out
        out["window_s"] = [window[0], window[1]]
        request = {k: str((request or {}).get(k) or "")[:n] for k, n in (("subject", 300), ("action", 600), ("context", 600))}
        dna = {k: str(v)[:n] for k, n in (("media_rule", 40), ("style", 300)) if (v := (dna or {}).get(k))}
        c = {"job_id": job_id, "production_id": production_id, "scene_idx": int(scene_idx), "media_path": media_path,
             "media_sha256": media_sha256, "window": window, "duration_s": duration_s, "request": request, "dna": dna, "model": model}

        def run(phase, rows):
            r = self._phase(phase, rows, c)
            out["phases"].append(phase)
            out["http_calls"] += 1 if r.get("http") else 0
            out["cached"] = out["cached"] or bool(r.get("cached"))
            if r["error"]:
                out["error"] = r["error"]
                out["notes"].append(f"{phase}: {r['error']['code']}")
                return None
            return tv.verify(r["proposal"], rows, window, duration_s)

        v = run("main", samples)
        if v is None:
            return out
        if v["decision"] == "NEEDS_MORE_ANALYSIS" and v["probe"]:
            probe = v["probe"]
            if len(probe) > MAX_FRAMES:  # duas bordas não cabem numa chamada: sonda só a primeira apontada
                probe = [p for p in probe if p["edge"] == probe[0]["edge"]]
            first = v
            v = run("border_probe", [{"t": p["t"], "zone": p["zone"]} for p in probe])
            if v is None:
                out["notes"] += first["notes"]
                return out
            v["notes"] = first["notes"] + v["notes"]
            if v["decision"] == "APPROVED":  # a sonda cobre só a borda: nunca aprova a janela sozinha
                v["decision"] = "NEEDS_REVIEW"
                v["notes"].append("approved_only_by_border_probe")
        if v["decision"] == "NEEDS_MORE_ANALYSIS":
            v["decision"] = "NEEDS_REVIEW"
            v["notes"].append("more_analysis_not_available: limite de chamadas do candidato")
        out.update(decision=v["decision"], confidence=v["confidence"], notes=out["notes"] + v["notes"], evidence=v["evidence"],
                   dimensions=v["dimensions"], coverage=v["coverage"])
        return out


def summary(result) -> dict:
    """Registro enxuto para o checkpoint e para assets.meta.selection (sem imagens nem dados sensíveis)."""
    keep = ("decision", "confidence", "notes", "evidence", "dimensions", "coverage", "phases", "http_calls", "cached",
            "model", "prompt_version", "media_sha256", "window_s")
    out = {k: result.get(k) for k in keep}
    out["notes"] = [str(n)[:300] for n in (out["notes"] or [])][:20]
    if result.get("error"):
        out["error"] = {k: result["error"].get(k) for k in ("code", "class")}
    return out
