import pytest
import visuals
from selection_rules import _has, _norm, _toks

@pytest.mark.parametrize('text,expected', [('Victor Hunter', True), ('Victor Hunterson', False),
    ('Victor-Hunter', True), ('Víctor,  Hunter', True), ('Victor Hunter son', True), ('XVictor Hunter', False)])
def test_complete_identity(text, expected):
    assert _has(_norm(text), _toks(text), 'Victor Hunter') is expected

@pytest.mark.parametrize('term', ['making of', 'behind the scenes', 'recap', 'movie recap',
    'fan trailer', 'concept trailer', 'teaser concept', 'speedart', 'tribute'])
@pytest.mark.parametrize('anime', [True, False])
def test_non_scene_content_is_rejected(term, anime):
    assert visuals.banned_title(anime).search('Thor Marvel ' + term)

@pytest.mark.parametrize('title', ['Naruto anime fight scene', 'Pixar animated movie scene',
    'Batman cinema battle', 'Documentary historical archive footage'])
def test_legitimate_content(title):
    assert not visuals.banned_title(True).search(title)

@pytest.mark.parametrize('base,action,required', [
    ('Captain America shield fight Avengers Endgame', 'Steve Rogers desfere golpe escudo 2019', ['Steve Rogers', 'shield', '2019']),
    ('Batman fighting Superman DC', 'Batman lutando com armadura', ['armor', 'Superman']),
    ('Naruto anime fighting', 'Naruto correndo pela cidade', ['running', 'city']),
    ('Silvio Santos apresentador televisão', 'Silvio Santos no palco 1980', ['Silvio Santos', 'palco', '1980'])])
def test_scene_queries(base, action, required):
    q = visuals.scene_query({'visual_query': base, '_direction': {'action': action}})
    assert all(word in q for word in required)
    if 'Silvio' not in base:
        assert not any(word in q for word in ['desfere', 'escudo', 'lutando', 'correndo', 'cidade'])