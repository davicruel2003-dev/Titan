# Relatório de execução

Data da corrida: 11 de dezembro de 2026. Protocolo `titan-selective-v1`, SHA-256 `fad7f7b8578a1108a55784735db151552a5f6472b1ab30ab34af5a1d78989883`.

Nenhum ativo foi aprovado. O paper não abre operação. O certificado de todos é **NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE**. O payout autenticado é **NÃO AUTENTICADO**. A meta de US$ 1.000 permanece bloqueada.

## O que é real e o que não é

Real, medido nesta máquina:

- Dez ativos, 43.432 candles M1 cada um, só do agregador `symbol-prices-aggregator.mybrokerdev.com`, slot `mybroker-8`, `type=otc`. Cerca de 30 dias. O arquivo local é `backend/data/m1.npz` (não vai no git).
- WebSocket `wss://symbol-ws.mybrokerdev.com/ws?slot=mybroker-8` aceita `{"action":"subscribe","pair":"...","slot":"mybroker-8","market":"otc"}` e responde `{"type":"subscribed",...}`. O preço chega em `symbol.price.update` com `openPrice`, `highPrice`, `lowPrice`, `closePrice`, `volume`, `time`, `processedAt`, `provider:"mybroker"`.
- Estudo de 150 configurações (10 ativos × M1/M5/M15/M30/H1 × horizontes de 1, 3 e 5 barras). Resultado em `backend/artifacts/estudo.json`.

Não é dado de mercado:

- Qualquer coisa marcada `HIPOTÉTICO — NÃO AUTENTICADO`.
- Votos de Ollama ou Gemini. Estão no código, desligados, peso zero. Não houve backtest deles.
- Fear & Greed, taxa do BCE e spot da Kraken. Os três responderam HTTP 200 nesta sessão, mas **não entraram no walk-forward**. Sem esse teste, o peso é zero. Não substituem candle.

Não foi feito:

- Contornar o 401. `GET https://broker-api.mybrokerdev.com/trades` devolveu 401 `Token not provided`. Não há payout público: `/payout`, `/payouts` e `/public/payout` deram 404. Por isso o campo autenticado fica NÃO AUTENTICADO.
- Teste de 45 segundos parado no relógio. O cliente corta a sessão se passam 45 s sem preço; o teste automático cobre o parse, a assinatura e uma queda de servidor local, não a espera cheia.
- Inclusão histórica do contexto externo. Os endpoints respondem; a vantagem fora da amostra não foi medida.
- Validação forward de LLM. Sem chave e sem dias de paper acumulado.
- Soak de 24 horas e um aparelho Android físico. A interface foi aberta em viewport de celular no Chrome desta máquina.
- Holdout confirmatório por ativo. A regra congelada só chega nele se o desenvolvimento tiver configuração elegível. Nenhuma teve. Inventar esse holdout seria escolher depois de ver o número.

## Fase 2 — o que a XGlobal devolveu

`GET /candles` sem query: 400, pedindo `symbol`, `slot`, `type`, `interval` (`1m`, `2m`, `5m`, `15m`, `30m`, `1h`, `1d`), `startTime` e `endTime` inteiros.

Com `type=otc` e símbolo `BTCUSDT.OTC` a resposta é 200 e `data[]` com `time`, `openPrice`, `closePrice`, `highPrice`, `lowPrice`, `volume`. `type=OTC` ou símbolo sem `.OTC` volta `data` vazio. Uma janela longa de M1 devolve no máximo 500 velas a partir de `startTime`, não as últimas. O download andou para a frente.

Janela de 1h em −30 dias tinha velas. Em −31 dias, não. O arquivo baixado confirma a mesma profundidade nos dez ativos: 43.432 M1.

`DOGEUSDT.OTC` não está na lista. O REST devolveu zero velas. O WebSocket chegou a responder `subscribed` para ele; o aplicativo não assina e não troca o gráfico.

Não apareceu evento oficial de seleção da Traderoom. A troca de ativo é manual. Ativo fora da lista: `ATIVO NÃO RECONHECIDO — GRÁFICO NÃO ALTERADO.`

O `/health` do WebSocket lista provedores internos (binance, tiingo, otc). Este processo não fala com eles. O preço usado é o que chega no host da XGlobal.

## Estudo — números

