# Frente X — Expansão de BookTicker L1, Reconstrução de Microestrutura e Validação de Custos

**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/front-x-bookticker-coverage-economic-cost-validation-2026-12-27`  
**Branch-base:** `dev/front-w-bookticker-integrity-historical-expansion-2026-12-27` (commit `555d57a902559f3f24a0794aca5fe7048aca23f7`, PR #94 DRAFT)  
**Veredito Operacional Obrigatório:** **`DECISION = AGUARDAR`**

## 1. Travas Invioláveis e Governança

Todas as travas obrigatórias foram preservadas integralmente:

- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `predictive_influence_authorized = False`
- `can_override_operational_contract = False`
- `can_change_decision_from_aguardar = False`
- `DECISION = AGUARDAR`

- **Holdout congelado:** zero leitura, cópia, consulta ou recálculo do conteúdo de `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json` (apenas verificação `sha256sum`).
- **Coleta ao vivo / Corretora / XGlobal / Produção:** zero WebSocket, zero conexão com corretora, zero dependência de XGlobal, zero ordens reais (`REAL_ORDERS = 0`), zero merge, zero deploy e zero restart.
- **Parser único:** reutilização integral de `backend/app/front_w_bookticker_integrity.py::aggregate_bookticker_events_to_bars` sem criar segundo parser independente.

## 2. Inventário Real de Disponibilidade Histórica L1 (90 Dias: 2024-01-01 a 2024-03-30)

Todos os **270 arquivos diários** de `bookTicker` na Binance Vision UM Futures (`https://data.binance.vision/data/futures/um/daily/bookTicker`) foram sondados via HTTP `HEAD` e `.CHECKSUM` em `5.39s`:

| Ativo | Dias Alvo | Disponíveis (HTTP 200) | Ausentes | Checksums Oficiais | SHA-256 Duplicados | Volume Total Comprimido (GB) | Média MB/dia |
|---|---:|---:|---:|---:|---:|---:|---:|
| BTCUSDT | 90 | 90 | 0 | 90 | 0 | 20.275 | 230.69 |
| ETHUSDT | 90 | 90 | 0 | 90 | 0 | 19.214 | 218.61 |
| SOLUSDT | 90 | 90 | 0 | 90 | 0 | 10.722 | 121.99 |
| **TOTAL** | **270** | **270** | **0** | **270** | **0** | **50.211** | — |

- Verificação de duplicatas no inventário: `has_duplicates = False`.

## 3. Cobertura L1 Efetivamente Ingerida vs Disponível na Fonte (Honestidade de Cobertura)

Dentro do envelope computacional e de armazenamento, foram efetivamente baixados (preservando todos os ZIPs brutos intactos em `/workspace/gb123-front-x-data/raw/`), verificados por SHA-256 contra os `.CHECKSUM` oficiais (`all_official_checksums_matched = True`) e reconstruídos com o parser v2 da Frente W **99/270 ativo-dias** (**18.921 GB** comprimidos, **2,143,161,795** eventos brutos `bookTicker` processados):

| Ativo | Dias Ingeridos | Intervalo Coberto | Cobertura vs 90d L1 | Cobertura vs 182d Candles H1 | ZIPs Brutos (GB) | Checksum Oficial | Dias Disponíveis Não Ingeridos (Diferidos) |
|---|---:|---|---:|---:|---:|---|---:|
| BTCUSDT | 42 | `2024-01-01` .. `2024-03-14` | 46.67% | 23.08% | 9.518 | OK (100%) | 48 |
| ETHUSDT | 29 | `2024-01-01` .. `2024-03-02` | 32.22% | 15.93% | 6.142 | OK (100%) | 61 |
| SOLUSDT | 28 | `2024-01-01` .. `2024-02-14` | 31.11% | 15.38% | 3.261 | OK (100%) | 62 |
| **TOTAL** | **99** | **Q1 2024 (Jan/Fev/Mar)** | **36.67%** | **18.13%** | **18.921** | **OK (100%)** | **171** |

> **Declaração de cobertura parcial:** Os 171 ativo-dias restantes da janela de 90 dias existem na Binance Vision UM Futures, porém foram **diferidos** e nunca substituídos por estimativas, interpolação ou dados sintéticos. Além disso, `bookTicker` contínuo para os 182 dias completos de H1 2024 (`2024-01..2024-06`) continua indisponível nessa fonte (`full_182d_l1_available = False`).

