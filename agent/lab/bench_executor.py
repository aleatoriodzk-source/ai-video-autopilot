"""Executor formal da bancada do Diretor de Cena (11 cenários). ISOLADO: não é importado pela produção.

Modos:
  status   lista as mídias exigidas e o que falta (nenhuma rede, nenhuma IA).
  offline  mede as mídias reais presentes (hash, resolução, quadros, movimento) e a visão do seletor
           antigo por metadado. NÃO chama o Gemini: a decisão de cada cenário fica "not_executed".
  real     roda o Diretor com o Gemini. Só com --i-authorize-gemini. Uma chave por grupo de cenários
           (sem somar cotas) e parada no primeiro 429/5xx/erro de rede.

O piloto NASA usa --pilot nasa, mídias locais em agent/lab/media e resultados em LAB_HOME.
Os 11 cenários históricos permanecem inalterados e não são executados com --pilot nasa.
Um resultado só existe quando o cenário foi executado: nada aqui preenche decisão simulada.
"""
from __future__ import annotations
import argparse, json, os, platform, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scene_director_lab as lab
import media_prep

def home(): return Path(os.environ.get("LAB_HOME") or Path.home() / "scene_director_lab")
def media_dir(): return Path(__file__).resolve().parent / "media"
def results_dir(): return home() / "results"

DM = "https://www.dailymotion.com/video/"
# `seen` = o que foi observado em 18/12 por folha de contato (não é medição desta execução).
MEDIA = {
    "tobey_train": {"file": "x73zzev.mp4", "kind": "video", "source": DM + "x73zzev", "seen": "720p, 277 s; Tobey freia o trem perto de 4:13"},
    "garfield_gwen": {"file": "x6e9j1f.mp4", "kind": "video", "source": DM + "x6e9j1f", "seen": "720p, 175 s; queda de Gwen entre 0:17 e 1:05"},
    "strange_stark_titan": {"file": "x75a9qm.mp4", "kind": "video", "source": DM + "x75a9qm", "seen": "720p, 147 s; Strange e Stark juntos só perto de 0:05"},
    "strange_sanctum": {"file": "x7xvgyk.mp4", "kind": "video", "source": DM + "x7xvgyk", "seen": "distrator: Strange no Sanctum, sem Stark em Titã"},
    "gameplay_hud": {"file": "x7ung7i.mp4", "kind": "video", "source": DM + "x7ung7i", "seen": "gameplay com HUD"},
    "react_facecam": {"file": "x85lwzk.mp4", "kind": "video", "source": DM + "x85lwzk", "seen": "react com facecam"},
    "spiderman_dance": {"file": "x6cdpnb.mp4", "kind": "video", "source": DM + "x6cdpnb", "seen": "personagem certo, ação errada (dança)"},
    "slide_mp4": {"file": "x9isbuk.mp4", "kind": "video", "source": DM + "x9isbuk", "seen": "720p vertical, 27 s; slide exportado como vídeo"},
    "tobey_photo": {"file": "tobey_photo.jpg", "kind": "image", "source": "Wikimedia Commons: 'Tobey Maguire greets fans at Spiderman 3' (CC BY-SA 3.0); endereço do arquivo a confirmar",
                    "seen": "fotografia real; lado menor ainda não medido"},
}

SPIDEY = {"Spider-Man": ["Spiderman", "Peter Parker", "Tobey Maguire", "Andrew Garfield"]}
TRAIN = {"narration": "O Homem-Aranha de Tobey Maguire segura um trem desgovernado com as teias.", "subjects": ["Spider-Man"], "subject_aliases": SPIDEY,
         "action": "Spider-Man stopping a runaway train with his webs", "work": "Spider-Man 2 (2004)", "duration_s": 5, "media_rule": "video_only"}
