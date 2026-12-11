# Limite de acertividade

**Veredito: LIMITE DE ACERTIVIDADE COMPLETO.**

O teto útil, medido por informação mútua e pela desigualdade de Fano no desenvolvimento, fica entre **50,9% e 51,6%** conforme o ativo. A busca de **27.370** configurações acha, no desenvolvimento, fatias seletivas com acerto aparente de 70% a 86% e n pequeno. Nenhuma dessas fatias se repete no holdout congelado depois da correção de Bonferroni. O painel continua em **AGUARDAR**. A certificação de 80% não muda. Payout autenticado continua **NÃO AUTENTICADO**.

Artefatos novos, ao lado dos antigos:

- `backend/artifacts/holdout-freeze-v1.json` — corte e hash gravados antes das métricas. SHA-256 do holdout: `5f511b5e025adbf7b7a07e1110297e11ad918c5bf4467a8389589442a1085d2f`.
- `backend/artifacts/limite-v1.json` — testes, busca, curva, holdout, PBO.
- `estudo.json` não foi regravado. SHA-256 `76b54c6d3ff99935d992e33cffb86d3cb71694a2c4dc2d4f70237bbaab619d6a`.

## 0. Holdout e histórico extra

Antes de qualquer acerto, os últimos 20% de cada série M1 foram separados. O desenvolvimento é só o que vem antes desse corte. Rótulo que precisaria de um preço do holdout não entra no treino.

Sonda no agregador público, BTCUSDT.OTC, nesta rodada: 1h a −31 dias devolve 10 velas; a −32, −40 e −60 dias devolve zero. 1d a −60 e a −365 dias devolve zero. Não há histórico público além de cerca de 31 dias. O arquivo `m1.npz` não foi regravado.

Não há arquivo de ticks do WebSocket. Microestrutura abaixo é a do OHLC de 1 minuto.

## 1. Testes de previsibilidade

Feitos no desenvolvimento, M1. Bateria direcional: Ljung-Box dos sinais, corridas, variance ratio q=2, permutação do rótulo no momentum de 1 barra, e o menor p-valor entre 24 horas. Rejeição da bateria usa Bonferroni 0,05/5.

Oito ativos não rejeitam essa bateria. USDJPY e GOOGL rejeitam por um efeito pequeno, não por um acerto alto:

- USDJPY: o menor p-valor horário é 0,0049. Contra 24 horas (0,05/24 = 0,0021) esse horário não passa. Ljung-Box dos sinais p = 0,82. Variance ratio q=2 é 0,991.
- GOOGL: corridas p = 0,003; a permutação do momentum de 1 barra rejeita com acerto observado de **50,9%**. Detectável, e inútil para uma meta de 80%.

Teto de Fano, a partir da informação mútua do sinal da última vela e da hora com o rótulo da próxima vela. Para rótulo binário, H(Y|X) ≤ h(Pe), logo o acerto máximo é 1 − h⁻¹(H(Y|X)).

| Ativo | Teto de Fano |
| --- | ---: |
| ADAUSDT.OTC | 0,513 |
| BTCUSDT.OTC | 0,511 |
| ETHUSDT.OTC | 0,514 |
| SOLUSDT.OTC | 0,514 |
| XRPUSDT.OTC | 0,514 |
| EURUSD.OTC | 0,513 |
| GBPUSD.OTC | 0,509 |
| EURGBP.OTC | 0,512 |
| USDJPY.OTC | 0,516 |
| GOOGLUSDT.OTC | 0,514 |

Entropia de permutação (ordem 4) e a fração de closes repetidos estão no JSON. Não apareceu um ciclo ou uma quantização que entregue acerto longe de 50%.

## 2. Busca no desenvolvimento

Walk-forward dentro do desenvolvimento: a segunda metade, em 4 blocos, com embargo igual ao horizonte. Modelo que precisa de ajuste só vê o passado do bloco. Grade de cobertura 100%, 50%, 20%, 10%, 5% e 1%, pelo ranking de confiança conhecido na hora da decisão, sem usar o rótulo para escolher quem entra.

Famílias: taxa-base, momentum 1/2/3/5/10/20, reversão 1/5/10, corpo da vela, engolfo, momentum só com volatilidade baixa, hora do dia em America/Sao_Paulo, sequência de 2 e de 3 velas iguais, logística curta, logística com hora, volatilidade, regime e retorno atrasado dos outros ativos, boosting por histograma (a família do LightGBM; a biblioteca LightGBM não está instalada), e uma TCN causal fixa em M5 e M15, horizonte 1, sem busca de arquitetura.

Tempos M1, M5, M15, M30, H1. Horizontes 1 a 5.