## 4. Sincronização OHLCV × L1 e Auditoria de Eventos Brutos

| Ativo | Barras M1 | OBSERVED | STALE | MISSING | INVALID | % OBSERVED | Eventos Brutos | Fora de Ordem (Ordenados) | Futuros Rejeitados | Pós-Cutoff | Max Streak sem L1 | Idade Mediana (ms) | Idade P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BTCUSDT | 60,480 | 60,372 | 108 | 0 | 0 | 99.8214% | 1,078,394,838 | 299,258,077 | 543,224 | 0 | 95 | 20.0 | 189.0 |
| ETHUSDT | 41,760 | 41,747 | 13 | 0 | 0 | 99.9689% | 717,779,331 | 262,192,214 | 135,222 | 0 | 13 | 19.0 | 174.0 |
| SOLUSDT | 40,320 | 40,307 | 13 | 0 | 0 | 99.9678% | 346,987,626 | 18,337,848 | 54,756 | 0 | 13 | 41.0 | 326.0 |
| **TOTAL** | **142,560** | **142,426** | **134** | **0** | **0** | **99.9060%** | **2,143,161,795** | — | — | **0** | — | — | — |

- **Carry-forward silencioso bloqueado:** nas **134 barras STALE** (108 em BTCUSDT incluindo uma pausa real de 95 minutos consecutivos, 13 em ETHUSDT e 13 em SOLUSDT), `spread_bps`, `bid`, `ask` e `mid` permaneceram `NaN` e foram excluídos de todas as médias de spread e cálculos econômicos.
- **Zero vazamento pós-cutoff:** `post_cutoff_rejected_count = 0` (100% dos dados estritamente anteriores a `DEV_CUTOFF_MS`).

## 5. Auditoria Econômica de Spread Observado e Taxonomia de Custos

### 5.1 Distribuição Geral de Spread L1 Observado (somente barras `OBSERVED`, em bps)

| Ativo | n_obs | Cobertura Válida | Média | Mediana | P75 | P90 | P95 | P99 | Máximo | Funding Oficial |Médio| (bps) | Custo Mín. Obs. 2024 (bps) | Custo Mín. Obs. Sens. (bps) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BTCUSDT | 60,372 | 99.8214% | 0.02203 | 0.02150 | 0.02314 | 0.02336 | 0.02347 | 0.02377 | 16.70341 | 2.39566 | 8.02203 | 10.02203 |
| ETHUSDT | 41,747 | 99.9689% | 0.04342 | 0.04219 | 0.04362 | 0.04463 | 0.04490 | 0.04551 | 8.46126 | 1.36217 | 8.04342 | 10.04342 |
| SOLUSDT | 40,307 | 99.9678% | 0.14142 | 0.10108 | 0.10446 | 0.10821 | 0.30398 | 1.05658 | 41.54318 | 1.32765 | 8.14142 | 10.14142 |

### 5.2 Spread por Regime de Volatilidade Causal e por Condição de Qualidade L1

| Ativo | LOW_VOL Média/P95 (n) | MID_VOL Média/P95 (n) | HIGH_VOL Média/P95 (n) | STALE n_obs (spread) | MISSING n_obs (spread) |
|---|---|---|---|---:|---:|
| BTCUSDT | 0.0199/0.0234 (16,575) | 0.0204/0.0234 (27,881) | 0.0271/0.0236 (15,796) | 0 (NaN) | 0 (NaN) |
| ETHUSDT | 0.0411/0.0447 (11,112) | 0.0419/0.0449 (19,494) | 0.0485/0.0451 (11,021) | 0 (NaN) | 0 (NaN) |
| SOLUSDT | 0.1106/0.1083 (10,800) | 0.1224/0.1783 (19,311) | 0.2111/0.7799 (10,076) | 0 (NaN) | 0 (NaN) |

### 5.3 Variação Intradiária (Horário UTC) — Resumo Extremos

