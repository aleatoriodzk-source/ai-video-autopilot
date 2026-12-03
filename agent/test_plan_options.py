import re
import plan_options as po

BAN = re.compile(r"(?i)\b(interview|gameplay)\b")


def test_b_diferente_de_a_e_sem_titulo_proibido():
    entries = [{"id": "AAAAAAAAAAA", "title": "x"}, {"id": "BBBBBBBBBBB", "title": "Interview"}, {"id": "CCCCCCCCCCC", "title": "Thor edit"}]
    b = po.option_b(entries, "Thor cinematic edit", "https://www.youtube.com/watch?v=AAAAAAAAAAA", BAN)
    assert b["url"].endswith("CCCCCCCCCCC") and b["asset_id"] is None and b["preview_url"]


def test_sem_b_valida_nao_inventa():
    assert po.option_b([{"id": "AAAAAAAAAAA", "title": "x"}], "q", "https://youtu.be/AAAAAAAAAAA", BAN) is None
    assert po.search_b(lambda a: (_ for _ in ()).throw(RuntimeError("rede")), "Thor", None, BAN) is None


def test_b_travada_vira_escolha_para_baixar():
    plan = {"scenes": [{"idx": 0, "media": {"manual_lock": True, "active": {"asset_id": None, "branch": "B"},
                                             "options": [{"branch": "B", "url": "https://www.youtube.com/watch?v=CCCCCCCCCCC"}]}},
                       {"idx": 1, "media": {"manual_lock": False, "active": {"asset_id": None, "branch": "B"}, "options": []}}]}
    assert po.locked_choice(plan, 0) == {"branch": "B", "url": "https://www.youtube.com/watch?v=CCCCCCCCCCC"}
    assert po.locked_choice(plan, 1) is None


def test_nova_busca_manual():
    assert po.research_query({"settings": {"scene_research": {"2": "  Ronaldo bicicleta "}}}, 2) == "Ronaldo bicicleta"
    assert po.research_query({"settings": {}}, 2) is None
