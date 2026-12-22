# Preparação offline do piloto NASA

## Escopo e comandos

Os dois URLs autorizados foram baixados por `curl -fL --retry 0 --max-time 300` e os downloads completos copiados para `agent/lab/media/`. Nenhuma fonte alternativa, yt-dlp, instalação, API Gemini ou benchmark real foi utilizado.

Comandos de validação:

```text
python -m pytest agent/lab -q -p no:cacheprovider
ffprobe -v error -show_streams -show_format -of json <arquivo local>
ffmpeg -v error -xerror -i <arquivo local> -map 0:v:0 -map 0:a? -threads 2 -f null -
PYTHONDONTWRITEBYTECODE=1 python agent/lab/bench_executor.py offline --pilot nasa
```

As execuções Python usaram `PYTHONDONTWRITEBYTECODE=1` para não alterar caches rastreados. A inspeção utiliza a extração existente de `scene_director_lab.py`, sem mudar seu código ou validadores.

## Arquivos reais

| Arquivo em agent/lab/media | Bytes | Resolução | Codec vídeo/áudio | FPS | Duração |
|---|---:|---|---|---|---:|
| Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4 | 114130656 | 1280×720 | H.264 / AAC | nominal e médio 24000/1001 ≈ 23,976 | 64,898167 s |
| Red_Lettuce720P.mp4 | 70071028 | 1280×720 | H.264 / AAC | nominal 24000/1001; médio 109710000/4575821 ≈ 23,976 | 203,392 s |

Ambos coincidem em tamanho e MD5 com o inventário remoto. A decodificação integral de vídeo e áudio terminou com código 0, sem erros. Os hashes SHA-256 e MD5 completos estão em `nasa_media_validation.json`. A integridade técnica não comprova ação ou identidade.

## Origem e condições de uso

- Item: https://archive.org/details/NASA-Ultra-High-Definition
- Arquivo positivo: https://archive.org/download/NASA-Ultra-High-Definition/Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4
- Arquivo negativo: https://archive.org/download/NASA-Ultra-High-Definition/Red_Lettuce720P.mp4
- Inventário consultado: https://archive.org/metadata/NASA-Ultra-High-Definition
- Criador informado: NASA; coleções `jsc-pao-video-collection` e `nasa`.
- Marca declarada no item: http://creativecommons.org/publicdomain/mark/1.0/
- Condições oficiais: https://www.nasa.gov/nasa-brand-center/images-and-media/

A marca de domínio público é uma declaração do item, não garantia absoluta para cada componente. As regras NASA permitem uso educacional/informativo, exigem reconhecimento da fonte e vedam sugerir endosso; imagens de pessoas, uso promocional e marcas têm restrições adicionais. A descrição da alface credita música de Dexter Britain, “Slow Motion Strut Version Two”. Os direitos dessa trilha não foram comprovados separadamente. O preparo aqui é local e o Diretor existente utiliza quadros sem áudio; isto não autoriza redistribuir o MP4 com trilha, publicar comercialmente ou enviar áudio a terceiros. Nenhuma autorização de terceiros foi inferida.

## Inspeção visual — não é gabarito humano

### Positivo

A folha `nasa_visual/water_contact.jpg` mostra cartela “Astronaut Scott Kelly” em 5 s e um homem de camiseta preta segurando raquetes marrons em 10–25 s. Isso corrige a descrição anterior de camiseta azul/raquetes brancas. Em 25–31 s ele prepara o material. Nos quadros de 35–57 s aparecem duas raquetes, uma acima e outra abaixo de uma esfera transparente junto ao rosto, com posições diferentes entre quadros. Em 58 s há escurecimento; 59–60 s já mostram a cartela de encerramento.

`nasa_visual/water_boundaries.jpg` contém 31–39 s e 54–60 s a cada segundo. **35–57 s é uma região conservadora de evidência amostrada, não início/fim exatos de cada rebatida.** O rosto visível e a cartela são consistentes com a identidade declarada pela fonte, mas reconhecimento independente de Scott Kelly não foi certificado por uma pessoa. A cartela não pode substituir reconhecimento visual pelo Gemini.

### Negativo