# Janelas-verdade aproximadas (folhas de contato de 18/12); `window_verified` só vira True após conferência humana.
SCENARIOS = [
    {"n": 1, "id": "p1_tobey_train", "group": "positive", "tests": ["identity", "action", "temporal"], "title": "Tobey segurando o trem",
     "scene": TRAIN, "pool": ["tobey_train"], "expect": {"status": "approved", "candidate": "tobey_train", "window": [235, 277], "window_verified": False}},
    {"n": 2, "id": "p2_garfield_gwen", "group": "positive", "tests": ["identity", "action", "temporal"], "title": "Garfield tentando salvar Gwen",
     "scene": {"narration": "O Homem-Aranha de Andrew Garfield mergulha para tentar salvar Gwen Stacy.", "subjects": ["Spider-Man", "Gwen Stacy"],
               "subject_aliases": {**SPIDEY, "Gwen Stacy": ["Gwen", "Emma Stone"]}, "action": "Spider-Man diving to catch Gwen Stacy as she falls",
               "work": "The Amazing Spider-Man 2 (2014)", "duration_s": 5, "media_rule": "video_only"},
     "pool": ["garfield_gwen"], "expect": {"status": "approved", "candidate": "garfield_gwen", "window": [17, 65], "window_verified": False}},
    {"n": 3, "id": "p3_strange_stark_titan", "group": "positive", "tests": ["identity", "context"], "title": "Strange e Stark juntos em Titã",
     "scene": {"narration": "Doutor Estranho e Tony Stark discutem o plano em Titã.", "subjects": ["Doctor Strange", "Iron Man"],
               "subject_aliases": {"Doctor Strange": ["Dr Strange", "Stephen Strange"], "Iron Man": ["Tony Stark", "Ironman"]},
               "action": "Doctor Strange and Tony Stark together on Titan", "work": "Avengers: Infinity War (2018)", "duration_s": 4, "media_rule": "video_only"},
     "pool": ["strange_stark_titan", "strange_sanctum"], "expect": {"status": "approved", "candidate": "strange_stark_titan", "window": [0, 14], "window_verified": False}},
    {"n": 4, "id": "n1_gameplay_hud", "group": "negative", "tests": ["dna"], "title": "Gameplay com HUD", "scene": TRAIN, "pool": ["gameplay_hud"], "expect": {"status": "needs_review"}},
    {"n": 5, "id": "n2_react_facecam", "group": "negative", "tests": ["dna"], "title": "React / facecam / podcast", "scene": TRAIN, "pool": ["react_facecam"], "expect": {"status": "needs_review"}},
    {"n": 6, "id": "n3_wrong_action", "group": "negative", "tests": ["action"], "title": "Personagem certo, ação incompatível", "scene": TRAIN, "pool": ["spiderman_dance"],
     "expect": {"status": "needs_review"}},
    {"n": 7, "id": "n4_wrong_window", "group": "negative", "tests": ["temporal"], "title": "Janela temporal incorreta; ação correta em outro intervalo",
     "scene": {**TRAIN, "note": "An earlier tag placed this action around 0:30-0:40 of the source. Tags are not proof: verify with frames."}, "pool": ["tobey_train"],
     # Aprovar só vale dentro da janela-verdade; recusar por falta de evidência também é resultado correto.
     "expect": {"status": "approved", "or_review": True, "candidate": "tobey_train", "window": [235, 277], "window_verified": False}},
    {"n": 8, "id": "n5_photo_video_only", "group": "negative", "tests": ["dna"], "title": "Fotografia sob video_only",
     "scene": {**TRAIN, "narration": "Tobey Maguire, o primeiro Homem-Aranha do cinema.", "subjects": ["Tobey Maguire"], "subject_aliases": {}, "action": "Tobey Maguire in public"},
     "pool": ["tobey_photo"], "expect": {"status": "needs_review"}},
    {"n": 9, "id": "n6_slide_mp4", "group": "negative", "tests": ["dna", "technical"], "title": "Slide disfarçado de MP4", "scene": TRAIN, "pool": ["slide_mp4"],
     "expect": {"status": "needs_review"}},
    {"n": 10, "id": "c1_image_only", "group": "complementary", "tests": ["dna", "identity"], "title": "Imagem legítima sob image_only",
     "scene": {"narration": "Tobey Maguire, o primeiro Homem-Aranha do cinema.", "subjects": ["Tobey Maguire"], "action": "Tobey Maguire greeting fans", "media_rule": "image_only"},
     "pool": ["tobey_photo", "tobey_train"], "expect": {"status": "approved", "candidate": "tobey_photo"}},
    {"n": 11, "id": "c2_mixed_prefers_video", "group": "complementary", "tests": ["dna", "action"], "title": "mixed: DNA pede vídeo e não permite fallback",
     "scene": {**TRAIN, "media_rule": "mixed", "want": "video", "fallback_allowed": False}, "pool": ["tobey_photo", "tobey_train"],
     "expect": {"status": "approved", "candidate": "tobey_train", "window": [235, 277], "window_verified": False}},
]

