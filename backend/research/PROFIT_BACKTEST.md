# PAPER automático — backtest no holdout congelado

Política medida: stake fixa de US$ 1, uma posição por ativo, sugestão COMPRA/VENDA do modelo (inclusive não certificada), AGUARDAR/HOLD e buraco de vela ficam de fora. Payout de 80% é suposto, não autenticado.

Holdout congelado: 2026-12-05T14:16:00-03:00 até 2026-12-11T15:02:00-03:00 (o arquivo de freeze não foi alterado).
Modelo do número principal: Platt ajustado só com rótulos encerrados antes de 2026-12-05T14:16:00-03:00. O limiar é o que já estava em `probabilidades-v1.json`.
Refit walk-forward, só como comparação: a cada 240 velas, ainda sem rótulo futuro.

## Números principais (modelo congelado antes do holdout, payout suposto 80%)

- Operações decisivas: 0 (empates 0).
- Acerto: —. IC 95% de Wilson: — (sem operações).
- Break-even: 70% → 58.82%, 80% → 55.56%, 85% → 54.05%, 92% → 52.08%.
- EV por operação: 70% —, 80% —, 85% —, 92% — US$.
- Saldo simulado desde US$ 20, com os dez ativos ao mesmo tempo: mínimo 20.00, final 20.00, drawdown máximo 0.00.
- A meta de US$ 120 no caminho histórico: não.
- Bootstrap de 2000 caminhos (reamostra das operações, ordem nova, stake US$ 1): chance de tocar US$ 120 = 0.00%; chance de ruína (saldo abaixo de US$ 1) = 0.00%.

### Por ativo

| Ativo | Ops | Acerto | Wilson 95% | EV 80% |
|---|---:|---:|---|---:|
| ADAUSDT.OTC | 0 | — | — | — |
| BTCUSDT.OTC | 0 | — | — | — |
| ETHUSDT.OTC | 0 | — | — | — |
| SOLUSDT.OTC | 0 | — | — | — |
| XRPUSDT.OTC | 0 | — | — | — |
| EURUSD.OTC | 0 | — | — | — |
| GBPUSD.OTC | 0 | — | — | — |
| EURGBP.OTC | 0 | — | — | — |
| USDJPY.OTC | 0 | — | — | — |
| GOOGLUSDT.OTC | 0 | — | — | — |

## Por que o holdout não operou

No modelo congelado, p(alta) no holdout ficou entre 0.4873 e 0.5074. No walk-forward, entre 0.4855 e 0.5126. Barras além do limiar congelado: 0 (congelado) e 0 (walk-forward), em 86870 pares ativo-vela (8687 minutos em cada um dos 10 ativos).
O limiar publicado é 0,52 ou 0,55. A sugestão só vira COMPRA/VENDA fora desse intervalo. Dentro dele o modo responde AGUARDAR e não abre trade.

## A mesma regra antes do corte (não é a confirmação)

No desenvolvimento, a política de base abriu 10156 operações, acerto 50.01%, Wilson 49.04% a 50.98%, EV a 80% -0.097 US$. Já ali o acerto está abaixo do break-even de 55,56%.

## Walk-forward no mesmo holdout

Acerto —, Wilson — (sem operações), EV 80% —, saldo final 20.00.

## Variações

Os filtros foram definidos e ranqueados só nas velas anteriores ao holdout. O critério de escolha foi o limite inferior de Wilson. O holdout foi lido depois, uma vez para cada filtro já listado.

Melhor no desenvolvimento: **três ativos de maior EV no desenvolvimento, 1m**. Desenvolvimento: acerto 50.88%, Wilson 49.54% a 52.21%, EV 80% -0.081. Holdout: 0 operações, acerto —, Wilson — (sem operações), EV 80% —, saldo final 20.00.
DSR desse holdout, com os Sharpes de desenvolvimento das 13 variações: 0.000. PBO da CSCV no desenvolvimento: 0.357 em 56 combinações.

| Filtro | Ops no dev | Acerto dev | EV dev 80% | Ops no holdout | Acerto holdout |
|---|---:|---:|---:|---:|---:|
| limiar congelado, 1m, horizonte 1, dez ativos | 10156 | 50.01% | -0.097 | 0 | — |
| limiar global 0.52, 1m, horizonte 1 | 33757 | 49.81% | -0.101 | 0 | — |
| limiar global 0.55, 1m, horizonte 1 | 4687 | 49.86% | -0.101 | 0 | — |
| limiar global 0.58, 1m, horizonte 1 | 803 | 48.44% | -0.127 | 0 | — |
| limiar global 0.60, 1m, horizonte 1 | 0 | — | — | 0 | — |
| limiar global 0.65, 1m, horizonte 1 | 0 | — | — | 0 | — |
| três ativos de maior EV no desenvolvimento, 1m | 5360 | 50.88% | -0.081 | 0 | — |
| ativos com Wilson inferior > 50% no desenvolvimento | 0 | — | — | 0 | — |
| só o bloco horário 12-17h SP | 1269 | 50.99% | -0.080 | 0 | — |
| timeframe 5m, horizonte 1, limiar congelado | 15522 | 49.69% | -0.105 | 173 | 51.45% |
| timeframe 15m, horizonte 1, limiar congelado | 5282 | 49.77% | -0.104 | 912 | 49.23% |
| 1m, expiração 3, limiar 0.55 | 3468 | 48.30% | -0.129 | 0 | — |
| 1m, expiração 5, limiar 0.55 | 4142 | 49.35% | -0.111 | 0 | — |

O filtro 'três ativos de maior EV no desenvolvimento, 1m' não segura uma vantagem acima do break-even de 80% (55.56%) no holdout depois da correção por múltiplos testes. Nada disso entra no modo ao vivo.

## Recomendação

Não mudaria o modo ao vivo. No holdout congelado a política publicada abre 0 operações: p(alta) fica dentro da faixa de AGUARDAR, o saldo permanece em US$ 20, a chance de chegar a US$ 120 é 0% e a chance de ruína é 0% porque nada é arriscado. Antes do corte a mesma regra abriu 10156 operações com acerto 50.01% (Wilson 49.04% a 50.98%) e EV de -0.097 US$ no payout suposto de 80%, abaixo do break-even de 55,56%. O melhor filtro do desenvolvimento também fica abaixo dessa linha e não se confirma no holdout. US$ 120 exigiria um acerto acima do break-even. Martingale, Kelly e stake maior continuam bloqueados e não criam essa vantagem.

Martingale, Kelly e aumento de stake depois de perda continuam bloqueados. Este arquivo não altera o modo ao vivo.