- **BTCUSDT:** menor spread médio na hora **10h UTC** (0.02004 bps, P95=0.02340, n=2,520); maior spread médio na hora **21h UTC** (0.03162 bps, P95=0.02354, n=2,520).
- **ETHUSDT:** menor spread médio na hora **08h UTC** (0.04140 bps, P95=0.04492, n=1,740); maior spread médio na hora **12h UTC** (0.05252 bps, P95=0.04477, n=1,727).
- **SOLUSDT:** menor spread médio na hora **10h UTC** (0.11087 bps, P95=0.11065, n=1,680); maior spread médio na hora **12h UTC** (0.24711 bps, P95=0.58421, n=1,667).

### 5.4 Taxonomia Rigorosa de Custos (Separação Spread vs Execução Real)

| Componente | Classificação | Valor / Observação |
|---|---|---|
| Taxas documentadas Binance UM Futures VIP0 taker | `KNOWN` | 8,0 bps RT (2024) / 10,0 bps RT (sensibilidade atual) |
| Spread L1 em barras `OBSERVED` | `OBSERVED` | 0,022 bps (BTC), 0,043 bps (ETH), 0,141 bps (SOL) — ver Tabela 5.1 |
| Funding oficial com timestamp verificável | `OBSERVED` | 2,396 bps (BTC), 1,362 bps (ETH), 1,328 bps (SOL) em valor absoluto médio por liquidação 8h |
| Custo mínimo observável (taxa + spread L1) | `DERIVED` | Limite inferior estrito (~8,02–8,14 bps RT em 2024); **NÃO representa custo completo de execução** |
| Slippage sem fills reais | `UNKNOWN` | `None` — **nunca preenchido com zero** |
| Latência sub-barra não medida | `UNKNOWN` | `None` — **nunca preenchido com zero** |
| Market impact não mensurado | `UNKNOWN` | `None` — **nunca preenchido com zero** |
| Profundidade L2+ histórica / Fills reais | `UNAVAILABLE` | Indisponível gratuitamente na Binance Vision |

## 6. Reavaliação das Frentes T, U e W nos Horizontes M1 a H1

Avaliação executada exclusivamente sobre barras `OBSERVED` e blocos contínuos, com **Purged Walk-Forward (5 folds, embargo = 60 barras)**, **Moving Block Bootstrap 95% (MBB)**, **sensibilidade a atrasos (`d = 0, 1, 2`)**, **BH/FDR** e **Bonferroni** sobre todas as 24 hipóteses (3 ativos × 8 horizontes):

### 6.1 BTCUSDT — `2024-01-01..2024-03-14 (42d)`

| Horizonte | n_obs | Descartadas | WR Bruto | EV Líquido (bps) | IC 95% MBB [LCB, UCB] | MFE Médio (bps) | MAE Médio (bps) | Custo Médio (bps) | EV d=1 (bps) | EV d=2 (bps) | WF Folds > 0 | BH/FDR q | EV_LCB_95 > 0 |
|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| M1 | 59,941 | 539 | 0.4945 | -8.0338 | [-8.0963, -7.9667] | 4.8178 | 4.6662 | 8.0220 | -8.2451 | -8.0537 | 0/5 | 1.0000 | False |
| M2 | 59,938 | 542 | 0.4864 | -8.2608 | [-8.3517, -8.1815] | 7.0715 | 6.9654 | 8.0220 | -8.2797 | -8.0923 | 0/5 | 1.0000 | False |
| M3 | 59,935 | 545 | 0.4908 | -8.2977 | [-8.4070, -8.1789] | 8.8349 | 8.7609 | 8.0220 | -8.3188 | -8.0391 | 0/5 | 1.0000 | False |
| M5 | 59,929 | 551 | 0.4913 | -8.2839 | [-8.4160, -8.1519] | 11.7129 | 11.5920 | 8.0220 | -8.3003 | -8.1030 | 0/5 | 1.0000 | False |
| M10 | 59,914 | 566 | 0.4906 | -8.4085 | [-8.6210, -8.2257] | 17.0036 | 16.9330 | 8.0220 | -8.3753 | -8.1433 | 0/5 | 1.0000 | False |
| M15 | 59,899 | 581 | 0.4922 | -8.3646 | [-8.6140, -8.1060] | 21.1488 | 21.0233 | 8.0220 | -8.3815 | -8.2478 | 0/5 | 1.0000 | False |
| M30 | 59,854 | 626 | 0.4883 | -8.4928 | [-8.8427, -8.0864] | 30.5040 | 30.3293 | 8.0220 | -8.4248 | -8.1491 | 0/5 | 1.0000 | False |
| H1 | 59,764 | 716 | 0.4934 | -8.0752 | [-8.6378, -7.5467] | 44.0737 | 43.4762 | 8.0220 | -8.0834 | -7.8987 | 0/5 | 1.0000 | False |

