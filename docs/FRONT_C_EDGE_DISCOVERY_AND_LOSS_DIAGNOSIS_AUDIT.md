# TITAN VISION AI — Auditoria Técnica da Frente C

**Descoberta de Vantagem Preditiva Real, Microestrutura, Dados Independentes e Redução Estrutural de LOSS**

- **Repositório exclusivo:** `davicruel2003-dev/Titan`
- **Base de referência:** PR #74 (commit `a7e7d8a`)
- **Branch isolada:** `dev/front-c-microstructure-loss-diagnosis-edge-discovery-2026-12-26`
- **Evidência JSON reproduzível (fora do repositório):** `/workspace/gb102-front-c-audit/results.json`
- **Decisão operacional:** **`AGUARDAR`**

---

## 1. Travas de Segurança e Governança Preservadas

- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `HOLDOUT = FROZEN_AND_UNTOUCHED` (uso estrito de `dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`)
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `MINIMAL_FROZEN_BASELINE` preservado integralmente.
- Componentes da Frente B (`UncertaintyCalibrator`, `CausalLossRegimeDetector`, `SelectiveAbstentionGate`) reutilizados diretamente sem duplicação.

---

## 2. Investigação de Dados, Lacunas de Microestrutura e Contrato de Ingestão

Auditoria de `/workspace/titan-archive/m1/*.csv` (`10` ativos OTC, `435.860` linhas `dev`):
- **Colunas presentes:** `t, o, h, l, c, v`.
- **Qualidade temporal/integridade:** `40` gaps `> 60 s` somados nos 10 ativos, `0` barras de range zero, `0` barras de volume zero, `0` violações de integridade OHLC.
- **Proxies causais deriváveis do OHLCV:** volatilidade intrabar (`(h-l)/c`, Parkinson, Garman-Klass), velocidade e aceleração de fechamento, geometria de pavios/corpo (CLV, body/range), gaps temporais, periodicidade UTC e proxy de iliquidez tipo Amihud.
- **Campos ausentes (`MISSING_REQUIRES_LEGITIMATE_SOURCE`):**
  1. Cotações reais `bid`/`ask` (L1)
  2. `spread` real (`ask - bid`)
  3. Sequência real de `ticks` e timestamps sub-segundo
  4. Profundidade de livro / liquidez real
  5. Latência de chegada das cotações (`receive_timestamp_ms - timestamp_ms`)
  6. Feed sincronizado de mercado convencional vs OTC
  7. Preço oficial de liquidação da corretora e `broker_operation_id`

Para viabilizar futuras fontes legítimas sem habilitar coleta ao vivo (`LIVE_COLLECTION_ENABLED=False`), foram implementados em `backend/app/front_c_edge_discovery.py`:
- `TickQuoteRecord`
- `MicrostructureFeedContract` (falha fechada; bloqueia `live_collection_enabled=True`)
- `validate_microstructure_feed()` (rejeita dados sintéticos, `ask < bid`, timestamps não monotônicos, metadados ausentes ou amostra insuficiente).

---

## 3. Triagem Causal dos 10 Motores Candidatos (M1, M5 e M15)

Validação **Purged Walk-Forward** (4 folds + embargo de 5 barras, separação cronológica treino → calibração → teste, `dev < 43.586`, 10 ativos OTC).
Teste anti-leakage por perturbação futura: **`max_diff == 0.0` APROVADO em 10/10 ativos nos 3 timeframes**.
Critério econômico: **breakeven de `55,56%` (payout 80%)**, exigindo `EV_LCB_95 > 0`, cobertura `>= 1%`, `n >= 30`, e sobrevivência sob **BH/FDR** e **Bonferroni**.

### Comparação Antes (Baseline Frente B) vs Depois (Motores Frente C)

#### M1 (`342.723` amostras OOS)
| Motor | WR OOS | ΔWR vs Base | EV80 | EV_LCB_95 | ΔBrier | ΔECE | BH q | Bonf p | Veredito |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Baseline Frente B** | **50,06%** | — | **-0,0989** | **-0,1013** | — | — | — | — | Referência |
| `microstructure_proxy_engine` | 49,98% | -0,083 pp | -0,1004 | -0,1032 | +0,000015 | +0,000419 | 1,0 | 1,0 | `DATA_BLOCKED_REQUIRES_TICKS` |
| `early_movement_engine` | 49,99% | -0,073 pp | -0,1002 | -0,1027 | +0,000023 | +0,000284 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `continuation_reversion_engine` | 50,09% | +0,031 pp | -0,0983 | -0,1011 | +0,000027 | -0,000496 | 1,0 | 1,0 | `DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE` |
| `false_breakout_engine` | 50,01% | -0,057 pp | -0,0999 | -0,1022 | +0,000033 | +0,001335 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `intrabar_momentum_engine` | 49,96% | -0,100 pp | -0,1007 | -0,1031 | +0,000043 | +0,001249 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `exhaustion_engine` | 50,06% | -0,000 pp | -0,0989 | -0,1015 | -0,000015 | -0,000493 | 1,0 | 1,0 | `DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE` |
| `temporal_anomaly_engine` | 49,96% | -0,098 pp | -0,1007 | -0,1031 | +0,000045 | +0,002111 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |

