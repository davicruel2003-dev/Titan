# Frente V — Auditoria de Suficiência, Representatividade, Proveniência e Cobertura dos Dados — TITAN VISION AI

**DECISION = AGUARDAR**

## 1. Resumo Executivo

A Frente V executou uma auditoria independente, causal e reproduzível sobre todos os **11 datasets reais** (`57.600` barras M1) utilizados nas Frentes H–U do TITAN VISION AI, **sem acessar o holdout congelado**, sem dados sintéticos como evidência, sem dependência da XGlobal e sem alterar indicadores R1–R5 ou o contrato operacional.

- **Amostra utilizável pré-holdout (`t < DEV_CUTOFF_MS = 1797021420000`, `2026-12-11T20:37:00Z`):** apenas **6 datasets** (`21.600` barras M1), todos restritos a `CRYPTO_FUTURES` (`BTCUSDT`, `ETHUSDT`, `SOLUSDT` em `2024-01-01..03` e `2024-03-01..02` — total de **5 dias calendário por ativo**, **0 domingos**, **0 quintas-feiras**).
- **Datasets excluídos da pesquisa pré-holdout:** **5 datasets** (`36.000` barras M1 em `2026-12-16..20`), todos **100% pós-`DEV_CUTOFF_MS`** e **100% sem `bookTicker` L1** (`bid/ask/spread_bps = NaN`), incluindo todos os 3 datasets de `CRYPTO_SPOT`.
- **Causalidade & Zero Leakage:** **6 / 6 datasets pré-holdout PASS** nos testes de perturbação futura das Frentes T e U com **`MAX_ABS_DIFF = 0.0`**.
- **Achados reais de sincronização OHLCV × L1:** identificadas **36 barras com `|close - mid| > 20 bps`** (`BTC 2024-01`: 11; `ETH 2024-01`: 10; `SOL 2024-01`: 15; `2024-03`: 0) durante o flash crash de `2024-01-03 12:09–12:22 UTC`, causadas por **carry-forward silencioso de `bookTicker`** quando `b_cnt == 0` no parser da Frente H (sem persistir `book_bar_tick_count`), além de **18.337.848 linhas fora de ordem (39,9%)** no arquivo bruto `bookTicker` de `BTCUSDT 2024-01`. Isso **não gera lookahead nem falso positivo** (pelo contrário, subestima o spread durante o flash crash).
- **Poder Estatístico (MDE 80%, Bonferroni 24 famílias):** alto poder em `M1` (`0,85 bps`) a `M5` (`3,80 bps`) — suficiente para refutar edge líquido acima do piso de `8,08–10,08 bps` — porém **baixo poder** em `M15` (`10,87 bps`), `M30` (`20,77 bps`) e `H1` (`41,60 bps`; apenas `47–71` janelas não-sobrepostas por período).
- **Custos não mensurados:** `slippage_bps`, `sub_bar_latency_ms` e `market_impact_bps` seguem `UNKNOWN` (nunca zero); `funding_rate_bps` segue `ESTIMATED`. **Nenhum domínio permite declarar viabilidade econômica completa.**

## 2. Proveniência e Integridade dos 11 Datasets Reais (Seção 3)