`nasa_visual/lettuce_contact.jpg` mostra manuseio de plantas em 10–50 s, vários tripulantes com folhas em 60–100 s e consumo/manuseio em 100–200 s. Em 100 e 140 s um tripulante central leva a mão/folha à boca; em 200 s o tripulante à direita faz o mesmo. Um homem careca aparece à direita em diversos quadros, coerente com a presença de Scott Kelly descrita pela fonte. Não foi certificado humanamente quem colhe, higieniza ou come em cada intervalo; “higienizar” não é comprovado pelos quadros amostrados. Não foi observada a ação de rebater água, mas amostragem não demonstra ausência absoluta em todo o vídeo.

A descrição do item nomeia Scott Kelly, Kjell Lindgren e Kimiya Yui. Corrige-se, portanto, a descrição anterior incompleta de apenas dois tripulantes.

### Estado do gabarito

Todos os registros NASA mantêm `human_verified: false` e `identity_verified: false`; o positivo mantém `window_verified: false`. A inspeção foi feita pelo assistente sobre quadros reais, não por humano e não por Gemini. Nenhuma janela anteriormente estimada foi promovida a verdade. O piloto real NASA é recusado antes de criar o modelo enquanto faltar confirmação humana.

## Catálogo e executor

`bench_executor.py` contém `NASA_MEDIA`, `NASA_REQUEST` e `NASA_SCENARIOS`, selecionados explicitamente por `--pilot nasa`. Os 11 cenários históricos e seus IDs/fontes permanecem intactos. Novos IDs:

- `p1_nasa_water_paddles`: pedido de rebater água; candidato água.
- `n3_nasa_wrong_action`: mesmo pedido e identidade; candidato alface; esperado `needs_review`, com rejeição por ação incompatível quando comprovada pelo Diretor.

O diretório padrão de mídia passa a `agent/lab/media/`, conforme destino autorizado. Os resultados do executor continuam em `~/scene_director_lab/results/`. Não há alterações nos validadores do Diretor ou de produção.

## Resultado offline real

Suíte antes das alterações: **72 aprovados em 71,58 s**. Suíte após as alterações e os três testes NASA adicionais: **75 aprovados em 66,02 s**, zero reprovados ou pulados. Testes antigos preservados; novos testes cobrem catálogo explícito sem substituir históricos, isolamento dos dois cenários offline e bloqueio real antes de criar modelo sem gabarito humano.

Relatório original: `/root/scene_director_lab/results/bench_offline_20261222T003615Z.json`; cópia no laboratório: `nasa_offline_report.json`.

- Dois cenários selecionados; nenhum dos nove outros cenários foi executado.
- Ambos localizaram mídia, hash, resolução e duração.
- Positivo: 8/8 quadros, timestamps 4,06; 12,17; 20,28; 28,39; 36,51; 44,62; 52,73; 60,84 s.
- Negativo: 8/8 quadros, timestamps 12,71; 38,14; 63,56; 88,98; 114,41; 139,83; 165,25; 190,68 s.
- Nenhuma falha de extração; piso de 720p cumprido.
- Ambos: `blocked_by: gemini_not_called: modo offline`, `obtained: null`, `judgement: not_executed`.
- Resumo: 2 cenários, 0 decisões executadas, 0 aprovados, 0 reprovados, 0 multimodal real, 0 simulações. Resumo e linhas individuais conferidos por assertions.

## Pendências para o piloto real

1. Confirmar humanamente identidades, ação e janela positiva usando arquivos e folhas de contato.
2. Delimitar individualmente o sujeito/ação no negativo; não atribuir a Scott o que outro tripulante faz.
3. Manter avaliação somente visual/sem trilha e sem redistribuição; qualquer uso diferente requer esclarecer direitos de terceiros.
4. Autorizar separadamente chamadas reais. A classe Gemini atual ainda usa timeout 90 s, retries e orçamento de 14 turnos; os limites pedidos de 30 s e 3 HTTP/cenário exigem adaptação isolada antes do piloto. Nenhuma chamada foi feita para testar esses limites nesta etapa.

Produção, banco, migrações, DNA, configurações, dependências e ZIP não foram alterados. O arquivo de cache `agent/__pycache__/youtube_runtime.cpython-313.pyc` já estava não rastreado no início desta etapa e foi preservado, sem ser tratado como mudança funcional.