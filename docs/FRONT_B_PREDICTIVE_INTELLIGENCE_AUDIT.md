# TITAN VISION AI — Auditoria Frente B: Inteligência Preditiva (Abstenção Seletiva, Calibração de Incerteza e Detecção Causal de Regimes de LOSS)

**Base:** `davicruel2003-dev/Titan` a partir de `53e0beb` (PR #73)
**Branch isolada:** `dev/front-b-selective-abstention-calibration-loss-regimes-2026-12-26`
**Módulo:** `backend/app/front_b_predictive_intelligence.py`
**Evidência bruta:** `/workspace/gb101-front-b-audit/results.json` (fora do repositório)
**Escopo de dados:** exclusivamente `/workspace/titan-archive/m1/*.csv` (10 ativos XGlobal OTC) na fatia permitida `dev < 43.586` (`DEV_CUTOFF_MS = 1797021420000`). Holdout congelado **não lido, não tocado e intacto**.
**Perfil experimental:** `MINIMAL_FROZEN_BASELINE` (4 folds Purged Walk-Forward com embargo de 5 barras + Moving Block Bootstrap 95% CI + BH/FDR + Bonferroni).
**Decisão operacional:** **`AGUARDAR`**.

---

## 1. Travas de Segurança Preservadas

| Trava | Estado |
| --- | --- |
| `REAL_ORDERS` | `0` |
| `LIVE_EXECUTION` | `DISABLED` |
| `HOLDOUT` | `FROZEN_AND_UNTOUCHED` |
| `LIVE_COLLECTION_ENABLED` | `False` |
| `LIVE_BROKER_CONNECTION_ENABLED` | `False` |
| `SYNTHETIC_DATA` | `PROHIBITED` |
| `MARTINGALE` | `1.0x_HARD_BLOCKED` |
| `OPERATIONAL_DECISION` | `AGUARDAR` |

---

## 2. Pilar 1 — Calibração de Incerteza (`UncertaintyCalibrator`)

Calibradores ajustados estritamente dentro de cada fold de treino (split cronológico interno 70% modelo-base / 30% calibrador; seleção do método também out-of-sample dentro da fatia de calibração), avaliados nos 4 folds purgados de teste.

### M1 (10 ativos, `342.723` amostras OOS)

| Método | Brier | BSS | Log-Loss | ECE (10 bins) | MCE (10 bins) | Cobertura IC 95% | Largura Média IC 95% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `raw` | `0.250096` | `-0.000386` | `0.693340` | `0.006962` | `0.395531` | — | — |
| `platt` | `0.250049` | `-0.000196` | `0.693245` | `0.004846` | `0.004909` | — | — |
| `temperature` | `0.250024` | `-0.000095` | `0.693195` | `0.001927` | `0.002212` | — | — |
| `beta_bin_shrinkage` | `0.250488` | `-0.001954` | `0.694128` | `0.016490` | `0.016848` | — | — |
| `selected_causal` | `0.250239` | `-0.000956` | `0.693628` | `0.006853` | `0.007087` | `1.000000` | `0.092444` |

### M5 (10 ativos, `69.201` amostras OOS)

| Método | Brier | BSS | Log-Loss | ECE (10 bins) | MCE (10 bins) | Cobertura IC 95% | Largura Média IC 95% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `raw` | `0.250594` | `-0.002378` | `0.694349` | `0.016840` | `0.731427` | — | — |
| `platt` | `0.250271` | `-0.001085` | `0.693690` | `0.011614` | `0.273572` | — | — |
| `temperature` | `0.250087` | `-0.000352` | `0.693323` | `0.003916` | `0.607146` | — | — |
| `beta_bin_shrinkage` | `0.251364` | `-0.005460` | `0.695920` | `0.029027` | `0.198645` | — | — |
| `selected_causal` | `0.250296` | `-0.001186` | `0.693741` | `0.010174` | `0.273572` | `1.000000` | `0.190052` |

### M15 (10 ativos, `23.101` amostras OOS)

| Método | Brier | BSS | Log-Loss | ECE (10 bins) | MCE (10 bins) | Cobertura IC 95% | Largura Média IC 95% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `raw` | `0.251472` | `-0.005892` | `0.696127` | `0.029083` | `0.704463` | — | — |
| `platt` | `0.250516` | `-0.002066` | `0.694182` | `0.019379` | `0.056707` | — | — |
| `temperature` | `0.250320` | `-0.001282` | `0.693794` | `0.009568` | `0.170096` | — | — |
| `beta_bin_shrinkage` | `0.252212` | `-0.008851` | `0.697620` | `0.041102` | `0.130501` | — | — |
| `selected_causal` | `0.250825` | `-0.003303` | `0.694814` | `0.020295` | `0.236696` | `0.999221` | `0.288350` |

**Leitura técnica (Pilar 1):** Temperature Scaling e Platt Scaling reduziram consistentemente Brier, Log-Loss, ECE (**-72,3%** em M1, **-76,7%** em M5, **-67,1%** em M15 com Temperature Scaling) e o erro extremo de calibração (MCE caiu de `0.3955` para `0.0022` em M1). A cobertura empírica do intervalo de incerteza de 95% ficou entre `99,92%` e `100%` (conservadora, como exigido por um gate fail-closed). Contudo, o **BSS permanece levemente negativo em todos os timeframes**, confirmando que a calibração elimina sobreconfiança, mas não cria sinal direcional inexistente no OHLCV.

---

## 3. Pilar 2 — Detecção Causal de Regimes de LOSS (`CausalLossRegimeDetector`)

Teste estrito anti-vazamento (perturbação aleatória de todas as barras `> t_cut` e inversão de todos os resultados `> t_cut - horizon` em 3 pontos de corte por ativo): **APROVADO em 10/10 ativos em M1, M5 e M15 com `max_diff == 0.0` e `regime_mismatches == 0`**.

| Timeframe | Anti-Leakage | `FAVORABLE` (share / loss rate) | `NEUTRAL` (share / loss rate) | `ADVERSE_LOSS_REGIME` (share / loss rate) | Delta Loss (`ADVERSE - não-ADVERSE`) |
| --- | --- | --- | --- | --- | ---: |
| **M1** | `PASS (max_diff=0.0)` | `14,73%` / `50,10%` | `29,97%` / `49,90%` | `55,30%` / `50,05%` | `+0,0845 pp` |
| **M5** | `PASS (max_diff=0.0)` | `14,16%` / `50,10%` | `31,84%` / `50,10%` | `54,00%` / `49,82%` | `-0,2727 pp` |
| **M15** | `PASS (max_diff=0.0)` | `13,57%` / `50,89%` | `31,13%` / `49,65%` | `55,30%` / `50,59%` | `+0,5619 pp` |

**Leitura técnica (Pilar 2):** O detector online separa de forma 100% causal os trechos de choque de volatilidade, whipsaw, compressão e deriva CUSUM de perdas (abstendo `54,0%–55,3%` das barras em condições adversas), mas a taxa de erro direcional do baseline permanece ancorada em ~`50,0%` nos três regimes — evidenciando ausência de persistência direcional explorável somente via OHLCV histórico.

---

## 4. Pilar 3 — Abstenção Seletiva Anti-Loss (`SelectiveAbstentionGate`)

Breakeven econômico a payout 80%: **`55,56%`** (`1 / 1.80`). Políticas com cobertura `< 1%` ou `n < 30` são rejeitadas automaticamente (`coverage_collapsed=True`).

### M1 (pooled 10 ativos, `n_oos = 342.723`)

| Política | n | Cobertura | Colapso? | WR | Redução Loss (pp) | EV80 | EV_LCB_95 |
| --- | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| `BASELINE_ALL` | `342.723` | `100,00%` | Não | `49,99%` | `0,0000` | `-0,1002` | `-0,1027` |
| `REGIME_ONLY` | `153.206` | `44,70%` | Não | `50,03%` | `+0,0467` | `-0,0994` | `-0,1031` |
| `LCB_0.50` | `2.862` | `0,84%` | **Sim** | `49,13%` | `-0,8614` | `-0,1157` | `-0,1434` |
| `LCB_0.51` | `1.806` | `0,53%` | **Sim** | `49,78%` | `-0,2094` | `-0,1040` | `-0,1409` |
| `LCB_0.52` | `1.010` | `0,29%` | **Sim** | `49,60%` | `-0,3839` | `-0,1071` | `-0,1519` |
| `LCB_0.53` | `349` | `0,10%` | **Sim** | `47,56%` | `-2,4234` | `-0,1438` | `-0,2369` |
| `FAVORABLE_ONLY_LCB_0.50` | `856` | `0,25%` | **Sim** | `48,95%` | `-1,0393` | `-0,1189` | `-0,1674` |
| `STRICT_BREAKEVEN_LCB_0.5556` | `0` | `0,00%` | **Sim** | — | — | — | — |

### M5 (pooled 10 ativos, `n_oos = 69.201`)

| Política | n | Cobertura | Colapso? | WR | Redução Loss (pp) | EV80 | EV_LCB_95 |
| --- | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| `BASELINE_ALL` | `69.201` | `100,00%` | Não | `50,05%` | `0,0000` | `-0,0991` | `-0,1049` |
| `REGIME_ONLY` | `31.834` | `46,00%` | Não | `49,90%` | `-0,1473` | `-0,1018` | `-0,1102` |
| `LCB_0.50` | `111` | `0,16%` | **Sim** | `57,66%` | `+7,6078` | `+0,0378` | `-0,0108` |
| `LCB_0.51` | `87` | `0,13%` | **Sim** | `58,62%` | `+8,5708` | `+0,0552` | `-0,0483` |
| `LCB_0.52` | `40` | `0,06%` | **Sim** | `62,50%` | `+12,4501` | `+0,1250` | `-0,0550` |
| `LCB_0.53` | `0` | `0,00%` | **Sim** | — | — | — | — |
| `FAVORABLE_ONLY_LCB_0.50` | `25` | `0,04%` | **Sim** | `52,00%` | `+1,9501` | `-0,0640` | `-0,2800` |
| `STRICT_BREAKEVEN_LCB_0.5556` | `0` | `0,00%` | **Sim** | — | — | — | — |

### M15 (pooled 10 ativos, `n_oos = 23.101`)

| Política | n | Cobertura | Colapso? | WR | Redução Loss (pp) | EV80 | EV_LCB_95 |
| --- | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| `BASELINE_ALL` | `23.101` | `100,00%` | Não | `49,66%` | `0,0000` | `-0,1061` | `-0,1155` |
| `REGIME_ONLY` | `10.326` | `44,70%` | Não | `49,97%` | `+0,3107` | `-0,1005` | `-0,1160` |
| `LCB_0.50` | `12` | `0,05%` | **Sim** | `16,67%` | `-32,9935` | `-0,7000` | `-0,8500` |
| `LCB_0.51` | `10` | `0,04%` | **Sim** | `10,00%` | `-39,6602` | `-0,8200` | `-1,0000` |
| `LCB_0.52` | `8` | `0,03%` | **Sim** | `0,00%` | `-49,6602` | `-1,0000` | `-1,0000` |
| `LCB_0.53` | `0` | `0,00%` | **Sim** | — | — | — | — |
| `FAVORABLE_ONLY_LCB_0.50` | `0` | `0,00%` | **Sim** | — | — | — | — |
| `STRICT_BREAKEVEN_LCB_0.5556` | `0` | `0,00%` | **Sim** | — | — | — | — |

### Correções para Múltiplos Testes (BH/FDR e Bonferroni, `alpha = 0.05`)

- **M1:** `77` hipóteses testadas → **`0` sobreviventes BH/FDR** e **`0` sobreviventes Bonferroni** com `EV_LCB_95 > 0` e cobertura válida (`>= 1%`, `n >= 30`).
- **M5:** `77` hipóteses testadas → **`0` sobreviventes BH/FDR** e **`0` sobreviventes Bonferroni**. (Mesmo os pontos colapsados `LCB_0.50–0.52` com `n <= 111` tiveram `EV_LCB_95 < 0`.)
- **M15:** `77` hipóteses testadas → **`0` sobreviventes BH/FDR** e **`0` sobreviventes Bonferroni**.
- **Global (M1 + M5 + M15):** `231` hipóteses testadas → **`0` sobreviventes BH/FDR** e **`0` sobreviventes Bonferroni**.

---

## 5. Conclusão Honesta e Decisão Operacional

1. **O que melhorou de forma verificável:**
   - **Calibração de incerteza:** Temperature Scaling e Platt reduziram ECE em `67%–77%` e eliminaram distorções extremas de MCE em M1, M5 e M15, entregando intervalos de incerteza de 95% confiáveis (`99,92%–100%` de cobertura empírica).
   - **Controle causal anti-loss (fail-closed):** o detector de regimes de LOSS opera com **vazamento zero (`max_diff == 0.0`)** e o `SelectiveAbstentionGate` bloqueou **100% das entradas (`0/435.025`)** no limiar de breakeven (`55,56%`), impedindo entradas sem margem estatística.
2. **O que NÃO cruzou o breakeven econômico:**
   - Nenhuma combinação de ativo, timeframe (M1, M5 ou M15) e política de abstenção atingiu `EV_LCB_95 > 0` com cobertura operacional válida (`>= 1%` e `n >= 30`).
   - Os dados OHLCV históricos isolados continuam confirmando teto direcional ao redor de ~`50%`, abaixo do breakeven de `55,56%`.
3. **Decisão operacional:** permanece **`AGUARDAR`** até a obtenção das evidências externas da XGlobal (8 documentos + >= 30 recibos conciliados), qualificação de fonte de dados externa e validação prospectiva independente.
