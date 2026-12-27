# Frente W — Integridade do BookTicker, Sincronização OHLCV × L1 e Expansão Histórica Offline — TITAN VISION AI

**DECISION = AGUARDAR**

Branch: `dev/front-w-bookticker-integrity-historical-expansion-2026-12-27`
Branch-base: `dev/front-v-data-sufficiency-representativeness-audit-2026-12-27` (commit `31c418163c6a6d05db45d1d7683a64e59ccc6987`, PR #93 DRAFT)
Artefatos fora do Git: `/workspace/gb122-front-w-audit/results.json`, `/workspace/gb122-front-w-data/reconstructed/`, `/workspace/gb122-front-w-data/expanded/`, `/workspace/gb122-front-w-data/raw/`.

Esta frente é engenharia de dados e validação. Não adiciona indicadores, estratégias, filtros ou motores preditivos, não altera R1–R5 e não autoriza influência preditiva.

## 1. Diagnóstico original da Frente V

A Frente V encontrou, nos 6 datasets pré-holdout de `CRYPTO_FUTURES` (21.600 barras M1):

- **36 barras** com `|close - mid| > 20 bps` no parser anterior (BTC 2024-01: 11; ETH 2024-01: 10; SOL 2024-01: 15; março/2024: 0), concentradas no flash crash de `2024-01-03 12:09–12:22 UTC`.
- Carry-forward silencioso do último `bookTicker` quando a barra não tinha atualização L1 (`b_cnt == 0`), sem persistir `book_bar_tick_count` e sem flag `STALE`.
- **18.337.848 linhas fora de ordem (39,9%)** no CSV bruto de `bookTicker` de `BTCUSDT 2024-01`.
- A Frente V concluiu que isso não gerava lookahead nem falso positivo de vantagem, e que o spread daqueles minutos ficava subestimado. A decisão operacional permaneceu `AGUARDAR`.

## 2. Causa raiz

O parser da Frente H associava à barra o último book conhecido mesmo quando nenhum evento L1 ocorria dentro dela, e gravava esse valor nos campos `bid/ask/spread_bps` como se fosse observação da barra. A ordem das linhas do CSV bruto não era tratada como potencialmente não cronológica de forma auditável no dataset derivado, e não havia estado explícito separando L1 observado, L1 antigo, L1 ausente e L1 inválido.

## 3. Correção implementada

Módulo novo: `backend/app/front_w_bookticker_integrity.py`. Os arquivos brutos ZIP não são sobrescritos. Os datasets derivados ficam fora do Git.

- Ordenação determinística por `(tx_ts, update_id, ev_ts, raw_row_index)`. Empates preservam `update_id`, depois `ev_ts`, depois o índice original da linha. Eventos fora de ordem no arquivo não são descartados por esse motivo.
- Deduplicação exata auditável de `(update_id, tx_ts, ev_ts, bid, bid_qty, ask, ask_qty)`.
- Por barra: `book_bar_tick_count`, `book_update_count`, `first_book_tx_ts`, `last_book_tx_ts`, `book_missing`, `book_stale`, `book_quality_status`, `sync_state`.
- Quando `book_bar_tick_count == 0`, `bid/ask/mid/spread_bps` permanecem `NaN`. O último valor conhecido fica só em `last_known_*` e `observation_age_ms`, identificado como histórico.
- Estados: `OBSERVED` (`sync_state = L1_IN_BAR`), `STALE` (`L1_PRIOR_STALE`), `MISSING` (`L1_MISSING`), `INVALID` (`L1_INVALID`). Tolerância de obsolescência configurável: `max_staleness_ms = 60000`.
- Evento com `tx_ts` na barra mas `ev_ts > close_ts` é rejeitado (`future_rejected`). Eventos com timestamp `>= DEV_CUTOFF_MS` (`1797021420000`, `2026-12-11T20:37:00Z`) são bloqueados.
- Preços inválidos (bid/ask <= 0, bid > ask) e timestamps inválidos são isolados com motivo explícito. Ausência não é convertida em zero.
- `l1_usable_for_cost_analysis` só é verdadeiro para L1 observado dentro da barra e dentro da tolerância.

## 4. Antes e depois do parser

| Dataset | Barras | Observadas v2 | STALE v2 | MISSING v2 | `|close-mid|>20` antes | depois | Máx. `|close-mid|` antes → depois (bps) | Spread médio antes → depois (bps) |
|---|---:|---:|---:|---:|---:|---:|---|---|
| BTCUSDT 2024-01-01..03 | 4320 | 4307 | 13 | 0 | 11 | 0 | 386,54 → 19,26 | 0,0251 → 0,0251 |
| ETHUSDT 2024-01-01..03 | 4320 | 4307 | 13 | 0 | 10 | 0 | 531,93 → 7,65 | 0,0500 → 0,0482 |
| SOLUSDT 2024-01-01..03 | 4320 | 4307 | 13 | 0 | 15 | 2 | 768,40 → 47,81 | 0,2742 → 0,2103 |
| BTCUSDT 2024-03-01..02 | 2880 | 2880 | 0 | 0 | 0 | 0 | 2,32 → 2,32 | 0,0166 → 0,0166 |
| ETHUSDT 2024-03-01..02 | 2880 | 2880 | 0 | 0 | 0 | 0 | 0,72 → 0,72 | 0,0293 → 0,0293 |
| SOLUSDT 2024-03-01..02 | 2880 | 2880 | 0 | 0 | 0 | 0 | 3,59 → 3,59 | 0,0854 → 0,0854 |
| **Total** | **21600** | **21561** | **39** | **0** | **36** | **2** | | |

As 39 barras STALE são `2024-01-03 12:09–12:21 UTC` (13 por ativo). Nelas `book_bar_tick_count = 0`, `bid/ask/mid/spread_bps = NaN` e o estado é `STALE`, nunca `OBSERVED`.

As 2 barras residuais de SOL com `|close-mid| > 20 bps` **não** são carry-forward: ambas são `OBSERVED`, com dezenas de milhares de ticks L1 na própria barra.

- `2024-01-03 12:01 UTC`: divergência 20,81 bps, 22.139 ticks, spread observado 41,54 bps, lag 8 ms.
- `2024-01-03 12:08 UTC`: divergência 47,81 bps, 23.422 ticks, spread observado 21,47 bps, lag 1.590 ms.

São diferenças reais entre o close do candle e o mid do último bookTicker da barra durante o choque, não preenchimento silencioso.

Ordenação: somente `BTCUSDT 2024-01` tinha linhas fora de ordem no bruto (**18.337.848**). Os outros cinco datasets originais tinham 0. Nenhum evento foi descartado só por chegar fora de ordem. Duplicatas exatas: 0. Inválidos: 0. Pós-cutoff nos brutos pré-holdout: 0.

Eventos rejeitados por `ev_ts` posterior ao fechamento da barra (futuros em relação à barra): BTC jan 5.699; ETH jan 3.859; SOL jan 3.104; BTC mar 8.422; ETH mar 9.004; SOL mar 3.242.

## 5. Integridade dos arquivos brutos

Os 45 ZIPs brutos dos 6 datasets originais foram hasheados antes e depois da reconstrução: **idênticos** (`raw_files_immutable_verified = true`).

Reprocessamento determinístico de `fut_solusdt_book_2024_03`: SHA-256 dos arrays `dcf30e0fcf577a2bfb25afc6a5251d6b60d1f51884c9e59e4b3882aabd38b395` nas duas execuções (`identical = true`).

SHA-256 dos NPZ derivados v2:

| Dataset | SHA-256 do NPZ v2 |
|---|---|
| fut_btcusdt_book_2024_01 | `ea3fd8a09543a19116c0727f24ca458b22a4a063d6cedc630a858abc9a628789` |
| fut_ethusdt_book_2024_01 | `b028a9c6ae7da4be6aea641735c4e1929d73974ac3f7cc96af01bbd3c29041d9` |
| fut_solusdt_book_2024_01 | `f0ac545ef53cc0df610f0ae03221b6bd3c55d297a07c4eb334777ec0ccae13f2` |
| fut_btcusdt_book_2024_03 | `b82a7b636a4a9aa0b8e1ca9c0e0413fc4bbcbfe0e906d921e5664dcadbb34871` |
| fut_ethusdt_book_2024_03 | `bae5820d08411a1991e873834db681482bb8c89cb5288234d85d90131cb521ad` |
| fut_solusdt_book_2024_03 | `f923898e6787c149d41c659f1707f19716fca03f6395933deb5db412ac57251a` |

Os 63 ZIPs baixados da expansão conferem com o `.CHECKSUM` publicado pela Binance Vision (63/63 MATCH) e passaram em `ZipFile.testzip`.

## 6. Cobertura histórica efetivamente obtida

Fonte: `https://data.binance.vision/data/futures/um/`, download HTTP público, sem credencial, sem API autenticada, sem WebSocket e sem coleta ao vivo. Domínio exclusivo: `CRYPTO_FUTURES`. Nada posterior a `DEV_CUTOFF_MS` foi usado. O holdout congelado não foi lido.

### 6.1 Klines 1m + fundingRate oficial, 182 dias contínuos

Período: `2024-01-01T00:00:00Z` a `2024-06-30T23:59:59.999Z`. Ativos: BTCUSDT, ETHUSDT, SOLUSDT.

| Ativo | Barras M1 | Dias | Gaps | Duplicatas | Pós-cutoff | Funding observado | Funding médio (bps) | Dias por weekday |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| BTCUSDT | 262080 | 182 | 0 | 0 | 0 | 546 | 1,4462 | 26 em cada dia da semana |
| ETHUSDT | 262080 | 182 | 0 | 0 | 0 | 546 | 1,5127 | 26 em cada dia da semana |
| SOLUSDT | 262080 | 182 | 0 | 0 | 0 | 546 | 1,7649 | 26 em cada dia da semana |

Total: **786.240** barras M1 e **1.638** eventos oficiais de funding, classificados `OBSERVED`.

### 6.2 L1 adicional (bookTicker)

Foram processados 3 dias extras por ativo, escolhidos porque a Frente V registrou ausência de quintas e domingos: `2024-01-04` (quinta), `2024-01-07` (domingo), `2024-03-03` (domingo).

| Dataset | Barras | OBSERVED | STALE | MISSING | Fora de ordem | Spread médio (bps) | `|close-mid|>20` |
|---|---:|---:|---:|---:|---:|---:|---:|
| BTC 2024-01-04 | 1440 | 1440 | 0 | 0 | 0 | 0,0235 | 0 |
| BTC 2024-01-07 | 1440 | 1440 | 0 | 0 | 0 | 0,0229 | 0 |
| BTC 2024-03-03 | 1440 | 1440 | 0 | 0 | 0 | 0,0163 | 0 |
| ETH 2024-01-04 | 1440 | 1440 | 0 | 0 | 0 | 0,0447 | 0 |
| ETH 2024-01-07 | 1440 | 1440 | 0 | 0 | 0 | 0,0449 | 0 |
| ETH 2024-03-03 | 1440 | 1440 | 0 | 0 | 0 | 0,0311 | 0 |
| SOL 2024-01-04 | 1440 | 1440 | 0 | 0 | 0 | 0,1665 | 0 |
| SOL 2024-01-07 | 1440 | 1440 | 0 | 0 | 0 | 0,1492 | 0 |
| SOL 2024-03-03 | 1440 | 1440 | 0 | 0 | 0 | 0,0914 | 0 |

L1 combinado (6 originais + 9 extras): **34.560** barras, **34.521** OBSERVED, **39** STALE, **0** MISSING.

### 6.3 Limite da expansão L1 de 90–180 dias

A expansão contínua de 90–180 dias foi obtida para **klines e funding**, não para **bookTicker**.

Sondagem HEAD pública (sem baixar o histórico completo de L1):

- bookTicker diário existe para BTCUSDT, ETHUSDT e SOLUSDT de `2024-01-01` a `2024-03-30` (90 dias por ativo).
- `2024-03-31` diário: HTTP 404 nos três ativos.
- bookTicker mensal de abril/2024 existe, mas o arquivo mensal de BTCUSDT abril contém somente `2024-04-01 00:00:00.006Z` a `2024-04-01 06:46:50.135Z` (3.223.964 linhas). Não é um mês completo.
- bookTicker mensal de maio/2024 e junho/2024: HTTP 404 nos três ativos.
- Os mensais de bookTicker de janeiro a março existem e são grandes (BTC: cerca de 6,95 GB, 8,27 GB e 6,71 GB compactados). Não foram baixados nem reprocessados nesta frente.

Portanto, 90 dias contínuos de L1 público existem até 2024-03-30, mas **não foram ingeridos**. 180 dias contínuos de L1 **não estão disponíveis** nessa fonte pública: a série diária some em 2024-03-31 e maio/junho não têm arquivo mensal. L1 ausente não foi substituído por OHLCV, preço estimado ou dado artificial. L2+ e fills reais continuam indisponíveis como evidência gratuita verificável sob as travas atuais.

## 7. Matriz de disponibilidade por ativo e período

| Ativo | klines 1m 2024-H1 | funding oficial 2024-H1 | L1 original | L1 extra qui/dom | L1 diário público 2024-01-01..03-30 | L1 após 2024-04-01 |
|---|---|---|---|---|---|---|
| BTCUSDT | 182 dias, 0 gaps | 546 eventos OBSERVED | 01–03 jan e 01–02 mar | 04 jan, 07 jan, 03 mar | disponível, não ingerido integralmente | indisponível como série contínua |
| ETHUSDT | 182 dias, 0 gaps | 546 eventos OBSERVED | idem | idem | disponível, não ingerido integralmente | indisponível como série contínua |
| SOLUSDT | 182 dias, 0 gaps | 546 eventos OBSERVED | idem | idem | disponível, não ingerido integralmente | indisponível como série contínua |
| CRYPTO_SPOT | não ampliado | — | — | — | — | domínio separado, não transferido |
| FX_SPOT | não ampliado | — | — | — | — | DATA_BLOCKED, sem ingestão |
| CONVENTIONAL_OTHER | não ampliado | — | — | — | — | DATA_BLOCKED, sem ingestão |
| XGLOBAL_OTC | não ampliado | — | — | — | — | sem conexão; dependência desligada |

## 8. Sincronização OHLCV × L1

Política: um evento pertence à barra se `open_ts <= tx_ts <= close_ts` e `ev_ts <= close_ts`. Evento posterior ao fechamento não preenche a barra. Campos de diferença temporal gravados: `bar_close_minus_first_tx_ms`, `bar_close_minus_last_tx_ms`, `effective_obs_lag_ms`, `observation_age_ms`.

Depois da correção, as divergências extremas de close versus mid causadas por carry-forward desaparecem nas barras sem tick. Restam as 2 barras SOL observadas descritas na seção 4.

## 9. Eventos stale e missing

| Conjunto | Barras | OBSERVED | STALE | MISSING |
|---|---:|---:|---:|---:|
| 6 datasets originais | 21600 | 21561 | 39 | 0 |
| 9 dias L1 extras | 12960 | 12960 | 0 | 0 |
| Combinado | 34560 | 34521 | 39 | 0 |

MISSING = 0 nestes arquivos reais porque, nas barras sem tick, já existia observação histórica anterior, então o estado correto é STALE. O teste adversarial cobre o caso MISSING quando não há observação anterior.

## 10. Custos observados e desconhecidos

| Componente | Classificação |
|---|---|
| Taxas documentadas Binance UM Futures VIP0 taker | KNOWN (8,0 bps RT em 2024 / 10,0 bps RT na tabela atual, conforme contrato já usado nas frentes T/U) |
| Spread L1 em barra OBSERVED e utilizável | OBSERVED |
| Funding oficial Binance Vision com timestamp | OBSERVED nos 182 dias |
| Funding sem arquivo oficial | ESTIMATED (não ocorreu nesta expansão de funding) |
| slippage_bps | UNKNOWN, nunca zero |
| sub_bar_latency_ms | UNKNOWN, nunca zero |
| market_impact_bps | UNKNOWN, nunca zero |

A correção de sincronização **não** mede slippage, latência de execução nem impacto. A latência de publicação bookTicker (`ev_ts - tx_ts`) registrada nos sumários não é latência de execução.

## 11. Impacto sobre as Frentes T, U e V

A comparação antes/depois usa um diagnóstico causal trivial `sign(retorno da barra anterior)`, apenas para medir sensibilidade da remoção das barras STALE. Não é uma estratégia e não foi usada para procurar combinação vencedora.

O EV líquido desse diagnóstico permanece negativo em todos os ativos, períodos e horizontes M1, M5, M15, M30 e H1, antes e depois. Os intervalos de confiança de 95% permanecem abaixo de zero, salvo a leitura já negativa. Exemplos M1:

| Dataset | EV líquido antes (bps) | depois (bps) | IC 95% depois |
|---|---|---|---|
| BTC 2024-01 | -7,8738 | -7,8867 | [-8,1929; -7,4608] |
| ETH 2024-01 | -8,0483 | -8,0853 | [-8,3161; -7,7217] |
| SOL 2024-01 | -8,2636 | -8,1953 | [-8,7559; -7,6499] |
| BTC 2024-03 | -8,1092 | -8,1092 | [-8,3353; -7,8549] |
| ETH 2024-03 | -8,2447 | -8,2447 | [-8,4786; -7,9626] |
| SOL 2024-03 | -8,7262 | -8,7262 | [-9,2778; -8,0901] |

Variações de EV são da ordem de centésimos de bp. WR bruto permanece perto de 0,50. Março/2024 é idêntico antes e depois.

Classificação do impacto:

- Frentes T e U: **confirmadas**. A correção não revela vantagem líquida e não inverte o sinal negativo do diagnóstico de custo.
- Frente V: **confirmada** quanto ao defeito de carry-forward e **corrigida** quanto à representação: as 39 barras sem L1 deixam de ser tratadas como spread observado. As 36 divergências > 20 bps caem para 2, ambas em barras SOL com L1 realmente observado.
- Nenhuma conclusão foi promovida a vantagem econômica.

Poder descritivo dos retornos absolutos nos 182 dias (MDE Bonferroni 80%, janelas não sobrepostas). Isto mede a precisão para estimar a média do retorno, **não** demonstra edge direcional, e **não** inclui spread L1 dos 182 dias:

| Ativo | MDE M1 | MDE M5 | MDE M15 | MDE H1 | Janelas H1 |
|---|---:|---:|---:|---:|---:|
| BTCUSDT | 0,0615 | 0,2931 | 0,8593 | 3,3754 | 4367 |
| ETHUSDT | 0,0710 | 0,3439 | 1,0074 | 4,0288 | 4367 |
| SOLUSDT | 0,1173 | 0,5702 | 1,6206 | 6,3987 | 4367 |

O aumento de amostra de klines reduz o MDE frente à janela curta da Frente V, mas custos de execução não observados continuam impedindo avaliação econômica completa.

## 12. Testes adversariais e causalidade

`backend/tests/test_front_w_bookticker_integrity.py`: **19 passed, 0 failed, 0 skipped**.

Os 15 casos adversariais obrigatórios passaram, inclusive a reprodução do carry-forward silencioso da Frente V: barra sem atualização fica com `book_bar_tick_count = 0` e estado `STALE`, nunca `OBSERVED`, com bid/ask/mid/spread em NaN.

Causalidade do agregador: alteração de eventos posteriores, remoção de futuros, reordenação da entrada, evento atrasado, duplicação e eventos fora da janela resultaram em `MAX_ABS_DIFF = 0.0`. Troca de timeframe M1/M5 e isolamento de domínio também passaram. Troca de ativo não é uma perturbação separada do agregador, porque o agregador não recebe símbolo: cada dataset é processado isoladamente por ativo. O isolamento entre domínios é testado por `validate_market_isolation`.

Os eventos controlados dos testes unitários validam código e **não** são evidência de mercado.

Resultados executados após o commit desta frente:

- Testes específicos da Frente W: **19 passed, 0 failed, 0 skipped**.
- Suíte Python completa (`backend/tests`): **1169 passed, 0 failed, 1 skipped**. Antes do commit, a mesma suíte falhou em `test_protected_files_untouched` porque esse teste rejeita qualquer arquivo ainda não commitado fora de uma lista antiga da bridge; após o commit, com a árvore limpa, passou. O teste não foi alterado.
- Suítes JavaScript e Chrome real (`/usr/bin/google-chrome`): **9/9 aprovadas**.
- Checkout limpo em `/workspace/gb122-front-w-audit/clean-checkout` no commit da frente: Python **1169 passed, 1 skipped** e JS/Chrome **9/9**.


## 13. Hashes protegidos

Antes e depois, idênticos:

- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (somente `sha256sum`; conteúdo não lido)
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

## 14. Limitações restantes

- L1 contínuo de 90 dias está publicado até 2024-03-30, mas não foi ingerido por completo. L1 de 180 dias contínuos não está disponível nessa fonte.
- Slippage, latência sub-barra de execução e impacto de mercado permanecem UNKNOWN.
- klines de 182 dias não substituem bookTicker.
- CRYPTO_SPOT, FX_SPOT, CONVENTIONAL_OTHER e XGLOBAL_OTC não foram ampliados.
- A reavaliação T/U usa um diagnóstico de sinal trivial, não uma reexecução integral de todos os estimadores daquelas frentes.
- Duas barras SOL observadas ainda têm `|close-mid| > 20 bps` por movimento real dentro da barra.

## 15. Plano técnico subsequente

Manter `DECISION = AGUARDAR`. Se for necessário L1 contínuo, processar offline, em lotes, os bookTicker diários públicos de 2024-01-01 a 2024-03-30 com o parser v2, sem streaming e sem corretora, registrando hashes e checksums. Não inventar L1 para 2024-03-31 em diante. Não tratar a correção de sincronização como medição de slippage ou latência. Qualquer hipótese nova exige pré-registro e protocolo independente.

## 16. Veredito

O carry-forward silencioso foi bloqueado nos datasets reconstruídos. A ordenação é determinística. STALE foi propagado. Os brutos permaneceram intactos. A expansão de 182 dias vale para klines e funding oficial de CRYPTO_FUTURES, não para L1 contínuo. Não há vantagem econômica demonstrada e nenhuma operação real é autorizada.

**DECISION = AGUARDAR**
