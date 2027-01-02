# Roadmap — Estúdio Inteligente (V3 + V2 + Multifaixa + Biblioteca)

## Fechamento técnico 7394e1b — offline, teto de 4 créditos
- [x] Corrigir exclusivamente o teste antigo video_only; S2-B/S3: 87 aprovados; servidor/limites: 32 aprovados.
- [x] Benchmark offline reproduzível: 120 cenas simuladas, 210 candidatos/chamadas simuladas, 120 reprovações; sem Gemini/rede ou alegação de ganho real.
- [x] ZIP íntegro: 74 entradas, 56 Python idênticos; somente o teste corrigido foi sincronizado após validação. Teste de paridade aprovado.
- [ ] Conclusão operacional real: aguarda autorização para produção ponta a ponta e medição real; não executada no fechamento de zero chamadas Gemini.

## Scene Director Lab — preparação NASA (sem Gemini)
- [x] Preparador NASA HTTP isolado, hashes fixados, MP4 ignorados localmente e suíte completa (91 aprovados).
- [ ] Recuperar ambas as mídias NASA: alface validada e 8/8 quadros offline; raquetes bloqueadas por download_timeout. Aguarda nova preparação da fonte/rede, sem piloto real.
- [x] Baixar por HTTP direto e validar as duas mídias autorizadas em agent/lab/media (tamanho/MD5, 720p e decodificação integral).
- [x] Registrar evidências temporais e catálogo explícito do piloto, preservando os cenários anteriores; gabarito humano continua pendente.
- [x] Executar suíte do laboratório (75 aprovados) e somente os dois cenários NASA em modo offline (16/16 quadros; nenhuma decisão IA).
- [ ] Piloto real — aguarda autorização separada e confirmação humana do gabarito; não executar nesta sessão.

## Etapa 5 — execução controlada atual (sem VIA/NLE/banco)
- [x] Aprovação por título/histórico removida; candidatos pendentes preservados na retomada, piloto para em revisão e servidor bloqueia IA; testes locais direcionados aprovados.
- [ ] Distribuição dessas correções no ZIP e homologação Windows — não autorizadas nesta sessão; pacote oficial permanece anterior.
- [x] Runtime YouTube fixado, isolamento/atualização registrada e testes reproduzíveis.
- [x] Correspondência integral de nomes, filtros de conteúdo inadequado e consultas por idioma.
- [x] Regressões Etapa 5/plano, ZIP com paridade e relatório de instalação.
- [ ] Homologação real no Windows — depende da execução e dos logs do computador do usuário.

## Bloco 3 — continuação restrita, saldo autorizado até 1,70 créditos
- [x] Diferenciar preto uniforme/congelamento de cenas escuras ou com pouco movimento; testes locais.
- [x] Aliases contextuais e elegibilidade por entidade + universo/obra + ação/objetos nos candidatos YouTube; testes de falsos positivos. Metadados não comprovam conteúdo visual.
- [ ] Validação conjunta do conteúdo visual real (pendente; conferência atual não fornece essa garantia).
- [ ] Reconhecer vinhetas e inadequação semântica visual (pendente por orçamento; estatísticas não comprovam conteúdo).
- [ ] Homologação Windows após aprovação do Bloco 4; ZIP não atualizado neste bloco.

## Bloco A — execução atual (sem iniciar B/C/D)
- [x] Reproduzir e corrigir duração multicena e sincronização, medindo 15 cenas e áudio final.
- [x] Resolver versões do DNA na mesma referência/usuário, preservar vínculos anteriores e sinalizar falhas.
- [x] Verificar parâmetros de referência no render real e regressões; atualizar ZIP Windows 0.3.1.
- [ ] Homologação da produção no Windows do usuário (depende do agente atualizado no PC).

Rodadas diárias às 21h (horário de Brasília).

## Sessão atual — busca direta de imagens (sem retomar o vídeo abandonado)
- [ ] Calibrar jornalistas/apresentadores e impedir troca de pessoa nos fallbacks.
- [ ] Busca pública Google/Bing com metadados reais e download direto com alternativa CDN, mantendo o piso HD.
- [ ] Espaçar requisições por provedor e respeitar 429 sem bloquear outros provedores.
- [ ] Testes direcionados, busca/download real e ZIP Windows atualizado.

## Feito
- [x] Roteiro: motor de engenharia reversa (blocos, frases curtas, sem CTA automático, máx. 3 personagens no Short)
- [x] Proibição de buscas metafóricas (cadeado, cofre, pesquisador…)
- [x] Pexels e Pixabay removidos do agente
- [x] Aprovação direta por título (sem tribunal de 1 frame do Gemini)
- [x] Timeouts menores (cookies 20s, socket 15s)
- [x] Filtro anti-entrevista/podcast/cortes/react nas buscas de vídeo e no roteiro
- [x] Preferência por vídeo da referência; fallback HD autorizado na Prioridade 1 quando o vídeo falha.

