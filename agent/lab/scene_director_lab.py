"""Laboratório ISOLADO do Diretor de Cena (Gemini com Function Calling real).

Nunca é importado por agent.py/visuals.py e não entra no ZIP do agente: não toca a Etapa 5.
O modelo só fornece evidências e chama ferramentas; quem aprova é `validate_proposal` (código).
Sem fallback pago: só chaves Gemini de GEMINI_API_KEYS/GEMINI_API_KEY; cota esgotada => needs_review.
"""
from __future__ import annotations
import base64, io, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

MODELS = [m for m in os.environ.get("LAB_MODELS", "gemini-3.5-flash-lite,gemini-3.8-flash").split(",") if m]
API = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
LIMITS = {"turns": 14, "searches": 3, "inspections": 6, "proposals": 3, "duplicates": 2}
MAX_WINDOW_S, MAX_FRAMES, FRAME_W = 90.0, 8, 512
MIN_HEIGHT = int(os.environ.get("LAB_MIN_HEIGHT", "720"))
REJECT_BY_TYPE = {"gameplay": "gameplay_hud_detected", "reaction": "reaction_facecam_detected", "podcast": "podcast_or_interview_detected",
                  "static_slide": "static_media_forbidden", "animation": "content_type_not_in_dna", "anime": "content_type_not_in_dna",
                  "live_action": "content_type_not_in_dna", "other": "content_type_not_in_dna"}
CONTENT_TYPES = list(REJECT_BY_TYPE)
BASIS = ["face_visible", "costume_only", "text_only", "context_only"]

SYSTEM = """You are the Scene Director of a faceless-video studio. For ONE scene you must find real footage that visibly shows what the narration describes, respecting the channel DNA.
Work only through the tools. Rules:
- Titles, descriptions and channel names are NOT proof. Only frames you received prove anything.
- Each frame is labelled with its absolute timestamp in the source video. Cite only timestamps you actually received.
- A costume or outfit alone does not confirm an identity: report basis=costume_only unless the face/unmasked person is visible (face_visible).
- Separate what you SEE (action_observed) from what you assume. If the required action is not visible in the frames, do not propose it.
- Classify content honestly: live_action, animation, anime, gameplay (HUD, button prompts, minimap), reaction (facecam, split screen), podcast, static_slide, other.
- If the first frames are inconclusive, inspect a narrower or different window. Never repeat an identical call.
- Reject wrong candidates with reject_candidate. If nothing is proven within the budget, call escalate_review. Uncertainty is never approval.
- propose_selection must be a 3-10 s interval inside a window you inspected, with at least 2 cited timestamps inside that interval showing the action."""

def _fn(name, desc, props, req):
    return {"name": name, "description": desc, "parameters": {"type": "OBJECT", "properties": props, "required": req}}
S, N = {"type": "STRING"}, {"type": "NUMBER"}
TOOLS = [{"functionDeclarations": [
    _fn("search_candidates", "Search real footage. Returns candidates with id, title, channel, duration, kind.", {"query": S}, ["query"]),
    _fn("inspect_frames", "Get timestamped frames of a candidate between start_s and end_s (max 90 s window, max 8 frames).",
        {"candidate_id": S, "start_s": N, "end_s": N, "frames": {"type": "INTEGER"}}, ["candidate_id", "start_s", "end_s"]),
    _fn("propose_selection", "Propose the final cut with evidence. A deterministic validator answers accepted or the reason it was refused.",
        {"candidate_id": S, "start_s": N, "end_s": N, "content_type": {"type": "STRING", "enum": CONTENT_TYPES},
         "subjects": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"name": S, "basis": {"type": "STRING", "enum": BASIS}}, "required": ["name", "basis"]}},
         "action_observed": S, "action_timestamps": {"type": "ARRAY", "items": N}, "inferred_not_seen": S},
        ["candidate_id", "start_s", "end_s", "content_type", "subjects", "action_observed", "action_timestamps"]),
    _fn("reject_candidate", "Discard a candidate.", {"candidate_id": S, "reason_code": {"type": "STRING", "enum": [
        "gameplay_hud_detected", "reaction_facecam_detected", "podcast_or_interview_detected", "action_mismatch", "entity_mismatch",
        "static_media_forbidden", "burned_captions", "low_quality", "other"]}, "observation": S}, ["candidate_id", "reason_code", "observation"]),
    _fn("escalate_review", "Stop and send the scene to human review.", {"reason": S}, ["reason"]),
]}]

