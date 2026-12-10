"""Bloco 3: qualidade técnica não equivale a relevância semântica."""
from pathlib import Path
from types import SimpleNamespace
import pytest
import visuals
from selection_rules import contextual_entities, video_candidate_relevance, name_phrases


def test_alias_requires_universe():
    assert "logan" in contextual_entities("Wolverine", "Marvel X-Men")
    assert contextual_entities("Wolverine", "documentary") == ["Wolverine"]


def test_real_names_not_expanded_or_substring_matched():
    assert contextual_entities("Victor Hunter", "anime") == ["Victor Hunter"]
    assert not video_candidate_relevance({"title": "Victor Hunterson signing"},
        {"visual_query": "Victor Hunter signing"}, "Victor Hunter signing")["ok"]


def _thor(title):
    return video_candidate_relevance({"title": title},
        {"visual_query": "Thor fighting", "_topic": "Marvel"}, "Thor fighting")


def test_alias_with_universe_and_action_is_only_metadata_eligible():
    result = _thor("God of Thunder Marvel fighting")
    assert result["ok"]
    assert result["visual_verified"] is False


def test_alias_alone_cannot_approve():
    assert _thor("God of Thunder")["ok"] is False


def test_wrong_universe_rejected():
    assert _thor("Thor DC fighting")["reason"] == "universe_or_work_mismatch"


def test_missing_action_rejected():
    assert _thor("Thor Marvel portrait")["reason"] == "action_mismatch"


def test_object_context_required():
    assert not video_candidate_relevance({"title": "Thor Marvel holding shield"},
        {"visual_query": "Thor holding Stormbreaker", "_topic": "Marvel"},
        "Thor holding Stormbreaker")["ok"]


def test_all_incompatible_candidates_stop_before_download(tmp_path, monkeypatch):
    monkeypatch.setattr(visuals, "_yt_searches", lambda *a: ["fixture"])
    monkeypatch.setitem(visuals._YT_CACHE, "fixture", [{"id": "bad", "title": "Thor DC fighting", "duration": 20}])
    def no_download(*a, **kw):
        raise AssertionError("irrelevant candidate downloaded")
    monkeypatch.setattr(visuals, "_ytdlp", no_download)
    runner = SimpleNamespace(log=lambda *a: None)
    assert visuals.youtube_clip(runner, {}, "Thor fighting", {"visual_query": "Thor fighting", "_topic": "Marvel"},
        tmp_path / "clip.mp4", set()) is None


def _window(monkeypatch, ys, ds, lo, hi, need=2):
    text = "\n".join(f"lavfi.signalstats.{k}={v}" for k, values in
                     (("YAVG", ys), ("YDIF", ds), ("YMIN", lo), ("YMAX", hi)) for v in values)
    monkeypatch.setattr(visuals, "_subprocess", lambda *a, **kw: SimpleNamespace(stderr=text, returncode=0))
    return visuals._best_window(Path("fixture.mp4"), need)


def test_cinematic_darkness_with_detail_is_preserved(monkeypatch):
    assert _window(monkeypatch, [17]*8, [.05]*8, [16]*8, [60]*8) == 0


def test_low_motion_is_not_a_frozen_frame(monkeypatch):
    assert _window(monkeypatch, [80]*8, [.02]*8, [20]*8, [150]*8) == 0


def test_real_black_is_rejected(monkeypatch):
    assert _window(monkeypatch, [16]*8, [.02]*8, [16]*8, [16]*8) is None


def test_frozen_image_is_rejected(monkeypatch):
    assert _window(monkeypatch, [80]*8, [0]*8, [20]*8, [150]*8) is None


def test_short_clip_cannot_fill_full_scene(monkeypatch):
    assert _window(monkeypatch, [80]*4, [2]*4, [20]*4, [150]*4) is None


def test_chooses_valid_window_after_black_intro(monkeypatch):
    assert _window(monkeypatch, [16]*8+[80]*8, [0]*8+[2]*8,
                   [16]*8+[20]*8, [16]*8+[150]*8) >= 1.5


