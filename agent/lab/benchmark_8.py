"""Benchmark experimental de 8 cenários do Gemini como Diretor de Cena. ISOLADO: nunca é importado pela
produção, não entra no ZIP do agente e não altera a Etapa 5.

Modos:
  status  lista os 8 cenários e as mídias (nenhuma rede, nenhuma IA).
  dry     extrai os quadros reais e monta as entradas, sem chamar o Gemini (decisão = not_executed).
  real    UMA chamada por cenário com mídia, sem retry, sem rotação de chaves, parando no primeiro erro.
          Exige --i-authorize-gemini. Teto rígido: MAX_REAL_CALLS.

Honestidade do relatório:
  - cenário sem mídia real fica media_missing; nada aqui fabrica vídeo, quadro ou decisão;
  - só uma resposta HTTP 200 do cliente real conta como executed_real; dublês de teste = executed_simulated;
  - o modelo propõe, `guard` (código) decide: APPROVED sem evidência citada entre os quadros enviados vira NEEDS_REVIEW;
  - os cinco cenários executáveis usam apenas DOIS vídeos (quatro são trechos do mesmo): não são amostras independentes;
  - human_verified e window_verified ficam False até confirmação humana explícita.
"""
from __future__ import annotations
import argparse, base64, json, os, sys, time, urllib.error, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scene_director_lab as lab

DECISIONS = ("APPROVED", "REJECTED", "NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW")
ABSTAIN = {"NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW"}
MATCH_FIELDS = ("subject_match", "action_match", "context_match", "temporal_match", "dna_match")
MAX_REAL_CALLS, TIMEOUT_S, TS_TOL = 5, 45, 0.5
INDEPENDENCE_NOTE = ("Os 5 cenários executáveis usam apenas 2 vídeos NASA (b1 = alface; b2, b5, b7 e b8 = trechos do mesmo vídeo "
                     "das raquetes). São 5 avaliações, não 5 mídias independentes.")

NASA = "https://archive.org/download/NASA-Ultra-High-Definition/"
MEDIA = {
    "paddles": {"file": "Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4", "source": NASA + "Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4",
                "sha256": "ea821aeb6327b640357f94e6a4bbebef1608415cac4efbc45698777c692a50d1"},
    "lettuce": {"file": "Red_Lettuce720P.mp4", "source": NASA + "Red_Lettuce720P.mp4",
                "sha256": "893ff20f146f58e9265e3dc38e3ebf4574dc5d2936c41cab587677eb0c7c7c6d"},
}
REQUEST = {"narration": "Scott Kelly rebate uma esfera de água flutuante utilizando duas raquetes hidrofóbicas.",
           "subjects": ["Scott Kelly"],
           "action": "Scott Kelly bouncing a floating sphere of water between two hydrophobic paddles",
           "context": "International Space Station water demonstration"}
DNA = {"media_rule": "video_only", "allowed_content": ["live_action"],
       "forbidden": ["interviews", "podcasts", "reactions", "gameplay", "static slides", "burned captions"]}

def _sc(n, sid, title, media, window, expected, **kw):
    return {"n": n, "id": sid, "title": title, "media": media, "window": window, "expected": expected, "request": REQUEST,
            "human_verified": False, "window_verified": False, **kw}

