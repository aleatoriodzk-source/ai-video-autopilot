"""Focused public search / identity / CDN / rate-limit regressions for Stage 5."""
import html
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from PIL import Image

import visuals
from selection_rules import context_category, relevance, scene_context, scene_queries


@pytest.fixture(autouse=True)
def isolate_providers():
    visuals._PROVIDER_NEXT.clear()
    visuals._PROVIDER_COOLDOWN.clear()
    visuals._WEB_CACHE.clear()
    yield
    visuals._PROVIDER_NEXT.clear()
    visuals._PROVIDER_COOLDOWN.clear()
    visuals._WEB_CACHE.clear()


def candidate(text="Carlos Nascimento apresenta o SBT Brasil", **kwargs):
    return {"id": "c", "url": "https://news.example/photo.jpg", "page": "https://news.example/carlos-nascimento",
            "text": text, "preview_url": "https://ts1.mm.bing.net/preview", **kwargs}


def test_journalists_are_not_actors_because_of_broadcaster():
    cat = context_category("8 apresentadores de telejornais", "Carlos Nascimento na bancada do SBT e Globo")
    assert cat == "jornalista"
    assert context_category("Globo SBT Record") is None
    c = scene_context({"visual_query": "Carlos Nascimento SBT telejornal"})
    assert relevance(candidate(), c, cat)["ok"]


def test_confirmed_journalist_in_article_about_actor_not_rejected():
    c = scene_context({"visual_query": "Carlos Nascimento apresentador"})
    assert relevance(candidate("Carlos Nascimento recebe ator e presidente"), c, "jornalista")["ok"]
    assert not relevance(candidate("Carlos Nascimento perfume em oferta"), c, "jornalista")["ok"]


def test_same_full_name_wrong_profession_still_rejected_for_actor():
    c = scene_context({"visual_query": "Thiago Rodrigues ator novela"})
    assert not relevance(candidate("Thiago Rodrigues Bayern jogador futebol", page="https://sport.example/thiago"), c, "ator")["ok"]


def test_first_name_plus_context_cannot_replace_surname():
    c = scene_context({"visual_query": "Eduardo Oineck apresentador telejornal SBT"})
    bad = candidate("Eduardo Saverin apresentador telejornal SBT", page="https://news.example/eduardo-saverin")
    r = relevance(bad, c, "jornalista")
    assert not r["ok"] and r["reason"] == "entity_mismatch"
    assert all("Eduardo Oineck" in q for q in scene_queries(c))


def test_lowercase_query_uses_compound_name_from_narration():
    c = scene_context({"visual_query": "ana paula padrao apresentadora", "narration": "Ana Paula Padrão saiu da bancada."})
    assert c["names"] == ["Ana Paula Padrão"]
    assert not relevance(candidate("Ana Maria Braga apresentadora", page="https://news.example/ana-maria"), c, "jornalista")["ok"]


def test_google_is_requested_without_cookies_and_preserves_result_metadata(monkeypatch):
    body = '<a href="/imgres?imgurl=https%3A%2F%2Fnews.example%2Fphoto.jpg&amp;imgrefurl=https%3A%2F%2Fnews.example%2Fsilvio"><img src="https://encrypted-tbn0.gstatic.com/images?q=abc" alt="Silvio Santos no SBT"></a>'
    get = Mock(return_value=SimpleNamespace(status_code=200, text=body))
    monkeypatch.setattr(visuals, "_google_cookies", lambda: {})
    monkeypatch.setattr(visuals, "_search_get", get)
    rows = visuals.google_images("Silvio Santos")
    assert get.call_count == 1
    assert get.call_args.kwargs["cookies"] == {}
    assert rows[0]["page"] == "https://news.example/silvio"
    assert rows[0]["preview_url"].startswith("https://encrypted-tbn0.gstatic.com/")
    assert "Silvio Santos" in rows[0]["text"]


def test_google_js_only_response_does_not_invent_metadata():
    assert visuals._google_results('<title>Silvio Santos</title><script>enablejs</script>') == []


def test_google_structured_result_keeps_original_preview_and_title():
    data = [["id", ["https://encrypted-tbn0.gstatic.com/abc", 200, 300],
             ["https://news.example/original.jpg", 800, 1200],
             {"2003": ["https://news.example/silvio", "Silvio Santos no SBT"]}]]
    rows = visuals._google_results("AF_initDataCallback({key:'ds:1',data:" + json.dumps(data) + ",sideChannel:{}});")
    assert rows[0]["url"] == "https://news.example/original.jpg"
    assert rows[0]["text"] == "Silvio Santos no SBT"


