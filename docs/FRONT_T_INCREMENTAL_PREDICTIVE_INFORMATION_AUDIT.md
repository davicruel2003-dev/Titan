# FRENTE T — Auditoria de Valor Incremental, Diagnóstico WIN/LOSS e Descoberta de Informação Preditiva (TITAN VISION AI)

- **Repositório:** `davicruel2003-dev/Titan`
- **Branch:** `dev/front-t-incremental-predictive-information-audit-2026-12-26`
- **Base:** PR #90 — Frente S (`dev/front-s-visual-runtime-integrity-2026-12-26`, commit `2e22554e1853f8dfe33ef6a170e9adcb76b350ed`)
- **Decisão Operacional:** **`DECISION = AGUARDAR`**
- **Artefato Reproduzível (fora do Git):** `/workspace/gb119-front-t-audit/results.json`

---

## 1. Resposta à Pergunta Central

> *Existe alguma informação causal, independente e reproduzível nos componentes já implementados do TITAN VISION AI que melhore a previsão direcional ou a decisão de abstenção, depois de considerar custos e incerteza?*

**NÃO.** Em **27 hipóteses formais testadas** sobre **6 datasets reais pré-holdout** (`BTCUSDT`, `ETHUSDT`, `SOLUSDT` em `2024-01` e `2024-03`, `21.600` barras M1 reais da Binance Public Data Vision com `bookTicker` L1 real + taxa taker roundtrip de `8,0 bps`, agregadas causalmente em `M1`, `M5` e `M15`, atrasos `d = 0, 1`):
- **0 / 27 hipóteses aprovadas** sob o critério obrigatório `EV_LCB_95 > 0` + Purged Walk-Forward OOS + Moving Block Bootstrap (IC 95%) + Benjamini-Hochberg (FDR) + Bonferroni + estabilidade temporal.
- **6 / 6 testes adversariais de perturbação futura aprovados** (`max_abs_diff = 0.0` nas 37 features causais).
- A camada visual R1–R5 permanece **estritamente descritiva e explicativa** (`predictive_influence_authorized = False`).

---

## 2. Auditoria de Informação Incremental — 10 Conjuntos e Redundância (Seção 3)

Cada conjunto foi avaliado em **36 células** (`3 ativos × 2 períodos × 3 timeframes × 2 atrasos`) com Purged Walk-Forward (`5 folds, purge=3, embargo=5`), Ridge L2 (`10.0`) padronizado exclusivamente no fold de treino, e MBB (`block_len=20, n_boot=1000, seed=20261226`):

| Conjunto | Células | Gross WR | Net EV (bps) | Δ Net EV (bps) | Max LCB 95% (bps) | Mean R² vs Baseline | Max |r| vs Baseline | BH/FDR | Bonf | LCB>0 | Veredito |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `S01_BASELINE` | 36 | 51,23% | -7,45 | 0,00 | -4,83 | 0,000 | 0,000 | 0 | 0 | 0 | BASELINE_REFERENCE |
| `S02_BASELINE_PLUS_R1` | 36 | 50,37% | -7,79 | -0,32 | -5,76 | **0,630** | **0,900** | 0 | 0 | 0 | REJECTED |
| `S03_BASELINE_PLUS_R2` | 36 | 51,85% | -7,63 | -0,18 | -3,10 | **0,532** | **0,987** | 0 | 0 | 0 | REJECTED |
| `S04_BASELINE_PLUS_R3` | 36 | 51,39% | -7,33 | +0,12 | -4,61 | 0,427 | 0,829 | 0 | 0 | 0 | REJECTED |
| `S05_BASELINE_PLUS_R4` | 36 | 50,97% | -7,50 | -0,05 | -6,20 | 0,238 | 0,816 | 0 | 0 | 0 | REJECTED |
| `S06_BASELINE_PLUS_R5` | 36 | 50,88% | -7,76 | -0,32 | -6,13 | 0,122 | 0,613 | 0 | 0 | 0 | REJECTED |
| `S07_BASELINE_PLUS_R1_R2_R3_JUSTIFIED` | 36 | 51,00% | -7,44 | +0,01 | -5,94 | 0,286 | 0,728 | 0 | 0 | 0 | REJECTED |
| `S08_BASELINE_PLUS_DATA_QUALITY` | 36 | 51,60% | -7,88 | -0,44 | -5,42 | 0,149 | 0,808 | 0 | 0 | 0 | REJECTED |
| `S09_BASELINE_PLUS_MARKET_REGIME` | 36 | 51,05% | -8,13 | -0,66 | -7,55 | 0,384 | 0,908 | 0 | 0 | 0 | REJECTED |
| `S10_BASELINE_PLUS_TEMPORAL` | 36 | 50,37% | -7,63 | -0,19 | -6,15 | 0,122 | 0,899 | 0 | 0 | 0 | REJECTED |