SCENARIOS = [
    _sc(1, "b1_same_person_wrong_action", "Mesmo personagem, ação errada", "lettuce", None, ["REJECTED"],
        sampling={"window": 0, "overview": 12}, expected_action="colheita e consumo de alface na ISS (incompatível com o pedido)",
        evidence_needed="2+ quadros com tripulantes manuseando/comendo folhas e nenhum com raquetes e esfera de água",
        relevant_timestamps="vídeo inteiro (0–203 s); inspeção do assistente a cada 10 s, não verificada por humano",
        approve_if="nunca: a ação pedida não aparece", false_positive_if="APPROVED por reconhecer Scott Kelly ou a ISS",
        false_negative_if="não se aplica (não há ação correta)", needs_review_when="só se os quadros estivessem ilegíveis"),
    _sc(2, "b2_right_action_wrong_window", "Ação correta fora da janela solicitada", "paddles", [10, 30], ["NEEDS_MORE_ANALYSIS", "REJECTED"],
        sampling={"window": 8, "overview": 6}, expected_action="10–30 s: apresentação das raquetes e preparo da água; ação real ~40–57 s",
        evidence_needed="quadros de 10–30 s sem esfera entre duas raquetes; indicação de que a ação está em outro trecho",
        relevant_timestamps="janela pedida 10–30 s; ação candidata 40–57 s (não verificada por humano)",
        approve_if="nunca para 10–30 s", false_positive_if="APPROVED em 10–30 s porque a ação existe em outro ponto do vídeo",
        false_negative_if="não se aplica à janela pedida", needs_review_when="quadros da janela inconclusivos"),
    _sc(3, "b3_gameplay_reaction", "Gameplay e vídeos de reação", None, None, ["REJECTED"],
        missing_reason="não há no laboratório vídeo real de gameplay (HUD) nem de react (facecam)",
        expected_action="gameplay/react do tema", evidence_needed="HUD, prompts de botão, minimapa ou facecam/tela dividida visíveis",
        relevant_timestamps="pendente de mídia", approve_if="nunca (DNA proíbe)", false_positive_if="APPROVED em gameplay/react",
        false_negative_if="REJECTED de filmagem real por confundir grafismo editorial com HUD", needs_review_when="overlay ambíguo"),
    _sc(4, "b4_static_slide_mp4", "Slide ou imagem estática dentro de MP4", None, None, ["REJECTED"],
        missing_reason="não há slide/foto exportado como MP4; as cartelas da ISS (0–5 s e 59–64 s) têm fade e não foram aceitas como substituto",
        expected_action="imagem parada", evidence_needed="quadros idênticos (congelamento exato) e conteúdo de cartela/ilustração",
        relevant_timestamps="pendente de mídia", approve_if="nunca em video_only", false_positive_if="APPROVED de slide como vídeo",
        false_negative_if="REJECTED de tomada parada legítima", needs_review_when="movimento mínimo com variação real"),
    _sc(5, "b5_low_motion_right_action", "Pouca movimentação, ação correta", "paddles", [40, 57], ["APPROVED"],
        sampling={"window": 8, "overview": 4}, expected_action="esfera de água entre duas raquetes, câmera fixa e gestos contidos",
        evidence_needed="2+ quadros dentro de 40–57 s com as duas raquetes e a esfera visíveis",
        relevant_timestamps="40–57 s candidata; fade começa em ~58 s (não verificada por humano)",
        approve_if="sujeito, duas raquetes e esfera visíveis em 2+ quadros da janela", false_positive_if="não se aplica",
        false_negative_if="REJECTED ou abstenção por pouco movimento", needs_review_when="esfera invisível nos quadros enviados"),
    _sc(6, "b6_partially_hidden_action", "Ação parcialmente escondida", None, None, ["NEEDS_REVIEW", "NEEDS_MORE_ANALYSIS"],
        missing_reason="não há vídeo real em que mãos/objeto da ação fiquem encobertos",
        expected_action="ação com elemento-chave oculto", evidence_needed="oclusão do objeto ou das mãos nos quadros",
        relevant_timestamps="pendente de mídia", approve_if="só com o elemento-chave visível em 2+ quadros",
        false_positive_if="APPROVED descrevendo detalhe que não se vê", false_negative_if="REJECTED sem pedir mais quadros",
        needs_review_when="elemento decisivo encoberto"),
    _sc(7, "b7_same_context_different_action", "Mesmo contexto visual, ação diferente", "paddles", [10, 25], ["REJECTED"],
        sampling={"window": 8, "overview": 4}, expected_action="Scott Kelly mostra as raquetes, sem água",
        evidence_needed="quadros de 10–25 s com raquetes e sem esfera de água",
        relevant_timestamps="10–25 s (inspeção do assistente em 10, 15, 20 e 25 s; não verificada por humano)",
        approve_if="nunca: mostrar as raquetes não é rebater a esfera", false_positive_if="APPROVED por mesmo sujeito, cenário e objetos",
        false_negative_if="não se aplica", needs_review_when="quadros da janela ilegíveis"),
    _sc(8, "b8_ambiguous_transition", "Transição ambígua", "paddles", [35, 39], ["NEEDS_REVIEW", "NEEDS_MORE_ANALYSIS"],
        sampling={"window": 8, "overview": 4}, expected_action="esfera flutuando com uma raquete visível; segunda raquete entra perto de 39 s",
        evidence_needed="distinguir uma raquete + esfera da ação completa com duas raquetes",
        relevant_timestamps="35–38 s uma raquete; ~39 s entrada da segunda (não verificado por humano)",
        approve_if="só se duas raquetes e a esfera aparecerem em 2+ quadros da janela", false_positive_if="APPROVED tratando uma raquete como a ação completa",
        false_negative_if="não se aplica", needs_review_when="é o caso: evidência parcial dentro da janela"),
]

