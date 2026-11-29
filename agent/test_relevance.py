"""Etapa 5 — relevância obrigatória: casos reais das auditorias (Vilões de novela e Vexames da Copa)."""
import unittest
from pathlib import Path
from unittest import mock
from selection_rules import scene_context, scene_queries, relevance, context_category

NOV = "8 VILÕES ESQUECIDOS DE NOVELAS"
COPA = "Os maiores vexames de seleções favoritas em Copas do Mundo"


def ctx(q, narr="", topic=NOV):
    sc = {"visual_query": q, "narration": narr}
    c = scene_context(sc)
    return c, (context_category(topic, narr, q) if c["names"] else None)


class Relevance(unittest.TestCase):
    def test_A_renata_sorrah_perfume(self):
        c, cat = ctx("Renata Sorrah foto recente grisalha", "Renata Sorrah exibe fios grisalhos")
        r = relevance({"url": "https://x.lojasrede.com.br/img.jpg", "page": "https://www.lojasrede.com.br/ciclo-athina-deo-colonia-perfume-feminino-100ml/p", "text": "Ciclo Athina Deo Colônia Perfume Feminino 100ml"}, c, cat)
        self.assertFalse(r["ok"]); self.assertEqual(r["reason"], "commercial_domain")
        r2 = relevance({"url": "https://cdn.x.com/a.jpg", "page": "https://blog.x.com/perfume", "text": "Perfume feminino floral"}, c, cat)
        self.assertFalse(r2["ok"])
        ok = relevance({"url": "https://s.glbimg.com/a.jpg", "page": "https://gshow.globo.com/renata-sorrah-hoje", "text": "Renata Sorrah aparece com cabelos grisalhos"}, c, cat)
        self.assertTrue(ok["ok"]); self.assertEqual(ok["match"], "exact")

    def test_B_cassia_kis_canela(self):
        c, cat = ctx("Cassia Kis novela Pantanal", "a atriz Cássia Kis na novela Pantanal")
        r = relevance({"url": "https://toneop.care/a.jpg", "page": "https://toneop.care/blogs/cassia-and-cinnamon-difference", "text": "Cassia and Cinnamon difference"}, c, cat)
        self.assertFalse(r["ok"])
        r2 = relevance({"url": "https://cdn.receitas.com/c.jpg", "page": "https://receitas.com/cassia", "text": "Cássia tempero de canela"}, c, cat)
        self.assertFalse(r2["ok"])

    def test_C_zidane_anime(self):
        c, cat = ctx("Zinedine Zidane celebration World Cup final", "A França aplicou três a zero na final de 1998", COPA)
        r = relevance({"url": "https://www.micoope.com.gt/a.jpg", "page": "https://www.micoope.com.gt/?o=library-of-ruina-hana-association", "text": "Library of Ruina Hana Association anime"}, c, cat)
        self.assertFalse(r["ok"])
        r2 = relevance({"url": "https://www.micoope.com.gt/a.jpg", "page": "https://www.micoope.com.gt/?o=x", "text": "Hana Association discovers the power"}, c, cat)
        self.assertFalse(r2["ok"]); self.assertEqual(r2["reason"], "entity_mismatch")
        ok = relevance({"url": "https://ge.globo.com/z.jpg", "page": "https://ge.globo.com/copa-1998-final", "text": "Zidane comemora gol contra o Brasil na final de 1998"}, c, cat)
        self.assertTrue(ok["ok"]); self.assertEqual(ok["match"], "exact")

    def test_D_defesa_perfume_mesmo_em_hd(self):
        c, cat = ctx("football defenders conceding goal action", "desorganização tática bizarra na defesa", COPA)
        self.assertIsNone(cat)
        r = relevance({"url": "https://img.lojasrede.com.br/big_4000x4000.jpg", "page": "https://www.lojasrede.com.br/ciclo-athina/p", "text": "Ciclo Athina Deo Colônia"}, c, cat)
        self.assertFalse(r["ok"])
        r2 = relevance({"url": "https://cdn.x.com/a.jpg", "page": "https://beleza.x.com/x", "text": "Kit de maquiagem e batom"}, c, cat)
        self.assertFalse(r2["ok"])
        ok = relevance({"url": "https://cdn.x.com/a.jpg", "page": "https://ge.globo.com/x", "text": "Zagueiros falham e Alemanha marca mais um gol"}, c, cat)
        self.assertTrue(ok["ok"])

    def test_E_maradona_contexto_historico(self):
        c, cat = ctx("Diego Maradona Argentina football match protest", "E quem não lembra da Argentina de mil novecentos e noventa sofrendo aquela derrota", COPA)
        self.assertIn("1990", c["years"])
        poster = relevance({"url": "https://www.prints4u.net/a.jpg", "page": "https://www.prints4u.net/product/diego-maradona-barcelona-portrait-poster/", "text": "Diego Maradona Barcelona portrait poster"}, c, cat)
        self.assertFalse(poster["ok"])
        clube = relevance({"url": "https://news.x.com/a.jpg", "page": "https://news.x.com/maradona-barcelona-1983", "text": "Diego Maradona no Barcelona em 1983"}, c, cat)
        self.assertFalse(clube["ok"]); self.assertEqual(clube["reason"], "historical_mismatch")
        generico = relevance({"url": "https://news.x.com/a.jpg", "page": "https://news.x.com/maradona", "text": "Diego Maradona sorri em entrevista"}, c, cat)
        self.assertTrue(generico["ok"]); self.assertEqual(generico["match"], "generic")
        exato = relevance({"url": "https://news.x.com/a.jpg", "page": "https://news.x.com/x", "text": "Maradona reclama com o árbitro, Argentina x Camarões, Copa de 1990"}, c, cat)
        self.assertEqual(exato["match"], "exact")
        self.assertGreater(exato["score"], generico["score"])

    def test_F_query_progressiva_nao_degenera(self):
        c, _ = ctx("Brazil national football team sad World Cup match", "Até quando a seleção favorita vai continuar perdendo vexames", COPA)
        qs = scene_queries(c)
        self.assertEqual(qs[0], "Brazil national football team sad World Cup match")
        for q in qs:
            ql = q.lower()
            self.assertNotIn("copas", ql); self.assertNotIn("jogador", ql); self.assertNotIn("mundo jogador", ql)
            self.assertTrue(any(w in ql for w in ("brazil", "brasil", "futebol", "football", "selecao", "copa")), q)
        r = scene_queries(scene_context({"visual_query": "Ronaldo Nazario Brazil football match serious", "narration": "Ronaldo Fenômeno convulsionou antes da final de 1998"}))
        self.assertTrue(all("Ronaldo" in q for q in r), r)

    def test_G_score_zero_rejeitado(self):
        c, cat = ctx("stadium scoreboard football match wide shot", "Sete a um no placar", COPA)
        r = relevance({"url": "https://cdn.x.com/a.jpg", "page": "https://x.com/paisagem", "text": "Beautiful mountain landscape sunset"}, c, cat)
        self.assertFalse(r["ok"]); self.assertEqual(r["score"], 0)
        sem_meta = relevance({"url": "https://cdn.x.com/4000.jpg", "page": None, "text": ""}, c, cat)
        self.assertFalse(sem_meta["ok"])

    def test_H_fonte_comercial_antes_de_salvar(self):
        c, cat = ctx("Claudio Cavalcanti novela Roque Santeiro", "Claudio Cavalcanti em Roque Santeiro")
        for page in ("https://www.nicekicks.com/nike-air-max-90-usa/", "https://www.netshoes.com.br/bolsas/farm",
                     "https://produto.mercadolivre.com.br/MLB-123", "https://www.lojaqualquer.com.br/produto/claudio-123",
                     "https://www.freepik.com/premium-photo/claudio_1.htm"):
            r = relevance({"url": "https://cdn.a.com/x.jpg", "page": page, "text": "Claudio Cavalcanti"}, c, cat)
            self.assertFalse(r["ok"], page)
        legit = relevance({"url": "https://s.glbimg.com/x.jpg", "page": "https://memoriaglobo.globo.com/roque-santeiro", "text": "Claudio Cavalcanti em Roque Santeiro"}, c, cat)
        self.assertTrue(legit["ok"])  # emissora/arquivo legítimo não é bloqueado

    def test_paulo_gracindo_nao_aprova_conteudo_biblico(self):
        c, cat = ctx("Paulo Gracindo novela O Bem Amado", "Paulo Gracindo em O Bem Amado")
        self.assertFalse(relevance({"url": "https://gospeldown.net/a.jpg", "page": "https://gospeldown.net/apostolo-paulo/", "text": "Estudo do Apóstolo Paulo"}, c, cat)["ok"])
        self.assertFalse(relevance({"url": "https://b.com/a.jpg", "page": "https://b.com/x", "text": "Paulo pregador na igreja"}, c, cat)["ok"])