**Configurações efetivamente pontuadas: 27.370.** Alfa de Bonferroni: 0,05 / 27.370 = **1,83×10⁻⁶**.

## 3. Curva de acerto contra cobertura

O candidato de cada ativo é o de maior limite inferior de Wilson no desenvolvimento, com pelo menos 30 sinais. A curva abaixo é desse candidato, ainda no desenvolvimento. O holdout não escolheu a linha.

| Ativo | Regra | 100% (acerto, n, LB) | 10% | 1% |
| --- | --- | --- | --- | --- |
| ADAUSDT.OTC | streak_2, M30, h4 | 53,6%, 302, 0,480 | 73,3%, 30, 0,556 | 100%, 3, 0,439 |
| BTCUSDT.OTC | mom_10, M5, h3 | 49,3%, 3470, 0,476 | 59,1%, 347, 0,538 | 82,9%, 35, 0,673 |
| ETHUSDT.OTC | hgb, M15, h2 | 50,2%, 1154, 0,473 | 62,6%, 115, 0,535 | 66,7%, 12, 0,391 |
| SOLUSDT.OTC | rev_1, M15, h5 | 50,7%, 1135, 0,478 | 68,4%, 114, 0,594 | 90,9%, 11, 0,623 |
| XRPUSDT.OTC | mom_3, M5, h4 | 48,3%, 3452, 0,466 | 50,1%, 345, 0,449 | 77,1%, 35, 0,610 |
| EURUSD.OTC | streak_3, M30, h5 | 50,3%, 161, 0,427 | 75,0%, 16, 0,505 | 100%, 2, 0,342 |
| GBPUSD.OTC | rev_5, M5, h4 | 52,5%, 3428, 0,508 | 51,9%, 343, 0,466 | 79,4%, 34, 0,632 |
| EURGBP.OTC | mom_10, M1, h4 | 49,5%, 16881, 0,487 | 47,4%, 1688, 0,450 | 66,3%, 169, 0,589 |
| USDJPY.OTC | rev_1, M15, h5 | 49,7%, 1152, 0,468 | 59,1%, 115, 0,500 | 58,3%, 12, 0,320 |
| GOOGLUSDT.OTC | rev_10, M15, h5 | 54,0%, 1145, 0,511 | 68,4%, 114, 0,594 | 100%, 11, 0,741 |

Em cobertura 100% o acerto fica em torno de 50% e o limite inferior não passa de 0,51. O acerto sobe quando sobra pouca operação. É o desenho de uma busca grande em cima de ruído.

## 4. Curva de aprendizado e parada

Melhor limite inferior de Wilson por rodada, no desenvolvimento, entre as configs com n ≥ 30:

| Rodada | O que entrou | Melhor LB |
| --- | --- | ---: |
| 0 | taxa-base | 0,514 |
| 1 | momentum de 1 barra | 0,526 |
| 2 | regras, hora, sequência, reversão, cobertura | 0,747 |
| 3 | logística | 0,586 |
| 4 | logística completa, boosting, TCN fixa | 0,616 |

A rodada 2 parece melhor porque escolhe o maior LB entre milhares de fatias de n ≈ 30. O erro de uma proporção com n = 30 e p = 0,8 é da ordem de 0,07. O holdout, no passo seguinte, derruba essas fatias. Mais capacidade (rodada 4) não supera o LB seletivo da rodada 2 e, na cobertura cheia, não sai de 50%. O ganho que sobra está dentro do erro de estimação e abaixo do teto de Fano. Parada.

## 5. Holdout, uma vez

Mesma regra, mesmos limiares de cobertura, modelo reestimado só com o desenvolvimento. Nenhum candidato tem p-valor contra 50% abaixo de 1,83×10⁻⁶. **Sobreviventes: zero.**

| Ativo | n | Acerto | LB de Wilson | p contra 50% | Payout de break-even |
| --- | ---: | ---: | ---: | ---: | ---: |
| ADAUSDT.OTC | 14 | 50,0% | 0,268 | 0,50 | 1,00 |
| BTCUSDT.OTC | 17 | 23,5% | 0,096 | 0,99 | 3,25 |
| ETHUSDT.OTC | 29 | 58,6% | 0,407 | 0,18 | 0,71 |
| SOLUSDT.OTC | 57 | 64,9% | 0,519 | 0,012 | 0,54 |
| XRPUSDT.OTC | 17 | 47,1% | 0,262 | 0,60 | 1,13 |
| EURUSD.OTC | 11 | 27,3% | 0,097 | 0,93 | 2,67 |
| GBPUSD.OTC | 17 | 58,8% | 0,360 | 0,23 | 0,70 |
| EURGBP.OTC | 85 | 51,8% | 0,413 | 0,37 | 0,93 |
| USDJPY.OTC | 29 | 41,4% | 0,255 | 0,82 | 1,42 |
| GOOGLUSDT.OTC | 28 | 39,3% | 0,236 | 0,87 | 1,55 |

