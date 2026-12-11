# TITAN VISION AI

Aplicativo de análise do OTC da XGlobal, em paper. Fundo `#000000`, acento `#00FF7F`, pensado para o Android.

Não envia ordem real. Não guarda senha. Não preenche gráfico com preço de outra fonte. Não certifica 80% sem intervalo de confiança e sem payout autenticado — e o payout autenticado está **NÃO AUTENTICADO**.

## Como rodar

No servidor Linux, na raiz do repositório:

```bash
python3 -m pip install -r backend/requirements.txt
bash scripts/run.sh
```

O comando baixa os candles públicos se ainda não existirem, gera `backend/artifacts/probabilidades-v1.json` se ele não existir, e deixa o processo em background em `0.0.0.0` na porta `PORT` (padrão 8080), pronto para um proxy reverso. Log: `backend/data/titan.log`.

Túnel HTTPS, por exemplo:

```bash
cloudflared tunnel --url http://127.0.0.1:8080
```

No Chrome do Android, abra o endereço `https://` do túnel e use Adicionar à tela inicial. O app não tem `localhost` no frontend. O WebSocket usa `window.location` e `wss` quando a página é HTTPS.

Para o estudo cronológico, que grava `backend/artifacts/estudo.json`:

```bash
cd backend
PYTHONPATH=. python3 -m research.download
PYTHONPATH=. python3 -m research.run_study
```

Sem esse arquivo o painel monitora e mostra AGUARDAR. Nenhum ativo fica aprovado.

## Ollama e Gemini gratuito

Os dois nascem desligados e com peso zero. Não há adaptador da OpenAI, da Anthropic nem da xAI.

- Ollama: instale o modelo local, exporte `OLLAMA_ENABLED=1` e, se quiser, `OLLAMA_MODEL`. Há teto de 4 chamadas por minuto. Se o serviço não responder, o voto é abstenção.
- Gemini gratuito: exporte `GEMINI_API_KEY` com uma chave sem cobrança. Teto de 8 chamadas por dia. Resposta 401, 403, 429 ou menção a cobrança desliga o assessor por 24 horas. A chave não é gravada no código nem no log.

Esses votos não mudam o sinal até um teste forward. Não entram no backtest.

## O que é real

- Candles e WebSocket da XGlobal, hosts do spec, slot `mybroker-8`, tipo `otc`.
- Dez ativos da lista. Qualquer outro devolve `ATIVO NÃO RECONHECIDO — GRÁFICO NÃO ALTERADO.`
- Paper de US$ 20, meta de US$ 120 visível, meta de US$ 1.000 visível e bloqueada.
- EV só com payout digitado, sempre `HIPOTÉTICO — NÃO AUTENTICADO`.

## Documentos

- `docs/ARQUITETURA.md`
- `docs/PESQUISA.md`
- `docs/RELATORIO_EXECUCAO.md` — o que passou, falhou ou não rodou, com os números do estudo.
