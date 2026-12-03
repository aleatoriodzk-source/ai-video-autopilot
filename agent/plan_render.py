"""Bloco 4: o plano de produção v2 manda no render — só nos campos que o usuário definiu no editor.

Precedência (AGENTS.md): trava/segurança > escolha explícita do usuário > perfil v2 > DNA legado > padrão.
Cada cena do plano lista em `user_set` o que o usuário ajustou ("crop", "motion", "transition_in").
Campos fora de `user_set` não mudam nada: o caminho atual (DNA/style_apply) continua valendo.
"""
from __future__ import annotations

MOTIONS = {"zoom_in", "zoom_out", "pan_left", "pan_right", "parallax"}
TRANSITIONS = {"cut", "fade", "flash", "zoom", "whip", "glitch", "slideleft", "slideright", "zoomin", "circleopen"}


def _clamp(v, lo, hi, default):
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return default


def scene_overrides(plan: dict | None, idx: int) -> dict:
    """{'crop': {x,y,zoom}?, 'motion': str?, 'transition_in': str?} somente com o que o usuário definiu e é válido."""
    if not plan:
        return {}
    sc = next((s for s in plan.get("scenes") or [] if isinstance(s, dict) and s.get("idx") == idx), None)
    if not sc:
        return {}
    keys = set(sc.get("user_set") or [])
    out: dict = {}
    c = sc.get("crop") or {}
    if "crop" in keys and isinstance(c, dict):
        out["crop"] = {"x": _clamp(c.get("x"), 0, 1, 0.5), "y": _clamp(c.get("y"), 0, 1, 0.5), "zoom": _clamp(c.get("zoom"), 1, 2.5, 1.0)}
    if "motion" in keys and sc.get("motion") in MOTIONS:
        out["motion"] = sc["motion"]
    if "transition_in" in keys and sc.get("transition_in") in TRANSITIONS:
        out["transition_in"] = sc["transition_in"]
    return out


def boundary_transitions(plan: dict | None, scenes: list[dict], current: list[str]) -> tuple[list[str], list[str]]:
    """Troca a transição de entrada das cenas que o usuário escolheu. current[i] = transição entre cena i e i+1
    (formato de fx.transitions). Devolve (lista nova, linhas para o registro)."""
    out, lines = list(current), []
    for i in range(1, len(scenes)):
        t = scene_overrides(plan, scenes[i].get("idx")).get("transition_in")
        if t and i - 1 < len(out):
            out[i - 1] = t
            lines.append(f"cena {scenes[i]['idx'] + 1}: transição de entrada '{t}' (sua escolha no editor)")
    return out, lines