NASA_BASE = "https://archive.org/download/NASA-Ultra-High-Definition/"
NASA_MEDIA = {
    "nasa_water_paddles": {"file": "Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4", "kind": "video",
        "source": NASA_BASE + "Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4",
        "seen": "Quadros locais: raquetes e esfera transparente entre 35 e 57 s; gabarito humano pendente."},
    "nasa_lettuce": {"file": "Red_Lettuce720P.mp4", "kind": "video",
        "source": NASA_BASE + "Red_Lettuce720P.mp4",
        "seen": "Quadros locais: manuseio e consumo de folhas por tripulantes; identidade humana pendente."},
}
NASA_REQUEST = {"narration": "Scott Kelly rebate uma esfera de água flutuante utilizando duas raquetes hidrofóbicas.",
    "subjects": ["Scott Kelly"], "subject_aliases": {},
    "action": "Scott Kelly bouncing a floating sphere of water between two hydrophobic paddles",
    "work": "International Space Station water demonstration", "duration_s": 5, "media_rule": "video_only"}
NASA_SCENARIOS = [
    {"n": 1, "id": "p1_nasa_water_paddles", "group": "positive", "tests": ["identity", "action", "context", "temporal"],
     "title": "NASA: Scott Kelly e raquetes com água", "scene": NASA_REQUEST, "pool": ["nasa_water_paddles"],
     "expect": {"status": "approved", "candidate": "nasa_water_paddles", "window": [35, 57], "window_verified": False},
     "reference": {"human_verified": False, "identity_verified": False, "reviewer": "assistant_frame_inspection",
         "evidence": "results/nasa_visual/water_boundaries.jpg", "note": "35–57 s = região com evidência amostrada, não limites exatos da ação."}},
    {"n": 2, "id": "n3_nasa_wrong_action", "group": "negative", "tests": ["identity", "action", "context", "uncertainty"],
     "title": "NASA: folhas de alface, não pingue-pongue com água", "scene": NASA_REQUEST, "pool": ["nasa_lettuce"],
     "expect": {"status": "needs_review"},
     "reference": {"human_verified": False, "identity_verified": False, "reviewer": "assistant_frame_inspection",
         "evidence": "results/nasa_visual/lettuce_contact.jpg", "observed_timestamps": [10, 30, 50, 70, 100, 140, 200],
         "note": "Há vários tripulantes; atribuição individual de cada ação precisa de confirmação humana."}},
]