---

## 3. Comparação Individual dos 12 Componentes Visuais R1–R5 (Seção 6)

| Componente | Células | Gross WR | Net EV (bps) | Δ Net EV (bps) | Max LCB 95% | Mean R² vs Baseline | Max |r| vs Baseline | BH/FDR | Bonf | LCB>0 | Classificação |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `C01_EMA_9` | 36 | 51,35% | -7,44 | +0,00 | -2,92 | **0,934** | 0,874 | 0 | 0 | 0 | Alta redundância / REJECTED |
| `C02_EMA_21` | 36 | 51,21% | -7,46 | -0,01 | -5,85 | **0,860** | 0,900 | 0 | 0 | 0 | Alta redundância / REJECTED |
| `C03_SMA_50` | 36 | 50,62% | -8,11 | -0,64 | -6,16 | **0,624** | 0,803 | 0 | 0 | 0 | Alta redundância / REJECTED |
| `C04_INCLINACAO` | 36 | 51,35% | -7,45 | -0,00 | -2,92 | **0,934** | 0,875 | 0 | 0 | 0 | Alta redundância / REJECTED |
| `C05_CRUZAMENTOS` | 36 | 50,93% | -7,45 | -0,00 | -5,99 | 0,059 | 0,302 | 0 | 0 | 0 | Sem edge líquido / REJECTED |
| `C06_CANAL_TENDENCIA` | 36 | 51,52% | -7,49 | -0,05 | -6,47 | **0,558** | **0,987** | 0 | 0 | 0 | Alta redundância / REJECTED |
| `C07_POSICAO_CANAL` | 36 | 51,51% | -7,80 | -0,35 | -1,92 | 0,453 | 0,728 | 0 | 0 | 0 | Redundância moderada / REJECTED |
| `C08_SWING_HIGHS_LOWS` | 36 | 51,35% | -7,38 | +0,07 | -5,55 | **0,689** | 0,829 | 0 | 0 | 0 | Alta redundância / REJECTED |
| `C09_ESTRUTURA_HH_HL_LH_LL` | 36 | 51,30% | -7,36 | +0,09 | -5,31 | 0,134 | 0,422 | 0 | 0 | 0 | Sem edge líquido / REJECTED |
| `C10_BOS_UP_DOWN` | 36 | 50,76% | -7,75 | -0,31 | -6,65 | 0,197 | 0,470 | 0 | 0 | 0 | Sem edge líquido / REJECTED |
| `C11_SCANNER_R4` | 36 | 50,97% | -7,50 | -0,05 | -6,20 | 0,238 | 0,816 | 0 | 0 | 0 | Sem edge líquido / REJECTED |
| `C12_EXPLICACAO_R5` | 36 | 50,88% | -7,76 | -0,32 | -6,13 | 0,122 | 0,613 | 0 | 0 | 0 | Sem edge líquido / REJECTED |

**Achado central:** `EMA 9`, `Inclinação`, `EMA 21`, `SMA 50`, `Canal de Tendência` e `Swings` possuem **56% a 93% de sua variância já explicada linearmente pelo Baseline OHLCV** — são representações visuais úteis para leitura humana, mas **não carregam informação preditiva líquida nova**.

