"""Bloco 2: consultas sem aspas falsas, entidades reais preservadas, termos negativos por nicho."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from selection_rules import name_phrases
import visuals as v

VERBS = ["Quantos Voar", "Aparecer", "Ser", "Lutar", "Olhar", "Desaparecer", "Cruzar", "Contudo Ficar", "Infelizmente Desvanecer"]


def test_sentence_start_verbs_are_not_entities():
    for w in VERBS:
        assert name_phrases(f"{w} sobre a cidade.") == [], w


def test_real_entities_preserved():
    assert "Cometa Humano" in name_phrases("O Cometa Humano voa mais rápido.")
    assert "Will Harris" in name_phrases("Will Harris criou o herói.")
    assert "Barry Allen" in name_phrases("Barry Allen corre.")
    assert "Betty Faria" in name_phrases("Betty Faria em Pecado Capital")


def test_no_blind_quotes_on_common_words():
    for s in v._yt_searches("Quantos Voar Human Comet flying"):
        assert '"Quantos' not in s and '"Voar' not in s
    assert '"Human Comet"' in v._yt_searches("Human Comet flying DC Comics")[0]


def test_scene_query_drops_pt_verbs():
    sc = {"narration": "Quantos segundos o Cometa Humano aguentaria voar?", "visual_query": "Human Comet flying at high speed DC Comics",
          "_direction": {"action": "Voar pela cidade em alta velocidade"}}
    q = v.scene_query(sc)
    assert "Voar" not in q and "Quantos" not in q
    assert q.startswith("Human Comet flying") and "DC Comics" in q


def test_comics_niche_allows_animation():
    assert v.anim_niche("Por que o herói da DC Cometa Humano foi esquecido nas HQs?")
    s = v._yt_searches("Human Comet flying", anim_ok=True)[0]
    assert "-anime" not in s and "-animation" not in s and "-interview" in s
    assert not v.banned_title(True).search("human comet animated series")
    assert v.banned_title(True).search("human comet toy unboxing")


def test_documentary_niche_keeps_animation_blocked():
    for t in ("Crime real que chocou o Brasil", "Neymar na Copa de 2014", "Notícias do dia"):
        assert not v.anim_niche(t), t
    s = v._yt_searches("Neymar goal 2014", anim_ok=False)[0]
    assert "-anime" in s and "-cartoon" in s
    assert v.banned_title(False).search("neymar cartoon animation")


def test_block1_protections_still_present():
    src = (pathlib.Path(__file__).parent / "visuals.py").read_text(encoding="utf-8")
    assert 'ps.get("video_only") is True' in src
    assert "free_master_shot" in src and "master_exhausted" in src
    assert 'or master["shots"]' not in src