| Dataset | Domínio | Ativo | Período | Barras M1 | Pré/Pós Cutoff | Gaps / Dups | Has L1 | Book OOO | Stale L1 (>5bps) | Max `|close-mid|` (bps) | SHA-256 `.npz` (16 hex) |
|---|---|---|---|---:|---|---:|---|---:|---:|---:|---|
| `fut_btcusdt_book_2024_01` | `CRYPTO_FUTURES` | `BTCUSDT` | `PERIOD_A_2024_01` | 4320 | 4320/0 | 0/0 | true | 18337848 | 13 | 372.16 | `e3877f670a70809e` |
| `fut_ethusdt_book_2024_01` | `CRYPTO_FUTURES` | `ETHUSDT` | `PERIOD_A_2024_01` | 4320 | 4320/0 | 0/0 | true | 0 | 12 | 505.06 | `4361831d3c250bc9` |
| `fut_solusdt_book_2024_01` | `CRYPTO_FUTURES` | `SOLUSDT` | `PERIOD_A_2024_01` | 4320 | 4320/0 | 0/0 | true | 0 | 13 | 713.57 | `235d8709950efd12` |
| `fut_btcusdt_book_2024_03` | `CRYPTO_FUTURES` | `BTCUSDT` | `PERIOD_B_2024_03` | 2880 | 2880/0 | 0/0 | true | 0 | 0 | 2.32 | `056b88c5a25a6da0` |
| `fut_ethusdt_book_2024_03` | `CRYPTO_FUTURES` | `ETHUSDT` | `PERIOD_B_2024_03` | 2880 | 2880/0 | 0/0 | true | 0 | 0 | 0.72 | `d7905ad81f92fe54` |
| `fut_solusdt_book_2024_03` | `CRYPTO_FUTURES` | `SOLUSDT` | `PERIOD_B_2024_03` | 2880 | 2880/0 | 0/0 | true | 0 | 0 | 3.59 | `aee3bc62f09572a5` |
| `fut_btcusdt_2026_12` | `CRYPTO_FUTURES` | `BTCUSDT` | `PERIOD_C_2026_12` | 7200 | 0/7200 | 0/0 | false | 0 | N/A | N/A | `c0aff081c70cc688` |
| `fut_ethusdt_2026_12` | `CRYPTO_FUTURES` | `ETHUSDT` | `PERIOD_C_2026_12` | 7200 | 0/7200 | 0/0 | false | 0 | N/A | N/A | `7b76a81ccf29a495` |
| `spot_btcusdt_2026_12` | `CRYPTO_SPOT` | `BTCUSDT` | `PERIOD_C_2026_12` | 7200 | 0/7200 | 0/0 | false | 0 | N/A | N/A | `f843f5ce13d986f7` |
| `spot_ethusdt_2026_12` | `CRYPTO_SPOT` | `ETHUSDT` | `PERIOD_C_2026_12` | 7200 | 0/7200 | 0/0 | false | 0 | N/A | N/A | `edb2b6b2caebc9ee` |
| `spot_solusdt_2026_12` | `CRYPTO_SPOT` | `SOLUSDT` | `PERIOD_C_2026_12` | 7200 | 0/7200 | 0/0 | false | 0 | N/A | N/A | `5c058faf4068b5ba` |

**Classificação estrita de campos (33 campos validados):** `OBSERVED = 15`, `DERIVED = 10`, `ESTIMATED = 2`, `UNKNOWN = 3`, `UNAVAILABLE = 3`.
- Nenhum campo estimado, desconhecido ou indisponível é classificado como `OBSERVED` e nenhum campo `UNKNOWN`/`UNAVAILABLE` é convertido em `0.0` (garantido por testes automatizados).
- Origem: `Binance Public Data Vision (https://data.binance.vision)`, schema `front_h_microstructure_v1`, timestamps UTC em milissegundos.

## 3. Matriz de Cobertura Temporal e Representatividade por Ativo e Período (Seção 4)

