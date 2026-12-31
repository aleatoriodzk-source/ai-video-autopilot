"""Etapa 5: regras de relevância (anti-homônimo), buscas progressivas e composição 9:16."""
from __future__ import annotations

import re
import unicodedata

# Categorias de pessoa/assunto: termos que identificam cada uma em títulos/snippets.
CATEGORIES = {
    "ator": ("ator", "atriz", "novela", "novelas", "elenco", "personagem", "filme", "série", "serie", "actor", "actress", "teatro", "galã", "gala"),
    "jornalista": ("jornalista", "jornalistas", "jornalismo", "apresentador", "apresentadora", "apresentadores", "telejornal", "telejornais", "bancada", "âncora", "ancora", "jornal", "jn", "reporter", "repórter", "journalist", "anchor", "newscaster"),
    "atleta": ("futebol", "jogador", "jogadora", "atacante", "zagueiro", "goleiro", "meia", "clube", "gol", "gols", "bayern", "fc", "football", "soccer", "player", "campeonato", "transfer", "transfermarkt", "seleção", "selecao", "nba", "ufc", "lutador"),
    "cantor": ("cantor", "cantora", "show", "álbum", "album", "música", "musica", "banda", "singer", "turnê", "turne"),
    "politico": ("deputado", "senador", "prefeito", "vereador", "ministro", "presidente", "governador", "político", "politico"),
}
QUALIFIER = {"ator": "ator", "atleta": "jogador", "cantor": "cantor", "politico": "político", "jornalista": "apresentador telejornal"}
METAPHORS = re.compile(r"(?i)\b(estrada|estradas|livro|livros|estante|paisagem|p[ôo]r do sol|horizonte|nuvens|rel[óo]gio|ampulheta|caminho|porta|chuva|sombra|silhueta|ponte|oceano|montanha)\b")