Amostra: 43.432 barras M1 por ativo, agregadas para os outros tempos só quando o balde de 5, 15, 30 ou 60 minutos está completo.

Regra de elegibilidade, escrita antes da corrida: pelo menos 3 folds de teste com amostra, cobertura média até 40%, limite inferior de Wilson (95%) acima de 0,50. GBM e a rede só recebem peso se ganharem 0,01 nesse limite. Aprovação de paper ainda exigiria o holdout seguinte, n ≥ 30 e p-valor abaixo de 0,05/10.

Resultado: **0 de 150 elegíveis. 0 ativos aprovados. GBM incluído em 0. Rede incluída em 0.**

89 configurações emitiram algum sinal no walk-forward de desenvolvimento. 61 ficaram o tempo todo em AGUARDAR. 30 tiveram 3 ou mais folds utilizáveis; nenhuma delas passou de 0,50 no limite inferior.

O maior limite inferior foi EURUSD.OTC, M1, horizonte 5:

- 492 acertos em 922 sinais
- taxa 53,36%
- limite inferior de Wilson 0,4865
- cobertura média 32,5%
- só 2 folds utilizáveis de 5

O melhor limite entre as que tiveram 3 folds foi XRPUSDT.OTC, M1, horizonte 3:

- 506 acertos em 1.018 sinais
- taxa 49,71%
- limite inferior 0,4621
- cobertura 23,7%

O maior ponto percentual foi SOLUSDT.OTC, M30, horizonte 1: 22 acertos em 34 sinais, 64,7%. O limite inferior ficou em 0,479, a cobertura em 70,8% e houve 1 fold. Não é vantagem. É amostra curta.

Busca da rede, só no pedaço inicial de BTC M5, horizonte 3, métrica Brier (0,25 é o chute de uma moeda):

| Arquitetura | Brier |
| --- | ---: |
| TCN, 8 canais | 0,2520 |
| TCN, 16 canais | 0,2529 |
| LSTM, hidden 16 | 0,2509 |
| LSTM, hidden 32 | 0,2504 |
| Transformer pequeno | 0,2498 |

O transformer ganhou a busca por uma margem mínima e, nas 40 configurações em que foi testado no walk-forward, não melhorou o comitê. As outras 110 nem o chamavam, porque o protocolo limita a rede a M5 e M15, horizontes 1 e 3.

Não há DSR de uma estratégia escolhida: não houve estratégia elegível para levar ao holdout. O DSR unitário está implementado e o teste reproduz o exemplo publicado (cerca de 0,900 com os parâmetros de Bailey e López de Prado). Aplicá-lo aqui, em dinheiro, exigiria payout autenticado. Não existe.

Correlação de retornos M5 no arquivo: 45 pares. Os primeiros são baixos (ADA com BTC 0,023; ADA com ETH 0,005). Isso descreve o histórico. Não é sinal e não libera operação.

## Testes

`cd backend && PYTHONPATH=. python3 -m pytest tests -q`

10 passaram, 0 falharam:

- constantes de segurança e ausência de URL da OpenAI, Anthropic e xAI
- integridade OHLC, agregação sem balde incompleto, meia-noite em America/Sao_Paulo
- recusa de candle sintético e preservação dos dados da decisão na liquidação
- feature causal, perturbação do futuro, purga do horizonte, filtro HMM
- quórum em AGUARDAR, sequência curta sem suspensão, promoção só com diferença significativa
- Wilson e o exemplo numérico do Deflated Sharpe
- paper bloqueado sem aprovação, mão que não sobe depois da perda, correlação, EV hipotético, certificado
- guarda do host REST e parse do WebSocket, inclusive ativo ignorado
- API, carimbo NOT_CERTIFIED, monitoramento interrompido sem feed, CSS com alvo de 48 px
- cliente WebSocket contra servidor local: assina, recebe um preço e a conexão cai

Não executado, de propósito ou por falta de condição: soak, aparelho físico, backtest de LLM, walk-forward do contexto externo, espera de 45 s do watchdog, holdout confirmatório (não houve candidato).

## Interface

PWA em preto `#000000` e verde `#00FF7F`. Abas Mercado, Comitê, Paper e Estudo. Gráfico de velas com M1, M5, M15, M30 e H1, SMA 20 e EMA 21. O paper mostra US$ 20, a meta de 120 e a de 1.000 como bloqueada. O EV pede um payout e escreve HIPOTÉTICO — NÃO AUTENTICADO.