### 6.2 ETHUSDT — `2024-01-01..2024-03-02 (29d)`

| Horizonte | n_obs | Descartadas | WR Bruto | EV Líquido (bps) | IC 95% MBB [LCB, UCB] | MFE Médio (bps) | MAE Médio (bps) | Custo Médio (bps) | EV d=1 (bps) | EV d=2 (bps) | WF Folds > 0 | BH/FDR q | EV_LCB_95 > 0 |
|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| M1 | 41,316 | 444 | 0.4938 | -8.0293 | [-8.1046, -7.9603] | 4.5021 | 4.3194 | 8.0434 | -8.2851 | -8.0832 | 0/5 | 1.0000 | False |
| M2 | 41,313 | 447 | 0.4867 | -8.2751 | [-8.3724, -8.1811] | 6.6442 | 6.5087 | 8.0434 | -8.3223 | -8.0611 | 0/5 | 1.0000 | False |
| M3 | 41,310 | 450 | 0.4850 | -8.3151 | [-8.4392, -8.1958] | 8.3177 | 8.2096 | 8.0434 | -8.2966 | -7.9837 | 0/5 | 1.0000 | False |
| M5 | 41,304 | 456 | 0.4917 | -8.2097 | [-8.3989, -8.0062] | 11.0493 | 10.8445 | 8.0434 | -8.2067 | -7.9957 | 0/5 | 1.0000 | False |
| M10 | 41,289 | 471 | 0.4886 | -8.3621 | [-8.5877, -8.0919] | 16.0710 | 15.8316 | 8.0434 | -8.3101 | -8.0771 | 0/5 | 1.0000 | False |
| M15 | 41,274 | 486 | 0.4906 | -8.2585 | [-8.5860, -7.9283] | 19.9728 | 19.6596 | 8.0434 | -8.2537 | -8.0777 | 0/5 | 1.0000 | False |
| M30 | 41,229 | 531 | 0.4905 | -8.2465 | [-8.6507, -7.7163] | 28.8068 | 28.3435 | 8.0435 | -8.1413 | -7.8955 | 0/5 | 1.0000 | False |
| H1 | 41,140 | 620 | 0.4933 | -7.9410 | [-8.5589, -7.1057] | 41.6090 | 40.9064 | 8.0435 | -7.9148 | -7.7414 | 0/5 | 1.0000 | False |

### 6.3 SOLUSDT — `2024-01-01..2024-02-14 (28d)`

| Horizonte | n_obs | Descartadas | WR Bruto | EV Líquido (bps) | IC 95% MBB [LCB, UCB] | MFE Médio (bps) | MAE Médio (bps) | Custo Médio (bps) | EV d=1 (bps) | EV d=2 (bps) | WF Folds > 0 | BH/FDR q | EV_LCB_95 > 0 |
|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| M1 | 40,151 | 169 | 0.4934 | -8.0785 | [-8.2246, -7.9520] | 9.8736 | 9.5584 | 8.1416 | -8.5650 | -8.1844 | 0/5 | 1.0000 | False |
| M2 | 40,149 | 171 | 0.4833 | -8.5186 | [-8.7210, -8.3240] | 14.2306 | 13.9177 | 8.1416 | -8.5978 | -8.1057 | 0/5 | 1.0000 | False |
| M3 | 40,147 | 173 | 0.4845 | -8.5595 | [-8.8337, -8.2961] | 17.5757 | 17.3246 | 8.1416 | -8.5106 | -8.1087 | 0/5 | 1.0000 | False |
| M5 | 40,143 | 177 | 0.4889 | -8.4757 | [-8.8204, -8.1752] | 22.9584 | 22.6519 | 8.1416 | -8.5277 | -8.2001 | 0/5 | 1.0000 | False |
| M10 | 40,133 | 187 | 0.4906 | -8.9520 | [-9.3252, -8.5409] | 32.9196 | 32.6292 | 8.1415 | -8.9502 | -8.4929 | 0/5 | 1.0000 | False |
| M15 | 40,123 | 197 | 0.4884 | -9.0111 | [-9.4984, -8.5534] | 40.6212 | 40.3307 | 8.1415 | -9.0962 | -8.7709 | 0/5 | 1.0000 | False |
| M30 | 40,094 | 226 | 0.4904 | -9.1531 | [-9.8122, -8.5295] | 57.5364 | 57.8572 | 8.1414 | -9.1516 | -8.7584 | 0/5 | 1.0000 | False |
| H1 | 40,034 | 286 | 0.4921 | -8.7719 | [-9.6990, -7.8435] | 82.1431 | 82.2408 | 8.1414 | -8.8140 | -8.3807 | 0/5 | 1.0000 | False |