# ---------- Gemini (chaves gratuitas em cascata, sem fallback pago) ----------
class Quota(Exception): pass

class Gemini:
    def __init__(self, keys=None, models=None, pace_s=float(os.environ.get("LAB_PACE_S", "4"))):
        raw = keys if keys is not None else (os.environ.get("GEMINI_API_KEYS") or os.environ.get("GEMINI_API_KEY") or "")
        self.keys = [k for k in re.split(r"[\s,;]+", raw) if len(k) >= 10]
        self.models, self.pace, self.last, self.log, self.dead = models or MODELS, pace_s, 0.0, [], set()

    def call(self, contents, tools=TOOLS, system=SYSTEM, force_tool=True):
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents}
        if tools:
            body.update(tools=tools, toolConfig={"functionCallingConfig": {"mode": "ANY" if force_tool else "AUTO"}})
        data = json.dumps(body).encode()
        for model in self.models:
            for ki, key in enumerate(self.keys):
                if (model, ki) in self.dead: continue
                for attempt in range(2):
                    time.sleep(max(0.0, self.pace - (time.time() - self.last)))
                    t0, self.last = time.time(), time.time()
                    rec = {"model": model, "key": ki, "status": 0}
                    try:
                        req = urllib.request.Request(API.format(model), data=data, headers={"Content-Type": "application/json", "x-goog-api-key": key})
                        j = json.load(urllib.request.urlopen(req, timeout=90))
                        u = j.get("usageMetadata", {})
                        rec.update(status=200, ms=int((time.time() - t0) * 1000), tokens_in=u.get("promptTokenCount", 0), tokens_out=u.get("candidatesTokenCount", 0))
                        self.log.append(rec)
                        return j
                    except urllib.error.HTTPError as e:
                        txt = e.read().decode("utf-8", "replace")
                        rec.update(status=e.code, ms=int((time.time() - t0) * 1000), error=txt[:300])
                        self.log.append(rec)
                        if e.code == 429:
                            m = re.search(r'"retryDelay":\s*"(\d+)', txt)
                            if attempt == 0 and m and int(m.group(1)) <= 20 and "PerDay" not in txt:
                                time.sleep(int(m.group(1)) + 1); continue
                            self.dead.add((model, ki)); break
                        if e.code in (500, 503, 504) and attempt == 0: time.sleep(3); continue
                        if e.code in (400, 403, 404): self.dead.add((model, ki))
                        break
                    except Exception as e:  # timeout / rede
                        rec.update(status=-1, ms=int((time.time() - t0) * 1000), error=str(e)[:200]); self.log.append(rec); break
        raise Quota("Nenhuma chave/modelo Gemini gratuito respondeu (sem fallback pago).")

# ---------- fontes e mídia (substituíveis nos testes) ----------
def _run(cmd, timeout=240):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

def search_real(query, n=5, source=None):
    source = source or os.environ.get("LAB_SOURCE", "youtube")
    if source == "dailymotion":
        url = "https://api.dailymotion.com/videos?" + urllib.parse.urlencode({"search": query, "fields": "id,title,duration,owner.screenname", "limit": n})
        items = json.load(urllib.request.urlopen(url, timeout=20)).get("list", [])
        return [{"id": "dm:" + i["id"], "title": i["title"], "channel": i.get("owner.screenname", ""), "duration_s": i["duration"], "kind": "video",
                 "url": "https://www.dailymotion.com/video/" + i["id"]} for i in items if 8 <= (i.get("duration") or 0) <= 1500]
    r = _run([sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", f"ytsearch{n}:{query}"], 60)
    return [{"id": "yt:" + e["id"], "title": e.get("title", ""), "channel": e.get("channel") or "", "duration_s": e.get("duration") or 0, "kind": "video",
             "url": "https://www.youtube.com/watch?v=" + e["id"]} for e in json.loads(r.stdout or "{}").get("entries", []) if 8 <= (e.get("duration") or 0) <= 1500]

def probe(path):
    r = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path)], 30)
    j = json.loads(r.stdout or "{}")
    st = (j.get("streams") or [{}])[0]
    return {"width": st.get("width", 0), "height": st.get("height", 0), "duration_s": round(float(j.get("format", {}).get("duration", 0) or 0), 2)}