| Dataset Pré-Holdout | Dias Cal. | Continuidade | Fins de Semana (barras) | Dias Ausentes (UTC) | `|r| > 3σ` | Max `|r_1m|` (bps) | Spread L1 Médio / p95 (bps) | Limitações |
|---|---:|---:|---:|---|---:|---:|---|---|
| `fut_btcusdt_book_2024_01` | 3 | 100% | 0 | Thu, Fri, Sat, Sun | 66 | 372.93 | 0.0251 / 0.0236 | RAW_BOOKTICKER_OUT_OF_ORDER_ROWS=18337848, SILENT_L1_FORWARD_FILL_DURING_STRESS_BARS=13, ZERO_SUNDAY_COVERAGE, SHORT_CALENDAR_SPAN_3.0_DAYS |
| `fut_ethusdt_book_2024_01` | 3 | 100% | 0 | Thu, Fri, Sat, Sun | 49 | 510.62 | 0.0500 / 0.0453 | SILENT_L1_FORWARD_FILL_DURING_STRESS_BARS=12, ZERO_SUNDAY_COVERAGE, SHORT_CALENDAR_SPAN_3.0_DAYS |
| `fut_solusdt_book_2024_01` | 3 | 100% | 0 | Thu, Fri, Sat, Sun | 61 | 692.62 | 0.2742 / 0.7647 | SILENT_L1_FORWARD_FILL_DURING_STRESS_BARS=13, ZERO_SUNDAY_COVERAGE, SHORT_CALENDAR_SPAN_3.0_DAYS |
| `fut_btcusdt_book_2024_03` | 2 | 100% | 1440 | Mon, Tue, Wed, Thu, Sun | 36 | 42.03 | 0.0166 / 0.0163 | ZERO_SUNDAY_COVERAGE, SHORT_CALENDAR_SPAN_2.0_DAYS |
| `fut_ethusdt_book_2024_03` | 2 | 100% | 1440 | Mon, Tue, Wed, Thu, Sun | 38 | 70.67 | 0.0293 / 0.0297 | ZERO_SUNDAY_COVERAGE, SHORT_CALENDAR_SPAN_2.0_DAYS |
| `fut_solusdt_book_2024_03` | 2 | 100% | 1440 | Mon, Tue, Wed, Thu, Sun | 21 | 107.00 | 0.0854 / 0.0781 | ZERO_SUNDAY_COVERAGE, SHORT_CALENDAR_SPAN_2.0_DAYS |

- **Viés de seleção documentado:** os 5 dias pré-holdout por ativo concentram-se exclusivamente em `2024-01-01..03` (feriado de Ano Novo + flash crash de rumor ETF em `03/Jan`) e `2024-03-01..02` (rali pré-ATH), com **0 domingos**, **0 quintas-feiras** e ausência completa de bear market ou lateralização multi-semana.
- BTCUSDT, ETHUSDT e SOLUSDT são auditados estritamente separados; nenhuma conclusão é transferida entre ativos ou domínios.

## 4. Matriz de Suficiência por Domínio — 5 Domínios Independentes (Seção 8)

> **Aviso de governança:** os vereditos abaixo referem-se **exclusivamente à suficiência dos dados para pesquisa** (`authorizes_predictive_influence = False`, `authorizes_financial_execution = False`).