# User-supplied metadata, not a claim about decoded frames or current YouTube titles.
REAL_CANDIDATES = [
    ("Nw1wkhDdBIM", "doctor strange in the multiverse of madness edits", "darkhold", "inconclusive"),
    ("jirPpJBh3Fc", "Doutor Estranho Luta Contra Sua Versão Corrompida", "darkhold", "eligible"),
    ("W9CzsdUIG1k", "Wanda Vs Os Illuminatis", "darkhold", "rejected"),
    ("LhPU5E5e95U", "Doutor Estranho, Wong e América Chavez vs Gargantos", "darkhold", "inconclusive"),
    ("QLHMzn1szlc", "Doutor Estranho no Multiverso da Loucura sem Spoilers", "darkhold", "rejected"),
    ("JHXawhiHiZ8", "Doutor Estranho Zumbi vs Wanda", "wanda", "eligible"),
    ("cOf7iBtSz-k", "Doutor Estranho vs Doutor Estranho", "darkhold", "eligible"),
    ("ThnXbBZ9Wgg", "Wanda Captures America Chavez", "darkhold", "rejected"),
    ("oI-AXFaYrbA", "Feiticeira Escarlate e Doutor Estranho conversando", "wanda", "inconclusive"),
    ("wGKawY2krcU", "Batalha em Titan, Vingadores: Guerra Infinita", "titan", "eligible"),
    ("RAM2qorNwTU", "Doutor Estranho: lutas, habilidades, magias e feitiços", "titan", "inconclusive"),
    ("TJ-mmsrXPkE", "Thanos vs Hulk", "titan", "rejected"),
    ("xq5WUkCZYbQ", "What If Doctor Strange Was Reborn With His Memories?", "titan", "rejected"),
    ("SocJ95sdMKs", "Doctor Strange All Powers and Best Fight Scenes Compilation", "titan", "inconclusive"),
    ("5iVkecaRMHk", "What If Star-Lord Never Punched Thanos?", "titan", "rejected"),
    ("8FaLGIKhQY4", "Doctor Doom Is The Reason Doctor Strange Saw Only One Universe Where The Avengers Won", "titan", "rejected"),
    ("xkhdvMCIOG8", "Avengers: Infinity War Blu-Ray Official Trailer", "titan", "rejected"),
    ("Nn0y7Yq0XtQ", "Top 10 Avengers Who Could Beat Thanos Solo", "titan", "rejected"),
    ("lXmenOZArts", "Doctor Strange deleted scenes compilation", "dormammu", "inconclusive"),
]


def real_scene(kind):
    queries = {
        "darkhold": "Doctor Strange Sinister Strange fight Darkhold Multiverse of Madness",
        "wanda": "Doctor Strange Wanda magic fight Darkhold Multiverse of Madness",
        "titan": "Doctor Strange Thanos Titan battle Avengers Infinity War",
        "dormammu": "Doctor Strange Dormammu bargain scene",
    }
    return {"visual_query": queries[kind], "_topic": "Marvel Doctor Strange"}


@pytest.mark.parametrize("vid,title,kind,status", REAL_CANDIDATES, ids=[c[0] for c in REAL_CANDIDATES])
def test_real_candidate_matrix(vid, title, kind, status):
    sc = real_scene(kind)
    result = video_candidate_relevance({"id": vid, "title": title}, sc, sc["visual_query"])
    assert result["status"] == status, result
    assert result["ok"] is (status == "eligible")
    assert result["visual_verified"] is False
    if vid == "SocJ95sdMKs":
        assert "compilation_risk" in result["tags"]


@pytest.mark.parametrize("text,expected", [
    ("Thanos Doctor Strange", ["Thanos", "Doctor Strange"]),
    ("Scarlet Witch, Stephen Strange e Sinister Strange", ["Scarlet Witch", "Stephen Strange", "Sinister Strange"]),
    ("Homem-Aranha e Feiticeira Escarlate", ["Homem-Aranha", "Feiticeira Escarlate"]),
    ("Victor Hunter", ["Victor Hunter"]),
])
def test_compound_and_adjacent_entities(text, expected):
    assert name_phrases(text) == expected


def test_aliases_are_separate_and_contextual():
    assert "stephen strange" in contextual_entities("Doutor Estranho", "Marvel")
    assert contextual_entities("Thanos Doctor Strange", "Marvel") == ["Thanos Doctor Strange"]
    sc = real_scene("darkhold")
    assert video_candidate_relevance({"title": "Stephen Strange fight"}, sc, sc["visual_query"])["status"] == "eligible"