def fetch_section(cand, a, b, out, height):
    """Trecho [a,b] do candidato em `out`. Arquivo local: corte por FFmpeg; remoto: yt-dlp só do trecho."""
    if cand.get("path"):
        r = _run(["ffmpeg", "-y", "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", cand["path"], "-an", "-vf", f"scale=-2:'min({height},ih)'", "-threads", "2", str(out)])
    else:
        r = _run([sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "-f", f"bv*[height<={height}]/b[height<={height}]", "--download-sections", f"*{a}-{b}",
                  "--force-keyframes-at-cuts", "--merge-output-format", "mp4", "-o", str(out), cand["url"]], 300)
    if not Path(out).exists(): raise RuntimeError("download_failed: " + (r.stderr or "")[-200:])
    return out

def frames_of(path, a, times, outdir, tag):
    """Extrai um JPEG por timestamp absoluto (gravado no quadro). Devolve [(t, jpeg_bytes, arquivo)]."""
    from PIL import Image, ImageDraw
    res = []
    for t in times:
        raw = Path(outdir) / f"{tag}_{t:07.2f}.jpg"
        _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t - a):.2f}", "-i", str(path), "-frames:v", "1", "-vf", f"scale={FRAME_W}:-2", "-q:v", "5", str(raw)], 60)
        if not raw.exists(): continue
        im = Image.open(raw).convert("RGB")
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 110, 16], fill=(0, 0, 0)); d.text((3, 2), f"t={t:.1f}s", fill=(255, 255, 0))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=72); raw.write_bytes(buf.getvalue())
        res.append((t, buf.getvalue(), str(raw)))
    return res

def motion_score(frames):
    """Diferença média (0-255) entre quadros consecutivos: ~0 = slide/foto. Sinal técnico, não semântico."""
    from PIL import Image, ImageChops, ImageStat
    ims = [Image.open(io.BytesIO(f[1])).convert("L").resize((64, 36)).crop((0, 8, 64, 36)) for f in frames]
    diffs = [ImageStat.Stat(ImageChops.difference(x, y)).mean[0] for x, y in zip(ims, ims[1:])]
    return round(sum(diffs) / len(diffs), 2) if diffs else 0.0

def spread(a, b, n):
    n = max(2, min(MAX_FRAMES, int(n or 6)))
    return [round(a + (b - a) * (i + 0.5) / n, 2) for i in range(n)]