Com o processo parado ou o feed caído o texto é **MONITORAMENTO INTERROMPIDO**. Não há promessa de 24 horas.

## Como ler a missão de US$ 20 a US$ 1.000

A etapa 1 está armada e vazia: há saldo simulado de US$ 20 e nenhum ativo com vantagem fora da amostra. Operar os dez, ou três, ou um, quebraria a regra. A etapa 4 não começa. Se no futuro um ativo passar no holdout com o Bonferroni e ainda assim o payout continuar não autenticado, o certificado de 80% continua fechado. Taxa de acerto não é lucro.

## Veredito desta rodada

O painel agora mostra, para cada ativo e para o tempo escolhido, a probabilidade calibrada da próxima vela e uma sugestão. A sugestão não é o sinal certificado. O paper automático antigo continua exigindo aprovação e o carimbo de 80%, que ninguém tem. As sugestões podem ir para um segundo livro, "Paper experimental (não certificado)", com US$ 20 e stake fixa de US$ 0,40 (2% do início, em dólares constantes).

Nesta amostra a probabilidade calibrada ficou entre 0,500 e 0,509. Nenhuma ultrapassa o limiar escolhido no desenvolvimento (0,52 ou 0,55). A sugestão ao vivo, portanto, é **AGUARDAR**, com o selo de não certificado e o acerto da faixa. Isso é o resultado, não um atalho.

O arquivo `backend/artifacts/estudo.json` não foi regravado. O SHA-256 dele continua `76b54c6d3ff99935d992e33cffb86d3cb71694a2c4dc2d4f70237bbaab619d6a`. O novo artefato é `backend/artifacts/probabilidades-v1.json`. A auditoria dos candles está em `backend/artifacts/auditoria-dados-v1.json`.

## Integridade dos candles

Arquivo `backend/data/m1.npz`, 6.967.154 bytes, SHA-256 `9da5b1f8339bc06ff47fa1343ca6b4b4fbe962233a6771c474698e8dd1261dfd`.

Cada um dos dez ativos: 43.432 timestamps, 0 duplicatas, 4 intervalos que não são de 60 segundos. Não houve preenchimento desses buracos.

## Calibração M1, próxima vela

Método escolhido só na validação: Platt, exceto EURUSD, em que a isotônica teve Brier melhor numa fatia com n suficiente. O Brier de uma moeda é 0,25. O limite da sugestão saiu da grade 0,52 / 0,55 / 0,58 / 0,60 no desenvolvimento.

| Ativo | P(alta) | Método | Limiar | Brier OOS | Faixa n | Acertos | Frequência | IC 95% |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |
| ADAUSDT.OTC | 0,5075 | Platt | 0,52 | 0,2501 | 2755 | 1399 | 50,8% | 48,9–52,6% |
| BTCUSDT.OTC | 0,5058 | Platt | 0,55 | 0,2502 | 1749 | 873 | 49,9% | 47,6–52,3% |
| ETHUSDT.OTC | 0,5025 | Platt | 0,55 | 0,2502 | 5753 | 2884 | 50,1% | 48,8–51,4% |
| SOLUSDT.OTC | 0,5000 | Platt | 0,55 | 0,2505 | 2823 | 1376 | 48,7% | 46,9–50,6% |
| XRPUSDT.OTC | 0,5006 | Platt | 0,55 | 0,2504 | 2854 | 1403 | 49,2% | 47,3–51,0% |
| EURUSD.OTC | 0,5094 | isotônica | 0,52 | 0,2500 | 2460 | 1224 | 49,8% | 47,8–51,7% |
| GBPUSD.OTC | 0,5085 | Platt | 0,55 | 0,2501 | 4216 | 2110 | 50,1% | 48,5–51,6% |
| EURGBP.OTC | 0,5017 | Platt | 0,55 | 0,2502 | 4174 | 2050 | 49,1% | 47,6–50,6% |
| USDJPY.OTC | 0,5028 | Platt | 0,55 | 0,2514 | 5257 | 2702 | 51,4% | 50,0–52,7% |
| GOOGLUSDT.OTC | 0,5036 | Platt | 0,55 | 0,2501 | 4227 | 2096 | 49,6% | 48,1–51,1% |

