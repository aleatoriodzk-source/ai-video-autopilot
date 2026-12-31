import unittest
from selection_rules import result_ok, progressive_queries, vertical_frames, contrast_highlight, context_category, landscape_budget


class Rules(unittest.TestCase):
    def test_homonimo_jogador_rejeitado_para_ator(self):
        cat = context_category("Atores de novela que sumiram", "Thiago Rodrigues brilhou na novela")
        self.assertEqual(cat, "ator")
        ok, _ = result_ok("Thiago Rodrigues Bayern futebol jogador", ["Thiago Rodrigues"], cat)
        self.assertFalse(ok)
        self.assertTrue(result_ok("Thiago Rodrigues ator Globo", ["Thiago Rodrigues"], cat)[0])

    def test_busca_progressiva_preserva_nome(self):
        qs = progressive_queries("Thiago Rodrigues capa revista", ["Thiago Rodrigues"], "ator")
        self.assertEqual(qs[0], "Thiago Rodrigues capa revista")
        self.assertIn("Thiago Rodrigues ator", qs)
        self.assertEqual(qs[-1], "Thiago Rodrigues")

    def test_metafora_trocada_pelo_personagem(self):
        qs = progressive_queries("estrada vazia", [], "ator", ["Marcio Kieling"])
        self.assertNotIn("estrada vazia", qs)
        self.assertEqual(qs[-1], "Marcio Kieling")

    def test_hook_nunca_16_9_e_teto_de_2_no_short(self):
        scenes = [{"idx": i} for i in range(16)]
        f = vertical_frames(scenes, ["16:9"])
        self.assertNotEqual(f[0], "16:9")
        self.assertLessEqual(sum(v == "16:9" for v in f.values()), 2)
        for i in range(1, 16):
            self.assertFalse(f[i] == "16:9" and f[i - 1] == "16:9")

    def test_teto_proporcional_em_vertical_longo(self):
        self.assertEqual(landscape_budget(16), 2)
        self.assertEqual(landscape_budget(70), 7)

    def test_destaque_igual_vira_contrastante(self):
        self.assertNotEqual(contrast_highlight("&H00FFFFFF", "&H00FFFFFF"), "&H00FFFFFF")
        self.assertEqual(contrast_highlight("&H00FFFFFF", "&H0000D7FF"), "&H0000D7FF")


if __name__ == "__main__":
    unittest.main()


class Resume(unittest.TestCase):
    def test_cena_publicada_com_journal_de_outra_assinatura_e_descartada(self):
        # S1: journal que não corresponde à cena atual nunca é adotado em silêncio (antes era reaproveitado).
        import tempfile, json
        from pathlib import Path
        from visual_checkpoint import SceneCheckpoint
        work = Path(tempfile.mkdtemp())
        ctx = {"work": work, "prod": {"id": "p", "settings": {}}, "settings": {"visuals": {}}, "w": 1080, "h": 1920}
        sc = {"id": "s1", "idx": 0, "narration": "x", "visual_query": "y", "status": "visual_ok", "asset_id": "a1"}
        f = work / "img_000.jpg"
        f.write_bytes(b"ok")
        cp = SceneCheckpoint(ctx, sc, lambda p: True)
        cp.path.parent.mkdir(parents=True, exist_ok=True)
        cp.path.write_text(json.dumps({"signature": "versao-antiga", "file": "img_000.jpg", "sha256": "zz"}))
        cp2 = SceneCheckpoint(ctx, sc, lambda p: True)
        got = cp2.recover([{"id": "a1", "local_path": str(f)}])
        self.assertIsNone(got)
        self.assertEqual(cp2.discarded, "assinatura diferente da cena atual")
        self.assertNotIn("asset_id", cp2.record)
