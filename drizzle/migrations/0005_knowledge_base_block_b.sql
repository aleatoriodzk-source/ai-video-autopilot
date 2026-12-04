CREATE TABLE public.knowledge_principles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid,
  scope text NOT NULL DEFAULT 'universal',
  platform text,
  niche text,
  format text NOT NULL DEFAULT 'any',
  pillar text NOT NULL,
  rule text NOT NULL,
  rationale text,
  source text NOT NULL,
  source_url text,
  evidence text,
  confidence text NOT NULL DEFAULT 'medium',
  version integer NOT NULL DEFAULT 1,
  status text NOT NULL DEFAULT 'approved',
  reference_id uuid REFERENCES public.reference_sources(id) ON DELETE CASCADE,
  origin_feedback_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.knowledge_principles TO authenticated;
GRANT ALL ON public.knowledge_principles TO service_role;
ALTER TABLE public.knowledge_principles ENABLE ROW LEVEL SECURITY;
CREATE POLICY "read curated or own" ON public.knowledge_principles FOR SELECT TO authenticated USING (user_id IS NULL OR auth.uid() = user_id);
CREATE POLICY "own insert" ON public.knowledge_principles FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id);
CREATE POLICY "own update" ON public.knowledge_principles FOR UPDATE TO authenticated USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
CREATE POLICY "own delete" ON public.knowledge_principles FOR DELETE TO authenticated USING (auth.uid() = user_id);
CREATE TRIGGER knowledge_principles_touch BEFORE UPDATE ON public.knowledge_principles FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();

CREATE TABLE public.creative_feedback (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL DEFAULT auth.uid(),
  production_id uuid REFERENCES public.productions(id) ON DELETE CASCADE,
  reference_id uuid REFERENCES public.reference_sources(id) ON DELETE SET NULL,
  scene_idx integer,
  target text NOT NULL,
  verdict text NOT NULL,
  note text,
  principle_ids text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.creative_feedback TO authenticated;
GRANT ALL ON public.creative_feedback TO service_role;
ALTER TABLE public.creative_feedback ENABLE ROW LEVEL SECURITY;
CREATE POLICY "own rows all" ON public.creative_feedback FOR ALL TO authenticated USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

INSERT INTO public.knowledge_principles (scope, platform, format, pillar, rule, rationale, source, evidence, confidence) VALUES
('universal', NULL, 'any', 'hook', 'A primeira frase abre uma lacuna concreta (pergunta, contradição ou promessa específica) sem entregar a resposta.', 'Lacuna de curiosidade sustenta a atenção até a resposta.', 'curadoria interna v1', 'Prática editorial amplamente usada; sem estudo externo processado pelo sistema.', 'medium'),
('platform', 'shorts', 'short', 'hook', 'O gancho cabe nos primeiros 2 a 3 segundos e já mostra o sujeito real do vídeo.', 'Feeds verticais decidem a permanência nos primeiros segundos.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', NULL, 'any', 'structure', 'Cada cena entrega uma informação nova ou avança a história; nenhuma cena repete a anterior.', 'Repetição derruba retenção.', 'curadoria interna v1', 'Sem estudo externo processado.', 'high'),
('universal', NULL, 'any', 'curiosity', 'Abra um novo loop de curiosidade antes de fechar o anterior (promessa → pista → revelação).', 'Loops encadeados evitam pontos de saída.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', NULL, 'any', 'tension', 'Coloque a maior revelação entre 70% e 90% da duração, seguida de payoff curto.', 'Escalada até o clímax e fechamento rápido.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('platform', 'shorts', 'short', 'payoff', 'O final entrega a resposta prometida no gancho; se a referência usa loop, a última frase emenda na primeira.', 'Promessa cumprida evita sensação de isca.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('platform', 'youtube_long', 'long', 'structure', 'Vídeo longo divide-se em capítulos com mini-gancho no início de cada um e recapitulação de uma frase.', 'Pontos de reengajamento ao longo de minutos.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', NULL, 'any', 'narration', 'Frases faladas, com alternância curta/longa e conectivos naturais; nada de tom de enciclopédia.', 'Narração natural soa humana na voz sintética.', 'curadoria interna v1', 'Sem estudo externo processado.', 'high'),
('universal', NULL, 'any', 'visual', 'A descrição visual mostra o sujeito real citado na fala fazendo a ação da frase, nunca metáfora genérica.', 'Coerência fala-imagem é a base da credibilidade.', 'curadoria interna v1', 'Regra também exigida pelo dono do canal.', 'high'),
('universal', NULL, 'any', 'energy', 'Alterne energia: picos no gancho e nas revelações, respiro curto antes de cada revelação.', 'Contraste de energia evita monotonia.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', NULL, 'any', 'editing', 'A duração de cada cena segue o ritmo de corte medido na referência; sem medição, cenas curtas no gancho e mais longas nas explicações.', 'O DNA do canal define o ritmo.', 'curadoria interna v1', 'Sem estudo externo processado.', 'high'),
('universal', NULL, 'any', 'sound', 'Efeito sonoro marca só viradas e revelações; música abaixa sob a fala.', 'Excesso de efeito cansa; o dono do canal proíbe risers/whooshes em excesso.', 'curadoria interna v1', 'Regra também exigida pelo dono do canal.', 'high'),
('universal', NULL, 'any', 'captions', 'A legenda destaca a palavra-chave da fala, no tamanho de bloco medido na referência.', 'Legenda orienta leitura sem competir com a imagem.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', 'curiosidades', 'any', 'structure', 'Curiosidades: fato concreto com número ou nome real em cada cena, do mais surpreendente para o mais chocante.', 'Escalada de surpresa.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', 'historias', 'any', 'structure', 'Histórias: um protagonista, linha causa → consequência, com virada no meio.', 'Narrativa linear prende mais que lista.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium'),
('universal', 'cultura_pop', 'any', 'visual', 'Cultura pop: cenas em movimento do personagem citado (filme/série), priorizando a ação descrita na fala.', 'Nicho de edits depende de movimento.', 'curadoria interna v1', 'Sem estudo externo processado.', 'medium');