EURUSD foi o único com sugestões no holdout posterior: 1.778 sinais, acerto 49,3%. Abaixo do limiar de certificação e abaixo do que um payout típico exigiria para valor esperado positivo. O sinal certificado continua AGUARDAR nos dez.

## Controles

Um teste lê as constantes e compara com os valores exigidos. Nada mudou: PAPER_ONLY=ACTIVE, XGLOBAL_ONLY=ACTIVE, SHADOW_ONLY=true, REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, EXTERNAL_FALLBACKS_DISABLED=true, SYNTHETIC_DATA=PROHIBITED, MARTINGALE=1.0x_HARD_BLOCKED, KELLY=LOCKED_PENDING_80PCT_CERTIFICATION. O `POST /api/models/rollback` responde 403. Não há rota de shell nem de execução de comando.

## Pesquisa técnica

Fontes abertas nesta rodada, ou no estudo imediatamente anterior deste mesmo repositório quando o PDF já tinha sido lido.

1. Wilson, Edwin B. *Probable Inference, the Law of Succession, and Statistical Inference.* Journal of the American Statistical Association, 22(158), 209–212, 1927. https://www.jhanley.biostat.mcgill.ca/c607/ch08/wilson_jasa_1927.pdf  
   É a origem do intervalo que o painel mostra em volta da taxa de acerto. O texto deixa claro que o intervalo fala da incerteza da amostra, não de uma certeza sobre o parâmetro.

2. Brier, Glenn W. *Verification of Forecasts Expressed in Terms of Probability.* Monthly Weather Review, 78(1), 1–3, 1950. https://journals.ametsoc.org/view/journals/mwre/78/1/1520-0493_1950_078_0001_vofeit_2_0_co_2.xml  
   O escore de Brier é a distância entre a probabilidade anunciada e o que aconteceu. Aqui ele fica em 0,25, o valor de uma moeda.

3. Platt, John C. *Probabilistic Outputs for Support Vector Machines and Comparisons to Regularized Likelihood Methods.* Advances in Large Margin Classifiers, MIT Press, 1999. Citado e usado como base em Niculescu-Mizil e Caruana, abaixo.  
   A calibração de Platt, uma logística em cima do escore, é o padrão deste painel.

4. Niculescu-Mizil, Alexandru; Caruana, Rich. *Predicting Good Probabilities with Supervised Learning.* ICML 2005. https://doi.org/10.1145/1102351.1102430 e https://www.cs.cornell.edu/~alexn/papers/calibration.icml05.crc.rev3.pdf  
   Compara Platt e regressão isotônica. A isotônica exige mais dados e overfita fácil. Por isso ela só entra se a fatia de validação tem pelo menos 500 pontos e o Brier melhora. Foi o caso só do EURUSD.

5. Bailey, David H.; López de Prado, Marcos. *The Deflated Sharpe Ratio.* The Journal of Portfolio Management, 40(5), 94–107, 2014. https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf  
   Continua no código como correção de busca múltipla. Não há estratégia elegível para um DSR monetário, e o payout não está autenticado.

6. López de Prado, Marcos. *Advances in Financial Machine Learning.* Wiley, 2018. Resumo do autor: https://www.quantresearch.org/Innovations.htm  
   A purga do horizonte e a separação entre lado e decisão de agir vêm daí. A barreira tripla não é o rótulo, porque o vencimento aqui é fixo.

7. Hamilton, James D. *A New Approach to the Economic Analysis of Nonstationary Time Series and the Business Cycle.* Econometrica, 57(2), 357–384, 1989. https://doi.org/10.2307/1912559  
   Base do regime de dois estados já usado no comitê. O filtro é causal.

8. Bai, Shaojie; Kolter, J. Zico; Koltun, Vladlen. *An Empirical Evaluation of Generic Convolutional and Recurrent Networks for Sequence Modeling.* arXiv:1803.01271, 2018. https://arxiv.org/abs/1803.01271  
   Define a TCN causal que entrou na busca de arquitetura. O Brier dela não bateu uma moeda de forma útil.