Break-even é o payout de lucro `(1 − p) / p` para o EV hipotético zerar. Acima de 1, nem um payout de 100% de lucro pagaria aquela taxa. SOL tem o único LB de holdout acima de 0,50 (0,519, n = 57, p = 0,012). Não passa de Bonferroni. Não vira sugestão. Não chega perto de 80% com o intervalo.

CSCV no desenvolvimento, 8 blocos, 70 combinações, 4.770 colunas com bloco completo: **PBO = 0,471**. Perto de 1/2: o processo de escolher o melhor no treino cai abaixo da mediana fora da amostra quase metade das vezes. É o sintoma descrito por Bailey, Borwein, López de Prado e Zhu.

O Sharpe deflacionado no JSON é unitário (+1/−1), não é dinheiro, e usa o número de tentativas da busca. Não certifica lucro.

## 6. O que o painel faz com isso

Nenhum candidato sobrevive. A sugestão permanece **AGUARDAR**, com o texto de limite completo quando o artefato está carregado. O sinal certificado não foi afrouxado. Paper automático antigo não abre operação por causa disto.

## 7. Fontes abertas nesta rodada

1. Bailey, David H.; Borwein, Jonathan M.; López de Prado, Marcos; Zhu, Qiji Jim. *The Probability of Backtest Overfitting.* Journal of Computational Finance, 20(4), 2017. DOI 10.21314/jcf.2016.322. PDF lido: https://escholarship.org/content/qt4w1110bb/qt4w1110bb.pdf e https://davidhbailey.com/dhbpapers/backtest-prob.pdf  
   Define PBO e o procedimento CSCV usado acima.

2. Ljung, Greta M.; Box, George E. P. *On a Measure of Lack of Fit in Time Series Models.* Biometrika 65 (1978) 297–303. Fórmula e referência conferidas em https://cpoli.github.io/financialkit/history/time_series_breakthroughs.html e no material da ASA https://ww2.amstat.org/meetings/proceedings/2013/data/assets/handouts/307753_79012.pdf  
   Estatística Q das autocorrelações.

3. Lo, Andrew W.; MacKinlay, A. Craig. *Stock Market Prices Do Not Follow Random Walks: Evidence from a Simple Specification Test.* Review of Financial Studies 1(1), 1988, 41–66. Variância de M1 conferida em Charles e Darné, *Variance-ratio tests of random walk: an overview*, Journal of Economic Surveys, 2009, https://doi.org/10.1111/j.1467-6419.2008.00570.x  
   VR(q) e o teste homocedástico M1.

4. Bandt, Christoph; Pompe, Bernd. *Permutation Entropy: A Natural Complexity Measure for Time Series.* Physical Review Letters 88, 174102, 2002. https://doi.org/10.1103/PhysRevLett.88.174102  
   Entropia dos padrões ordinais da série de preços.

5. Scarlett, Jonathan; Cevher, Volkan. *An Introductory Guide to Fano’s Inequality with Applications in Statistical Estimation.* arXiv:1901.00555. https://arxiv.org/pdf/1901.00555v3.pdf  
   Para alfabeto binário, Pe ≥ h⁻¹(H(Y|X)). É o teto da tabela.

6. Cover, Thomas M.; Thomas, Joy A. *Elements of Information Theory.* Wiley, 2006. Capítulo 2.10, Fano. https://doi.org/10.1002/0471200611 e as notas de Stanford EE376A que reproduzem a prova: https://www-leland.stanford.edu/class/ee376a/files/2017-18/lecture_11.pdf

7. Holm, Sture. *A Simple Sequentially Rejective Multiple Test Procedure.* Scandinavian Journal of Statistics, 1979. https://doi.org/10.2307/4615733  
   O passo a passo implementado nos testes. A decisão de sobrevivência usa Bonferroni, mais duro, sobre as 27.370 configs.

8. Bailey, David H.; López de Prado, Marcos. *The Deflated Sharpe Ratio.* Journal of Portfolio Management 40(5), 2014. https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf  
   Sharpe unitário do holdout, deflacionado pelo número de tentativas. Não é retorno em dinheiro.

Controles inalterados: PAPER_ONLY, XGLOBAL_ONLY, SHADOW_ONLY, REAL_ORDERS=0, LIVE_EXECUTION desligado, sem fallback de preço, sem dado sintético como evidência, martingale bloqueado, Kelly bloqueado, sem IA paga.