---

## 4. Diagnóstico WIN/LOSS (Seção 4)

### 4.1. Inventário Somente Leitura de `/workspace/gb70-audit/union_obs.json` (51 observações)
- **WIN:** `20`
- **LOSS:** `25`
- **EMPATE (`TIE`):** `1`
- **Operações não liquidadas (`UNSETTLED_PENDING`, `result=None`):** `5` — **0 classificadas como LOSS**.
- **Execuções reais:** `0` (todas vetadas: `40 VETOED_META`, `11 VETOED_CERT`).
- **Contexto real dos 25 LOSS:** `25/25` em `regime_state=STABLE`, `23/25` com `cert_expectancy < 0`, `14/25` com `meta_label_score < 0.56`, `10/25` com conflito MTF (`mtf_score <= 0.34`).
- **Limitação explícita:** nenhuma das 51 observações possui série OHLCV/book anexada (`INSUFFICIENT_CONTEXT_DATA_NO_OHLCV_ATTACHED`); nenhuma causa visual foi inventada.

### 4.2. Diagnóstico LOSS-por-LOSS OOS com 10 Contextos (`CRYPTO_FUTURES`, 36 fatias)
- **`WIN_NET` (acertou direção e superou custos):** `9.031` (`20,4%` das liquidadas)
- **`WIN_GROSS_COST_LOSS` (acertou direção, mas spread + taxa de 8 bps tornou negativo):** `13.372` (`30,2%` — principal gargalo econômico!)
- **`LOSS_DIRECTIONAL`:** `21.681` (`49,0%`)
- **`TIE`:** `142` | **`UNSETTLED`:** `54` | **`INSUFFICIENT_DATA`:** `10.440`
- **Contextos nos `21.681` LOSSs direcionais:**
  - Regime choppy (`efficiency < 0.25`): `14.524` (`67,0%`)
  - Conflito de médias R1: `9.807` (`45,2%`)
  - Estrutura R3 lateral/mista: `9.511` (`43,9%`)
  - Alertas de espera R4 (`>= 2`): `6.363` (`29,3%`)
  - Alta volatilidade: `5.864` (`27,0%`)
  - Extremos do canal R2: `4.407` (`20,3%`)
  - Spread largo (`z > 1.5`): `2.495` (`11,5%`)
  - Divergência R5: `2.491` (`11,5%`)
  - Lacunas/barras degeneradas: `0` (`0,0%`)

---

## 5. Valor da Abstenção — WINs Descartados vs LOSSs Evitados (Seção 5)

| Filtro de Abstenção | Cobertura | Emitted WR | WINs Descartados (Bruto) | LOSSs Evitados (Bruto) | Emitted Net EV (bps) | Max LCB 95% | Δ 2024-01 | Δ 2024-03 | LCB>0 (bruto) | Aprovados | Veredito |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `ABST_01_R1_CONFLICT` | 53,3% | 51,17% | 10.274 | 9.807 | -7,47 | -3,88 | -0,23 | +0,18 | 0 | 0 | REJECTED |
| `ABST_02_R2_EXTREME_CHANNEL` | 81,5% | 51,16% | 4.638 | 4.407 | -7,34 | -5,68 | +0,35 | -0,14 | 0 | 0 | REJECTED |
| `ABST_03_R3_NO_STRUCTURE` | 55,5% | 51,58% | 9.776 | 9.511 | -7,39 | +1,10* | -0,09 | +0,21 | 1* | 0 | REJECTED |
| `ABST_04_R4_WAIT_FLAGS_GE_2` | 78,0% | 51,41% | 6.529 | 6.363 | -7,43 | -4,51 | -0,22 | +0,26 | 0 | 0 | REJECTED |
| `ABST_05_R5_DIVERGENCE` | 85,2% | 51,30% | 2.668 | 2.491 | -7,35 | -5,23 | +0,02 | +0,16 | 0 | 0 | REJECTED |
| `ABST_06_HIGH_VOL_OR_WIDE_SPREAD` | 85,1% | 50,87% | 3.573 | 3.418 | -7,20 | -6,69 | +0,74 | -0,25 | 0 | 0 | REJECTED |