| Domínio | Veredito | Dados Disponíveis | Dados Ausentes | Custos Conhecidos | Custos Desconhecidos | Suficiência Estatística | Avaliação Econômica |
|---|---|---|---|---|---|---|---|
| `CRYPTO_FUTURES` | **`PARTIALLY_SUFFICIENT`** | 6 datasets pré-holdout (BTCUSDT, ETHUSDT, SOLUSDT em 2024-01-01..03 e 2024-03-01..02; 21.600 barras M1 com OHLCV + aggTrades + bookTicker L1); 2 datasets pós-cutoff em 2026-12 excluídos da pesquisa pré-holdout e sem L1. | Cobertura multi-mês (>= 90-180 dias contínuos), domingos e quintas-feiras, bear market / lateralização prolongada, fundingRate histórico observado, L2+ order book depth, fills reais, latência sub-barra e flag book_bar_tick_count no .npz. | Tabela pública taker VIP0 (8,0 bps RT 2024 / 10,0 bps RT atual) + spread L1 observado via bookTicker (~0,08 bps médio, com ressalva no flash crash). | Slippage real (L2+/fills), latência sub-barra, impacto de mercado e funding efetivamente observado por barra. | ALTA para refutar edge líquido em M1–M5 (MDE Bonferroni < 4 bps vs EV -7,8 bps); BAIXA em M30–H1 (47–71 janelas não-sobrepostas por período, MDE Bonferroni > 18 bps). | PARCIAL — permite refutar estratégias que não superam o piso mínimo comprovável (~8,08–10,08 bps), mas NÃO permite certificar viabilidade econômica líquida positiva sem slippage/latência/funding observados. |
| `CRYPTO_SPOT` | **`INSUFFICIENT_DATA`** | 3 datasets reais em cache (BTCUSDT, ETHUSDT, SOLUSDT em 2026-12-16..20; OHLCV + aggTrades), porém 100% pós-DEV_CUTOFF_MS e 100% sem bookTicker L1. | Qualquer dataset pré-holdout (< DEV_CUTOFF_MS), bookTicker L1 histórico (indisponível gratuitamente na Binance Vision Spot), L2+ depth, slippage real e latência. | Tabela pública VIP0 Spot (20,0 bps RT = 10,0 bps/lado). | Spread L1 histórico, slippage real, latência sub-barra e impacto de mercado. | NULA (0 amostras pré-holdout). | BLOQUEADA — sem dados pré-holdout nem spread L1. |
| `FX_SPOT` | **`DATA_BLOCKED`** | Nenhum dataset histórico real ingerido no repositório/cache com proveniência verificada. | OHLCV/ticks L1 reais pré-holdout, spreads por sessão, comissões ECN/corretora, swap/rollover, slippage e latência. | Nenhum custo de venue/corretora verificado. | Spread real da corretora, comissão ECN, swap/rollover, slippage e latência. | NULA. | IMPOSSÍVEL (DATA_BLOCKED). |
| `CONVENTIONAL_OTHER` | **`DATA_BLOCKED`** | Nenhum dataset histórico real ingerido. | Séries históricas OHLCV/L1 reais, taxas de bolsa/corretagem/emolumentos, slippage e latência. | Nenhum. | Todos os custos (corretagem, emolumentos, spread, slippage, latência). | NULA. | IMPOSSÍVEL (DATA_BLOCKED). |
| `XGLOBAL_OTC` | **`DATA_BLOCKED`** | Apenas 51 observações vetadas em /workspace/gb70-audit/union_obs.json (somente leitura, sem OHLCV nem L1 anexados, 0 ordens reais). | Série histórica OHLCV/L1 independente, mecanismo de formação de preço OTC, payout efetivo por ativo/horário, latência e execução verificável. | Modelo de payout binário de referência (80% -> breakeven 55,56% WR), sem confirmação independente contínua. | Payout dinâmico por horário, rejeições, atraso de execução e spread OTC. | NULA (51 eventos vetados, 5 pendentes). | IMPOSSÍVEL e PROIBIDA (XGLOBAL_DEPENDENCY_ENABLED = False). |

## 5. Auditoria de Custos e Sensibilidade Conservadora (Seção 6)

- **Piso mínimo comprovável (`CRYPTO_FUTURES`):** `8.0801 bps` (tabela VIP0 2024 `8,0 bps` RT + spread L1 médio `0.0801 bps`) ou `10.0801 bps` (tabela VIP0 vigente `10,0 bps` RT + L1).
- **Discrepância de tabela documentada:** `front_h` referencia `5,0 bps/lado` (`10,0 bps` RT), enquanto `front_t`/`front_u` usam `4,0 bps/lado` (`8,0 bps` RT) com sensibilidade de `10,0 bps` RT; ambos mantêm EV líquido negativo.
- **Custos separados:** `entry_fee`/`exit_fee` (`KNOWN_PUBLIC_SCHEDULE`), `spread_l1` (`OBSERVED_WITH_STRESS_STALE_CAVEAT`), `funding_rate` (`ESTIMATED`), `slippage_bps` (`UNKNOWN`), `sub_bar_latency_ms` (`UNKNOWN`), `market_impact_bps` (`UNKNOWN`).
- **Cenários conservadores de breakeven (retorno bruto mínimo necessário, sem substituir desconhecidos por estimativas reais):**
  - VIP0 2024 (`8,0 bps` + L1): `+0 bps stress -> 8,08 bps`, `+2 bps -> 10,08 bps`, `+5 bps -> 13,08 bps`, `+10 bps -> 18,08 bps`.
  - VIP0 atual (`10,0 bps` + L1): `+0 bps stress -> 10,08 bps`, `+2 bps -> 12,08 bps`, `+5 bps -> 15,08 bps`, `+10 bps -> 20,08 bps`.

