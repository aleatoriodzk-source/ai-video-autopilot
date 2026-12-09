import visuals
from selection_rules import name_phrases


def test_sentence_start_word_is_not_a_name():
    assert name_phrases("Não se assuste ao descobrir quem eram os apresentadores") == []


def test_query_keeps_year_action_and_uses_direction():
    sc = {"narration": "Ele segurou um ônibus inteiro.", "visual_query": "Spider-Man holding bus",
          "_direction": {"action": "Spider-Man segurando ônibus em Spider-Man 2 2004"}}
    q = visuals.scene_query(sc, "Homem-Aranha")
    assert "2004" in q and "holding bus" in q and "ônibus" not in q
    assert "segurando" not in q  # Bloco 2: verbo PT não contamina a busca em inglês
    assert "Homem-Aranha" not in q  # nunca usa o título do vídeo


def test_youtube_search_has_no_generic_suffix():
    s = visuals._yt_searches("Doutor Druida conjurando feitiço")
    assert all("in action edit" not in x for x in s) and '"Doutor Druida"' in s[0]