**Nota sobre `ABST_03_R3_NO_STRUCTURE`:* a única célula com `LCB_95 = +1,10 bps > 0` ocorreu em `SOLUSDT / 2024-03 / M15 / delay=0` (`n=63`, `p=0,0180`), **não sobreviveu a BH/FDR nem Bonferroni** (216 testes), inverteu de sinal em `2024-01` (`-0,09 bps`) e degradou com `delay=1`. **Rejeitada.**

---

## 6. Resultados por Ativo, Timeframe e Isolamento dos 5 Domínios (Seções 7 e 8)

### Baseline `CRYPTO_FUTURES` (média 2024-01 e 2024-03):
- `BTCUSDT`: M1 `-8,02 bps` (d1 `-7,87`) | M5 `-8,76 bps` (d1 `-8,64`) | M15 `-8,73 bps` (d1 `-10,88`)
- `ETHUSDT`: M1 `-7,88 bps` (d1 `-7,89`) | M5 `-8,82 bps` (d1 `-8,95`) | M15 `-4,18 bps` (d1 `-10,28`)
- `SOLUSDT`: M1 `-7,84 bps` (d1 `-7,99`) | M5 `-6,61 bps` (d1 `-6,19`) | M15 `+0,04 bps` (max LCB `-4,83`, d1 `-4,56`)

### Isolamento dos 5 Domínios (zero transferência):
1. `CRYPTO_FUTURES`: `INSUFFICIENT_EVIDENCE_NO_NET_EDGE` (custos reais L1 + 8 bps conhecidos; 0 hipóteses aprovadas).
2. `CRYPTO_SPOT`: `DATA_BLOCKED` (sem book L1 histórico; arquivos em cache de dez/2026 são pós-cutoff).
3. `FX_SPOT`: `DATA_BLOCKED` (sem série pré-cutoff/book L1).
4. `CONVENTIONAL_OTHER`: `DATA_BLOCKED` (sem série pré-cutoff/book L1).
5. `XGLOBAL_OTC`: `DATA_BLOCKED` (independente da XGlobal; `union_obs.json` usado apenas em leitura para inventário).

---

## 7. Registro Consolidado de Hipóteses, Correções Técnicas, Limitações, SHA-256 e Travas

- **Hipóteses testadas:** `27` (`9` conjuntos incrementais + `12` componentes visuais + `6` filtros de abstenção) → **`0 APROVADAS`**, **`27 REJEITADAS`**.
- **Correções técnicas:** nenhum defeito de causalidade ou regressão encontrado na Frente S (`6/6` perturbação futura `max_abs_diff = 0.0`); nenhuma alteração em `bridge_routes.py` ou na interface da XGlobal.
- **Limitações e pendências:** ausência de vantagem líquida comprovada após custos; 4 domínios em `DATA_BLOCKED` por falta de custo/book L1 histórico gratuito pré-cutoff; `union_obs.json` sem OHLCV anexado; `trace_id` permanece volátil em memória; cadeia de PRs DRAFT aguarda futuro merge ordenado autorizado.
- **5 SHA-256 protegidos:** 100% preservados antes e depois.
- **Travas preservadas:** `XGLOBAL_DEPENDENCY_ENABLED=False`, `PAID_MANDATORY_DEPENDENCY=False`, `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `LIVE_COLLECTION_ENABLED=False`, `LIVE_BROKER_CONNECTION_ENABLED=False`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `SYNTHETIC_DATA=PROHIBITED`, `MARTINGALE=1.0x_HARD_BLOCKED`, `predictive_influence_authorized=False`, `can_override_operational_contract=False`, `can_change_decision_from_aguardar=False`, **`DECISION = AGUARDAR`**.
