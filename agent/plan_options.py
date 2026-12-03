"""Opções A/B por cena no plano de produção (Bloco 3).

A = mídia aprovada pela Etapa 5 (contextual). B = corte cinematográfico achado só por metadados
(sem baixar nada: lazy download, baixa apenas se o usuário escolher B no editor).
B nunca é inventada: sem resultado distinto de A, a cena fica só com A.
"""
from __future__ import annotations

import json
import re

_VID = re.compile(r"(?:v=|youtu\.be/|/shorts/)([\w-]{11})")


def video_id(url: str | None) -> str | None:
    m = _VID.search(url or "")
    return m.group(1) if m else None


def lang_of(q: str) -> str:
    return "pt" if re.search(r"[ãõçáéíóúâê]|\b(de|do|da|que|com)\b", (q or "").lower()) else "en"


def option_a(asset_id: str, kind: str, query: str, source: str = "agente", url: str | None = None) -> dict:
    return {"branch": "A", "kind": kind, "asset_id": asset_id, "url": url, "preview_url": None, "query": (query or "")[:200],
            "lang": lang_of(query), "source": source, "rights": "unknown", "verification": "unverified", "score": None}


def b_query(anchor: str) -> str:
    return f"{anchor} cinematic edit".strip()


def option_b(entries: list, query: str, a_url: str | None, banned) -> dict | None:
    """Primeiro resultado utilizável, diferente de A e sem título proibido (entrevista, jogo, brinquedo...)."""
    a_vid = video_id(a_url)
    for e in entries or []:
        vid, title = e.get("id"), e.get("title") or ""
        if not vid or vid == a_vid or (banned and banned.search(title)):
            continue
        return {"branch": "B", "kind": "video", "asset_id": None, "url": f"https://www.youtube.com/watch?v={vid}",
                "preview_url": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "query": query[:200], "lang": "en",
                "source": "youtube", "rights": "unknown", "verification": "pending", "score": None}
    return None


def search_b(ytdlp, anchor: str, a_url: str | None, banned) -> dict | None:
    q = b_query(anchor)
    try:
        entries = json.loads(ytdlp(["--flat-playlist", "-J", f"ytsearch4:{q}"])).get("entries") or []
    except Exception:
        return None
    return option_b(entries, q, a_url, banned)


def locked_choice(plan: dict | None, idx: int) -> dict | None:
    """Escolha manual de B ainda não baixada: {'url': ...}. A trava com asset pronto já é tratada pela cena."""
    if not plan:
        return None
    s = next((x for x in plan.get("scenes") or [] if x.get("idx") == idx), None)
    if not s or not s["media"].get("manual_lock"):
        return None
    act = s["media"].get("active") or {}
    if act.get("branch") != "B" or act.get("asset_id"):
        return None
    opt = next((o for o in s["media"].get("options") or [] if o.get("branch") == "B" and o.get("url")), None)
    return {"branch": "B", "url": opt["url"]} if opt else None


def research_query(prod: dict, idx: int) -> str | None:
    q = ((prod.get("settings") or {}).get("scene_research") or {}).get(str(idx))
    return q.strip()[:200] if isinstance(q, str) and q.strip() else None