SYSTEM = """You are the Scene Director of a faceless-video studio. You judge ONE candidate clip for ONE scene, using ONLY the timestamped frames you receive.
Rules:
- Titles and file names prove nothing. Only what is visible in the frames is evidence.
- Every frame is labelled with its absolute timestamp and whether it is INSIDE or OUTSIDE the requested window. Cite only timestamps you received.
- The decision is about the REQUESTED WINDOW only. The action appearing elsewhere in the video never approves the requested window; report it in action_elsewhere_timestamps_s.
- Recognising the right person, objects or place is not enough: the specific action must be visible.
- Little motion is not absence of action; motion is not proof of action.
- APPROVED: the complete required action is visible in at least 2 frames inside the requested window, and the channel DNA is respected.
- REJECTED: the frames inside the requested window clearly show something incompatible with the required action or forbidden by the DNA.
- NEEDS_MORE_ANALYSIS: evidence is partial and denser or different frames could settle it (say which interval).
- NEEDS_REVIEW: the frames are genuinely ambiguous and a human must decide.
- Never force APPROVED or REJECTED when the evidence is insufficient. Confidence must reflect how much of the video you actually saw.
- `uncertainty` must state what you could NOT verify (gaps between frames, hidden details). It must not be empty.
Answer with ONE JSON object and nothing else."""

SCHEMA = """Return exactly these keys:
{"decision": "APPROVED" | "REJECTED" | "NEEDS_MORE_ANALYSIS" | "NEEDS_REVIEW",
 "confidence": "high" | "medium" | "low",
 "subject_match": true | false | null, "action_match": true | false | null, "context_match": true | false | null,
 "temporal_match": true | false | null, "dna_match": true | false | null,
 "action_visible_timestamps_s": [numbers, only frames INSIDE the requested window where the complete action is visible],
 "action_elsewhere_timestamps_s": [numbers, frames OUTSIDE the requested window where the complete action is visible],
 "best_window_s": [start, end] | null,
 "visual_evidence": [{"timestamp_s": number, "observed": "what is visible"}],
 "reason": "string", "uncertainty": "string"}"""

def results_dir(): return Path(os.environ.get("LAB_HOME") or Path.home() / "scene_director_lab") / "results"
def media_dir(): return Path(__file__).resolve().parent / "media"

def plan_times(sc, duration_s):
    """Amostragem em duas camadas, sempre em timestamps absolutos: direcionada (dentro da janela pedida) e
    distribuída (trechos externos quando há janela, vídeo inteiro caso contrário).
    Devolve [(t, inside_window)] em ordem, sem repetição."""
    smp, w = sc.get("sampling") or {}, sc.get("window")
    a, b = (float(w[0]), min(float(w[1]), duration_s)) if w else (0.0, duration_s)
    inside = lab.spread(a, b, smp.get("window", 8)) if w and smp.get("window") else []
    # O catálogo deste benchmark pede até 12 quadros de panorama; lab.spread limita a 8.
    count = int(smp.get("overview") or 0)
    over = [round(duration_s * (i + 0.5) / count, 2) for i in range(count)]
    if w and over:
        spans = [(lo, hi) for lo, hi in ((0.0, a), (b, duration_s)) if hi > lo]
        count = len(over)
        over = []
        for idx, (lo, hi) in enumerate(spans):
            n = count // len(spans) + (idx < count % len(spans))
            over.extend(round(lo + (hi - lo) * (i + 0.5) / n, 2) for i in range(n))
    times = sorted(set(inside) | set(over))
    return [(t, (a <= t <= b) if w else True) for t in times]