def test_bing_uses_working_endpoint_keeps_full_query_and_blocks_commerce(monkeypatch):
    records = [{"murl": "https://store.example/photo.jpg", "purl": "https://store.example/product/photo", "t": "Carlos Nascimento tênis"},
               {"murl": "https://news.example/photo.jpg", "purl": "https://news.example/carlos", "turl": "https://ts1.mm.bing.net/preview", "t": "Carlos Nascimento no SBT"}]
    body = ''.join('<a m="' + html.escape(json.dumps(r), quote=True) + '"></a>' for r in records)
    get = Mock(return_value=SimpleNamespace(status_code=200, text=body))
    monkeypatch.setattr(visuals, "_search_get", get)
    rows = visuals._web_images_raw("Carlos Nascimento telejornal SBT Brasil")
    assert len(rows) == 1 and rows[0]["preview_url"] == "https://ts1.mm.bing.net/preview"
    assert get.call_args.kwargs["params"]["mmasync"] == 1
    assert get.call_args.kwargs["params"]["q"] == "Carlos Nascimento telejornal SBT Brasil"


def test_bing_block_uses_google_without_cookie_requirement(monkeypatch):
    monkeypatch.setattr(visuals, "_search_get", Mock(side_effect=requests.RequestException("blocked")))
    google = Mock(return_value=[candidate()])
    monkeypatch.setattr(visuals, "google_images", google)
    assert visuals._web_images_raw("Carlos Nascimento") == [candidate()]
    google.assert_called_once_with("Carlos Nascimento")


def test_original_403_uses_same_candidate_hd_preview(tmp_path, monkeypatch):
    calls = []
    def download(url, path, **kwargs):
        calls.append((url, kwargs))
        if "photo.jpg" in url:
            raise requests.HTTPError("403")
        Image.new("RGB", (960, 720)).save(path)
    monkeypatch.setattr(visuals, "_download", download)
    result = visuals._download_image(candidate(), tmp_path / "photo.jpg", SimpleNamespace(log=Mock()), {}, 0)
    assert result["download_source"] == "preview"
    assert result["dimensions"] == [960, 720]
    assert [v[0] for v in calls] == [candidate()["url"], candidate()["preview_url"]]
    assert calls[0][1]["budget"] == 4.0  # sites de notícia levam 1,5–3 s


def test_small_cdn_preview_cannot_masquerade_as_hd(tmp_path, monkeypatch):
    def download(url, path, **kwargs):
        if "photo.jpg" in url:
            raise requests.Timeout("slow")
        Image.new("RGB", (300, 200)).save(path)
    monkeypatch.setattr(visuals, "_download", download)
    out = tmp_path / "photo.jpg"
    assert visuals._download_image(candidate(), out, SimpleNamespace(log=Mock()), {}, 0) is None
    assert not out.exists()


def test_429_cooldown_does_not_repeat_provider_or_block_alternative(monkeypatch):
    get = Mock(side_effect=[SimpleNamespace(status_code=429, headers={"Retry-After": "45"}), SimpleNamespace(status_code=200)])
    monkeypatch.setattr(visuals.requests, "get", get)
    with pytest.raises(requests.RequestException, match="429"):
        visuals._search_get("wikimedia", "https://commons.wikimedia.org")
    with pytest.raises(requests.RequestException, match="pausa"):
        visuals._search_get("wikimedia", "https://commons.wikimedia.org")
    assert visuals._search_get("bing", "https://www.bing.com").status_code == 200
    assert get.call_count == 2


def test_pacing_is_shared_between_workers(monkeypatch):
    starts = []
    monkeypatch.setattr(visuals.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(visuals.time, "sleep", lambda delay: None)
    def get(url, **kwargs):
        with visuals._PROVIDER_LOCK:
            starts.append(visuals._PROVIDER_NEXT["bing"])
        return SimpleNamespace(status_code=200)
    monkeypatch.setattr(visuals.requests, "get", get)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: visuals._search_get("bing", "https://www.bing.com"), range(4)))
    assert visuals._PROVIDER_NEXT["bing"] == pytest.approx(101.6)
    assert len(starts) == 4


def test_empty_result_is_not_cached(monkeypatch):
    search = Mock(side_effect=[[], [candidate()]])
    monkeypatch.setattr(visuals, "_web_images_raw", search)
    assert visuals.web_images("Carlos Nascimento") == []
    assert visuals.web_images("Carlos Nascimento") == [candidate()]
    assert search.call_count == 2