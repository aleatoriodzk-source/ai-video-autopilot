# VoiceStudio no Autopilot (voz clonada grátis pelo seu PC)

## Como vai funcionar para você
1. Você instala e abre o VoiceStudio no seu Windows (programa grátis, com instalador).
2. Na aba **Vozes** do site, cada voz clonada (ex.: "Odisseu") ganha a opção **"Narrar pelo VoiceStudio"** e um campo com o nome da voz como ela aparece no VoiceStudio.
3. Na aba **Agente**, aparece um aviso "VoiceStudio: conectado / não encontrado", para você saber antes de criar o vídeo.
4. Ao produzir, o agente manda cada frase do roteiro para o VoiceStudio e recebe o áudio com a voz clonada.
5. Se o VoiceStudio estiver fechado ou falhar, o vídeo **não para**: o log diz claramente o motivo e usa a próxima opção (ElevenLabs, se tiver chave → clonador do PC → voz grátis).

## Ordem de preferência da voz clonada
```text
VoiceStudio aberto?  ── sim ──> narra pelo VoiceStudio
        │ não
ElevenLabs com chave? ── sim ──> narra na nuvem
        │ não
Clonador do PC instalado? ── sim ──> narra local
        │ não
Voz grátis no ritmo da voz clonada (com aviso no log)
```

## Etapas
1. **Confirmar a conexão do VoiceStudio** na documentação oficial e no código dele (endereço, porta, formato do pedido e como escolher a voz). Nada é programado sobre suposição.
2. Agente: novo conector do VoiceStudio, checagem rápida se está aberto, narração por cena e queda automática para a próxima opção.
3. Site: opção na aba Vozes, nome da voz no VoiceStudio e o aviso de conexão na aba Agente; texto da aba corrigido (hoje fala só de instalar o clonador pesado).
4. Testes do agente para: VoiceStudio respondendo, fechado e com erro no meio do vídeo.
5. ZIP novo do agente para você substituir.

## Detalhes técnicos
- `agent/voice.py`: `voicestudio_ok(base_url)` (timeout curto) e `voicestudio_tts(text, voice, out_wav, base_url)`, convertendo para WAV mono como as outras vozes.
- `agent/agent.py` (step de narração, bloco `clone, cv = ...`): novo ramo antes do ElevenLabs; `base_url` vem de `config.json` (`voicestudio_url`, padrão a confirmar na etapa 1); workers de narração limitados (ex.: 2) quando VoiceStudio; cache por hash já inclui o motor.
- Heartbeat do agente envia `voicestudio: true/false` junto ao status já existente, para o aviso na aba Agente.
- Voz: campos `engine` e `voicestudio_voice` guardados em `voices.stats` (JSON existente), sem mudar tabelas.
- `src/routes/_authenticated/vozes.tsx` e tela do Agente: só interface.
- ZIP `public/downloads/agente-estudio-windows.zip` atualizado com `voice.py` e `agent.py`; `test_day1.py` confirma.

## Fora deste plano
- Correções da Etapa 5 (lista de hoje) ficam para o lote separado.