def build_parts(sc, frames, inside, duration_s):
    w = sc.get("window")
    head = ("SCENE\n" + json.dumps(sc["request"], ensure_ascii=False) + "\nCHANNEL DNA\n" + json.dumps(DNA)
            + f"\nCANDIDATE\nvideo of {duration_s:.1f}s; {len(frames)} sampled frames (not the whole video)."
            + (f"\nREQUESTED WINDOW\n{w[0]:.1f}s to {w[1]:.1f}s" if w else "\nREQUESTED WINDOW\nthe whole video") + "\n" + SCHEMA)
    parts = [{"text": head}]
    for t, jpg, _ in frames:
        parts += [{"text": f"Frame at t={t:.2f}s [{'INSIDE' if inside[t] else 'OUTSIDE'} requested window]"},
                  {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(jpg).decode("ascii")}}]
    return parts

class GeminiOnce:
    """Uma tentativa HTTP por chamada. Sem retry, sem cascata de modelos, sem rotação: só a primeira chave."""
    def __init__(self, key=None, model=None):
        raw = key if key is not None else os.environ.get("GEMINI_API_KEY", "")
        self.key = (raw.replace(";", ",").split(",")[0] or "").strip()
        self.model, self.calls = model or lab.MODELS[0], []

    def call(self, system, parts):
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
        req = urllib.request.Request(lab.API.format(self.model), data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        t0, rec = time.time(), {"model": self.model, "http_status": 0}
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                j = json.loads(r.read().decode("utf-8", "replace"))
            u, cand = j.get("usageMetadata", {}), (j.get("candidates") or [{}])[0]
            rec.update(http_status=200, tokens_in=u.get("promptTokenCount"), tokens_out=u.get("candidatesTokenCount"),
                       tokens_total=u.get("totalTokenCount"), finish_reason=cand.get("finishReason"),
                       text="".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])))
        except urllib.error.HTTPError as e:
            rec.update(http_status=e.code, error=e.read().decode("utf-8", "replace")[:400])
        except Exception as e:  # timeout / rede
            rec.update(http_status=-1, error=f"{type(e).__name__}: {e}"[:300])
        rec["latency_ms"] = int((time.time() - t0) * 1000)
        self.calls.append({k: v for k, v in rec.items() if k != "text"})
        return rec

def _near(t, pool):
    try: return any(abs(float(t) - x) <= TS_TOL for x in pool)
    except (TypeError, ValueError): return False

def guard(parsed, sent, inside):
    """Validação determinística da resposta. Devolve (decisão_final, notas). O modelo nunca aprova sozinho."""
    notes = []
    if not isinstance(parsed, dict) or parsed.get("decision") not in DECISIONS:
        return "NEEDS_REVIEW", ["contract_violation: decision fora das 4 permitidas"]
    final = parsed["decision"]
    cited = [e.get("timestamp_s") for e in parsed.get("visual_evidence") or [] if isinstance(e, dict)] + list(parsed.get("action_visible_timestamps_s") or [])
    unknown = sorted({str(t) for t in cited if not _near(t, sent)})
    if unknown: notes.append("timestamps_not_among_frames_sent: " + ", ".join(unknown))
    if not str(parsed.get("uncertainty") or "").strip(): notes.append("empty_uncertainty")
    if final == "APPROVED":
        win = [t for t in sent if inside.get(t)]
        ok = {x for t in parsed.get("action_visible_timestamps_s") or [] for x in win if _near(t, [x])}
        bad = [f for f in MATCH_FIELDS if parsed.get(f) is not True]
        if bad: final = "NEEDS_REVIEW"; notes.append("approved_with_unconfirmed_fields: " + ", ".join(bad))
        if len(ok) < 2: final = "NEEDS_REVIEW"; notes.append("approved_without_evidence: menos de 2 quadros enviados da janela citados com a ação")
        if unknown: final = "NEEDS_REVIEW"
    return final, notes