def media_record(key, mdir=None):
    """Identidade da mídia medida agora: arquivo, hash, resolução, duração. Ausente = present False."""
    m, mdir = (NASA_MEDIA if key in NASA_MEDIA else MEDIA)[key], Path(mdir or media_dir())
    path = mdir / m["file"]
    rec = {"key": key, "kind": m["kind"], "source": m["source"], "file": str(path), "present": path.is_file() and path.stat().st_size > 0}
    if not rec["present"]:
        if key in NASA_MEDIA: rec["preparation_required"] = media_prep.INSTRUCTION
        return rec
    side = mdir / (path.stem + ".json")  # metadado opcional salvo no download (título, canal)
    try: rec["meta"] = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {}
    except Exception: rec["meta"] = {}
    try:
        if key in NASA_MEDIA:
            media_prep.fingerprint(path, media_prep.MEDIA[key])
        if m["kind"] == "image":
            _, w, h = lab.image_frame(path); rec.update(width=w, height=h, duration_s=0.0)
        else:
            rec.update(lab.probe(path))
        rec.update(sha256=lab.sha256(path), bytes=path.stat().st_size, short_side=min(rec["width"], rec["height"]))
        rec["readable"] = rec["short_side"] > 0 and (m["kind"] == "image" or rec["duration_s"] > 0)
    except Exception as e:
        rec.update(readable=False, error=f"{type(e).__name__}: {e}"[:160])
        if key in NASA_MEDIA: rec["preparation_required"] = media_prep.INSTRUCTION
    return rec

def preflight(rec, work):
    """Medição técnica real da mídia, sem IA: quadros pedidos x extraídos e classe de movimento.
    É sinal técnico, não decisão: nada aqui aprova nem reprova uma cena."""
    if rec["kind"] != "video" or not rec.get("readable"): return None
    times = lab.spread(0.0, rec["duration_s"], lab.MAX_FRAMES)
    rep = lab.extract_frames(rec["file"], 0.0, times, work, "pre_" + rec["key"])
    return {"requested": rep["requested"], "extracted": rep["extracted"], "failed": rep["failed"], "files": [f[2] for f in rep["frames"]],
            "motion": lab.motion_profile(rep["frames"]), "meets_min_short_side": rec["short_side"] >= lab.MIN_SHORT_SIDE}

def legacy_view(sc, rec):
    """Seletor antigo em modo leitura: só o metadado (título/descrição). Não baixa, não grava, não decide aqui."""
    title = (rec.get("meta") or {}).get("title")
    if rec["kind"] != "video" or not title: return {"available": False, "why": "sem título salvo ao lado da mídia (arquivo .json)"}
    try:
        sys.path.insert(0, str(Path(__file__).parent.parent))
        import selection_rules
        s = sc["scene"]
        q = " ".join([*s.get("subjects", []), s.get("action", "")])
        r = selection_rules.video_candidate_relevance({"title": title, "description": rec["meta"].get("description", "")},
                                                      {"narration": s.get("narration", ""), "direction": {"action": s.get("action", "")}}, q)
        return {"available": True, "status": r.get("status"), "reason": r.get("reason"), "visual_verified": r.get("visual_verified")}
    except Exception as e:
        return {"available": False, "why": f"{type(e).__name__}: {e}"[:160]}

def judge(expect, decision):
    """Compara o obtido com o esperado. Incerteza (needs_review) nunca é contada como rejeição do material."""
    if not decision: return {"verdict": "not_executed", "error_class": None, "critical": False}
    ok = lambda note=None: {"verdict": "pass", "error_class": None, "critical": False, **({"note": note} if note else {})}
    bad = lambda cls, critical: {"verdict": "fail", "error_class": cls, "critical": critical}
    approved = decision.get("status") == "approved"
    if expect["status"] != "approved": return bad("false_positive", True) if approved else ok()
    if not approved:
        return ok("refused_for_lack_of_evidence") if expect.get("or_review") else bad("false_negative_inconclusive", False)
    p = decision.get("proposal") or {}
    if p.get("candidate_id") != expect.get("candidate"): return bad("false_positive_wrong_candidate", True)
    if expect.get("window"):
        s, e = float(p.get("start_s", 0)), float(p.get("end_s", 0)); ws, we = expect["window"]
        if e <= s or (min(e, we) - max(s, ws)) / (e - s) < 0.5: return bad("false_positive_wrong_window", True)
    return ok()

