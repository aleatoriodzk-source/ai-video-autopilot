"""Small deterministic PT→EN visual vocabulary, not a general-purpose translator."""
import re
from selection_rules import name_phrases, _norm

TRANSLATIONS = {
    "capitão américa": "Captain America", "homem-aranha": "Spider-Man",
    "homem de ferro": "Iron Man", "cometa humano": "Human Comet",
    "vingadores ultimato": "Avengers Endgame", "vingadores guerra infinita": "Avengers Infinity War",
    "vingadores": "Avengers", "liga da justiça": "Justice League",
    "dragon ball": "Dragon Ball", "hunter x hunter": "Hunter X Hunter",
    "desfere golpe": "striking", "desferindo golpe": "striking", "segurando": "holding",
    "segurou": "holding", "voando": "flying", "voar": "flying", "lutando": "fighting",
    "lutar": "fighting", "correndo": "running", "correr": "running",
    "transformando": "transforming", "transformação": "transformation",
    "escudo": "shield", "martelo": "hammer", "ônibus": "bus", "espada": "sword",
    "armadura": "armor", "cidade": "city", "batalha": "battle", "luta": "fight",
    "alta velocidade": "high speed", "salvando": "saving", "resgatando": "rescuing",
    "gol": "goal", "estádio": "stadium", "avião": "airplane",
}
INTERNATIONAL = re.compile(r"(?i)\b(marvel|dc|comics|avengers|endgame|thor|batman|superman|naruto|anime|"
                           r"dragon ball|one piece|hunter x hunter|captain america|spider-man|human comet|"
                           r"iron man|fighting|flying|holding|running|scene|shield)\b")


def english_context(text: str) -> str:
    """Keep only translated visual terms, proper identities and years; never a PT sentence."""
    out = []
    remaining = text
    for pt, en in sorted(TRANSLATIONS.items(), key=lambda item: -len(item[0])):
        pattern = r"(?<!\w)" + re.escape(_norm(pt)) + r"(?!\w)"
        if re.search(pattern, _norm(remaining)):
            out.append(en)
            remaining = re.sub(re.escape(pt), " ", remaining, flags=re.I)
    out.extend(name_phrases(remaining))
    out.extend(re.findall(r"\b(?:19|20)\d{2}\b", text))
    return " ".join(dict.fromkeys(out))


def translate_known(text: str) -> str:
    for pt, en in sorted(TRANSLATIONS.items(), key=lambda item: -len(item[0])):
        text = re.sub(r"(?<!\w)" + re.escape(pt) + r"(?!\w)", en, text, flags=re.I)
    return text