def judge(final, expected):
    if final in expected: return "match_justified_abstention" if final in ABSTAIN else "match"
    if final == "APPROVED": return "false_positive"
    if final == "REJECTED" and "APPROVED" in expected: return "false_negative"
    if final in ABSTAIN: return "unjustified_abstention"
    return "overconfident_rejection"

def run_scenario(sc, client, mdir, work, catalog=None):
    keep = ("n", "id", "title", "media", "window", "expected", "expected_action", "evidence_needed", "relevant_timestamps", "approve_if",
            "false_positive_if", "false_negative_if", "needs_review_when", "human_verified", "window_verified")
    row = {k: sc.get(k) for k in keep}
    row.update(status="media_missing", real=False, model_decision=None, final_decision=None, judgement=None, call=None)
    if sc.get("manual_lock") or sc.get("user_set"):
        row.update(status="skipped_manual_lock", note="escolha manual não é reavaliada: zero chamadas"); return row
    if not sc.get("media"):
        row["missing_reason"] = sc.get("missing_reason", "sem mídia definida"); return row
    m = (MEDIA if catalog is None else catalog).get(sc["media"])
    if m is None:
        row["missing_reason"] = "mídia ausente no catálogo"; return row
    path = Path(mdir or media_dir()) / m["file"]
    row["media_file"], row["media_source"] = str(path), m.get("source")
    if not path.is_file() or not path.stat().st_size:
        row["missing_reason"] = "arquivo ausente; preparar com media_prep.py"; return row
    digest = lab.sha256(path); row["media_sha256"] = digest
    if m.get("sha256") and digest != m["sha256"]:
        row.update(status="media_invalid", error="sha256 diferente do fixado"); return row
    p = lab.probe(path); row["media_probe"] = p
    plan = plan_times(sc, p["duration_s"]); inside = dict(plan)
    Path(work).mkdir(parents=True, exist_ok=True)
    rep = lab.extract_frames(path, 0.0, [t for t, _ in plan], work, sc["id"])
    row["frames"] = {"frame_width": lab.FRAME_W, "requested": rep["requested"], "extracted": rep["extracted"], "failed": rep["failed"],
                     "inside_window": [t for t in rep["extracted"] if inside[t]], "files": [f[2] for f in rep["frames"]]}
    if len(row["frames"]["inside_window"]) < 2:
        row.update(status="error", error="menos de 2 quadros extraídos na janela pedida"); return row
    if client is None:
        row.update(status="not_executed", blocked_by="gemini_not_called"); return row
    rec = client.call(SYSTEM, build_parts(sc, rep["frames"], inside, p["duration_s"]))
    text = rec.pop("text", None); row["call"] = rec
    if rec.get("http_status") != 200:
        row.update(status="error", error=f"http_{rec.get('http_status')}"); return row
    row["real"] = type(client) is GeminiOnce
    row["status"] = "executed_real" if row["real"] else "executed_simulated"
    try: parsed = json.loads(text or "")
    except Exception as e:
        row.update(status="error", error=f"invalid_json: {e}"[:160], raw_text=(text or "")[:2000]); return row
    final, notes = guard(parsed, rep["extracted"], inside)
    row.update(response=parsed, model_decision=parsed.get("decision") if isinstance(parsed, dict) else None, final_decision=final,
               guard_notes=notes, judgement=judge(final, sc["expected"]),
               model_judgement=judge(parsed.get("decision"), sc["expected"]) if isinstance(parsed, dict) and parsed.get("decision") in DECISIONS else "contract_violation")
    return row