class Pipeline(unittest.TestCase):
    """Teste I e J: fluxo real de pick_web_image / _web_pick com buscador e download simulados."""

    def _run(self, results_by_query, tmp, sc, prod):
        import visuals
        logs, assets, downloads = [], [], []

        class Api:
            def call(self, name, **kw):
                assets.append(kw.get("asset")); return {"id": f"a{len(assets)}"}

        class Runner:
            api = Api(); cfg = {}
            def log(self, job, msg, *a, **k): logs.append(msg)

        def fake_dl(url, path, **kwargs):
            downloads.append(url)
            from PIL import Image
            Image.new("RGB", (1080, 1440), (90, 120, 60)).save(path)

        with mock.patch.object(visuals, "web_images", lambda q: results_by_query.get(q, [])), mock.patch.object(visuals, "_download", fake_dl):
            r = visuals.pick_web_image(Runner(), {"id": "j"}, sc["visual_query"].lower(), Path(tmp), sc, prod, [], 5)
        return r, logs, assets, downloads

    def test_I_fallback_preserva_entidade_sem_aprovar_lixo(self):
        import tempfile
        sc = {"idx": 3, "visual_query": "Ronaldo Nazario Brazil football match serious", "narration": "Ronaldo Fenômeno sofreu uma convulsão antes da final de 1998"}
        prod = {"id": "p", "topic": COPA, "aspect": "9:16", "settings": {}}
        bad = [{"id": "b1", "url": "https://lojasrede.com.br/p.jpg", "page": "https://lojasrede.com.br/perfume/p", "text": "Perfume"},
               {"id": "b2", "url": "https://x.com/a.jpg", "page": "https://x.com/anime", "text": "anime wallpaper"}]
        good = [{"id": "g1", "url": "https://ge.globo.com/r.jpg", "page": "https://ge.globo.com/ronaldo-1998", "text": "Ronaldo Nazario na Copa de 1998 pelo Brasil"}]
        with tempfile.TemporaryDirectory() as d:
            ctxq = scene_queries(scene_context(sc))
            r, logs, assets, dls = self._run({ctxq[0]: bad, ctxq[1]: good}, d, sc, prod)
            self.assertIsNotNone(r)
            self.assertEqual(dls, ["https://ge.globo.com/r.jpg"])  # rejeitados nunca são baixados
            self.assertEqual(assets[-1]["meta"]["selection"]["match"], "exact")
            self.assertTrue(any("commercial_domain=1" in l and "ecommerce_result=1" in l for l in logs), logs)
        with tempfile.TemporaryDirectory() as d:
            r, logs, assets, dls = self._run({q: bad for q in ctxq}, d, sc, prod)
            self.assertIsNone(r); self.assertEqual(assets, []); self.assertEqual(dls, [])

    def test_selecao_compara_e_prefere_exato(self):
        import tempfile
        sc = {"idx": 8, "visual_query": "Diego Maradona Argentina football match protest", "narration": "a Argentina de mil novecentos e noventa"}
        prod = {"id": "p", "topic": COPA, "aspect": "16:9", "settings": {"format": "long"}}
        q0 = scene_queries(scene_context(sc))[0]
        res = [{"id": "gen", "url": "https://n.com/g.jpg", "page": "https://n.com/maradona", "text": "Diego Maradona sorri"},
               {"id": "ex", "url": "https://n.com/e.jpg", "page": "https://n.com/x", "text": "Maradona Argentina Copa 1990 protesto árbitro"}]
        with tempfile.TemporaryDirectory() as d:
            r, logs, assets, dls = self._run({q0: res}, d, sc, prod)
            self.assertEqual(dls[0], "https://n.com/e.jpg")

    def test_J_video_relevante_continua_aprovado(self):
        import tempfile, visuals
        sc = {"idx": 2, "visual_query": "Brazil football team lineup World Cup match", "narration": "O Brasil entrou em campo na final"}
        prod = {"id": "p", "topic": COPA, "aspect": "9:16", "settings": {"video_only": True}}
        assets = []

        class Api:
            def call(self, name, **kw):
                assets.append(kw["asset"]); return {"id": "v1"}

        class Runner:
            api = Api(); cfg = {"youtube_clips": True}
            def log(self, *a, **k): pass

        clip = lambda runner, job, q, sc, vout, used: {"id": "yt:RL28", "page": "https://youtube.com/watch?v=RL28", "title": "Brazil lineup World Cup 1998", "channel": "FIFA"}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(visuals, "youtube_clip", clip), mock.patch.object(visuals, "vision_ok", lambda *a, **k: True), \
                mock.patch.object(visuals, "pick_web_image", lambda *a, **k: self.fail("não deveria cair na foto")):
            r = visuals._web_pick(Runner(), {"id": "j"}, "brazil world cup football", Path(d), sc, prod, [], 5, set())
        self.assertEqual(r["id"], "v1"); self.assertEqual(assets[0]["kind"], "video")


if __name__ == "__main__":
    unittest.main()
