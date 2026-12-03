# Bloco A — alterações e evidências

## Estado
Correções implementadas e aprovadas em testes locais; homologação física no Windows pendente. Não foram iniciados os Blocos B, C ou D. Nenhuma produção, análise ou mídia existente foi apagada ou reprocessada no banco.

## Causas confirmadas nos testes
- Clipes usavam `sc.duration_s`, enquanto montagem e legendas usavam a duração medida dos WAVs. Diferenças acumuladas podiam colocar um xfade depois do fim disponível da cadeia.
- O código já tentava compensar sobreposições com padding: a explicação anterior de que bastava subtrair overlaps era incompleta. A correção mantém a voz integral, normaliza segmentos e calcula fronteiras em quadros cumulativos com handles de saída.
- Mixagem com `-shortest` aceitava montagem truncada e cortava a voz. Agora a montagem precisa passar por checagem antes do mux, limitado explicitamente pela duração integral da voz.
- A integração real dos testes revelou outro problema: concatenar fotos `yuvj420p` e vídeos `yuv420p` reinicializava filtros de timestamps, perdendo quadros. A montagem passa pelo grafo normalizador quando os formatos diferem. A checagem final mede também a duração da trilha de vídeo, não apenas a duração do contêiner que o áudio pode mascarar.
- Múltiplos perfis V2 da mesma referência eram recusados como ambíguos, mesmo com datas de análise confiáveis.
- O renderer consumia só parte dos parâmetros de legenda, e o reaproveitamento de clipes ignorava alterações de foco/zoom manual.

Essas falhas foram reproduzidas com material controlado. Não se afirma ter identificado o exato frame de parada ou inspecionado audiovisualmente o MP4 original do Doutor Druida nesta execução.

## Correções
- WAV de cada cena é a fonte temporal comum para clipes, fronteiras, legendas e áudio.
- Fronteiras são arredondadas cumulativamente para o FPS, evitando deriva por arredondamento cena a cena.
- Cortes secos continuam cortes secos; transições têm handles compensatórios e a soma efetiva é verificada.
- Segmentos materialmente truncados e divergências AV são rejeitados; não se resolve falha longa com congelamento ou silêncio.
- `render_timing.json` e logs registram duração, sobreposições e offsets.
- Seleção automática usa análise concluída, V2 válido, mesmo dono e mesma referência. Datas da análise e do perfil ordenam versões; versões sem data confiável não são adivinhadas.
- Vínculos explícitos válidos permanecem fixos. Produções antigas sem vínculo recebem o perfil no pacote sem alteração automática do registro antigo.
- Falha de DNA esperado é explícita e sinaliza a produção no agente; produções genuinamente legadas continuam compatíveis.
- Traits disponíveis de fonte, tamanho, posição, palavras por bloco, animação suportada, cores, proporções, movimento/intensidade, filtro e volume/clima musical têm caminhos de consumo. Escolhas explícitas continuam prioritárias.
- Informações ausentes ou pouco confiáveis são registradas como limitações, não inventadas como medições.
- Ajustes manuais de crop/foco/zoom invalidam o clipe correspondente no reaproveitamento.

## Testes e resultados
74 testes distintos aprovados:
- 32 Python: Bloco A, aplicação de estilo, edição manual, homologação dos três perfis de formato, divisão de clipes e biblioteca.
- 13 Python de integração: referência controlada → associação TypeScript → Runner real → MP4 → cortes, áudio decodificado, SFX, legenda com OCR, auditoria e recuperação seletiva.
- 9 Python: agente básico e integridade do ZIP.
- 20 TypeScript: associação de perfil e compatibilidade/validação de perfis.

### Teste multicena com MP4 real
Material de teste identificado por cores e marcadores móveis; áudio por frequências diferentes por cena. Não é homologação editorial nem um vídeo destinado à publicação.

| Medição | Resultado |
|---|---:|
| Cenas identificadas no MP4 | 15/15 |
| Planejado | 73,140 s |
| Voz WAV | 73,140167 s |
| Montagem de vídeo | 73,133333 s |
| MP4 final | 73,166667 s |
| Sobreposições | 2,500 s |
| Handles compensatórios | 2,500 s |
| Frequência do último trecho decodificado | 860 Hz, conforme o marcador esperado |

Também foram verificados movimento dentro das cenas, ausência de intervalos pretos, presença da cena 15 perto do último frame, legenda solicitada no centro com duas palavras lidas no MP4 e rejeição de vídeo de 1 s com voz de 4 s.

### Referências já analisadas no projeto
Perfis reais foram lidos do banco e usados em produções isoladas do Runner, sem criar ou alterar produções reais no banco:
- **supergeekverso:** selecionado perfil `98d28751-77da-4ed0-b500-1061b4da9cdd`, análise `bff70d2f-fd5f-4980-a233-a319d551e060`; logs confirmaram V2, cortes de 1,11 s, posição/cor inferidas da legenda, proporção 9:16, intensidade 0,0665 e movimento zoom_out. MP4 de teste: 4,000 s.
- **sinotebr:** selecionado perfil `fcff2c79-6de5-4e36-b1ca-592d4662b0e2`, análise `8eb25a3e-6609-46ef-b509-dd87388aba92`; logs confirmaram V2, cortes de 1,10 s, proporção 9:16, intensidade 0,1238 e movimento pan_left. MP4 de teste: 4,000 s.
- Nos testes de integração controlados, cortes internos de 2,25 s foram detectados no MP4, a legenda foi localizada e lida por OCR, e a contribuição dos SFX foi medida diferencialmente no áudio final. Receber um parâmetro não foi tratado como prova suficiente.

## Arquivos alterados
- `agent/agent.py`, `agent/fx.py`, `agent/media.py`, `agent/style_apply.py`.
- `src/lib/style-link.ts`, `src/routes/api/public/agent.ts`.
- `agent/test_block_a.py` (novo), `agent/test_style_apply.py`, `src/test/style-link.test.ts`.
- `public/downloads/agente-estudio-windows.zip` — versão 0.3.1, 56 entradas, hashes Python conferidos e sem config.json pessoal.
- `AGENTS.md`, `roadmap.md`, este relatório.

Compilação automática: OK. Nenhuma migração de schema, modificação de roteiro, Etapa 5, NLE ou interface cosmética.

## Limitações / aceite ainda pendente
- Executar o agente 0.3.1 no notebook e renderizar uma produção real, conferindo seu MP4, fontes e instalação. O ambiente local não executa o agente instalado no computador do usuário.
- Os perfis reais consultados ainda não possuem medições de família tipográfica, tamanho e animação; sinotebr também não possui posição/cor de legenda medida. Essas camadas usam o legado explicitamente sinalizado. Este bloco não implementou uma nova extração multimodal e não comprova clonagem integral desses elementos ausentes.
- O roteiro ainda consulta a última análise concluída; um render com vínculo explicitamente fixado preserva sua versão anterior. Unificar a escolha do roteirista pertence à integração posterior, não foi alterado silenciosamente neste bloco.
- O teste não reproduz nem repara automaticamente o MP4 de 24 s já salvo no computador do usuário.
- Disponibilidade e direitos de mídias, qualidade semântica da Etapa 5 e avaliação editorial não foram alterados.

## Créditos
Saldo consultado no início: 28,50. Última consulta: 20,90. Queda observada durante esta execução: aproximadamente 7,60 créditos; não é atribuição contábil exclusiva garantida a este turno, nem garantia do saldo após a cobrança final. Não foi consumida IA para gerar vídeos ou narração nos testes.