### 6.4 Comparação Consolidada Antes/Depois (Frentes T, U, W vs Frente X)

| Métrica | Frentes T / U (Base Original) | Frente W (Reconstruída + 9d Extras) | Frente X (Expansão L1 Offline) |
|---|---:|---:|---:|
| Barras M1 com L1 ingerido | 21,600 | 34,560 | **142,560** (6.6× vs T/U; 4.12× vs W) |
| Barras OBSERVED | — (carry-forward silencioso) | 34,521 | **142,426** |
| Barras STALE bloqueadas | 0 (ocultas) | 39 | **134** |
| Hipóteses com `EV_LCB_95 > 0` | 0 | 0 | **0 / 24** |
| Hipóteses significativas após BH/FDR (5%) | 0 | 0 | **0 / 24** |
| Veredito operacional | `AGUARDAR` | `AGUARDAR` | **`AGUARDAR`** |

**Impacto nas conclusões das Frentes T, U e W:** **100% CONFIRMADAS.** Ampliar a cobertura L1 em 6,60× sobre T/U (4,12× sobre W) não revelou nenhuma vantagem econômica líquida positiva; em todos os ativos, horizontes e atrasos, `EV_LCB_95` permanece estritamente negativo (~-7,94 a -9,15 bps).

## 7. Robustez Temporal (Horizonte de Referência M5)

| Regime | BTCUSDT n / EV / IC95 / Status | ETHUSDT n / EV / IC95 / Status | SOLUSDT n / EV / IC95 / Status |
|---|---|---|---|
| Dias úteis (Seg–Sex) | n=42,882 / -8.2792 bps / [-8.456, -8.1027] / `NO_ECONOMIC_EDGE` | n=28,578 / -8.0902 bps / [-8.3114, -7.8732] / `NO_ECONOMIC_EDGE` | n=28,676 / -8.5035 bps / [-8.9168, -8.0954] / `NO_ECONOMIC_EDGE` |
| Fins de semana (Sáb–Dom) | n=17,047 / -8.2957 bps / [-8.4448, -8.1269] / `NO_ECONOMIC_EDGE` | n=12,726 / -8.4781 bps / [-8.6472, -8.3039] / `NO_ECONOMIC_EDGE` | n=11,467 / -8.4063 bps / [-8.8104, -7.892] / `NO_ECONOMIC_EDGE` |
| Quintas-feiras | n=8,603 / -8.3703 bps / [-8.7016, -7.9882] / `NO_ECONOMIC_EDGE` | n=5,715 / -8.2857 bps / [-8.7644, -7.8685] / `NO_ECONOMIC_EDGE` | n=5,746 / -8.353 bps / [-9.0678, -7.5194] / `NO_ECONOMIC_EDGE` |
| Domingos | n=8,553 / -7.9998 bps / [-8.2328, -7.7617] / `NO_ECONOMIC_EDGE` | n=5,663 / -8.2023 bps / [-8.477, -7.8732] / `NO_ECONOMIC_EDGE` | n=5,730 / -8.0449 bps / [-8.7152, -7.2851] / `NO_ECONOMIC_EDGE` |
| Alta volatilidade | n=15,759 / -8.6101 bps / [-8.9919, -8.1921] / `NO_ECONOMIC_EDGE` | n=10,969 / -8.2165 bps / [-8.7516, -7.7155] / `NO_ECONOMIC_EDGE` | n=10,041 / -8.9238 bps / [-9.8607, -8.0348] / `NO_ECONOMIC_EDGE` |
| Baixa volatilidade | n=16,334 / -8.039 bps / [-8.2035, -7.8591] / `NO_ECONOMIC_EDGE` | n=10,918 / -7.9943 bps / [-8.1844, -7.8052] / `NO_ECONOMIC_EDGE` | n=10,742 / -8.2256 bps / [-8.6424, -7.7627] / `NO_ECONOMIC_EDGE` |
| Spread elevado | n=23,718 / -8.4452 bps / [-8.7273, -8.1885] / `NO_ECONOMIC_EDGE` | n=16,515 / -8.4647 bps / [-8.7678, -8.121] / `NO_ECONOMIC_EDGE` | n=19,952 / -8.5147 bps / [-9.0272, -8.019] / `NO_ECONOMIC_EDGE` |
| Spread reduzido | n=36,152 / -8.1786 bps / [-8.3683, -7.9996] / `NO_ECONOMIC_EDGE` | n=24,730 / -8.0417 bps / [-8.2812, -7.84] / `NO_ECONOMIC_EDGE` | n=20,133 / -8.4378 bps / [-8.777, -8.0775] / `NO_ECONOMIC_EDGE` |
| Períodos de descontinuidade | n=32 / 40.8366 bps / [-11.8109, 70.5033] / `NO_ECONOMIC_EDGE` | n=22 / 53.3109 bps / [-26.5388, 126.794] / `INCONCLUSIVE_SMALL_SAMPLE` | n=16 / 90.2008 bps / [None, None] / `INCONCLUSIVE_SMALL_SAMPLE` |

