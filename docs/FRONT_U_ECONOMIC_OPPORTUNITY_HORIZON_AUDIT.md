# FRENTE U — Auditoria de Oportunidades Economicamente Viáveis, Horizonte Adaptativo e Eficiência de Custos (TITAN VISION AI)

**Decisão Final:** `DECISION = AGUARDAR`  
**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/front-u-economic-opportunity-horizon-audit-2026-12-26`  
**Base:** `dev/front-t-incremental-predictive-information-audit-2026-12-26` (PR #91 DRAFT, commit `1d44e86b3cd1ddda63838101a24ae31b0caf2daa`)  
**Artefato Reproduzível (fora do Git):** `/workspace/gb120-front-u-audit/results.json`

---

## 1. Resumo Executivo

A Frente U investigou diretamente se existem horizontes (`M1` a `H1`), barreiras assimétricas pré-registradas ou regimes de mercado já existentes no TITAN VISION AI capazes de produzir **oportunidades economicamente viáveis** após todos os custos conhecidos, com `EV_LCB_95 > 0`, correção de múltiplas hipóteses (BH/FDR e Bonferroni), estabilidade entre períodos independentes (`2024-01` vs `2024-03`) e sobrevivência a atrasos de execução (`d = 0, 1, 2` barras).

**Conclusão empírica direta:**
- **0 oportunidades economicamente viáveis encontradas** em `1.194` células avaliadas (`24` famílias de hipóteses testadas → `0 APROVADAS`, `24 REJEITADAS`).
- `0 / 1.194` células atingiram `EV_LCB_95 > 0`, `0` passaram BH/FDR (`q = 0,05`) e `0` passaram Bonferroni.
- **Achado estrutural central (magnitude ≠ direção ≠ lucro líquido):** a magnitude absoluta dos movimentos cresce de forma previsível com o horizonte (mediana de `|r|` de `5,75 bps` em `M1` até `39,01 bps` em `H1`, e autocorrelação lag-1 de `|r|` fortemente positiva entre `+0,178` e `+0,379`). Porém, **a excursão adversa (MAE) cresce na mesma proporção que a excursão favorável (MFE)** e a previsibilidade direcional OOS permanece próxima de 50% (`50,4%` a `51,7%`), mantendo o **EV líquido negativo em todos os 8 horizontes, todos os 3 ativos, todos os 3 atrasos, todas as 5 barreiras assimétricas e todos os regimes**, já no piso de custo conhecido (`8,08 bps`) e **antes mesmo do slippage real (`UNKNOWN`)**.

---

## 2. Resultados por Horizonte (`M1` a `H1`), MFE/MAE e Distribuição de Movimentos

Avaliados sobre **6 datasets reais pré-holdout** da Binance Public Data Vision (`BTCUSDT`, `ETHUSDT`, `SOLUSDT` em `2024-01` e `2024-03`; `21.600` barras M1 reais com `bookTicker` L1 real, todas `< DEV_CUTOFF_MS = 1797021420000`):

| Horizonte | Janelas Não-Sobrepostas | `|r|` Mediano (bps) | `|r| > 8,08 bps` | Piso Custo (bps) | MFE Med. (bps) | MAE Med. (bps) | Tempo até MFE (barras) | `ac1(r)` | `ac1(|r|)` | WR Bruta (`d0`) | EV Líq. `d0` / `d1` / `d2` (bps) | Max LCB 95% | Veredito |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|
| `M1` | 2.879–4.319 | 5,75 | 32,6% | 8,08 | 4,94 | 4,53 | 1,0 | -0,023 | +0,379 | 50,9% | -7,91 / -7,92 / -8,24 | -7,74 | REJECTED |
| `M2` | 1.439–2.159 | 8,08 | 44,9% | 8,08 | 7,44 | 7,00 | 1,0 | -0,011 | +0,323 | 51,1% | -7,59 / -7,98 / -8,15 | -7,75 | REJECTED |
| `M3` | 959–1.439 | 9,68 | 51,8% | 8,08 | 9,39 | 8,93 | 2,0 | -0,091 | +0,348 | 50,9% | -7,63 / -7,98 / -8,17 | -8,06 | REJECTED |
| `M5` | 575–863 | 12,15 | 60,0% | 8,08 | 12,21 | 11,98 | 3,0 | -0,038 | +0,319 | 50,4% | -7,79 / -8,09 / -8,08 | -8,49 | REJECTED |
| `M10` | 287–431 | 16,96 | 70,6% | 8,08 | 18,04 | 16,87 | 5,2 | -0,076 | +0,238 | 51,0% | -7,48 / -8,00 / -8,35 | -6,32 | REJECTED |
| `M15` | 191–287 | 20,69 | 76,1% | 8,08 | 22,14 | 21,17 | 7,7 | -0,007 | +0,178 | 51,1% | -7,85 / -8,08 / -8,25 | -8,71 | REJECTED |
| `M30` | 95–143 | 27,91 | 81,3% | 8,08 | 31,85 | 30,11 | 14,3 | +0,029 | +0,268 | 51,3% | -6,88 / -6,84 / -7,22 | -10,42 | REJECTED |
| `H1` | 47–71* | 39,01 | 86,6% | 8,08 | 43,65 | 40,76 | 29,5 | +0,081 | +0,231 | 51,7% | -6,58 / -6,21 / -6,07 | -9,11 | REJECTED |

\* Nota de adequação amostral: `H1` em `2024-03` (48h) possui `47` janelas não-sobrepostas (`LIMITED_NON_OVERLAPPING_SAMPLE`), explicitamente sinalizado no artefato.

### Distribuição de Retornos e Sensibilidade a Taxa VIP0 10 bps (`d = 0`)

| Horizonte | `|r|` Médio (%) | p05 (bps) | p50 (bps) | p95 (bps) | Assimetria (Skew) | Excesso de Curtose | `|r| > 10,08 bps` | EV Líq. (Taxa 10 bps) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `M1` | 0,0801% | -16,5 | +0,08 | +16,6 | -4,56 | +183,63 | 24,8% | -9,91 bps |
| `M2` | 0,1117% | -23,1 | +0,18 | +22,9 | -4,32 | +194,62 | 36,6% | -9,59 bps |
| `M3` | 0,1350% | -28,0 | +0,34 | +28,0 | -3,47 | +122,52 | 43,4% | -9,63 bps |
| `M5` | 0,1696% | -35,1 | +0,43 | +35,2 | -2,49 | +90,88 | 51,8% | -9,79 bps |
| `M10` | 0,2368% | -49,0 | +0,96 | +48,0 | -2,94 | +73,69 | 63,9% | -9,48 bps |
| `M15` | 0,2877% | -58,0 | +1,49 | +57,4 | -2,34 | +53,11 | 70,4% | -9,85 bps |
| `M30` | 0,3982% | -81,8 | +2,05 | +81,8 | -1,90 | +27,77 | 77,1% | -8,88 bps |
| `H1` | 0,5526% | -116,1 | +2,37 | +110,9 | -1,19 | +14,35 | 83,5% | -8,58 bps |

---

## 3. Separação Estrita de Custos (Conhecido vs Estimado vs Desconhecido)

**Regra inegociável:** custo desconhecido **nunca** é substituído por zero.

| Domínio | Taxa Entrada | Taxa Saída | Spread L1 | Slippage Real | Latência / Atraso | Funding / Outros | Completude |
|---|---|---|---|---|---|---|---|
| `CRYPTO_FUTURES` | `KNOWN` (4,0 bps; sens. 5,0 bps) | `KNOWN` (4,0 bps; sens. 5,0 bps) | `KNOWN` (real `bookTicker`: média `0,080 bps`, p95 `0,160 bps`) | **`UNKNOWN`** (sem book L2+ / fills reais) | `KNOWN` em barras (`d=0,1,2`); sub-barra **`UNKNOWN`** | `ESTIMATED` (se cruzar 8h) | `PARTIALLY_KNOWN` (piso conhecido = `8,08 bps`) |
| `CRYPTO_SPOT` | `KNOWN` (10,0 bps) | `KNOWN` (10,0 bps) | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `DATA_BLOCKED` |
| `FX_SPOT` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `DATA_BLOCKED` |
| `CONVENTIONAL_OTHER` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `DATA_BLOCKED` |
| `XGLOBAL_OTC` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `DATA_BLOCKED` |

---

## 4. Oportunidades Assimétricas (Barreiras Pré-Registradas) e Regimes Existentes

### 4.1 Barreiras Assimétricas e Simétrica de Referência (Regra Intra-Barra Conservadora, Sem Martingale)

| Barreira | TP / SL (bps) | `P(TP antes de SL)` (`d0`) | `P(Timeout)` | EV Líq. `d0` / `d1` / `d2` (bps) | Max LCB 95% | BH/FDR / Bonf | Veredito |
|---|---|---:|---:|---|---:|---|---|
| `SYM_15_15` | 15 / 15 | 49,6% | 14,0% | -8,15 / -8,14 / -8,18 | -7,25 | 0 / 0 | REJECTED |
| `ASYM_15_10` | 15 / 10 | 38,7% | 9,1% | -8,11 / -8,09 / -8,14 | -7,45 | 0 / 0 | REJECTED |
| `ASYM_20_10` | 20 / 10 | 31,6% | 12,3% | -7,88 / -7,88 / -7,92 | -7,00 | 0 / 0 | REJECTED |
| `ASYM_30_15` | 30 / 15 | 28,9% | 24,8% | -7,76 / -7,78 / -7,83 | -7,12 | 0 / 0 | REJECTED |
| `ASYM_50_25` | 50 / 25 | 23,0% | 46,3% | -7,81 / -7,86 / -7,95 | -7,47 | 0 / 0 | REJECTED |

### 4.2 Regimes e Interações Pré-Registradas (Apenas Features Já Existentes da Frente T)

| Regime / Condição | Células Avaliadas | Cobertura Média | EV Líq. `d0` / `d1` (bps) | Max LCB 95% | BH/FDR / Bonf | Veredito |
|---|---:|---:|---|---:|---|---|
| `R_CHOP` | 60 / 60 | 67,5% | -7,18 / -7,24 | -7,77 | 0 / 0 | REJECTED |
| `R_TREND` | 60 / 60 | 15,9% | -5,96 / -5,91 | -1,92 | 0 / 0 | REJECTED |
| `R_HIGH_VOL` | 60 / 60 | 26,9% | -6,62 / -6,53 | -4,56 | 0 / 0 | REJECTED |
| `R_LOW_VOL` | 60 / 60 | 31,8% | -8,42 / -8,39 | -7,82 | 0 / 0 | REJECTED |
| `R_WIDE_SPREAD` | 60 / 60 | 21,8% | -7,79 / -7,51 | -6,64 | 0 / 0 | REJECTED |
| `R_TIGHT_SPREAD` | 60 / 60 | 59,7% | -7,19 / -7,27 | -7,79 | 0 / 0 | REJECTED |
| `R_REGIME_SHIFT` | 60 / 60 | 23,4% | -8,41 / -8,55 | -8,01 | 0 / 0 | REJECTED |
| `R_PERSISTENCE` | 60 / 60 | 8,4% | -4,13 / -4,05 | -2,12 | 0 / 0 | REJECTED |
| `R_DATA_DISCONTINUITY` | 0 / 60 | 0,0% | N/A | N/A | 0 / 0 | NO_OBSERVATIONS |
| `INT_TREND_AND_TIGHT_SPREAD` | 60 / 60 | 9,9% | -6,96 / -7,12 | -3,69 | 0 / 0 | REJECTED |
| `INT_HIGH_VOL_AND_TIGHT_SPREAD` | 60 / 60 | 16,6% | -6,83 / -6,99 | -1,65 | 0 / 0 | REJECTED |

---

## 5. Resultados por Ativo × Horizonte (`CRYPTO_FUTURES`) e Isolamento dos 5 Domínios

| Ativo | `M1` EV `d0/d1/d2` | `M5` EV `d0/d1/d2` | `M15` EV `d0/d1/d2` | `M30` EV `d0/d1/d2` | `H1` EV `d0/d1/d2` | Melhor Max LCB 95% |
|---|---|---|---|---|---|---:|
| `BTCUSDT` | -8,02 / -7,87 / -8,16 | -8,18 / -8,45 / -8,63 | -8,94 / -9,33 / -9,61 | -10,97 / -11,08 / -11,21 | -7,64 / -7,48 / -7,71 | -7,74 bps |
| `ETHUSDT` | -7,88 / -7,89 / -8,13 | -8,08 / -8,27 / -8,20 | -8,62 / -8,82 / -9,08 | -8,06 / -8,33 / -8,41 | -7,64 / -6,99 / -6,84 | -7,75 bps |
| `SOLUSDT` | -7,84 / -7,99 / -8,42 | -7,12 / -7,55 / -7,42 | -6,00 / -6,08 / -6,06 | -1,61 / -1,12 / -2,04 | -4,46 / -4,16 / -3,66 | -6,32 bps |

- **`CRYPTO_FUTURES`:** `INSUFFICIENT_EVIDENCE_NO_NET_EDGE` (0 oportunidades viáveis).
- **`CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC`:** `DATA_BLOCKED` (zero transferência entre domínios ou timeframes).

---

## 6. Protocolo Estatístico, Perturbação Futura e Registro de Hipóteses

- **Purged Walk-Forward:** 5 folds cronológicos com `purge = max(3, h)` e `embargo = max(5, h)`.
- **Bootstrap Temporal:** Moving Block Bootstrap (`1.000` reamostras, `block_len = max(20, 2*h)`, IC 95%).
- **Múltiplas Hipóteses:** BH/FDR (`q = 0,05`) e Bonferroni sobre todas as `1.194` células avaliadas.
- **Perturbação Futura (Zero Leakage):** `6 / 6 PASS` com **`MAX_ABS_DIFF = 0.0`** em todas as features causais e máscaras de regime.
- **Registro de Hipóteses:** `1.194` células avaliadas (`24` famílias: 8 horizontes + 5 barreiras + 11 regimes/interações) → **`0 APROVADAS`**, **`24 REJEITADAS`** (sendo 1 sem observações de gap).

---

## 7. Métricas Descritivas Futuras para o TITAN (Documentação Apenas — NÃO Implementadas como Sinais)

Conforme Seção 9, métricas meramente informativas (com `operational_signal = False`, `can_trigger_order = False`) que poderão futuramente ser exibidas apenas para contexto de custo/risco, sem alterar o contrato operacional nem habilitar R1–R5:
1. `known_cost_floor_bps`: piso de custo conhecido (taxas conhecidas + spread L1 real).
2. `cost_completeness_status`: selo explícito (`COMPLETE` / `PARTIALLY_KNOWN` / `DATA_BLOCKED`).
3. `historical_move_to_cost_ratio`: razão entre mediana histórica de `|retorno|` no horizonte e o piso de custo conhecido.
4. `historical_mfe_mae_envelope`: envelope histórico de excursão favorável e adversa por horizonte.
5. `horizon_sample_adequacy`: adequação amostral de janelas não-sobrepostas no histórico pré-holdout.

---

## 8. Limitações, Pendências, 5 SHA-256 Protegidos e Travas Inegociáveis

### Limitações e Pendências
1. **Slippage real (`UNKNOWN`):** ausência de livro L2+ e recibos reais de preenchimento impede o cálculo do custo total exato mesmo em `CRYPTO_FUTURES`.
2. **Amostra limitada em `H1`:** em janelas de 48h (`2024-03`), há apenas 47 janelas não-sobrepostas de 60 minutos.
3. **Quatro domínios bloqueados (`DATA_BLOCKED`):** `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` e `XGLOBAL_OTC` seguem sem dados L1 e custos completos pré-holdout.
4. **Nenhuma vantagem direcional líquida:** sem um mecanismo de execução maker/passivo auditado ou nova fonte de informação causal com evidência OOS independente que supere custos completos, `DECISION` permanece `AGUARDAR`.

### 5 Arquivos Protegidos por SHA-256 (Intocados)
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

### Travas Preservadas
`XGLOBAL_DEPENDENCY_ENABLED = False`, `PAID_MANDATORY_DEPENDENCY = False`, `REAL_ORDERS = 0`, `LIVE_EXECUTION = DISABLED`, `LIVE_COLLECTION_ENABLED = False`, `LIVE_BROKER_CONNECTION_ENABLED = False`, `HOLDOUT = FROZEN_AND_UNTOUCHED`, `SYNTHETIC_DATA = PROHIBITED`, `MARTINGALE = 1.0x_HARD_BLOCKED`, `predictive_influence_authorized = False`, `can_override_operational_contract = False`, `can_change_decision_from_aguardar = False`, **`DECISION = AGUARDAR`**.