@pytest.mark.parametrize("title", ["Marvel 4K Scene", "Avengers MCU", "Thanos vs Hulk", "Superman DC fight",
    "Doctor Strange review", "Doctor Strange podcast", "Doctor Strange gameplay", "Doctor Strange trailer",
    "Doctor Strange reaction", "Doctor Strange movie recap", "Doctor Strange theory"])
def test_negative_boundaries(title):
    sc = real_scene("titan")
    assert video_candidate_relevance({"title": title}, sc, sc["visual_query"])["status"] == "rejected"


@pytest.mark.parametrize("title", ["Doctor Strange", "Doutor Estranho luta", "Sinister Strange Doctor Strange fight"])
def test_short_identity_titles_do_not_require_every_secondary_word(title):
    sc = real_scene("darkhold")
    assert video_candidate_relevance({"title": title}, sc, sc["visual_query"])["status"] == "eligible"


def test_event_without_protagonist_requires_exact_work_and_event():
    sc = real_scene("titan")
    for title in ("Titan battle Marvel", "Battle Avengers Infinity War", "Titan Avengers Infinity War"):
        assert not video_candidate_relevance({"title": title}, sc, sc["visual_query"])["ok"]
    assert video_candidate_relevance({"title": "Titan battle Avengers Infinity War"}, sc, sc["visual_query"])["ok"]


def test_inconclusive_compilation_never_downloaded(tmp_path, monkeypatch):
    monkeypatch.setattr(visuals, "_yt_searches", lambda *args: ["compilation-fixture"])
    monkeypatch.setitem(visuals._YT_CACHE, "compilation-fixture", [{"id": "SocJ95sdMKs", "title": REAL_CANDIDATES[13][1], "duration": 25}])
    monkeypatch.setattr(visuals, "_ytdlp", lambda *args: pytest.fail("inconclusive candidate downloaded"))
    sc = real_scene("titan")
    used = set()
    assert visuals.youtube_clip(SimpleNamespace(log=lambda *args: None), {}, sc["visual_query"], sc, tmp_path / "clip.mp4", used) is None
    assert used == set()


@pytest.mark.parametrize("base,action,narration,required,forbidden", [
    ("Doctor Strange casting spells New York movie scene", "Conjura Nova Iorque Doutor Estranho Terra", "Abre olhos assustado mutação sofrida", ["Doctor Strange", "casting spells", "New York"], ["Conjura", "Terra", "olhos", "sofrida"]),
    ("Doctor Strange Thanos Titan battle Avengers Infinity War", "Doctor Strange corpo usando portais místicos", "Elimina Thanos", ["Doctor Strange", "Thanos", "Titan", "Infinity War"], ["corpo", "usando", "Elimina"]),
    ("Batman fighting Superman DC", "Batman lutando com armadura", "Caminha câmera seriedade", ["Batman", "Superman", "armor"], ["lutando", "Caminha", "seriedade"]),
    ("Naruto anime fighting", "Naruto correndo pela cidade", "Discutem", ["Naruto", "running", "city"], ["correndo", "cidade", "Discutem"]),
    ("Silvio Santos apresentador televisão", "Silvio Santos no palco 1980", "Silvio Santos apresenta", ["Silvio Santos", "palco", "1980"], ["stage"]),
    ("Neymar futebol brasileiro gol 2014", "Neymar no estádio brasileiro", "Neymar marca gol", ["Neymar", "futebol", "2014"], ["soccer"]),
])
def test_clean_queries_preserve_scene_and_national_language(base, action, narration, required, forbidden):
    q = visuals.scene_query({"visual_query": base, "_direction": {"action": action}, "narration": narration})
    assert all(term in q for term in required), q
    assert all(term not in q for term in forbidden), q
    searches = visuals._yt_searches(q, anim_ok=True)
    assert 1 <= len(searches) <= 2
    assert all(term not in search for term in forbidden for search in searches)


def test_best_window_is_unchanged_from_approved_commit():
    import ast
    import subprocess
    source = Path(visuals.__file__).read_text(encoding="utf-8")
    old = subprocess.check_output(["git", "show", "eaf4fa4:agent/visuals.py"], text=True)
    def window(text):
        return next(ast.dump(node) for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "_best_window")
    assert window(source) == window(old)