#### M5 (`69.201` amostras OOS)
| Motor | WR OOS | ΔWR vs Base | EV80 | EV_LCB_95 | ΔBrier | ΔECE | BH q | Bonf p | Veredito |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Baseline Frente B** | **49,72%** | — | **-0,1050** | **-0,1100** | — | — | — | — | Referência |
| `microstructure_proxy_engine` | 50,13% | +0,406 pp | -0,0977 | -0,1037 | +0,000213 | +0,001819 | 1,0 | 1,0 | `DATA_BLOCKED_REQUIRES_TICKS` |
| `early_movement_engine` | 49,96% | +0,237 pp | -0,1007 | -0,1057 | +0,000000 | +0,000738 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `continuation_reversion_engine` | 49,98% | +0,256 pp | -0,1004 | -0,1057 | +0,000254 | +0,002057 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `false_breakout_engine` | 49,68% | -0,043 pp | -0,1058 | -0,1109 | +0,000129 | +0,003603 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `intrabar_momentum_engine` | 49,86% | +0,133 pp | -0,1026 | -0,1083 | +0,000110 | +0,000381 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `exhaustion_engine` | 50,06% | +0,332 pp | -0,0990 | -0,1046 | +0,000037 | -0,000853 | 1,0 | 1,0 | `DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE` |
| `temporal_anomaly_engine` | 50,01% | +0,287 pp | -0,0998 | -0,1057 | +0,000245 | +0,003146 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |

#### M15 (`23.101` amostras OOS)
| Motor | WR OOS | ΔWR vs Base | EV80 | EV_LCB_95 | ΔBrier | ΔECE | BH q | Bonf p | Veredito |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Baseline Frente B** | **50,15%** | — | **-0,0973** | **-0,1064** | — | — | — | — | Referência |
| `microstructure_proxy_engine` | 49,93% | -0,216 pp | -0,1012 | -0,1106 | -0,000030 | +0,003241 | 1,0 | 1,0 | `DATA_BLOCKED_REQUIRES_TICKS` |
| `early_movement_engine` | 49,85% | -0,299 pp | -0,1027 | -0,1121 | -0,000362 | +0,002346 | 1,0 | 1,0 | `DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE` |
| `continuation_reversion_engine` | 49,99% | -0,156 pp | -0,1001 | -0,1096 | +0,000165 | +0,003806 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `false_breakout_engine` | 50,32% | +0,173 pp | -0,0942 | -0,1042 | -0,000102 | -0,002328 | 1,0 | 1,0 | `DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE` |
| `intrabar_momentum_engine` | 50,01% | -0,139 pp | -0,0998 | -0,1088 | +0,000455 | +0,004925 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `exhaustion_engine` | 50,57% | +0,424 pp | -0,0897 | -0,0993 | +0,000108 | +0,000994 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |
| `temporal_anomaly_engine` | 50,12% | -0,026 pp | -0,0978 | -0,1078 | +0,000536 | +0,004632 | 1,0 | 1,0 | `REJECTED_NO_CONTRIBUTION` |

**Motores integrados/delegados:**
- `adverse_conditions_engine` → `INTEGRATED_VIA_FRONT_B` (`CausalLossRegimeDetector`, zero duplicação).
- `loss_diagnosis_engine` → `DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE` (atribuição forense em 11 dimensões + filtro causal anti-loss OOS).
- `opportunity_selection_engine` → `INTEGRATED_VIA_FRONT_B` (`UncertaintyCalibrator` + `SelectiveAbstentionGate`, fail-closed `AGUARDAR`).

**Resumo de múltiplas hipóteses:** `0/21` sobreviventes BH/FDR com `EV_LCB_95 > 0`, `0/21` sobreviventes Bonferroni com `EV_LCB_95 > 0`, **`0/10` motores promovidos**.