9. Ke, Guolin; Meng, Qi; Finley, Thomas; Wang, Taifeng; Chen, Wei; Ma, Weidong; Ye, Qiwei; Liu, Tie-Yan. *LightGBM: A Highly Efficient Gradient Boosting Decision Tree.* NeurIPS, 2017. https://proceedings.neurips.cc/paper_files/paper/2017/file/6449f44a102fde848669bdd9eb6b76fa-Paper.pdf  
   Referência do boosting eficiente. O estudo usa o boosting por histograma do scikit-learn, não a biblioteca LightGBM. Nenhum dos dois ganhou peso.

10. Kelly Jr., J. L. *A New Interpretation of Information Rate.* Bell System Technical Journal, 35(4), 917–926, 1956. https://onlinelibrary.wiley.com/doi/abs/10.1002/j.1538-7305.1956.tb03809.x  
    Explica o critério que este app mantém bloqueado. Sem certificação e sem payout autenticado, Kelly não é usado.

11. Lo, Andrew W. *The Adaptive Markets Hypothesis.* Journal of Portfolio Management, 30, 15–29, 2004. https://www.mit.edu/~alo/Papers/JPM2004.html  
    Lembra que uma vantagem, se existir, muda de regime. Por isso uma sequência curta de perdas não apaga um ativo, e uma janela longa pode suspender.

12. CFTC e SEC. *Investor Alert: Binary Options and Fraud.* https://www.cftc.gov/LearnAndProtect/AdvisoriesAndArticles/fraudadv_binaryoptions.html e https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-alerts/investor-61  
    O alerta mostra o exemplo em que um payout de 50% com chance de 50% tem valor esperado negativo, e lista fraudes de plataforma. É o motivo de o EV hipotético não virar promessa e de não haver ordem real.

13. ESMA. *Decision (EU) 2018/795*, 22 de maio de 2018. https://eur-lex.europa.eu/eli/dec/2018/795/oj  
    Proibiu, para clientes de varejo na União Europeia, a venda de opções binárias: pagamento fixo ou zero, só no vencimento. O TITAN não vende esse contrato e não executa ordem.

## Como abrir no celular

No servidor Linux, na pasta do repositório:

```bash
bash scripts/run.sh
```

Isso baixa os candles públicos se `backend/data/m1.npz` não existir, calcula `probabilidades-v1.json` se ele não existir, e sobe o processo em background em `0.0.0.0` na porta `PORT` (padrão 8080), com `--proxy-headers`. Log em `backend/data/titan.log`. Se o pid ainda estiver vivo, o comando não sobe outro.

O túnel, à parte:

```bash
cloudflared tunnel --url http://127.0.0.1:8080
```

No Chrome do Android, abra o `https://` que o túnel mostrar. O frontend só usa caminhos relativos. O WebSocket sai de `window.location`: `wss` quando a página é `https`. Para instalar, menu do Chrome → Adicionar à tela inicial. O manifesto e o service worker estão na raiz (`/manifest.webmanifest` e `/sw.js`).

## Testes desta rodada

`cd backend && PYTHONPATH=. python3 -m pytest tests -q` — 15 passaram, 0 falharam. Os novos cobrem calibração que ignora o futuro, sugestão separada do sinal certificado, ledger experimental que não mexe no saldo certificado, EV e break-even, Monte Carlo com a mesma seed, e o fechamento do rollback no link público.

## Limite de acertividade

Rodada posterior, artefato `backend/artifacts/limite-v1.json`, holdout congelado em `holdout-freeze-v1.json`. Veredito: **LIMITE DE ACERTIVIDADE COMPLETO**. Teto de Fano entre 50,9% e 51,6%. 27.370 configurações. Nenhum candidato sobrevive ao holdout com Bonferroni. PBO da CSCV = 0,47. Detalhe em `docs/LIMITE_ACERTIVIDADE.md`. O `estudo.json` anterior não foi regravado.

## Pendente

- Acompanhar ao vivo o ledger experimental exige o processo ligado, feed da XGlobal e um payout hipotético digitado. Sem o payout, a sugestão que ficaria abaixo do break-even não liquida dinheiro.
- As probabilidades atuais não cruzam o limiar. Não há COMPRA ou VENDA honesta para forçar.
- Contexto externo e LLM gratuito continuam com peso zero.
- Não houve teste de um dia inteiro nem de um aparelho físico além do viewport do Chrome.