## Fase 1 — Cérebro V3 + Etapa 5 (falta)
- [x] Miniatura real de cada cena enviada ao site enquanto o agente trabalha
- [x] Conferência em 4 momentos do clipe (mosaico) + descarte local de tela preta
- [x] Rastreio de rosto no corte 9:16 (já existia no agente)
- [x] Pool de chaves Gemini com revezamento automático

## Fase 2 — Biblioteca
- [x] Aba Biblioteca (filtros, legendas, SFX com prévia, trilhas) — escolha salva no navegador
- [ ] Ligar a escolha da Biblioteca ao agente (aplicar no render)
- [x] Upload de SFX/músicas próprios (MP3/WAV)
- [ ] Pacote de canal 1-clique

## Fase 3 — Editor Multifaixa
- [x] Timeline com faixas Vídeo / Legenda / Voz / SFX+Trilha e player de prévia

## Fase 4 — Comandos e render
- [ ] Cortar, trocar mídia na faixa, ajustar pontas e mandar renderizar no agente
- [ ] Botão de baixar o pacote do agente
- [x] Etapa 5: miniatura ao vivo do .mp4, filtro anti-brinquedo/jogo/entrevista, escolha local do melhor trecho (sem tela preta/parada)
- [ ] Terça: Smart Framing 9:16 + ranking ouro, cortar/trocar mídia, Biblioteca→render, fontes, render 1080p 60fps

## Preparação pré-Dia 2 — sessão atual (não inicia Dia 2)
- [x] Workers por cena com limite de quatro, duas operações FFmpeg, arquivos próprios e erros isolados.
- [x] Downloads com orçamento limitado e formatos >=720p sem restrição a codec MP4.
- [x] Fotos decodificadas aceitas sem mínimo arbitrário de bytes; piso 720×480 preservado.
- [x] Reduzir ampliações do roteiro a uma tentativa; alternar chaves em 429 sem repetir pool e preservar roteiro em falhas de ampliação.
- [ ] Validar formato/duração persistidos na criação da produção.
- [ ] Homologar instalação e produção real no Windows (depende do computador do usuário).
- [ ] Dia 2: integração Referências/Laboratório e métricas V2 — não iniciada nesta sessão.
- [ ] Testar busca/download com serviços externos e quatro workers no Windows real; testes locais não homologam contas, rede ou hardware do usuário.
- [x] ZIP 0.2.1: 37 entradas sem duplicatas/configuração local, hashes Python iguais às fontes e imports do pacote extraído aprovados.
- [x] Validação local: 67 testes Python de regressão + 5 de pacote; 39 testes direcionados do site; build automático sem erros.
- [ ] Concluir suíte geral do site: 45 testes passaram, mas o worker restante encerrou por falta de memória; não há aprovação integral dessa suíte.

## Prioridade 1 — confiabilidade da Etapa 5 (sessão autorizada)
- [x] Checkpoints locais atômicos, arquivos válidos preservados, retomada somente de cenas pendentes e tentativas/estados registrados; busca/manual/fatiador e trims idempotentes; faxina não remove produções com checkpoints.
- [x] Preservar quatro workers; formatos alternativos >=720p e fallback para foto HD após falha de vídeo.
- [x] 26 testes direcionados de recuperação/publicação/integridade/paralelismo e 1 de pacote aprovados; imports extraídos OK; ZIP 0.2.2 com 39 entradas e hashes conferidos.
- [ ] Homologação física Windows e retomada da produção real — depende do computador do usuário.
- Limite: cadastro remoto com resposta perdida é reconciliado quando há exatamente um asset correspondente no bundle; sem confirmação visível não há garantia de exactly-once da API existente, embora a mídia selecionada seja preservada.
- Inteligência visual e direção criativa ficam para sessões posteriores; sem mudanças em outros subsistemas.

## Roteirista — correção restrita do DNA
- [x] Remover imposições genéricas, transmitir DNA sem truncamento e reutilizar contexto na ampliação.
- [x] Cadência explícita > agregado confiável > DNA > fallback; preservar duração solicitada.
- [x] Regressões isoladas sem IA paga nem banco real.
- [ ] Homologação criativa com diferentes referências — depende de autorização para gerações reais e avaliação humana.

## Resiliência parcial da Etapa 5 — sessão limitada a 5 créditos
- [x] Parada automática em awaiting_review, diagnósticos preservados e retomada por checkpoints; proteção transacional de conclusão/render no Cloud.
- [ ] Validar as proteções SQL em bancada isolada com concorrência e concluir revisão antes do commit — interrompido pelo teto de créditos.
- [ ] Distribuir agente atualizado e homologar falha parcial/retomada real no Windows — aguarda autorização e computador do usuário.