---

## 4. Diagnóstico Individual de LOSS (Reais + OOS) e Teste Anti-LOSS Causal

### 4.1. 25 LOSS reais observados (`/workspace/gb70-audit/union_obs.json`, somente leitura)
- Total no arquivo: `51` observações (`20 WIN`, `25 LOSS`, `1 EMPATE`, `5 PENDING`).
- **100% dos 25 LOSS já haviam sido vetados antes da execução** (`19 VETOED_META`, `6 VETOED_CERT`).
- Distribuição por timeframe: `18` em `5m`, `5` em `1m`, `2` em `15m`.
- Distribuição por ativo: `XRPUSDT.OTC (6)`, `EURUSD.OTC (5)`, `GOOGLUSDT.OTC (4)`, `SOLUSDT.OTC (4)`, `BTCUSDT.OTC (3)`, `ADAUSDT.OTC (2)`, `ETHUSDT.OTC (1)`.
- Causas estruturais nos campos disponíveis: `23/25` (`92%`) com `cert_expectancy < 0` (`NEGATIVE_CERT_EXPECTANCY`) e `2/25` vetados pelo gate meta (`ALREADY_VETOED_BY_META_GATE`). Todos os `25` estavam rotulados `regime_state = STABLE`.
- Campos externos ausentes em 25/25: `broker_operation_id`, `bid/ask/spread`, `official_settlement_price` e `official_payout_and_costs` (não inventados).

### 4.2. População OOS Purged WF (`217.044` LOSS em `435.025` amostras) e Filtro Causal Anti-LOSS
- **M1 (`170.821` LOSS, taxa base `49,84%`, movimento contrário médio `0,1161%`):** `CHOP_NOISE_EQUILIBRIUM` responde por `64,35%` das barras (loss `49,86%`), `INDICATOR_DIVERGENCE` `18,61%`, `FALSE_BREAKOUT` `11,72%` (loss `49,95%`). Filtro causal anti-loss + regime Frente B: cobertura `86,65%`, Δloss `-0,0041 pp`, `EV80 = -0,0971`, `EV_LCB_95 = -0,0999`.
- **M5 (`34.665` LOSS, taxa base `50,09%`, movimento contrário médio `0,2568%`):** `POST_GAP_ANOMALY` tem loss `53,33%` (`+3,24 pp`) e `VOLATILITY_SHOCK` `51,26%` (`+1,17 pp`), mas `CHOP_NOISE_EQUILIBRIUM` domina `64,08%`. Filtro causal anti-loss + regime Frente B: cobertura `62,44%`, Δloss `-0,0238 pp`, `EV80 = -0,1013`, `EV_LCB_95 = -0,1078`.
- **M15 (`11.558` LOSS, taxa base `50,03%`, movimento contrário médio `0,4369%`):** `POST_GAP_ANOMALY` tem loss `56,67%` (`+6,63 pp`), `FALSE_BREAKOUT` `50,54%` (`+0,50 pp`) e `INDICATOR_DIVERGENCE` `50,52%` (`+0,48 pp`). Filtro causal anti-loss + regime Frente B: cobertura `62,70%`, Δloss `-0,4812 pp` (WR `50,45%`), `EV80 = -0,0919`, `EV_LCB_95 = -0,1027`.

**Conclusão do diagnóstico de LOSS:** em M1, M5 e M15, cerca de `64%` das perdas ocorrem em regime de equilíbrio/ruído (`CHOP_NOISE_EQUILIBRIUM`) com taxa de acerto próxima de `50,0%`, explicando a baixa assertividade estrutural de M1 e confirmando que filtros puramente baseados em OHLCV não cruzam o breakeven de `55,56%`.

---

## 5. Bloqueios Restantes

1. **8 documentos oficiais da XGlobal (`0/8`).**
2. **Mínimo de 30 recibos oficiais conciliados 1:1 com `broker_operation_id` (`0/30`).**
3. **Ausência de microestrutura real no histórico** (bid/ask, spread, ticks sub-segundo, profundidade/liquidez, latência e referência convencional vs OTC).
4. **Validação real de persistência Neon em banco de staging exclusivo** (`psycopg[binary]` pendente de autorização humana).
5. **Validação prospectiva independente** out-of-sample em dados novos mantendo o holdout congelado.
6. **Ausência de vantagem econômica comprovada** (`0/21` hipóteses com `EV_LCB_95 > 0` acima de `55,56%`).

**Decisão operacional final:** **`AGUARDAR`**.