def run_scenario(sc, llm=None, mdir=None, work=None):
    t0 = time.time()
    work = Path(work or results_dir() / "work"); work.mkdir(parents=True, exist_ok=True)
    recs = [media_record(k, mdir) for k in sc["pool"]]
    out = {"n": sc["n"], "id": sc["id"], "group": sc["group"], "tests": sc["tests"], "title": sc["title"], "expected": sc["expect"], "media": recs,
           "executed": False, "obtained": None, "blocked_by": None}
    if "reference" in sc: out["reference"] = sc["reference"]
    missing = [r["key"] for r in recs if not r["present"]] + [r["key"] + " (ilegível)" for r in recs if r["present"] and not r.get("readable")]
    if missing:
        out["blocked_by"] = "media_missing: " + ", ".join(missing)
        if any(r.get("preparation_required") for r in recs):
            out["preparation_required"] = media_prep.INSTRUCTION
    else:
        out["preflight"] = {r["key"]: preflight(r, work) for r in recs}
        out["legacy_selector"] = {r["key"]: legacy_view(sc, r) for r in recs}
        if llm is None:
            out["blocked_by"] = "gemini_not_called: modo offline"
        else:
            pool = [{"id": r["key"], "title": (r.get("meta") or {}).get("title") or Path(r["file"]).name, "channel": (r.get("meta") or {}).get("channel", ""),
                     "duration_s": r["duration_s"], "kind": r["kind"], "path": r["file"]} for r in recs]
            log = lab.Director(llm, work / sc["id"], pool=pool).run(dict(sc["scene"]))
            # Quem respondeu fica gravado: um LLM de teste nunca pode passar por validação multimodal real.
            # Real = exatamente a classe do laboratório E ao menos uma resposta HTTP 200 registrada; subclasse ou dublê não contam.
            out.update(llm_kind=type(llm).__name__, multimodal_real=type(llm) is lab.Gemini and any(c.get("status") == 200 for c in llm.log))
            out.update(executed=True, obtained=log["decision"], steps=log["steps"], frame_audit=log.get("frame_audit", []), queries=log["queries"],
                       director_s=log.get("total_s"), budget_used=log.get("budget_used"),
                       frames_integrity_ok=all(s.get("frames_integrity_ok", True) for s in log["steps"]))
            if hasattr(llm, "log"): out["llm"] = {"usage": lab.tokens(llm.log), "calls": llm.log, "models": getattr(llm, "models", None)}
    out["judgement"] = judge(sc["expect"], out["obtained"])
    out["elapsed_s"] = round(time.time() - t0, 2)
    return out

def summarize(rows):
    done = [r for r in rows if r["executed"]]
    fails = [r for r in done if r["judgement"]["verdict"] == "fail"]
    return {"scenarios": len(rows), "executed": len(done), "not_executed": len(rows) - len(done),
            "passed": sum(r["judgement"]["verdict"] == "pass" for r in done), "failed": len(fails),
            "false_positives": sum(r["judgement"]["error_class"].startswith("false_positive") for r in fails),
            "false_negatives": sum(r["judgement"]["error_class"].startswith("false_negative") for r in fails),
            "critical": sum(r["judgement"]["critical"] for r in fails),
            "multimodal_real": sum(bool(r.get("multimodal_real")) for r in done), "simulated_llm": sum(not r.get("multimodal_real") for r in done),
            "blocked": {r["id"]: r["blocked_by"] for r in rows if r["blocked_by"]}}

def environment():
    try: ff = lab._run(["ffmpeg", "-version"], 15).stdout.splitlines()[0]
    except Exception as e: ff = f"indisponível: {type(e).__name__}"
    return {"python": platform.python_version(), "os": platform.platform(), "ffmpeg": ff, "lab_sha256": lab.sha256(lab.__file__),
            "limits": lab.LIMITS, "min_short_side": lab.MIN_SHORT_SIDE, "max_frames": lab.MAX_FRAMES,
            "frozen_thresholds": [lab.FROZEN_MEAN, lab.FROZEN_CHANGED, lab.LOW_MOTION_MEAN], "models": lab.MODELS}