- **Amostras pequenas e descontinuidades:** em `discontinuity_periods` (`n=32` BTC, `n=22` ETH, `n=16` SOL), os intervalos de confiança incluem valores negativos ou a amostra é pequena demais (`INCONCLUSIVE_SMALL_SAMPLE`); nenhuma vantagem econômica é declarada.
- **Sem extrapolação de domínio:** todos os resultados se restringem exclusivamente a `CRYPTO_FUTURES` (Binance UM Futures) e não são extrapolados para `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` ou `XGLOBAL_OTC`.

## 8. Testes de Integridade, Adversariais e Causalidade

- Suíte dedicada: `backend/tests/test_front_x_bookticker_coverage_audit.py` cobrindo os 16 cenários da Seção 9 (arquivo ausente, corrompido, checksum divergente, duplicado, data incorreta, CSV truncado, fora de ordem, eventos duplicados, futuros, timestamp inválido, bid/ask inválidos, ausência na barra `MISSING`, estado `STALE`, reprocessamento determinístico, separação por ativo, separação por domínio, respeito ao `DEV_CUTOFF_MS`) e perturbação futura com **`MAX_ABS_DIFF = 0.0`**.

## 9. Integridade dos Cinco Arquivos Protegidos (SHA-256)

| Arquivo Protegido | SHA-256 Verificado | Status |
|---|---|---|
| `backend/app/http_auth.py` | `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` | OK (IDÊNTICO) |
| `render.yaml` | `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` | OK (IDÊNTICO) |
| `backend/requirements.txt` | `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` | OK (IDÊNTICO) |
| `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json` | `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` | OK (IDÊNTICO) |
| `/workspace/gb70-audit/union_obs.json` | `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` | OK (IDÊNTICO) |

## 10. Limitações Remanescentes e Próximas Necessidades de Dados

1. **Cobertura L1 parcial:** 99/270 ativo-dias ingeridos do Q1 2024 (171 ativo-dias disponíveis na fonte porém diferidos); L1 contínuo de 182 dias (H1 2024 completo) segue indisponível gratuitamente na Binance Vision.
2. **Custos de execução desconhecidos:** `slippage_bps`, `sub_bar_latency_ms` e `market_impact_bps` permanecem `UNKNOWN`; sem profundidade L2+ histórica e sem logs de fills reais, o custo mínimo observável (~8,02–8,14 bps RT) é apenas um limite inferior.
3. **Isolamento de domínios:** nenhuma ampliação foi feita para `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` ou `XGLOBAL_OTC`.
4. **Ausência de vantagem econômica:** nenhuma hipótese apresentou `EV_LCB_95 > 0` após custos mínimos observáveis. **`DECISION = AGUARDAR`** permanece obrigatório.