## 6. Auditoria de Suficiência Estatística — Frentes T e U (Seção 7)

| Horizonte | Janelas Não-Sobrep./Período | `n_eff` Médio (NW) | Inflação Sobreposição | `σ` Bruto / Trim p99 (bps) | MDE Nom. 80% (bps) | MDE Bonf. 80% (bps) | Largura IC 95% MBB d0 (bps) | Avaliação de Poder |
|---|---:|---:|---:|---|---:|---:|---:|---|
| `M1` | 2879–4319 | 3599.0 | 1.0× | 13.87 / 9.80 | 0.57 | 0.85 | 0.836 | `HIGH_POWER_REFUTES_SHORT_TERM_EDGE` |
| `M2` | 1439–2159 | 1684.3 | 2.0× | 17.15 / 13.88 | 1.04 | 1.55 | 1.354 | `HIGH_POWER_REFUTES_SHORT_TERM_EDGE` |
| `M3` | 959–1439 | 1199.0 | 3.0× | 24.76 / 16.23 | 1.75 | 2.61 | 1.803 | `HIGH_POWER_REFUTES_SHORT_TERM_EDGE` |
| `M5` | 575–863 | 719.0 | 5.0× | 27.77 / 20.10 | 2.55 | 3.80 | 2.978 | `HIGH_POWER_REFUTES_SHORT_TERM_EDGE` |
| `M10` | 287–431 | 359.0 | 10.0× | 42.44 / 28.23 | 5.48 | 8.17 | 5.056 | `MODERATE_POWER` |
| `M15` | 191–287 | 212.8 | 15.0× | 43.41 / 34.28 | 7.29 | 10.87 | 7.738 | `LOW_POWER_SMALL_NON_OVERLAPPING_SAMPLE` |
| `M30` | 95–143 | 104.0 | 30.0× | 57.74 / 48.77 | 13.94 | 20.77 | 15.299 | `LOW_POWER_SMALL_NON_OVERLAPPING_SAMPLE` |
| `H1` | 47–71 | 51.8 | 60.0× | 81.32 / 70.28 | 27.90 | 41.60 | 28.754 | `LOW_POWER_SMALL_NON_OVERLAPPING_SAMPLE` |

## 7. Problemas de Qualidade, Sincronização e Testes Adversariais (Seção 5)

1. **Perturbação futura (Frentes T + U):** `6 / 6` datasets PASS, `all_zero_leakage = true`, **`MAX_ABS_DIFF = 0`**.
2. **Injeção adversarial de lookahead:** detectada (`passed = true`, `diff = 0.249898`).
3. **Enforce de `DEV_CUTOFF_MS`:** `passed = true` (`0` barras pós-cutoff no conjunto de pesquisa).
4. **Preço L1 stale no instante da decisão:** detectadas **`36` barras** com `|close - mid| > 20 bps` (`BTC 2024-01`: 11; `ETH 2024-01`: 10; `SOL 2024-01`: 15; `2024-03`: 0) durante o flash crash de `2024-01-03 12:09–12:22 UTC` devido ao carry-forward silencioso quando `b_cnt == 0`.
5. **Execuções teóricas impossíveis:** `passed = true` (`0` violações `close` fora de `[low, high]`, `0` violações `bid > ask`, `slippage_bps = None`).
6. **Vazamento pós-entrada em atrasos `d >= 1`:** `passed = true`, `max_abs_diff = 0`.
7. **Linhas L1 fora de ordem:** `18.337.848` linhas (39,9%) no CSV bruto de `bookTicker` de `BTCUSDT 2024-01` foram lidas sem ordenação intra-barra por `tx_ts`.

## 8. Respostas Objetivas às 9 Perguntas Obrigatórias (Seção 10)