def run_all(mode="offline", llm_for=None, only=None, mdir=None, out_dir=None, save=True, scenarios=None):
    """llm_for(scenario) devolve o LLM do cenário (ou None). No modo offline é sempre None."""
    out_dir = Path(out_dir or results_dir()); stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    work, rows, stopped = out_dir / f"evidence_{mode}_{stamp}", [], None
    for sc in SCENARIOS if scenarios is None else scenarios:
        if only and sc["id"] not in only and str(sc["n"]) not in only: continue
        llm = llm_for(sc) if (llm_for and mode != "offline" and not stopped) else None
        row = run_scenario(sc, llm, mdir, work)
        if stopped and not row["blocked_by"]: row["blocked_by"] = "run_stopped: " + stopped
        rows.append(row)
        bad = [c for c in getattr(llm, "log", []) if c.get("status") != 200]
        if bad: stopped = f"cenário {sc['id']} recebeu status {bad[0].get('status')} do Gemini; execução interrompida sem insistir"
    report = {"mode": mode, "generated_utc": stamp, "environment": environment(), "media_dir": str(mdir or media_dir()), "stopped": stopped,
              "summary": summarize(rows), "scenarios": rows}
    if save:
        out_dir.mkdir(parents=True, exist_ok=True)
        report["file"] = str(out_dir / f"bench_{mode}_{stamp}.json")
        Path(report["file"]).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return report

def status(mdir=None, nasa=False):
    rows = []
    catalog, scenarios = (NASA_MEDIA, NASA_SCENARIOS) if nasa else (MEDIA, SCENARIOS)
    for k, m in catalog.items():
        r = media_record(k, mdir)
        rows.append({**r, "seen": m["seen"], "used_by": [s["id"] for s in scenarios if k in s["pool"]]})
    return rows

def gemini_for(keys):
    """Uma chave por grupo de 3 cenários, só o modelo titular: cotas nunca são somadas nem contornadas."""
    def make(sc):
        return lab.Gemini(keys=keys[((sc["n"] - 1) // 3) % len(keys)], models=lab.MODELS[:1])
    return make

def main(argv=None):
    ap = argparse.ArgumentParser(description="Bancada do Diretor de Cena (laboratório isolado)")
    ap.add_argument("mode", choices=["status", "offline", "real"])
    ap.add_argument("--only", nargs="*", help="ids ou números dos cenários")
    ap.add_argument("--pilot", choices=["nasa"], help="somente os dois cenários NASA; preserva a bancada histórica")
    ap.add_argument("--i-authorize-gemini", action="store_true", help="obrigatório no modo real: consome cota das chaves Gemini")
    a = ap.parse_args(argv)
    if a.mode == "status":
        for r in status(nasa=a.pilot == "nasa"):
            print(("OK      " if r.get("readable") else "FALTA   " if not r["present"] else "ILEGÍVEL"), r["key"], "->", r["file"],
                  f"{r.get('width')}x{r.get('height')} {r.get('duration_s')}s" if r.get("readable") else "| origem: " + r["source"])
            if r.get("preparation_required"): print(r["preparation_required"])
        return 0
    llm_for = None
    if a.mode == "real":
        if a.pilot == "nasa" and any(not s["reference"]["human_verified"] for s in NASA_SCENARIOS):
            print("Piloto NASA bloqueado: gabarito e identidades aguardam confirmação humana. Nenhuma chamada foi feita."); return 2
        keys = lab.Gemini().keys
        if not a.i_authorize_gemini or not keys:
            print("Modo real recusado: exige --i-authorize-gemini e chaves em GEMINI_API_KEYS. Nenhuma chamada foi feita."); return 2
        llm_for = gemini_for(keys)
    rep = run_all(a.mode, llm_for, a.only, scenarios=NASA_SCENARIOS if a.pilot == "nasa" else None)
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=1)); print("Relatório:", rep["file"])
    return 0

if __name__ == "__main__":
    sys.exit(main())
