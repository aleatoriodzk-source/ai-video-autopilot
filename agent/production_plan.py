"""Leitura/validação do contrato production_plan v2 no agente (sem dependências extras).

O site sempre envia um plano (salvo ou derivado das cenas). Plano inválido nunca derruba a produção:
validate() devolve os problemas e o agente segue pelo caminho anterior (cenas + style_apply).
"""
from __future__ import annotations

PLAN_VERSION = 2
INTENTS = {"hook", "build", "payoff", "cta"}
RIGHTS = {"licensed_verified", "public_domain_verified", "use_under_review", "unknown", "restricted"}
WANTS = {"video", "image", "any"}


def validate(plan) -> list[str]:
    if not isinstance(plan, dict):
        return ["plano ausente"]
    errs: list[str] = []
    if plan.get("version") != PLAN_VERSION:
        errs.append(f"versão {plan.get('version')!r} != {PLAN_VERSION}")
    if not isinstance(plan.get("direction"), dict):
        errs.append("direction ausente")
    scenes = plan.get("scenes")
    if not isinstance(scenes, list):
        return errs + ["scenes ausente"]
    seen = set()
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict) or not isinstance(sc.get("idx"), int):
            errs.append(f"cena {i}: idx inválido"); continue
        if sc["idx"] in seen:
            errs.append(f"cena {sc['idx']}: idx duplicado")
        seen.add(sc["idx"])
        if sc.get("intent") not in INTENTS:
            errs.append(f"cena {sc['idx']}: intent inválido")
        m = sc.get("media")
        if not isinstance(m, dict) or m.get("want") not in WANTS or not isinstance(m.get("manual_lock"), bool):
            errs.append(f"cena {sc['idx']}: media inválida"); continue
        opts = m.get("options") or []
        if len(opts) > 2:
            errs.append(f"cena {sc['idx']}: mais de 2 opções A/B")
        for o in opts:
            if not isinstance(o, dict) or o.get("branch") not in ("A", "B") or o.get("rights", "unknown") not in RIGHTS:
                errs.append(f"cena {sc['idx']}: opção A/B inválida")
    return errs


def load(bundle: dict) -> tuple[dict | None, list[str]]:
    """Retorna (plano válido ou None, linhas para o registro)."""
    plan = (bundle or {}).get("production_plan")
    meta = (bundle or {}).get("production_plan_meta") or {}
    errs = validate(plan)
    if errs:
        return None, [f"plano de produção inválido ({'; '.join(errs[:3])}) — seguindo pelas cenas"]
    origin = "salvo" if meta.get("origin") == "stored_v2" else "derivado das cenas"
    locks = sum(1 for s in plan["scenes"] if s["media"]["manual_lock"])
    lines = [f"plano de produção v2 rev {plan.get('revision')} ({origin}), {len(plan['scenes'])} cenas, {locks} travada(s) manualmente"]
    return plan, lines


def scene(plan: dict | None, idx: int) -> dict | None:
    if not plan:
        return None
    return next((s for s in plan["scenes"] if s["idx"] == idx), None)


def hook_wants_video(plan: dict | None) -> bool | None:
    """True/False pelo DNA; None quando não há plano (decisão antiga continua valendo)."""
    if not plan:
        return None
    return ((plan.get("direction") or {}).get("hook_media") or {}).get("value") == "video"


def is_locked(plan: dict | None, idx: int) -> bool:
    s = scene(plan, idx)
    return bool(s and s["media"]["manual_lock"])
