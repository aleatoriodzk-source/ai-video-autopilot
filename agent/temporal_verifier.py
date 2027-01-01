"""Núcleo temporal OFFLINE da Etapa 5 (S2-A). Determinístico, só biblioteca padrão: não chama IA, não lê vídeo,
não usa rede e NÃO é importado pela produção. Recebe os quadros que foram enviados (timestamp absoluto + zona) e
a resposta de um avaliador, e decide se há evidência temporal suficiente.

Princípios:
  - o avaliador propõe, este código decide: nunca promove uma resposta para APPROVED ou REJECTED, só mantém ou rebaixa;
  - ação só é comprovada por 2+ quadros enviados de DENTRO da janela; quadro OUTSIDE nunca prova a janela;
  - identidade, ação e contexto são dimensões independentes (presença da entidade não comprova a ação);
  - movimento não é dimensão: pouco movimento não reprova e muito movimento não aprova;
  - transição não observada junto à borda = NEEDS_MORE_ANALYSIS com sonda de borda; depois da sonda = NEEDS_REVIEW;
  - dado ausente, timestamp inválido ou resposta incoerente = NEEDS_REVIEW;
  - a confiança é limitada pela cobertura temporal realmente amostrada.
"""
from __future__ import annotations
import math

INSIDE, OUTSIDE = "INSIDE", "OUTSIDE"
DECISIONS = ("APPROVED", "REJECTED", "NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW")
ABSTAIN = {"NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW"}
MATCH_FIELDS = ("subject_match", "action_match", "context_match", "temporal_match", "dna_match")
DIMENSIONS = ("subject", "action", "context")
TS_TOL = 0.5       # distância máxima entre um timestamp citado e um quadro enviado
MIN_INSIDE = 2     # quadros da janela exigidos para comprovar (ou refutar) a ação
PROBE_SPAN = 1.5   # a sonda de borda cobre ±1,5 s em torno do limite da janela
PROBE_STEP = 0.5   # passo da sonda; borda "resolvida" = quadro a até 0,5 s de cada lado
COVER_S = 1.0      # cada quadro sustenta ±1 s da janela no cálculo de cobertura
_RANK = {"low": 0, "medium": 1, "high": 2}
_EPS = 1e-6


def _num(x):
    if isinstance(x, bool):
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _window(window, duration_s):
    """Normaliza (janela, duração). Janela None = vídeo inteiro. Levanta ValueError quando inválidas."""
    d = None
    if duration_s is not None:
        d = _num(duration_s)
        if d is None or d <= 0:
            raise ValueError("duração inválida")
    if window is None:
        return None, d
    try:
        a, b = (_num(x) for x in window)
    except (TypeError, ValueError):
        raise ValueError("janela deve ter início e fim") from None
    if a is None or b is None or a < 0 or b <= a or (d is not None and a >= d):
        raise ValueError("janela fora do vídeo ou com fim antes do início")
    return (a, b if d is None else min(b, d)), d


def zone(t, window):
    """INSIDE só quando o timestamp está dentro da janela (limites incluídos)."""
    return INSIDE if window is None or window[0] <= t <= window[1] else OUTSIDE


def spread(a, b, n, cap=8):
    n = max(2, min(cap, int(n or 6)))
    return [round(a + (b - a) * (i + 0.5) / n, 2) for i in range(n)]


def border_probes(window, duration_s=None, edges=("start", "end"), span=PROBE_SPAN, step=PROBE_STEP):
    """Amostras densas em torno dos limites da janela, cada uma rotulada pela própria posição."""
    w, d = _window(window, duration_s)
    if w is None:
        return []
    out, k = {}, int(round(span / step))
    for e in edges:
        x = w[0] if e == "start" else w[1]
        if (e == "start" and x <= 0) or (e == "end" and d is not None and x >= d - _EPS):
            continue  # não há vídeo do outro lado desse limite
        for i in range(-k, k + 1):
            t = round(x + i * step, 2)
            if t >= 0 and (d is None or t <= d):
                out.setdefault(t, {"t": t, "zone": zone(t, w), "role": "probe", "edge": e})
    return [out[t] for t in sorted(out)]


def plan_samples(window, duration_s, inside_n=8, outside_n=4, cap=8, probe_edges=()):
    """Plano de amostragem em timestamps absolutos: direcionada (dentro da janela), contexto (fora dela, dividido
    entre antes e depois) e, opcionalmente, sondas de borda. Sem janela, as amostras cobrem o vídeo inteiro."""
    w, d = _window(window, duration_s)
    if d is None:
        raise ValueError("duração obrigatória para planejar")
    a, b = w or (0.0, d)
    rows = {}
    if w and inside_n:
        for t in spread(a, b, inside_n, cap):
            rows.setdefault(t, "window")
    n = int(outside_n or 0)
    spans = [(lo, hi) for lo, hi in ((0.0, a), (b, d)) if hi > lo] if w else [(0.0, d)]
    for i, (lo, hi) in enumerate(spans):
        k = n // len(spans) + (i < n % len(spans))
        for j in range(k):
            rows.setdefault(round(lo + (hi - lo) * (j + 0.5) / k, 2), "context" if w else "window")
    for p in border_probes(window, duration_s, probe_edges) if probe_edges else []:
        rows.setdefault(p["t"], "probe")
    return [{"t": t, "zone": zone(t, w), "role": rows[t]} for t in sorted(rows)]


