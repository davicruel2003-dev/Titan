# TITAN Companion — voz e palavra de ativação

- Palavra de ativação em espera: **Jarvis** (correspondência textual exata por palavra).
- `Ultron`, `javis`, `javes` e aproximações fonéticas não ativam o assistente.
- Hipóteses parciais do Android SpeechRecognizer não podem acordar o assistente; a ativação ocorre somente após o resultado final do reconhecimento.
- Sem a palavra Jarvis, fala ambiente é ignorada no modo de espera.
- Depois de ativado, há uma janela curta de conversa para perguntas de acompanhamento; expirado o período, volta a exigir Jarvis.
- A voz usa TTS pt-BR instalado no Android, priorizando uma voz masculina quando disponível, com pitch e velocidade mais graves/comedidos. O timbre exato depende da voz instalada no aparelho.

## Limitação importante

O `SpeechRecognizer` do Android é um reconhecedor geral de fala, não um detector acústico dedicado de palavra-chave. A filtragem reduz ativações acidentais, mas não pode garantir zero falsos positivos se áudio ambiente for transcrito como “Jarvis”. Para garantia mais forte, é necessário integrar um motor local de wake-word (com modelo acústico dedicado) e testar no aparelho real.