**1. Os dados atuais são suficientes para avaliar vantagem direcional?**
PARCIALMENTE para refutação em curto prazo (M1-M5 em CRYPTO_FUTURES), mas INSUFICIENTE para certificação geral ou horizontes maiores (M30-H1). Em M1 (MDE Bonferroni 80% = 0.848 bps) e M5 (3.803 bps), a amostra já tem poder suficiente para refutar vantagem líquida acima do piso de 8.0801 bps; porém em H1 há apenas 47-71 janelas não-sobrepostas por período (MDE Bonferroni 80% = 41.6 bps), cobertura de apenas 5 dias calendário sem domingos e 4 domínios bloqueados/insuficientes.

**2. Quais conclusões são sustentadas pelos dados reais?**
(a) Em CRYPTO_FUTURES (BTCUSDT, ETHUSDT, SOLUSDT, jan/mar 2024), os indicadores visuais R1-R5, filtros de abstenção e horizontes M1-M15 apresentam EV líquido consistentemente negativo contra o piso mínimo comprovável de 8.0801-10.0801 bps; (b) magnitude de retorno é serialmente persistente (volatilidade agrupada), mas direção não supera custos; (c) o pipeline causal das Frentes T e U tem zero leakage futuro (MAX_ABS_DIFF = 0.0 em 6/6 datasets).

**3. Quais conclusões ainda são impossíveis?**
(a) Certificar qualquer vantagem econômica líquida positiva em qualquer domínio (slippage, latência sub-barra e impacto de mercado são UNKNOWN); (b) Avaliar com poder estatístico adequado horizontes M30-H1 ou estratégias de média frequência (amostra de 5 dias com MDE > 18 bps); (c) Generalizar para bear markets, lateralizações multi-semana, domingos ou sessões ausentes; (d) Concluir qualquer viabilidade sobre CRYPTO_SPOT, FX_SPOT, CONVENTIONAL_OTHER ou XGLOBAL_OTC.

**4. Quais domínios possuem cobertura insuficiente?**
TODOS os 5 domínios têm limitações: CRYPTO_FUTURES = PARTIALLY_SUFFICIENT (apenas 5 dias em 2024, 0 domingos, sem L2+/funding observado); CRYPTO_SPOT = INSUFFICIENT_DATA (3 datasets 100% pós-DEV_CUTOFF_MS e sem L1); FX_SPOT = DATA_BLOCKED; CONVENTIONAL_OTHER = DATA_BLOCKED; XGLOBAL_OTC = DATA_BLOCKED.

**5. Quais custos impedem uma avaliação econômica completa?**
slippage_bps (UNKNOWN — sem L2+ nem fills reais), sub_bar_latency_ms (UNKNOWN — sem RTT observado), market_impact_bps (UNKNOWN) e funding_rate_bps (ESTIMATED — CSV histórico de funding ainda não ingerido). Além disso, a tabela pública de taker fee varia entre 8,0 bps RT (VIP0 2024) e 10,0 bps RT (VIP0 vigente).

**6. Quais problemas de qualidade ou sincronização foram encontrados?**
Três achados concretos sem lookahead: (1) Carry-forward silencioso de bookTicker L1 em front_h_microstructure_orderflow.py quando b_cnt==0, gerando 36 barras com |close - mid| > 20 bps (até 372 bps em BTC, 505 bps em ETH e 714 bps em SOL durante o flash crash de 2024-01-03 12:09-12:22 UTC) com spread congelado e sem flag book_bar_tick_count no .npz; (2) 18.337.848 linhas fora de ordem (39,9%) no arquivo bruto bookTicker de BTCUSDT 2024-01 sobrescritas na ordem do CSV sem verificar tx_ts >= last_bar_tx_ts; (3) 5 datasets de 2026-12 (incluindo todo CRYPTO_SPOT) são pós-DEV_CUTOFF_MS e têm bid/ask/spread_bps = 100% NaN (com ofi_book inicializado em 0.0).