def label(sent, inside):
    """Adapta o formato do laboratório (lista de timestamps + mapa dentro/fora) para amostras rotuladas."""
    return [{"t": t, "zone": INSIDE if inside.get(t) else OUTSIDE} for t in sent]


def validate_samples(samples, window=None, duration_s=None):
    """Problemas dos quadros ENVIADOS. Lista vazia = consistentes."""
    w, d = _window(window, duration_s)
    bad, seen = [], set()
    for s in samples:
        t = _num(s.get("t")) if isinstance(s, dict) else None
        if t is None or t < 0:
            bad.append(f"invalid_timestamp:{s.get('t') if isinstance(s, dict) else s!r}")
            continue
        if d is not None and t > d + 0.05:
            bad.append(f"timestamp_beyond_duration:{t}")
        if t in seen:
            bad.append(f"duplicate_timestamp:{t}")
        seen.add(t)
        z = s.get("zone")
        if z not in (INSIDE, OUTSIDE):
            bad.append(f"invalid_zone:{t}")
        elif (w is not None or d is not None) and z != zone(t, w):
            bad.append(f"zone_mismatch:{t}")
    return bad


def _coverage(n, length):
    """Fração da janela sustentada pelos quadros e a maior confiança que ela permite."""
    if not length:
        return None, "high"
    ratio = min(1.0, n * 2 * COVER_S / length)
    allowed = "high" if ratio >= 0.5 and n >= 4 else "medium" if ratio >= 0.2 and n >= MIN_INSIDE else "low"
    return round(ratio, 3), allowed


