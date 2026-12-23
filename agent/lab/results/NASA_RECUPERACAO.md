# Recuperação das mídias NASA (sem Gemini)

## Limitação do ambiente

Na inspeção desta sessão, não existiam `/root/scene_director_lab/media/` nem `agent/lab/media/`.
Os hashes e tamanhos anteriores permaneciam em `nasa_media_validation.json`. Não foi recuperada uma cópia original local.
Não há garantia de retenção dos MP4 ignorados pelo Git após reiniciar o ambiente. O mecanismo é **recuperação reproduzível**, não armazenamento permanente: a preparação precisa ser executada novamente se os arquivos desaparecerem, com acesso HTTP e as fontes disponíveis.
Nenhum download ou chamada Gemini acontece automaticamente quando se executa `status` ou `offline`.

## Comandos separados

```text
PYTHONDONTWRITEBYTECODE=1 python agent/lab/media_prep.py
PYTHONDONTWRITEBYTECODE=1 python agent/lab/bench_executor.py status --pilot nasa
PYTHONDONTWRITEBYTECODE=1 python agent/lab/bench_executor.py offline --pilot nasa
PYTHONDONTWRITEBYTECODE=1 pytest agent/lab -q -p no:cacheprovider
```

O preparador usa apenas biblioteca padrão e FFmpeg/FFprobe já disponíveis. Sem yt-dlp, dependências novas ou IA.
Os arquivos finais ficam em `agent/lab/media/`; `.gitignore` local ao laboratório protege o diretório e MP4 sem alterar o `.gitignore` gerenciado na raiz. Não há Git LFS.

## Contrato de integridade

- Apenas os dois URLs fixados de `https://archive.org/download/NASA-Ultra-High-Definition/`.
- SHA-256 e tamanho fixados a partir da validação anterior; nunca atualizados para acomodar um download diferente.
- Arquivo existente válido: reutilização sem HTTP; divergente: erro explícito, sem overwrite ou novo download automático.
- Cópia preservada em `~/scene_director_lab/media/`, quando presente: hash conferido antes de copiar.
- Arquivo temporário `.part` no mesmo diretório; download completo, hash e tamanho exatos, container MP4, vídeo >=1280×720, duração/FPS positivos e decodificação integral de vídeo/áudio.
- Publicação atômica sem sobrescrever um destino concorrente (hard link no mesmo filesystem); remoção do temporário em sucesso ou falha.
- Um erro não publica a mídia nem modifica os hashes esperados. Falha em um arquivo não impede registrar o diagnóstico do outro.
- HTTP sem retry, timeout de socket de 30 segundos, limite total verificado entre blocos de 600 segundos e limite de tamanho esperado.
- Registro individual `.prepared.json` e consolidado `preparation.json`, ignorados junto com os binários. Relatório de execução copiado para `results/nasa_recovery_validation.json` após término.
- O executor também verifica tamanho/hash NASA antes da extração. Ausência ou divergência: orientação para preparação e `not_executed`, nunca aprovação/rejeição.

## Arquivos esperados

| Arquivo | Bytes | SHA-256 fixado |
|---|---:|---|
| Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4 | 114130656 | ea821aeb6327b640357f94e6a4bbebef1608415cac4efbc45698777c692a50d1 |
| Red_Lettuce720P.mp4 | 70071028 | 893ff20f146f58e9265e3dc38e3ebf4574dc5d2936c41cab587677eb0c7c7c6d |

Estes valores são assinaturas esperadas do relatório anterior. Uma nova execução só confirma recuperação quando a validação dos arquivos efetivos termina.

## Isolamento e pendências

Os 11 cenários históricos, os dois cenários NASA, as janelas preliminares e os bloqueios humanos foram preservados. Nenhum validador do Diretor foi alterado. A preparação não importa produção, Diretor ou Gemini.
Gabarito temporal e identidade humana continuam não verificados. Persistem a autorização separada para Gemini, a adaptação isolada dos limites de chamadas/timeout antes do piloto real e a ressalva sobre direitos da trilha de terceiros da alface. As fontes e condições já documentadas em `NASA_PREPARACAO.md` continuam sendo referências, não garantia irrestrita de direitos. Nenhuma nova identidade ou janela foi afirmada nesta recuperação.