**7. Quais evidências adicionais são necessárias?**
(1) Expansão offline gratuita da Binance Vision UM Futures para >= 90-180 dias contínuos pré-holdout cobrindo todos os dias da semana e múltiplos regimes, com correção prévia do parser L1 (ordenação por tx_ts dentro da barra + persistência de b_cnt e flag is_stale em vez de forward-fill silencioso); (2) Ingestão gratuita do fundingRate histórico oficial da Binance Vision; (3) Para FX_SPOT (se desejado em pesquisa futura), ticks públicos Dukascopy .bi5 + custos reais verificáveis; (4) Reconhecer que L2+ histórico e fills reais são INDISPONÍVEIS GRATUITAMENTE sob as travas atuais.

**8. Existe algum erro metodológico que possa ter distorcido as conclusões anteriores?**
NENHUM erro que tenha gerado falso positivo ou invalidado o veredito negativo das Frentes T e U. O carry-forward silencioso de L1 no flash crash de 2024-01-03 (0,35% das barras) subestima o spread real naqueles minutos — ou seja, corrigi-lo tornaria o custo ainda maior e o EV líquido ainda mais negativo. A principal limitação metodológica identificada nas Frentes T e U é o baixo poder estatístico (MDE elevado) em M30-H1 devido à janela de apenas 5 dias calendário.

**9. Qual é o próximo passo técnico mais justificável?**
Manter DECISION = AGUARDAR e corrigir primeiro a infraestrutura de dados offline de pesquisa em CRYPTO_FUTURES: (a) endurecer o parser de bookTicker para ordenar intra-barra por tx_ts e gravar book_bar_tick_count + is_stale (eliminando forward-fill silencioso); (b) baixar offline >= 90-180 dias contínuos pré-holdout de Binance Vision UM Futures (klines + aggTrades + bookTicker + fundingRate histórico) para reavaliar horizontes M15-H1 com poder estatístico adequado antes de qualquer nova hipótese.

## 9. Plano de Aquisição Independente de Evidências (Seção 9)

| ID | Domínio | Evidência Alvo | Disponibilidade | Custo / Licença | Viabilidade Técnica | Limitações |
|---|---|---|---|---|---|---|
| `SRC_01_BINANCE_VISION_UM_FUTURES_EXPANDED` | `CRYPTO_FUTURES` | OHLCV M1 + aggTrades + bookTicker L1 em >= 90-180 dias contínuos pré-holdout (ex.: 2023-06 a 2024-06) cobrindo todos os dias da semana, bull/bear/chop | `AVAILABLE_FREE_PUBLIC` | Dados públicos de mercado Binance; custo $0; sem credenciais | HIGH (requer correção prévia do parser para ordenar bookTicker por tx_ts dentro da barra e persistir b_cnt / flag is_stale em vez de forward-fill silencioso) | Não inclui profundidade L2+, nem fills reais, nem latência de rede do operador. |
| `SRC_02_BINANCE_VISION_UM_FUNDING_RATE` | `CRYPTO_FUTURES` | Histórico oficial de fundingRate (8h) para promover funding_rate_bps de ESTIMATED para OBSERVED | `AVAILABLE_FREE_PUBLIC` | Público; custo $0; sem credenciais | HIGH (arquivos pequenos, alinhamento exato por timestamp UTC de 8h) | Relevante principalmente para horizontes >= H1 / multi-hora. |
| `SRC_03_BINANCE_VISION_SPOT_PRE_CUTOFF` | `CRYPTO_SPOT` | OHLCV M1 + aggTrades pré-holdout (< DEV_CUTOFF_MS) | `PARTIALLY_AVAILABLE_NO_L1` | Público; custo $0; sem credenciais | MEDIUM (permite auditoria de magnitude OHLCV/trades pré-holdout, mas bookTicker L1 histórico de Spot é INDISPONÍVEL gratuitamente na Binance Vision) | Sem L1 histórico gratuito na Binance Vision Spot; spread L1 histórico Spot permanece INDISPONÍVEL. |
| `SRC_04_DUKASCOPY_FX_HISTORICAL_TICKS` | `FX_SPOT` | Ticks históricos bid/ask L1 de FX Spot (ex.: EURUSD, USDJPY) pré-holdout | `AVAILABLE_FREE_PUBLIC_L1_ONLY` | Dados históricos públicos Dukascopy para pesquisa; custo $0; sem credenciais | MEDIUM (exige parser .bi5 e validação rigorosa de fuso/horário de verão e gaps de fim de semana) | Comissões ECN, swap/rollover e slippage específico da corretora seguem UNKNOWN. |
| `SRC_05_L2_ORDERBOOK_AND_REAL_FILLS` | `ALL_DOMAINS` | Profundidade L2+ histórica multi-mês e recibos de fills reais para medir slippage_bps e market_impact_bps | `UNAVAILABLE_FREE` | Indisponível gratuitamente em cobertura histórica confiável (serviços comerciais pagos como Tardis/Kaiko são proibidos por PAID_MANDATORY_DEPENDENCY = False) | BLOCKED_BY_FREE_NO_LIVE_POLICY | Classificado honestamente como INDISPONÍVEL GRATUITAMENTE; proibido inventar substitutos ou usar dados sintéticos. |
| `SRC_06_ISOLATED_LATENCY_BENCHMARK` | `CRYPTO_FUTURES` | Medição de latência RTT em ambiente de pesquisa isolado (somente leitura pública, sem ordens) | `BLOCKED_BY_CURRENT_LOCK` | Custo $0, porém bloqueado atualmente por LIVE_COLLECTION_ENABLED = False | DEFERRED_UNTIL_EXPLICIT_GOVERNANCE_APPROVAL | Não executar coleta ao vivo nem conexão com corretora na Frente V. |