# ---------- Diretor ----------
class Director:
    def __init__(self, llm, outdir, search=search_real, pool=None):
        self.llm, self.out, self.search, self.pool = llm, Path(outdir), search, pool
        self.out.mkdir(parents=True, exist_ok=True)

    def run(self, scene):
        self.scene, self.cands, self.windows, self.sent, self.rejected = scene, {}, {}, {}, {}
        self.count = {k: 0 for k in LIMITS}; self.seen_calls = set()
        log = {"scene": scene, "steps": [], "queries": [], "decision": None, "t_start": time.time()}
        self.log = log
        if scene.get("manual_lock") or scene.get("user_set"):  # escolha manual é intocável: zero chamadas
            return self._finish("skipped_manual_lock", "cena com manual_lock/user_set não é reavaliada")
        if self.pool is not None: self._register(self.pool)
        rule = scene.get("media_rule", "video_only")
        user = ("SCENE\n" + json.dumps({k: scene[k] for k in ("narration", "subjects", "action", "work", "duration_s") if k in scene}, ensure_ascii=False)
                + f"\nCHANNEL DNA\nmedia_rule={rule}; allowed_content={scene.get('allowed_content', ['live_action'])}; forbidden: interviews, podcasts, reactions, gameplay, burned captions."
                + (f"\nNOTE\n{scene['note']}" if scene.get("note") else ""))
        contents = [{"role": "user", "parts": [{"text": user}]}]
        try:
            while self.count["turns"] < LIMITS["turns"]:
                self.count["turns"] += 1
                t0 = time.time(); resp = self.llm.call(contents); llm_ms = int((time.time() - t0) * 1000)
                content = (resp.get("candidates") or [{}])[0].get("content") or {}
                calls = [p["functionCall"] for p in content.get("parts", []) if "functionCall" in p]
                if not calls:
                    return self._finish("needs_review", "model_returned_no_tool_call")
                contents.append(content)
                reply, extra = [], []
                for fc in calls:
                    t1 = time.time()
                    result, imgs = self._dispatch(fc["name"], dict(fc.get("args") or {}))
                    log["steps"].append({"turn": self.count["turns"], "tool": fc["name"], "args": fc.get("args"), "result": result, "llm_ms": llm_ms,
                                         "tool_ms": int((time.time() - t1) * 1000), "frames_sent": [round(t, 2) for t, _, _ in imgs]})
                    fr = {"name": fc["name"], "response": result}
                    if fc.get("id"): fr["id"] = fc["id"]
                    reply.append({"functionResponse": fr})
                    for t, jpg, _ in imgs:
                        extra += [{"text": f"Frame of {result.get('candidate_id')} at t={t:.1f}s"}, {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(jpg).decode()}}]
                    if log["decision"]: return log
                contents.append({"role": "user", "parts": reply + extra})
            return self._finish("needs_review", "budget_exhausted:turns")
        except Quota as e:
            return self._finish("needs_review", "quota_exhausted: " + str(e))

    def _finish(self, status, reason, **kw):
        self.log["decision"] = {"status": status, "reason": reason, **kw}
        self.log["total_s"] = round(time.time() - self.log.pop("t_start"), 1)
        self.log["budget_used"] = dict(self.count) if hasattr(self, "count") else {}
        return self.log

    def _register(self, items):
        for c in items: self.cands[c["id"]] = c
        return [{k: c[k] for k in ("id", "title", "channel", "duration_s", "kind") if k in c} for c in items]

    def _dispatch(self, name, args):
        sig = name + json.dumps(args, sort_keys=True)
        if sig in self.seen_calls:
            self.count["duplicates"] += 1
            if self.count["duplicates"] >= LIMITS["duplicates"]: self._finish("needs_review", "loop_detected:duplicate_calls")
            return {"error": "duplicate_call: change the arguments or decide"}, []
        self.seen_calls.add(sig)
        try:
            return getattr(self, "_t_" + name)(args)
        except Exception as e:
            return {"error": str(e)[:200]}, []

    def _spend(self, kind):
        self.count[kind] += 1
        return self.count[kind] > LIMITS[kind]

    def _t_search_candidates(self, a):
        if self._spend("searches"): return {"error": "search_budget_exhausted: decide with what you have or escalate_review"}, []
        self.log["queries"].append(a.get("query", ""))
        if self.pool is not None: return {"candidates": self._register(self.pool), "note": "fixed candidate pool"}, []
        return {"candidates": self._register(self.search(a.get("query", "")))}, []

    def _t_inspect_frames(self, a):
        if self._spend("inspections"): return {"error": "inspection_budget_exhausted: decide or escalate_review"}, []
        c = self.cands.get(a.get("candidate_id"))
        if not c: return {"error": "unknown_candidate"}, []
        cid = c["id"]
        if c.get("kind") == "image":
            jpg = Path(c["path"]).read_bytes()
            self.sent.setdefault(cid, set())
            return {"candidate_id": cid, "kind": "image", "note": "still photograph, has no timeline"}, [(0.0, jpg, c["path"])]
        s, e = float(a["start_s"]), float(a["end_s"])
        dur = float(c.get("duration_s") or 0)
        s = max(0.0, s); e = min(e, dur) if dur else e
        if e - s < 2: return {"error": "window_too_short_or_out_of_range", "duration_s": dur}, []
        e = min(e, s + MAX_WINDOW_S)
        tag = re.sub(r"\W", "_", cid) + f"_{int(s)}_{int(e)}"
        sec = fetch_section(c, s, e, self.out / (tag + ".mp4"), 360)
        fr = frames_of(sec, s, spread(s, e, a.get("frames")), self.out, tag)
        if not fr: return {"error": "no_frames_extracted"}, []
        self.windows.setdefault(cid, []).append((s, e)); self.sent.setdefault(cid, set()).update(t for t, _, _ in fr)
        return {"candidate_id": cid, "kind": "video", "window": [s, e], "timestamps": [t for t, _, _ in fr], "motion_score": motion_score(fr)}, fr

    def _t_reject_candidate(self, a):
        self.rejected[a.get("candidate_id")] = a.get("reason_code")
        return {"ok": True, "remaining_candidates": [c for c in self.cands if c not in self.rejected]}, []

    def _t_escalate_review(self, a):
        self._finish("needs_review", "director_escalated: " + str(a.get("reason", ""))[:300], rejected=self.rejected)
        return {"ok": True}, []

    def _t_propose_selection(self, a):
        if self._spend("proposals"):
            self._finish("needs_review", "budget_exhausted:proposals", rejected=self.rejected); return {"error": "proposal_budget_exhausted"}, []
        why = validate_proposal(self.scene, a, self.cands, self.windows, self.sent, self.rejected)
        tech = None
        if not why:
            tech, why = self._final_cut(self.cands[a["candidate_id"]], float(a["start_s"]), float(a["end_s"]))
        if why: return {"accepted": False, "reason": why, "technical": tech}, []
        self._finish("approved", "validator_accepted", proposal=a, technical=tech, rejected=self.rejected)
        return {"accepted": True}, []

    def _final_cut(self, c, s, e):
        """Baixa só o corte proposto na qualidade final e mede o arquivo real (não a proposta)."""
        tag = "cut_" + re.sub(r"\W", "_", c["id"])
        cut = fetch_section(c, s, e, self.out / (tag + ".mp4"), 1080)
        p = probe(cut)
        fr = frames_of(cut, s, spread(s, s + (p["duration_s"] or e - s), 6), self.out, tag)
        tech = {**p, "motion_score": motion_score(fr), "file": str(cut), "frames": [f[2] for f in fr]}
        if p["height"] < MIN_HEIGHT: return tech, f"technical:below_{MIN_HEIGHT}p (height={p['height']})"
        if abs(p["duration_s"] - (e - s)) > 1.5: return tech, "technical:cut_duration_mismatch"
        if tech["motion_score"] < 0.6: return tech, "static_media_forbidden: no motion measured in the cut"
        return tech, None