def verify(response, samples, window=None, duration_s=None):
    """Decisão final determinística. `samples` = quadros enviados ({"t", "zone"}); `response` = proposta do avaliador
    (decision, confidence, *_match, action_visible_timestamps_s, action_elsewhere_timestamps_s, opcional
    action_partial_timestamps_s, visual_evidence, uncertainty). Com janela e duração omitidas, os rótulos são aceitos
    como vieram e não há verificação de cobertura nem de borda."""
    notes = []
    v = {"decision": "NEEDS_REVIEW", "model_decision": None, "confidence": "low", "notes": notes,
         "dimensions": dict.fromkeys(DIMENSIONS), "coverage": None, "probe": [],
         "evidence": {"inside_action": [], "inside_partial": [], "inside_cited": [], "outside_action": []}}

    def end(decision, note=None, probe=()):
        if note:
            notes.append(note)
        v["decision"], v["probe"] = decision, list(probe)
        return v

    if not isinstance(response, dict) or response.get("decision") not in DECISIONS:
        return end("NEEDS_REVIEW", "contract_violation: decision fora das 4 permitidas")
    proposal = v["model_decision"] = response["decision"]
    try:
        w, d = _window(window, duration_s)
    except ValueError as e:
        return end("NEEDS_REVIEW", f"invalid_window: {e}")
    samples = list(samples or [])
    problems = validate_samples(samples, window, duration_s)
    if problems:
        return end("NEEDS_REVIEW", "invalid_samples: " + ", ".join(problems))
    zones = {float(s["t"]): s["zone"] for s in samples}
    ts = sorted(zones)
    ins = [t for t in ts if zones[t] == INSIDE]
    if not ins:
        return end("NEEDS_REVIEW", "no_frames_inside_window")

    gaps = [y - x for x, y in zip(ts, ts[1:])]
    tol = min(TS_TOL, max(0.05, 0.49 * min(gaps))) if gaps else TS_TOL
    unknown = set()

    def cited(key):
        raw = response.get(key)
        if raw is None:
            return set()
        if not isinstance(raw, (list, tuple)):
            unknown.add(f"{key}:not_a_list")
            return set()
        got = set()
        for x in raw:
            if key == "visual_evidence":
                if not isinstance(x, dict):
                    continue
                x = x.get("timestamp_s")
            n = _num(x)
            best = min(ts, key=lambda t: abs(t - n)) if n is not None else None
            if best is None or abs(best - n) > tol + _EPS:
                unknown.add(str(x))
            else:
                got.add(best)
        return got

    vis, els, par, evd = (cited(k) for k in ("action_visible_timestamps_s", "action_elsewhere_timestamps_s",
                                             "action_partial_timestamps_s", "visual_evidence"))
    act_in = sorted(t for t in vis if zones[t] == INSIDE)
    moved = sorted(t for t in vis if zones[t] == OUTSIDE)
    par_in = sorted(t for t in par if zones[t] == INSIDE)
    act_out = sorted(set(moved) | {t for t in els if zones[t] == OUTSIDE})
    ev_in = sorted({t for t in evd if zones[t] == INSIDE} | set(act_in) | set(par_in))
    v["evidence"] = {"inside_action": act_in, "inside_partial": par_in, "inside_cited": ev_in, "outside_action": act_out}
    incoherent = []
    if moved:
        notes.append("action_cited_outside_window: " + ", ".join(map(str, moved)))
    if any(zones[t] == INSIDE for t in els):
        incoherent.append("elsewhere_cited_inside_window")
    if set(act_in) & set(par_in):
        incoherent.append("frame_cited_as_complete_and_partial")
    if unknown:
        notes.append("timestamps_not_among_frames_sent: " + ", ".join(sorted(unknown)))
    if not str(response.get("uncertainty") or "").strip():
        notes.append("empty_uncertainty")

    # dimensões independentes; a ação é recalculada pelas evidências, não pela palavra do avaliador
    dims = v["dimensions"]
    for k in ("subject", "context"):
        m = response.get(k + "_match")
        dims[k] = m if isinstance(m, bool) else None
    dims["action"] = True if len(act_in) >= MIN_INSIDE else False if response.get("action_match") is False and not act_in else None

    length = (w[1] - w[0]) if w else d
    v["coverage"], allowed = _coverage(len(ins), length)
    declared = response.get("confidence")
    if declared not in _RANK:
        notes.append("invalid_confidence")
        declared = "low"
    v["confidence"] = declared if _RANK[declared] <= _RANK[allowed] else allowed
    if v["confidence"] != declared:
        notes.append(f"confidence_capped_by_coverage: {declared}->{allowed} ({len(ins)} quadros, cobertura {v['coverage']})")

    if unknown or incoherent:
        return end("NEEDS_REVIEW", ("inconsistent_response: " + ", ".join(incoherent)) if incoherent else None)
    if proposal in ABSTAIN:
        return end(proposal)
    if len(ins) < MIN_INSIDE:
        return end("NEEDS_MORE_ANALYSIS", "insufficient_sampling: menos de 2 quadros enviados dentro da janela")

    if proposal == "APPROVED":
        bad = [f for f in MATCH_FIELDS if response.get(f) is not True]
        if bad:
            notes.append("approved_with_unconfirmed_fields: " + ", ".join(bad))
        if len(act_in) < MIN_INSIDE:
            notes.append("approved_without_evidence: menos de 2 quadros enviados da janela citados com a ação")
            if act_out:
                notes.append("action_only_outside_window")
        return end("NEEDS_REVIEW" if bad or len(act_in) < MIN_INSIDE else "APPROVED")

    # REJECTED: exige dimensão explicitamente incompatível e quadros da janela citados
    falses = [f for f in MATCH_FIELDS if response.get(f) is False]
    if not falses:
        return end("NEEDS_REVIEW", "rejected_without_incompatible_dimension")
    only_action = set(falses) <= {"action_match", "temporal_match"}
    if only_action and len(act_in) >= MIN_INSIDE:
        return end("NEEDS_REVIEW", "rejected_but_action_cited_inside_window")
    if len(ev_in) < MIN_INSIDE:
        return end("NEEDS_REVIEW", "rejected_without_evidence: menos de 2 quadros da janela citados")
    if only_action and w is not None:
        edges = {}
        for e in ("start", "end"):
            x = w[0] if e == "start" else w[1]
            if (e == "start" and x <= 0) or (e == "end" and d is not None and x >= d - _EPS):
                continue
            beyond = [t for t in ts if zones[t] == OUTSIDE and (t < x if e == "start" else t > x)]
            near = lambda pool: any(abs(t - x) <= PROBE_STEP + _EPS for t in pool)
            edges[e] = {"x": x, "resolved": near(ins) and near(beyond),
                        "neighbour": (max(beyond) if e == "start" else min(beyond)) if beyond else None}
        crossing = [e for e, s in edges.items() if not s["resolved"] and s["neighbour"] in act_out]
        partial = act_in + par_in
        if partial and edges:  # ação incompleta dentro da janela: a borda mais próxima decide
            e = min(edges, key=lambda k: min(abs(t - edges[k]["x"]) for t in partial))
            if edges[e]["resolved"]:
                return end("NEEDS_REVIEW", f"ambiguous_after_border_probe: ação parcial na janela junto ao limite {e}")
            crossing = sorted(set(crossing) | {e})
        elif partial:
            return end("NEEDS_REVIEW", "partial_action_inside_window")
        if crossing:
            probe = [p for p in border_probes(window, duration_s, crossing) if p["t"] not in zones]
            return end("NEEDS_MORE_ANALYSIS", "ambiguous_transition: a ação pode começar ou terminar em trecho não observado junto ao limite "
                       + "/".join(crossing), probe)
    return end("REJECTED")