## 10. Hashes Protegidos (Antes e Depois) e Travas Preservadas

- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` (`match = true`)
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` (`match = true`)
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` (`match = true`)
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (`match = true`)
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` (`match = true`)

Travas preservadas integralmente: `XGLOBAL_DEPENDENCY_ENABLED = False`, `PAID_MANDATORY_DEPENDENCY = False`, `REAL_ORDERS = 0`, `LIVE_EXECUTION = DISABLED`, `LIVE_COLLECTION_ENABLED = False`, `LIVE_BROKER_CONNECTION_ENABLED = False`, `HOLDOUT = FROZEN_AND_UNTOUCHED`, `SYNTHETIC_DATA = PROHIBITED`, `MARTINGALE = 1.0x_HARD_BLOCKED`, `predictive_influence_authorized = False`, `can_override_operational_contract = False`, `can_change_decision_from_aguardar = False`.

## 11. Testes Executados, Limitações Remanescentes e Veredito Final

- **Testes da Frente V:** `backend/tests/test_front_v_data_sufficiency_audit.py` (`8` testes automatizados cobrindo todos os 11 tópicos da Seção 11), executados juntamente com a suíte Python completa, as 9 suítes JS + Chrome real, checkout limpo e CI remoto (`pull_request` e `push`).
- **Limitações remanescentes:** janela pré-holdout de apenas 5 dias calendário sem domingos em `CRYPTO_FUTURES`; baixo poder estatístico em `M30–H1`; `slippage_bps`, `sub_bar_latency_ms` e `market_impact_bps` não mensurados; `CRYPTO_SPOT` sem dados pré-holdout nem L1; `FX_SPOT`, `CONVENTIONAL_OTHER` e `XGLOBAL_OTC` bloqueados.
- **Veredito Final:** os dados atuais refutam com alto poder qualquer vantagem econômica líquida em `M1–M5` de `CRYPTO_FUTURES` contra o piso conhecido de `8,08–10,08 bps`, mas são **insuficientes** para avaliar horizontes maiores (`M30–H1`), múltiplos regimes de mercado ou os demais 4 domínios. **Nenhuma estratégia ou sinal operacional é autorizado.**

**`DECISION = AGUARDAR`**