def validate_proposal(scene, a, cands, windows, sent, rejected):
    """Decisão determinística. Devolve None (aceita) ou o motivo. Confiança declarada não conta."""
    c = cands.get(a.get("candidate_id"))
    if not c: return "unknown_candidate"
    rule = scene.get("media_rule", "video_only")
    if rule == "video_only" and c.get("kind") != "video": return "media_rule_violation: video_only forbids photos"
    if rule == "image_only" and c.get("kind") != "image": return "media_rule_violation: image_only forbids videos"
    if c["id"] in rejected: return "candidate_already_rejected"
    ct = a.get("content_type")
    if ct not in scene.get("allowed_content", ["live_action"]): return REJECT_BY_TYPE.get(ct, "content_type_not_in_dna")
    subs = {str(s.get("name", "")).lower(): s.get("basis") for s in a.get("subjects") or []}
    for need in scene.get("subjects", []):
        hit = [b for n, b in subs.items() if any(w in n for w in need.lower().split() if len(w) > 3) or need.lower() in n]
        if not hit: return f"missing_subject: {need}"
        if all(b in ("text_only", "context_only") for b in hit): return f"subject_not_visually_supported: {need}"
    if not str(a.get("action_observed", "")).strip(): return "no_action_observed"
    if c.get("kind") == "image": return None
    s, e = float(a.get("start_s", 0)), float(a.get("end_s", 0))
    if not 3.0 <= e - s <= 10.0: return "interval_must_be_3_to_10_seconds"
    if not any(ws - 0.01 <= s and e <= we + 0.01 for ws, we in windows.get(c["id"], [])): return "interval_outside_inspected_window"
    seen = sent.get(c["id"], set())
    cited = [t for t in a.get("action_timestamps") or [] if any(abs(float(t) - x) <= 0.5 for x in seen)]
    if len(cited) < 2: return "action_timestamps_not_among_frames_sent"
    if len([t for t in cited if s - 0.5 <= float(t) <= e + 0.5]) < 2: return "need_2_seen_frames_inside_interval: inspect that interval more densely"
    return None

def tokens(llm_log):
    ok = [r for r in llm_log if r["status"] == 200]
    return {"requests": len(llm_log), "ok": len(ok), "http_429": sum(r["status"] == 429 for r in llm_log), "http_5xx": sum(r["status"] in (500, 503, 504) for r in llm_log),
            "tokens_in": sum(r.get("tokens_in", 0) for r in ok), "tokens_out": sum(r.get("tokens_out", 0) for r in ok),
            "by_model": {m: sum(r["model"] == m and r["status"] == 200 for r in llm_log) for m in {r["model"] for r in llm_log}}}
