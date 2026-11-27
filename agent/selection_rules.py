"""Etapa 5: regras de relevância (anti-homônimo), buscas progressivas e composição 9:16."""
from __future__ import annotations

import re
import unicodedata

# Categorias de pessoa/assunto: termos que identificam cada uma em títulos/snippets.
CATEGORIES = {
    "ator": ("ator", "atriz", "novela", "novelas", "elenco", "personagem", "globo", "sbt", "record", "filme", "série", "serie", "actor", "actress", "teatro", "galã", "gala"),
    "atleta": ("futebol", "jogador", "jogadora", "atacante", "zagueiro", "goleiro", "meia", "clube", "gol", "gols", "bayern", "fc", "football", "soccer", "player", "campeonato", "transfer", "transfermarkt", "seleção", "selecao", "nba", "ufc", "lutador"),
    "cantor": ("cantor", "cantora", "show", "álbum", "album", "música", "musica", "banda", "singer", "turnê", "turne"),
    "politico": ("deputado", "senador", "prefeito", "vereador", "ministro", "presidente", "governador", "político", "politico"),
}
QUALIFIER = {"ator": "ator", "atleta": "jogador", "cantor": "cantor", "politico": "político"}
METAPHORS = re.compile(r"(?i)\b(estrada|estradas|livro|livros|estante|paisagem|p[ôo]r do sol|horizonte|nuvens|rel[óo]gio|ampulheta|caminho|porta|chuva|sombra|silhueta|ponte|oceano|montanha)\b")


def _norm(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")


def _hits(text: str, cat: str) -> int:
    t = set(re.findall(r"[a-z0-9]+", _norm(text)))
    return sum(1 for w in CATEGORIES[cat] if _norm(w) in t)


def context_category(*texts: str) -> str | None:
    """Categoria predominante do vídeo (tema + fala da cena)."""
    joined = " ".join(t or "" for t in texts)
    scores = {c: _hits(joined, c) for c in CATEGORIES}
    best = max(scores, key=scores.get)
    return best if scores[best] else None


def result_ok(text: str, names: list[str], category: str | None) -> tuple[bool, str]:
    """Rejeita resultado que claramente é de outra categoria (ex.: ator x jogador). Sem título, não decide."""
    if not text or not category:
        return True, "sem metadado/contexto"
    own = _hits(text, category)
    for other in CATEGORIES:
        if other != category and _hits(text, other) >= 1 and own == 0:
            return False, f"homônimo provável: título indica '{other}', cena pede '{category}'"
    return True, "ok"


def result_score(text: str, names: list[str], category: str | None) -> int:
    t = _norm(text)
    score = 0
    for n in names:
        parts = [p for p in _norm(n).split() if len(p) > 2]
        if parts and all(p in t for p in parts):
            score += 3
        elif parts and parts[-1] in t:
            score += 1
    if category:
        score += _hits(text, category)
    return score


def progressive_queries(q: str, names: list[str], category: str | None, topic_names: list[str] | None = None) -> list[str]:
    """Específica → nome+profissão → nome+contexto → nome. Nunca troca o personagem por metáfora."""
    names = [n for n in dict.fromkeys(names or topic_names or []) if n]
    out = []
    if not (names and METAPHORS.search(q) and not any(_norm(n) in _norm(q) for n in names)):
        out.append(q)
    if names:
        lead = names[0]
        qual = QUALIFIER.get(category or "")
        if qual and qual not in _norm(q):
            out.append(f"{lead} {qual}")
        if category == "ator":
            out.append(f"{lead} novela")
        out.append(lead)
    seen, res = set(), []
    for x in out:
        k = _norm(x).strip()
        if k and k not in seen:
            seen.add(k)
            res.append(x.strip())
    return res


def landscape_budget(total: int) -> int:
    """Máximo de cenas 16:9 num vídeo vertical: 2 por Short; ~10% em vídeos com muitas cenas."""
    return max(2, total // 10) if total > 20 else min(2, max(0, total - 1))


def vertical_frames(scenes: list[dict], mix: list[str], overrides: dict | None = None) -> dict[int, str]:
    """Distribui proporções em produção 9:16: hook nunca 16:9, teto global e sem 16:9 consecutivo."""
    overrides = overrides or {}
    base = [f for f in mix if f in ("9:16", "3:4", "1:1", "16:9")] or ["9:16", "9:16", "3:4", "9:16", "1:1"]
    budget = landscape_budget(len(scenes))
    out, used, prev = {}, 0, None
    for pos, sc in enumerate(sorted(scenes, key=lambda s: s.get("idx", 0))):
        idx = sc.get("idx", pos)
        f = overrides.get(str(idx)) or sc.get("frame") or base[idx % len(base)]
        if f == "16:9" and (pos == 0 or used >= budget or prev == "16:9"):
            f = "9:16"
        if f == "16:9":
            used += 1
        out[idx] = f
        prev = f
    return out


def aspect_class(w: int, h: int) -> str:
    r = w / max(1, h)
    if r <= 0.62:
        return "9:16"
    if r <= 0.85:
        return "3:4"
    if r <= 1.15:
        return "1:1"
    return "16:9"


def contrast_highlight(main: str, hi: str) -> str:
    """Garante destaque visível: se a palavra ativa tiver cor quase igual à normal, usa amarelo forte."""
    def lum(c):
        m = re.fullmatch(r"&H[0-9A-Fa-f]{2}([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})", c or "")
        if not m:
            return None
        b, g, r = (int(x, 16) for x in m.groups())
        return (0.2126 * r + 0.7152 * g + 0.0722 * b, (r, g, b))
    a, b = lum(main), lum(hi)
    if not a or not b:
        return hi
    dist = sum(abs(x - y) for x, y in zip(a[1], b[1]))
    if dist < 150:
        return "&H0000E6FF" if a[0] > 128 else "&H0000D7FF"
    return hi