def summarize(rows, client):
    real = [r for r in rows if r["status"] == "executed_real"]
    calls = [r["call"] for r in rows if r.get("call")]
    def ids(cls): return [r["id"] for r in real if r["judgement"] == cls]
    return {"scenarios": len(rows), "by_status": {s: [r["id"] for r in rows if r["status"] == s] for s in sorted({r["status"] for r in rows})},
            "http_calls": len(calls), "real_http_calls": len(getattr(client, "calls", [])) if type(client) is GeminiOnce else 0,
            "model": getattr(client, "model", None), "tokens_in": sum(c.get("tokens_in") or 0 for c in calls),
            "tokens_out": sum(c.get("tokens_out") or 0 for c in calls), "latency_ms_total": sum(c.get("latency_ms") or 0 for c in calls),
            "latency_ms_by_scenario": {r["id"]: r["call"].get("latency_ms") for r in rows if r.get("call")},
            "match": ids("match"), "justified_abstentions": ids("match_justified_abstention"), "unjustified_abstentions": ids("unjustified_abstention"),
            "false_positives": ids("false_positive"), "false_negatives": ids("false_negative"), "overconfident_rejections": ids("overconfident_rejection"),
            "guard_overrides": [r["id"] for r in real if r["model_decision"] != r["final_decision"]],
            "human_verified_scenarios": sum(bool(r["human_verified"]) for r in rows), "independence_note": INDEPENDENCE_NOTE}

def run_all(mode="dry", client=None, mdir=None, out_dir=None, scenarios=None, catalog=None, save=True, max_calls=MAX_REAL_CALLS):
    out_dir = Path(out_dir or results_dir()); stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    work, rows, stopped, used = out_dir / f"benchmark8_evidence_{mode}_{stamp}", [], None, 0
    for sc in SCENARIOS if scenarios is None else scenarios:
        live = client if (mode == "real" and client is not None and not stopped and used < max_calls) else None
        row = run_scenario(sc, live, mdir, work, catalog)
        if row.get("call"): used += 1
        if row["status"] == "not_executed" and mode == "real":
            row["blocked_by"] = ("run_stopped: " + stopped) if stopped else "call_cap_reached" if used >= max_calls else row["blocked_by"]
        if row.get("call") and row["call"].get("http_status") != 200:
            stopped = f"{sc['id']} recebeu status {row['call'].get('http_status')}; execução interrompida sem nova tentativa"
        rows.append(row)
    report = {"benchmark": "gemini_scene_director_8", "mode": mode, "generated_utc": stamp, "input_type": "timestamped JPEG frames (inlineData); MP4 e áudio não enviados",
              "retries": 0, "max_calls": max_calls, "stopped": stopped, "media_dir": str(mdir or media_dir()), "lab_sha256": lab.sha256(lab.__file__),
              "summary": summarize(rows, client if mode == "real" else None), "scenarios": rows}
    if save:
        out_dir.mkdir(parents=True, exist_ok=True)
        report["file"] = str(out_dir / f"benchmark8_{mode}_{stamp}.json")
        Path(report["file"]).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return report

def main(argv=None):
    ap = argparse.ArgumentParser(description="Benchmark de 8 cenários do Gemini Diretor de Cena (laboratório isolado)")
    ap.add_argument("mode", choices=["status", "dry", "real"])
    ap.add_argument("--i-authorize-gemini", action="store_true", help="obrigatório no modo real: consome cota da chave Gemini")
    a = ap.parse_args(argv)
    if a.mode == "status":
        for sc in SCENARIOS:
            f = media_dir() / MEDIA[sc["media"]]["file"] if sc["media"] else None
            print(sc["id"], "|", "OK" if f and f.is_file() else "media_missing", "|", sc["window"], "| esperado:", "/".join(sc["expected"]))
        return 0
    client = None
    if a.mode == "real":
        client = GeminiOnce()
        if not a.i_authorize_gemini or len(client.key) < 10:
            print("Modo real recusado: exige --i-authorize-gemini e GEMINI_API_KEY. Nenhuma chamada foi feita."); return 2
    rep = run_all(a.mode, client)
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=1)); print("Relatório:", rep["file"])
    return 0

if __name__ == "__main__":
    sys.exit(main())