def _norm(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")


def _hits(text: str, cat: str) -> int:
    tn = _norm(text)
    t = set(re.findall(r"[a-z0-9]+", tn))
    return sum(1 for w in CATEGORIES[cat] if _has(tn, t, w))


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


# ---------------------------------------------------------------------------
# Etapa 5 v2: relevância obrigatória (entidade + contexto), bloqueio comercial e buscas que preservam a cena.
# Nenhuma mídia é aprovada só por baixar/ter resolução: sem relevância comprovada pelo metadado, é rejeitada.
# ---------------------------------------------------------------------------
from urllib.parse import urlparse

# Domínios de varejo/marketplace/stock com marca d'água (extensível). Notícias, emissoras e arquivos não entram aqui.
COMMERCIAL_DOMAINS = (
    "amazon.", "mercadolivre", "mercadolibre", "aliexpress", "alibaba", "shopee", "ebay.", "etsy.", "magazineluiza", "magalu",
    "americanas.", "submarino.", "casasbahia", "pontofrio", "extra.com.br", "carrefour", "walmart", "target.com", "netshoes",
    "centauro.", "dafiti", "zattini", "lojasrede", "lojasrenner", "riachuelo", "cea.com.br", "farm.com", "nicekicks", "nike.com",
    "adidas.", "footlocker", "stockx", "goat.com", "kabum", "boticario", "natura.", "sephora", "belezanaweb", "epocacosmeticos",
    "drogasil", "drogaraia", "paguemenos", "prints4u", "redbubble", "teepublic", "zazzle", "displate", "posterstore",
    "allposters", "society6", "auctions.yahoo", "rakuten", "temu.", "shein.", "wish.com", "olx.", "enjoei", "elo7",
    "toneop", "healthjade", "uindex", "uplarn", "gospeldown",
)
WATERMARK_DOMAINS = ("freepik.", "shutterstock.", "istockphoto.", "alamy.", "dreamstime.", "depositphotos.", "123rf.",
                     "stock.adobe.", "canstockphoto.", "bigstockphoto.", "vectorstock.", "agefotostock.")
# Sinais de página de produto na URL e no texto (preço, SKU, carrinho...).
_PRODUCT_URL = re.compile(r"(?i)(/produto|/product|/products/|/p$|/p/|/dp/|/item/|/itm/|/sku|/comprar|/shop/|/loja/|/store/|/cart|/checkout|[?&](sku|pid|productid)=|/auction/)")
_COMMERCE_TXT = re.compile(r"(?i)\b(comprar|compre|pre[çc]o|frete|parcel|em estoque|sku|carrinho|oferta|promo[çc][ãa]o|desconto|r\$|us\$|buy now|add to cart|shop now|free shipping|for sale|price|perfume|col[ôo]nia|deo col[ôo]nia|cosm[ée]tico|maquiagem|batom|shampoo|t[êe]nis|sneakers?|air max|cal[çc]ados?|bolsas?|vestido|camiseta|tempero|canela|cinnamon|suplemento|receita|recipe|p[ôo]ster|poster|print|canvas|quadro decorativo|wallpaper|papel de parede)\b")
# Conteúdo fora de categoria para pessoas reais / esporte / TV.
_OFFTOPIC_TXT = re.compile(r"(?i)\b(anime|mang[áa]|cosplay|videogame|video game|jogo de|gameplay|steam|playstation|xbox|nintendo|library of ruina|fanart|fan art|artstation|ilustra[çc][ãa]o|cartoon|desenho|estudo b[íi]blico|b[íi]blia|ap[óo]stolo|pregador|padre|igreja|vers[íi]culo|xvideos|porn|nudist|nudista|meme template|clipart|vetor|vector|logo png|png transparente)\b")

# Seleções/países e clubes: contexto histórico (não pessoa). pt e en.
TEAMS = {
    "brasil": ("brasil", "brazil", "selecao brasileira", "amarelinha"), "argentina": ("argentina",), "franca": ("franca", "france", "frança"),
    "alemanha": ("alemanha", "germany", "deutschland"), "camaroes": ("camaroes", "cameroon", "camarões"), "italia": ("italia", "italy"),
    "espanha": ("espanha", "spain"), "inglaterra": ("inglaterra", "england"), "holanda": ("holanda", "netherlands"),
    "portugal": ("portugal",), "uruguai": ("uruguai", "uruguay"), "mexico": ("mexico",), "japao": ("japao", "japan"),
    "barcelona": ("barcelona", "barca"), "napoli": ("napoli",), "real madrid": ("real madrid",), "boca juniors": ("boca",),
    "flamengo": ("flamengo",), "corinthians": ("corinthians",), "palmeiras": ("palmeiras",), "sao paulo": ("sao paulo",),
    "santos": ("santos",), "inter de milao": ("inter",), "milan": ("milan",), "psg": ("psg", "paris saint"), "juventus": ("juventus",),
    "manchester": ("manchester",), "bayern": ("bayern",), "globo": ("globo", "rede globo"), "sbt": ("sbt",),
}
_TEAM_WORDS = {_v for vs in TEAMS.values() for _v in vs}
# Sinônimos pt/en para cenas sem nome próprio (zagueiros, torcida, placar...).
SYNONYMS = {
    "football": ("football", "futebol", "soccer", "fifa"), "soccer": ("football", "futebol", "soccer"), "futebol": ("football", "futebol", "soccer"),
    "world": ("world cup", "copa do mundo", "copa", "mundial", "fifa"), "cup": ("world cup", "copa", "mundial", "fifa"), "copa": ("copa", "world cup", "mundial", "fifa"),
    "defenders": ("defender", "defenders", "defesa", "zagueiro", "zagueiros", "defence", "defense"), "defesa": ("defesa", "zagueiro", "defender", "defense"),
    "goal": ("goal", "gol", "gols", "golaço"), "gol": ("gol", "goal"), "fans": ("fans", "torcida", "torcedores", "supporters", "crowd"),
    "crowd": ("crowd", "torcida", "fans", "arquibancada"), "torcida": ("torcida", "fans", "torcedores", "crowd"),
    "stadium": ("stadium", "estadio", "arena", "mineirao", "maracana"), "estadio": ("estadio", "stadium", "arena"),
    "scoreboard": ("scoreboard", "placar", "score", "7x1", "7-1"), "placar": ("placar", "scoreboard", "score"),
    "manager": ("manager", "coach", "tecnico", "treinador", "head coach"), "coach": ("coach", "manager", "tecnico", "treinador"),
    "tecnico": ("tecnico", "treinador", "coach", "manager"), "press": ("press", "imprensa", "coletiva", "reporters", "journalists", "conference"),
    "conference": ("conference", "coletiva", "press"), "reporters": ("reporters", "jornalistas", "press", "imprensa"),
    "players": ("players", "jogadores", "player", "jogador", "team", "time", "squad", "elenco"), "team": ("team", "time", "selecao", "squad", "national team"),
    "national": ("national team", "selecao"), "sad": ("sad", "triste", "lament", "dejected", "derrota", "defeat", "tears", "choro", "eliminated", "eliminacao"),
    "celebration": ("celebration", "celebrates", "comemora", "comemoracao", "festa", "celebrate"), "final": ("final", "decisao"),
    "match": ("match", "partida", "jogo", "game"), "protest": ("protest", "protesto", "reclama", "argues", "referee", "arbitro"),
    "bench": ("bench", "banco", "reservas", "sideline", "beira do campo"), "pitch": ("pitch", "gramado", "campo", "field"),
    "lineup": ("lineup", "perfilados", "escalacao", "team photo", "posado", "anthem", "hino"), "novela": ("novela", "telenovela", "folhetim", "trama"),
    "ator": ("ator", "atriz", "actor", "actress", "elenco"), "atriz": ("atriz", "ator", "actress", "actor"),
    "apresentador": ("apresentador", "apresentadora", "anchor", "newscaster", "jornalista", "telejornal"),
    "telejornal": ("telejornal", "jornal", "news", "newscaster", "bancada"),
    "jornalista": ("jornalista", "journalist", "reporter", "apresentador"),
}
_GENERIC_Q = set("the a an of and in on at with for to from foto fotos photo image imagem real hd 4k close shot wide action scene cena arquivo antigo antiga epoca recente".split())
_NAME_STOP = {"the", "a", "o", "os", "as", "de", "da", "do", "dos", "das", "e", "cena", "scene", "movie", "filme", "trailer", "série", "series",
              "world", "cup", "copa", "mundo", "final", "national", "football", "soccer", "match", "rede", "tv", "fifa", "gancho", "ângulo", "angulo"}
MIN_RELEVANCE = 3  # com entidade: sobrenome (4) ou nome+contexto (3); sem entidade: 2 termos distintos da cena (com sinônimos).
_SPELLED_YEARS = {"noventa e oito": "1998", "noventa e quatro": "1994", "noventa": "1990", "oitenta e seis": "1986", "oitenta e dois": "1982",
                  "setenta": "1970", "cinquenta e oito": "1958", "cinquenta": "1950", "dois mil e catorze": "2014", "dois mil e quatorze": "2014",
                  "dois mil e dez": "2010", "dois mil e seis": "2006", "dois mil e dois": "2002", "dois mil e dezoito": "2018", "dois mil e vinte e dois": "2022"}


def _toks(text: str) -> set:
    return set(re.findall(r"[a-z0-9]+", _norm(text)))


def _has(text_norm: str, toks: set, term: str) -> bool:
    words = re.findall(r"[a-z0-9]+", _norm(term))
    if not words:
        return False
    if len(words) == 1:
        return words[0] in toks
    # Punctuation/whitespace are equivalent separators; letters cannot extend an identity.
    normalized = " ".join(re.findall(r"[a-z0-9]+", _norm(text_norm)))
    return re.search(r"(?<!\w)" + re.escape(" ".join(words)) + r"(?!\w)", normalized) is not None


# Objetos, armas e lugares nunca viram nome de pessoa (contam só como palavra da cena).
OBJECT_WORDS = {"stormbreaker", "mjolnir", "martelo", "escudo", "armadura", "espada", "manopla", "joia", "joias", "estudio", "estudios",
                "predio", "fita", "fitas", "monitor", "disco", "discos", "fachada", "camarim", "cenario", "palco", "bancada", "emissora",
                "camera", "microfone", "trofeu", "taca", "estadio", "arena", "carro", "mansao", "casa", "hospital", "tribunal", "igreja",
                "museu", "teatro", "studio", "studios", "building", "tape", "stadium", "trophy", "hammer", "shield", "sword", "logo", "logotipo"}

# Clubes comuns: em "Nome Sobrenome Clube" o clube é contexto, nunca sobrenome.
CLUB_WORDS = {"schalke", "bayern", "dortmund", "barcelona", "madrid", "real", "juventus", "milan", "inter", "chelsea", "arsenal", "liverpool",
              "united", "city", "psg", "flamengo", "corinthians", "palmeiras", "santos", "gremio", "internacional", "vasco", "fluminense",
              "botafogo", "cruzeiro", "atletico", "benfica", "porto", "ajax", "napoli", "roma", "lazio", "tottenham", "everton", "wolfsburg",
              "leipzig", "leverkusen", "monaco", "lyon", "marseille", "sevilla", "valencia", "boca", "river", "wycombe", "watford"}

# Verbos/advérbios/quantificadores que abrem frase ("Quantos Voar", "Aparecer", "Olhar") nunca são nome próprio.
_PT_VERB_END = re.compile(r"(ar|er|ir|ando|endo|indo|mente)$")
_FUNC_WORDS = {"quantos", "quantas", "quanto", "quanta", "qual", "quais", "contudo", "porem", "entretanto", "todavia", "infelizmente",
    "felizmente", "praticamente", "varios", "varias", "todos", "todas", "muito", "pouco", "talvez", "inclusive", "afinal", "enfim",
    "jamais", "tambem", "ser", "ter", "ver", "dar", "ler", "ir", "toda", "todo", "voar", "correr", "so", "ja", "nem", "mais", "menos", "seu", "sua", "seus", "suas", "nesse", "nessa", "neste", "nesta", "dessa", "desse"}
_SENT_START = {"nao", "voce", "voces", "sabia", "imagine", "existe", "existem", "foi", "era", "ele", "ela", "eles", "elas", "sera", "veja", "olha", "saiba", "conheca", "descubra", "pois", "entao", "ate", "quando", "mas", "depois", "antes", "entao", "agora", "hoje", "ainda", "nunca", "sempre", "porque", "como", "onde", "essa", "esse", "este", "esta", "isso", "aqui", "ali", "tudo", "nada", "muitos", "muitas", "poucos", "alguns", "cada", "outro", "outra", "mesmo", "apenas", "logo", "assim"}


def _only_sentence_start(text: str, w: str) -> bool:
    """'Não se assuste...': palavra isolada em maiúscula só no início de frase não é nome; nome real aparece em maiúscula no meio da frase também."""
    hits = [m.start() for m in re.finditer(r"(?<![\wÀ-ú])" + re.escape(w) + r"(?![\wÀ-ú])", text or "")]
    return bool(hits) and all(not (text[:i].rstrip()) or text[:i].rstrip()[-1] in ".!?:;\"'“(\n-—" for i in hits)


def _sentence_word(w: str, at_start: bool = False) -> bool:
    """Palavra gramatical/verbo PT capitalizado só por abrir frase. Nomes reais ("Cometa", "Humano", "Will") passam."""
    n = _norm(w)
    if n in _FUNC_WORDS or n in _SENT_START:
        return True
    return at_start and len(n) > 3 and bool(_PT_VERB_END.search(n)) and n not in _NAME_KEEP


# Nomes reais que terminam como verbo/advérbio (evita falsos negativos do sufixo verbal).
_NAME_KEEP = {"thor", "victor", "vitor", "heitor", "igor", "junior", "oscar", "cesar", "edgar", "omar", "baltazar", "mar", "vader",
    "spider", "joker", "lucifer", "sniper", "hunter", "silver", "oliver", "walter", "peter", "parker", "baker", "carter", "flor",
    "astor", "dior", "ivar", "kar", "pikachu", "goku", "sasuke", "itachi", "ichigo", "luffy", "zoro", "naruto", "dio", "maria",
    "julia", "sofia", "lucia", "patricia", "claudia", "silvia", "gloria", "lidia", "virginia", "valeria", "amelia", "emilia",
    "alicia", "cecilia", "natalia", "olivia", "ofelia", "georgia", "pandora", "mia", "lia", "tia", "dalia", "india", "bolivia",
    "colombia", "russia", "siberia", "bahia", "jamaica", "cidade", "alvorada", "brado", "prado", "machado", "conrado", "eduardo",
    "ricardo", "leonardo", "bernardo", "gerardo", "fernando", "orlando", "rolando", "armando", "rolando", "alado", "toledo",
    "acevedo", "ido", "cupido", "lou", "bou", "neymar", "kylian", "amar", "pilar", "guimar", "almir", "vladimir", "yamir",
    "samir", "nadir", "jair", "moacir", "altair", "emir", "bashir", "kashmir", "dior", "condor", "meruem", "netero", "gon",
    "killua", "toguro", "togashi", "humano", "humana", "cometa", "flash", "superman", "batman"}


def name_phrases(text: str) -> list[str]:
    """Nomes próprios reais (pessoa/obra) preservando caixa: sequências de palavras capitalizadas, sem seleções/clubes nem
    palavras genéricas (World Cup, Copas, Mundo). Nunca usa o título do vídeo."""
    out = []
    for m in re.finditer(r"(?:\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wÀ-ú'-]+(?:\s+(?:de|da|do|dos|das|e)?\s*)?)+", text or ""):
        words = [w for w in re.split(r"\s+", m.group(0).strip()) if w]
        _pre = (text or "")[:m.start()].rstrip()
        _start = not _pre or _pre[-1] in ".!?:;\"'“(\n-—"
        while words and _start and _sentence_word(words[0], True):
            words = words[1:]
        cur = []
        for w in words + [None]:
            if w is not None and w[0].isupper() and _norm(w) not in _NAME_STOP and _norm(w) not in _TEAM_WORDS and _norm(w) not in OBJECT_WORDS and len(w) > 2:
                cur.append(w)
                continue
            while cur and _sentence_word(cur[0]):
                cur = cur[1:]
            if cur and (len(cur) > 1 or (_norm(cur[0]) not in _SENT_START)):
                out.append(" ".join(cur))
            cur = []
    # "Leon Goretzka Schalke" / "Betty Faria Pecado Capital": só nome+sobrenome é a pessoa; o resto (clube, novela) é contexto.
    people, context = [], []
    for ph in out:
        # Recognized identities delimit adjacent characters; never split an unknown
        # real person's compound name merely because its words are capitalized.
        known = sorted({a for group, _ in ENTITY_ALIASES for a in group}, key=len, reverse=True)
        pattern = r"(?<!\w)(?:" + "|".join(re.escape(a) for a in known) + r")(?!\w)"
        matches = list(re.finditer(pattern, _norm(ph)))
        if matches:
            cursor = 0
            for match in matches:
                prefix = ph[cursor:match.start()].strip()
                if prefix:
                    people.append(prefix)
                people.append(ph[match.start():match.end()])
                cursor = match.end()
            suffix = ph[cursor:].strip()
            if suffix:
                context.append(suffix)
            continue
        ws = ph.split()
        if len(ws) >= 4 or (len(ws) == 3 and _norm(ws[-1]) in CLUB_WORDS):
            people.append(" ".join(ws[:2]))
            context.append(" ".join(ws[2:]))
        else:
            people.append(ph)
    return list(dict.fromkeys(people + context))


def scene_context(sc: dict, q: str | None = None) -> dict:
    """Entidade principal, contexto histórico (anos, seleções/clubes, obras) e termos visuais da cena original."""
    vq = sc.get("visual_query") or q or ""
    narr = sc.get("narration") or ""
    extra = " ".join(str(sc.get(k) or "") for k in ("caption", "visual_description"))
    full = f"{vq} {narr} {extra}"
    # Preserve compound names from the narration when a query was lowercased upstream.
    names = name_phrases(vq)
    if not names and not (_toks(vq) & OBJECT_WORDS):  # busca de objeto/lugar não herda o ator da fala
        names = name_phrases(narr)
    fn = _norm(full)
    years = set(re.findall(r"\b(19[3-9]\d|20[0-4]\d)\b", full))
    for k, y in _SPELLED_YEARS.items():
        if k in fn:
            years.add(y)
    teams = {key for key, vs in TEAMS.items() if any(_has(fn, _toks(full), v) for v in vs)}
    kws = [w for w in re.findall(r"[a-z0-9]+", _norm(vq)) if len(w) > 2 and w not in _GENERIC_Q and not any(w in _norm(n).split() for n in names) and w not in _TEAM_WORDS]
    return {"names": names, "years": years, "teams": teams, "keywords": list(dict.fromkeys(kws)), "query": vq}


def commercial_reason(url: str, page: str | None, text: str) -> str | None:
    """'commercial_domain' | 'ecommerce_result' | 'watermark' | None."""
    hosts = " ".join((urlparse(u).netloc or "").lower() for u in (url or "", page or "") if u)
    if any(d in hosts for d in COMMERCIAL_DOMAINS):
        return "commercial_domain"
    if any(d in hosts for d in WATERMARK_DOMAINS):
        return "watermark"
    if page and _PRODUCT_URL.search(urlparse(page).path + ("?" + urlparse(page).query if urlparse(page).query else "")):
        return "ecommerce_result"
    if _COMMERCE_TXT.search(_norm(text or "") + " " + (text or "")):
        return "ecommerce_result"
    return None


def relevance(cand: dict, ctx: dict, category: str | None = None) -> dict:
    """Avalia um candidato ANTES de baixar/registrar. Retorna {ok, score, match: exact|generic, reason}.
    Sinais vêm só do metadado real (título, descrição, página, URL); sem metadado não há relevância comprovada."""
    url, page = cand.get("url") or "", cand.get("page") or ""
    text = cand.get("text") or ""
    meta = " ".join([text, re.sub(r"[-_/.+%]", " ", urlparse(page).path if page else ""), re.sub(r"[-_/.+%]", " ", urlparse(url).path)])
    tn, tk = _norm(meta), _toks(meta)
    why = commercial_reason(url, page, text)
    if why:
        return {"ok": False, "score": 0, "match": None, "reason": why}
    if _OFFTOPIC_TXT.search(meta) or _OFFTOPIC_TXT.search(tn):
        return {"ok": False, "score": 0, "match": None, "reason": "wrong_category"}
    # A confirmed full identity must not be rejected just because a news title also says
    # "presidente", "ator" or "jogador" (the person being interviewed).
    lead = [p for p in _norm(ctx["names"][0]).split() if len(p) > 2] if ctx["names"] else []
    full_identity = bool(lead) and all(p in tk for p in lead)
    if category and not (category == "jornalista" and full_identity):
        ok, _w = result_ok(text, ctx["names"], category)
        if not ok:
            return {"ok": False, "score": 0, "match": None, "reason": "wrong_category"}
    # Contexto: anos e seleções/clubes da cena; conflitos (outro clube / outra época) são rejeição histórica.
    ctx_hits = 0
    ctx_hits += sum(1 for y in ctx["years"] if y in tk)
    ctx_hits += sum(1 for t in ctx["teams"] if any(_has(tn, tk, v) for v in TEAMS[t]))
    other_teams = {key for key, vs in TEAMS.items() if key not in ctx["teams"] and any(_has(tn, tk, v) for v in vs)}
    other_years = {y for y in re.findall(r"\b(19[3-9]\d|20[0-4]\d)\b", meta) if ctx["years"] and all(abs(int(y) - int(c)) > 2 for c in ctx["years"])}
    kw_hits = 0
    for k in ctx["keywords"]:
        if any(_has(tn, tk, s) for s in SYNONYMS.get(k, (k,))):
            kw_hits += 1
    score, ent = 0, None
    if ctx["names"]:
        if lead and all(p in tk for p in lead):
            ent = "full"
        elif lead and lead[-1] in tk:
            ent = "surname"
        # Never accept only a first name plus profession/context: Eduardo Saverin
        # cannot satisfy Eduardo Oinegue, even in an article about television.
        for n in ctx["names"][1:]:  # obra/personagem/2º nome contam como contexto
            parts = [p for p in _norm(n).split() if len(p) > 2]
            if parts and all(p in tk for p in parts):
                ctx_hits += 1
        if not ent:
            return {"ok": False, "score": 0, "match": None, "reason": "entity_mismatch"}
        score = {"full": 6, "surname": 4}[ent] + 2 * ctx_hits + kw_hits
    else:
        score = kw_hits + 2 * ctx_hits
        if kw_hits + ctx_hits < 2:  # cena sem nome: exige ao menos 2 termos distintos da cena (com sinônimos)
            return {"ok": False, "score": score, "match": None, "reason": "zero_relevance" if score == 0 else "context_mismatch"}
    needs_ctx = bool(ctx["years"] or ctx["teams"])
    if needs_ctx and not ctx_hits and (other_teams or other_years):
        return {"ok": False, "score": score, "match": None, "reason": "historical_mismatch"}
    if score < (MIN_RELEVANCE if ctx["names"] else 2):
        return {"ok": False, "score": score, "match": None, "reason": "zero_relevance" if score == 0 else "context_mismatch"}
    match = "exact" if (not needs_ctx or ctx_hits) else "generic"
    return {"ok": True, "score": score, "match": match, "reason": f"{ent or 'keywords'}:{score}:{match}"}


# Explicit, contextual identities, never substring-based aliases or guessed real names.
ENTITY_ALIASES = (
    (("doctor strange", "doutor estranho", "stephen strange"), ("marvel", "mcu", "avengers", "vingadores", "multiverse", "multiverso")),
    (("sinister strange", "strange corrompido", "versao corrompida"), ("marvel", "multiverse", "multiverso", "doctor strange", "doutor estranho")),
    (("scarlet witch", "feiticeira escarlate", "wanda", "wanda maximoff"), ("marvel", "mcu", "multiverse", "multiverso")),
    (("thanos",), ("marvel", "mcu", "avengers", "vingadores")),
    (("hulk", "bruce banner"), ("marvel", "mcu", "avengers", "vingadores")),
    (("wong",), ("marvel", "doctor strange", "doutor estranho")),
    (("america chavez", "américa chavez"), ("marvel", "multiverse", "multiverso")),
    (("dormammu",), ("marvel", "doctor strange", "doutor estranho")),
    (("gargantos",), ("marvel", "doctor strange", "doutor estranho")),
    (("spider-man", "homem-aranha", "peter parker"), ("marvel", "mcu")),
    (("batman", "bruce wayne"), ("dc", "gotham", "justice league")),
    (("thor", "deus do trovao", "god of thunder"), ("marvel", "avengers", "vingadores", "mcu")),
    (("iron man", "homem de ferro", "tony stark"), ("marvel", "avengers", "vingadores", "mcu")),
    (("wolverine", "logan"), ("marvel", "x-men", "x men")),
    (("superman", "clark kent", "homem de aco"), ("dc", "krypton", "justice league")),
    (("homelander", "capitao patria"), ("the boys",)),
    (("human comet", "cometa humano"), ("dc", "justice society")),
    (("hunter x hunter", "hxh"), ("anime", "manga", "hunter x hunter")),
    (("avengers infinity war", "vingadores guerra infinita", "infinity war"), ("marvel", "mcu", "avengers")),
)
ACTION_GROUPS = (
    ("fight", "fighting", "battle", "combat", "luta", "lutar", "lutando", "batalha"),
    ("fly", "flying", "flight", "voar", "voando", "voo"),
    ("hold", "holding", "wield", "wielding", "segurar", "segurando", "empunha"),
    ("run", "running", "correr", "correndo"),
    ("goal", "scoring", "gol", "marcando"),
    ("sign", "signing", "assinar", "assinando"),
)


def contextual_entities(entity: str, context: str) -> list[str]:
    """Expand only whole identities within an explicitly supported universe."""
    out = [entity] if entity else []
    en, et = _norm(entity), _toks(entity)
    cn, ct = _norm(context), _toks(context)
    for aliases, universe in ENTITY_ALIASES:
        if any(_norm(entity) == _norm(a) for a in aliases) and any(_has(cn, ct, u) for u in universe):
            out.extend(aliases)
    return list(dict.fromkeys(out))


def video_candidate_relevance(candidate: dict, sc: dict, q: str) -> dict:
    """Three metadata outcomes. Eligible permits inspection, never proves pixels.
    Missing secondary words are not contradictions; scores only rank candidates
    after mandatory identity/context and negative-content gates.
    """
    direction = sc.get("_direction") or sc.get("direction") or {}
    context = " ".join(str(x or "") for x in (q, sc.get("narration"), sc.get("_topic"),
                        sc.get("visual_description"), direction.get("visual_description")))
    ctx = scene_context(sc, q)
    names = ctx["names"] or name_phrases(q)
    meta = " ".join(str(candidate.get(k) or "") for k in ("title", "description"))
    mn, mt = _norm(meta), _toks(meta)
    cn, ct = _norm(context), _toks(context)
    score, tags, evidence = 0, [], []
    def result(status, reason):
        return {"ok": status == "eligible", "status": status, "reason": reason,
                "score": score, "tags": tags, "evidence": evidence, "visual_verified": False}
    if commercial_reason("", None, meta):
        return result("rejected", "commercial")
    prohibited = r"\b(review|podcast|interview|entrevista|react|reaction|gameplay|walkthrough|gaming|trailer|recap|ranking|listicle|essay|ensaio|teoria|theory|sem spoilers|no spoilers|making of|behind the scenes|speedart|tribute)\b|\bwhat if\b|\btop\s+\d+\b|\bis the reason\b"
    if re.search(prohibited, mn):
        return result("rejected", "prohibited_format")
    if not names:
        return result("inconclusive", "entity_unresolved")
    aliases = contextual_entities(names[0], context)
    identity = any(_has(mn, mt, a) for a in aliases)
    # Explicit foreign franchises are negative evidence, unlike an omitted MCU label.
    franchises = (("marvel", "mcu", "avengers", "vingadores"), ("dc", "justice league", "gotham", "krypton"), ("the boys",))
    expected = [g for g in franchises if any(_has(cn, ct, a) for a in g)]
    foreign = [g for g in franchises if g not in expected and any(_has(mn, mt, a) for a in g)]
    if expected and foreign and not any(_has(mn, mt, a) for g in expected for a in g):
        return result("rejected", "universe_or_work_mismatch")
    # An explicit vs-confrontation with a different participant is not a generic
    # absence of secondary words. Use title only; descriptions may mention cameos.
    title = _norm(candidate.get("title") or "")
    if re.search(r"\b(vs|versus|contra)\b", title):
        participants = [g for g, _ in ENTITY_ALIASES[:12] if any(_has(title, _toks(title), a) for a in g)]
        planned = [g for g in participants if any(_has(cn, ct, a) for a in g)]
        if len(participants) >= 2 and planned and any(g not in planned for g in participants):
            if not identity:
                return result("rejected", "clash_mismatch")
            return result("inconclusive", "different_confrontation")
    works = (("infinity war", "avengers infinity war", "vingadores guerra infinita", "vingadores guerra de infinita"),
             ("multiverse of madness", "multiverse madness", "multiverso da loucura", "multiverso loucura"),
             ("avengers endgame", "vingadores ultimato"))
    locations = (("titan", "tita", "titã"), ("sanctum", "sanctum sanctorum"), ("darkhold",), ("dormammu",))
    work_hit = any(any(_has(cn, ct, a) for a in g) and any(_has(mn, mt, a) for a in g) for g in works)
    event_hit = any(any(_has(cn, ct, a) for a in g) and any(_has(mn, mt, a) for a in g) for g in locations)
    # Known event + exact work + matching planned battle can establish textual
    # eligibility without a protagonist literal. Generic franchise words cannot.
    battle = any(_has(cn, ct, a) for a in ACTION_GROUPS[0]) and any(_has(mn, mt, a) for a in ACTION_GROUPS[0])
    if not identity and not (work_hit and event_hit and battle):
        return result("rejected", "entity_mismatch")
    if identity:
        score += 6
        evidence.append("identity")
    if work_hit:
        score += 3
        evidence.append("specific_work")
    if event_hit:
        score += 3
        evidence.append("scene_event")
    action = " ".join(str(x or "") for x in (q, direction.get("action"), sc.get("visual_description")))
    an, at = _norm(action), _toks(action)
    actions = [g for g in ACTION_GROUPS if any(_has(an, at, w) for w in g)]
    action_hit = any(_has(mn, mt, w) for g in actions for w in g)
    if action_hit:
        score += 2
        evidence.append("action")
    if actions and re.search(r"\b(portrait|retrato|static image|foto)\b", mn):
        return result("rejected", "action_mismatch")
    objects = (_toks(q) | _toks(action)) & OBJECT_WORDS
    object_hit = bool(objects & mt)
    if object_hit:
        score += 1
        evidence.append("object")
    if objects and not object_hit and mt & OBJECT_WORDS:
        return result("inconclusive", "object_context_uncertain")
    if ctx["years"] & mt:
        score += 1
        evidence.append("year")
    compilation = r"\b(compilation|all powers|best (?:fight )?scenes|moments|melhores lutas|pack de cenas|melhores momentos|edits|deleted scenes)\b|\blutas\s+habilidades\s+magias"
    if re.search(compilation, " ".join(re.findall(r"[a-z0-9]+", mn))):
        tags.append("compilation_risk")
        score -= 3
        return result("inconclusive", "compilation_risk")
    if actions and re.search(r"\b(conversando|talking|conversation|dialogue)\b", mn) and not action_hit:
        return result("inconclusive", "action_context_uncertain")
    # Opaque nicknames need corroboration; literal compound identities do not
    # need every prop/action/year repeated in the title.
    literal = _has(mn, mt, names[0])
    distinctive = any(_has(mn, mt, a) for a in aliases if a in ("doctor strange", "doutor estranho", "stephen strange", "sinister strange", "scarlet witch", "feiticeira escarlate", "homem-aranha", "spider-man"))
    if identity and not literal and not distinctive and not (work_hit or event_hit or action_hit and any(_has(mn, mt, a) for g in expected for a in g)):
        return result("inconclusive", "context_unproven")
    return result("eligible", "metadata_eligible_not_visual_approval")


def scene_queries(ctx: dict, q: str = "") -> list[str]:
    """Buscas progressivas ligadas à cena: exata → entidade+contexto → entidade+sinônimos → entidade+categoria →
    contexto amplo da cena. Nunca usa palavras do título nem troca a entidade."""
    vq = (ctx.get("query") or q or "").strip()
    names, years = ctx["names"], sorted(ctx["years"])
    teams = [TEAMS[t][0] for t in sorted(ctx["teams"])]
    kws = ctx["keywords"]
    out = [vq]
    if names:
        lead = names[0]
        cx = " ".join([*teams[:1], *years[:1]]).strip()
        if cx:
            out.append(f"{lead} {cx}")
        if len(names) > 1:
            out.append(f"{lead} {names[1]}")
        if kws:
            out.append(f"{lead} {' '.join(kws[:2])}")
        out.append(lead)
    else:
        base = " ".join([*teams[:1], *years[:1]]).strip()
        pt = [SYNONYMS[k][1] if k in SYNONYMS and len(SYNONYMS[k]) > 1 else k for k in kws[:3]]
        if base and kws:
            out.append(f"{base} {' '.join(kws[:3])}")
        if pt:
            out.append(" ".join(([base] if base else []) + pt))
        if base:
            out.append(f"{base} {'futebol' if any(k in ('football', 'soccer', 'futebol') for k in kws) else ' '.join(kws[:1])}".strip())
    seen, res = set(), []
    for x in out:
        k = _norm(x).strip()
        if k and k not in seen:
            seen.add(k)
            res.append(" ".join(x.split()))
    return res[:5]


def canonical_source(value) -> str:
    """Identidade única da fonte: variações do mesmo endereço (watch/shorts/youtu.be, www, rastreadores) viram uma chave."""
    from urllib.parse import urlsplit
    s = str(value or "").strip()
    m = re.match(r"^(yt|tt):([\w-]+)", s)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|embed/|live/)|youtu\.be/)([\w-]{11})", s)
    if m:
        return "yt:" + m.group(1)
    m = re.search(r"tiktok\.com/[^?#]*?/video/(\d+)", s)
    if m:
        return "tt:" + m.group(1)
    if "://" not in s:
        return s
    p = urlsplit(s)
    query = "&".join(sorted(kv for kv in p.query.split("&") if kv and not re.match(r"(?i)(utm_\w+|fbclid|gclid|ref|si|feature)=", kv)))
    return p.netloc.lower().removeprefix("www.") + p.path.rstrip("/") + ("?" + query if query else "")
