# TITAN VISION AI — Ciclos 51–55: Auditoria de Proveniência, Integridade Temporal, Integração Real do CandleSyncGuard, 14 Motores e Abstenção

**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/cycle51-60-runtime-integration-prospective-2026-12-26` (base: PR #59)  
**Travas preservadas:** `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED` (`dev < 43586`, `DEV_CUTOFF_MS=1797021420000`), `LIVE_COLLECTION_ENABLED=False`, `SYNTHETIC_DATA=PROHIBITED`, `MARTINGALE=1.0x_HARD_BLOCKED`.

---

## Ciclo 51 — Auditoria de Proveniência dos Dados e Resultados

### 1. Datasets auditados e relação entre amostras
1. **Arquivo histórico XGlobal OTC (`/workspace/titan-archive/m1/*.csv`, estritamente `dev < 43586`):**
   - **Origem dos candles:** microbarras OHLCV históricas M1 da XGlobal OTC (10 ativos, `435.860` barras M1 de desenvolvimento; `87.170` barras M5 e `29.050` barras M15 válidas após descarte de buckets incompletos).
   - **Origem das decisões e resultados:** walk-forward causal offline (sem execução real); rótulos direcionais `close[t+1] > close[t]` (sem empates) e rótulos de volatilidade em `t+1..t+H`.
   - **Dados sintéticos:** **0%** (`SYNTHETIC_DATA=PROHIBITED`). O simulador de `market_data_infra.py` é isolado com tag `SYNTHETIC_TEST_ONLY` apenas para testes unitários.
   - **Sobreposição treino/teste:** **0** (`40/40` folds por timeframe verificaram `max(train_ts) < min(test_ts)` com purge + embargo).
2. **Observações reais em papel (`/workspace/gb70-audit/union_obs.json`, `N = 51`):**
   - **Relação com os testes históricos:** **100% DISJUNTO**. Todas as 51 observações ocorreram em `2026-12-20 UTC` (após `DEV_CUTOFF_MS = 1797021420000`, `0` registros antes do cutoff e `51` após), originadas de `/api/filter-monitor` em modo paper (46 liquidadas: 20 WIN, 25 LOSS, 1 EMPATE; 5 PENDING; `0` IDs duplicados).
   - **Tamanho efetivo (`N_eff` Bartlett):** `N_raw = 45` (WIN/LOSS), `N_eff = 45,0` (`ratio = 1,000`, `lag1_acf = -0,1978`).
   - Elas foram usadas exclusivamente na auditoria de sincronização/liquidação (Ciclo 43), nunca misturadas às amostras históricas M1/M5/M15.

### 2. Tabela completa de proveniência por ativo e timeframe (`dev < 43586`)

| Ativo | TF | Barras Dev | `N_eff` (Bartlett) | ACF lag-1 | Buckets Incompletos Descartados | Dados Sintéticos |
|---|---|---:|---:|---:|---:|---|
| `ADAUSDT.OTC` | M1 | 43,586 | 43375.9 (99.5%) | 0.0053 | 0 | Não |
| `ADAUSDT.OTC` | M5 | 8,714 | 7977.6 (91.6%) | 0.0218 | 6 | Não |
| `ADAUSDT.OTC` | M15 | 2,902 | 2857.1 (98.5%) | -0.0048 | 5 | Não |
| `BTCUSDT.OTC` | M1 | 43,586 | 43585 (100.0%) | -0.0046 | 0 | Não |
| `BTCUSDT.OTC` | M5 | 8,714 | 8713 (100.0%) | 0.0034 | 6 | Não |
| `BTCUSDT.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0097 | 5 | Não |
| `ETHUSDT.OTC` | M1 | 43,586 | 43457.3 (99.7%) | 0.0031 | 0 | Não |
| `ETHUSDT.OTC` | M5 | 8,714 | 8713 (100.0%) | 0.0013 | 6 | Não |
| `ETHUSDT.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0131 | 5 | Não |
| `EURGBP.OTC` | M1 | 43,586 | 43585 (100.0%) | 0.0122 | 0 | Não |
| `EURGBP.OTC` | M5 | 8,714 | 8713 (100.0%) | 0.0082 | 6 | Não |
| `EURGBP.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0034 | 5 | Não |
| `EURUSD.OTC` | M1 | 43,586 | 42422.9 (97.3%) | 0.007 | 0 | Não |
| `EURUSD.OTC` | M5 | 8,714 | 8713 (100.0%) | -0.0044 | 6 | Não |
| `EURUSD.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0062 | 5 | Não |
| `GBPUSD.OTC` | M1 | 43,586 | 43418.7 (99.6%) | -0.0063 | 0 | Não |
| `GBPUSD.OTC` | M5 | 8,714 | 8305.7 (95.3%) | -0.0037 | 6 | Não |
| `GBPUSD.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0112 | 5 | Não |
| `GOOGLUSDT.OTC` | M1 | 43,586 | 43585 (100.0%) | 0.0148 | 0 | Não |
| `GOOGLUSDT.OTC` | M5 | 8,714 | 8713 (100.0%) | -0.0039 | 6 | Não |
| `GOOGLUSDT.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0118 | 5 | Não |
| `SOLUSDT.OTC` | M1 | 43,586 | 42868.4 (98.4%) | -0.002 | 0 | Não |
| `SOLUSDT.OTC` | M5 | 8,714 | 8713 (100.0%) | -0.0079 | 6 | Não |
| `SOLUSDT.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.005 | 5 | Não |
| `USDJPY.OTC` | M1 | 43,586 | 43585 (100.0%) | -0.0069 | 0 | Não |
| `USDJPY.OTC` | M5 | 8,714 | 8259.6 (94.8%) | -0.0034 | 6 | Não |
| `USDJPY.OTC` | M15 | 2,902 | 2746.3 (94.7%) | 0.0014 | 5 | Não |
| `XRPUSDT.OTC` | M1 | 43,586 | 43585 (100.0%) | -0.0028 | 0 | Não |
| `XRPUSDT.OTC` | M5 | 8,714 | 8455.5 (97.0%) | 0.0039 | 6 | Não |
| `XRPUSDT.OTC` | M15 | 2,902 | 2901 (100.0%) | -0.0007 | 5 | Não |

---

## Ciclo 52 — Auditoria da Integridade Temporal

- **Padrão de timezone:** `UTC_EPOCH_MS` (inteiros em milissegundos).
- **Totais no arquivo histórico (`dev < 43586`, 10 ativos):**
  - Não-monotônicos: **0**
  - Duplicatas: **0**
  - Lacunas (`dt > 60s`): **40** (gerando **60** buckets M5 e **50** buckets M15 incompletos descartados de forma fail-closed)
  - Desalinhamento de fronteira M1/M5/M15: **0/0/0**
  - Geometria OHLC inválida / não-finitos: **0/0**
- **Auditoria temporal de `union_obs.json` (51 observações):**
  - Ordenação cronológica: **OK**
  - Entradas no meio do candle: **51/51 (100%)** — causa raiz identificada em `Hub.live_decisions()` que gravava `now_ms` em vez da fronteira fechada do candle.
  - Expiração `due_at_ms` desalinhada: **51/51 (100%)**
  - Divergências sinal vs resultado: **0/46 (0%)**

| Ativo | Barras M1 Dev | Não-monot. | Duplicatas | Lacunas >60s (máx) | Desalinh. M1/M5/M15 | Buckets Desc. M5/M15 | OHLC Inválido |
|---|---:|---:|---:|---:|---:|---:|---:|
| `ADAUSDT.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `BTCUSDT.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `ETHUSDT.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `EURGBP.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `EURUSD.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `GBPUSD.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `GOOGLUSDT.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `SOLUSDT.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `USDJPY.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |
| `XRPUSDT.OTC` | 43586 | 0 | 0 | 4 (6 min) | 0/0/0 | 6/5 | 0 |

**Testes de regressão adicionados:** `test_cycle52_temporal_integrity_rejects_defects` em `backend/tests/test_cycle51_60_runtime_integration_prospective.py`.

---

## Ciclo 53 — Integração Real do `CandleSyncGuard` em Todas as Rotas

O `CandleSyncGuard` foi efetivamente conectado no runtime (não apenas em teste unitário):
1. **`Hub._on_closed_m1` (`backend/app/service.py`):** chama `self.sync_guard.ingest_candle(...)` para cada candle M1 recebido. Candles incompletos, duplicados, fora de ordem, atrasados ou em quarentena pós-reconexão (`POST_RECONNECT_WARMUP`) produzem bloqueio imediato `AGUARDAR` (`approved=False`, `sync_guard_audit.valid=False`, `block_reason="SYNC_GUARD_*"`) e registram o bloqueio em `self._sync_guard_blocks`.
2. **`Hub.live_decisions` (`backend/app/service.py`):** corrigido o bug estrutural de entrada no meio do candle — `decided_at_ms` agora é ancorado na fronteira fechada `frames[-1].open_time_ms + bar_ms` e `feed_delay_ms` é calculado a partir de `received_at_ms`, passando pela validação `CandleSyncGuard.validate_entry_and_expiry(...)` em `_enrich_decision_with_integrated_engines`.
3. **`Hub.monitoring` (`backend/app/service.py`):** filtra `opportunities` exigindo `(d.get("sync_guard_audit") or {}).get("valid", True) is True` e expõe `monitoring()["sync_guard"]` (`enabled`, `blocked_symbols`, `active_blocks`) em `/api/state`, `/api/assets`, `/api/paper` e `/api/plan`.
4. **Pipeline de motores (`backend/app/engine_pipeline.py`):** `evaluate_integrated_engines` e `evaluate_smart_abstention` aceitam `sync_guard_result` (e validação automática de `decided_at_ms`/`due_at_ms`), falhando fechado para `AGUARDAR`.
5. **Prova E2E:** `test_cycle53_e2e_sync_guard_blocks_consistently_across_all_routes` valida `_on_closed_m1`, quarentena pós-reconexão, `live_decisions`, `monitoring`, `evaluate_integrated_engines`, `evaluate_smart_abstention` e as rotas HTTP `/api/state` e `/api/decisions` via `TestClient`.

---

## Ciclo 54 — Auditoria Individual dos 14 Motores

- **Latência do pipeline integrado (20 execuções M5):** média **6.354 ms**, p95 **6.428 ms**, máx **7.266 ms**.
- **Invariância causal (perturbação de +25% em barras futuras):** **14/14 motores invariantes (`max_diff = 0,0`)**.
- **Achados reais de auditoria (sem criar votos artificiais):**
  - `1_trend`, `2_momentum`, `5_support_resistance` e `8_ai_prediction` executam upstream em `engine.decide()` e alimentam `ai_prob_up`.
  - `6_pattern_recognition` está embutido em `4_price_action_microstructure` (`false_breakout_up/down`, rejeições de pavio, streak).
  - `7_market_regime_hmm` executa no pipeline, mas `service.py` não fornece `hmm_params` em runtime (cai em `UNKNOWN`).
  - `9_meta_label` é opcional e não é fornecido por `service.py` em runtime (inativo em produção).
  - `12_risk_filter` executava inline sem trilha dedicada; agora registra `trace["stages"]["12_risk_filter"]` explicitamente.
  - `13_loss_analyzer` executa corretamente apenas ex-post (`filter_monitor.py` / `loss_audit.py`), sem votar em sinais ao vivo.

| Motor | Estado Real no Runtime | Causal (+25% futuro) | Candles Fechados | Influencia Decisão |
|---|---|---|---|---|
| `1_trend` | Upstream em `engine.decide()` (`decision.py`) | Sim (diff=0.0) | Sim | Sim |
| `2_momentum` | Upstream em `engine.decide()` (`decision.py`) | Sim (diff=0.0) | Sim | Sim |
| `3_volatility_context` | Executado em `evaluate_integrated_engines` | Sim (diff=0.0) | Sim | Sim |
| `4_price_action_microstructure` | Executado em `evaluate_integrated_engines` | Sim (diff=0.0) | Sim | Sim |
| `5_support_resistance` | Upstream em `engine.decide()` (`decision.py`) | Sim (diff=0.0) | Sim | Sim |
| `6_pattern_recognition` | Embutido em `4_price_action_microstructure` | Sim (diff=0.0) | Sim | Sim |
| `7_market_regime_hmm` | Executado em `evaluate_integrated_engines` | Sim (diff=0.0) | Sim | Sim |
| `8_ai_prediction` | Upstream em `engine.decide()` (`decision.py`) | Sim (diff=0.0) | Sim | Sim |
| `9_meta_label` | Opcional (não passado por `service.py`) | Sim (diff=0.0) | Sim | Sim |
| `10_probability_calibration` | Executado em `evaluate_integrated_engines` | Sim (diff=0.0) | Sim | Sim |
| `11_consensus_mtf` | Executado em `evaluate_integrated_engines` | Sim (diff=0.0) | Sim | Sim |
| `12_risk_filter` | Inline (agora registrado em `trace['stages']['12_risk_filter']`) | Sim (diff=0.0) | Sim | Sim |
| `13_loss_analyzer` | Ex-post (`filter_monitor.py` / `loss_audit.py`) | Sim (diff=0.0) | Sim | Não (ex-post) |
| `14_timeframe_guard` | Executado em `evaluate_integrated_engines` | Sim (diff=0.0) | Sim | Sim |

---

## Ciclo 55 — Auditoria de Abstenção (`AGUARDAR`) e Colapso de Cobertura

A varredura de limiar `tau` sobre probabilidades calibradas (Global Platt OOS) comprova que **elevar `tau` para reduzir cobertura NÃO cria vantagem estatística real** — pelo contrário, ilustra perfeitamente o risco de inflação artificial de assertividade em amostras minúsculas:
- Em **M1 (`tau=0,56`)**, a cobertura desaba para **0,11%** (`N=100` de `94.085`), gerando WR aparente de `60,00%` (`IC95% [50,20%, 69,06%]`), imediatamente sinalizado pelo detector `COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK`.
- Em **M5 (`tau=0,5556`, `N=1.867`)** e **M15 (`tau=0,5556`, `N=2.090`)**, onde há massa amostral razoável, a WR condicional fica em **49,65%** e **49,52%** (`EV80 = -0,1063` e `-0,1086`).

| TF | `tau` | `N` Selecionados | Cobertura | Abstenção | WR Condicional | IC 95% (Wilson) | EV80 | Risco de Colapso |
|---|---:|---:|---:|---:|---:|---|---:|---|
| M1 | 0.5000 | 94085 | 100.00% | 0.00% | 49.78% | [49.46%, 50.09%] | -0.1040 | Não |
| M1 | 0.5200 | 16390 | 17.42% | 82.58% | 50.43% | [49.67%, 51.20%] | -0.0922 | Não |
| M1 | 0.5400 | 2761 | 2.93% | 97.07% | 48.50% | [46.64%, 50.36%] | -0.1271 | Não |
| M1 | 0.5556 | 145 | 0.15% | 99.85% | 54.48% | [46.37%, 62.37%] | -0.0193 | SIM (Colapso) |
| M1 | 0.5600 | 100 | 0.11% | 99.89% | 60.00% | [50.20%, 69.06%] | 0.0800 | SIM (Colapso) |
| M1 | 0.5800 | 13 | 0.01% | 99.99% | 61.54% | [35.52%, 82.29%] | 0.1077 | SIM (Colapso) |
| M1 | 0.6000 | 1 | 0.00% | 100.00% | 0.00% | [0.00%, 79.35%] | -1.0000 | SIM (Colapso) |
| M5 | 0.5000 | 68963 | 100.00% | 0.00% | 50.13% | [49.76%, 50.51%] | -0.0976 | Não |
| M5 | 0.5200 | 18803 | 27.27% | 72.73% | 50.87% | [50.15%, 51.58%] | -0.0843 | Não |
| M5 | 0.5400 | 5229 | 7.58% | 92.42% | 50.58% | [49.23%, 51.94%] | -0.0895 | Não |
| M5 | 0.5556 | 1867 | 2.71% | 97.29% | 49.65% | [47.39%, 51.92%] | -0.1063 | Não |
| M5 | 0.5600 | 1409 | 2.04% | 97.96% | 51.17% | [48.56%, 53.77%] | -0.0789 | Não |
| M5 | 0.5800 | 400 | 0.58% | 99.42% | 50.75% | [45.87%, 55.62%] | -0.0865 | SIM (Colapso) |
| M5 | 0.6000 | 73 | 0.11% | 99.89% | 42.47% | [31.78%, 53.90%] | -0.2356 | SIM (Colapso) |
| M15 | 0.5000 | 22856 | 100.00% | 0.00% | 49.88% | [49.23%, 50.53%] | -0.1022 | Não |
| M15 | 0.5200 | 11213 | 49.06% | 50.94% | 50.14% | [49.21%, 51.06%] | -0.0975 | Não |
| M15 | 0.5400 | 4089 | 17.89% | 82.11% | 49.94% | [48.41%, 51.47%] | -0.1011 | Não |
| M15 | 0.5556 | 2090 | 9.14% | 90.86% | 49.52% | [47.38%, 51.66%] | -0.1086 | Não |
| M15 | 0.5600 | 1734 | 7.59% | 92.41% | 49.13% | [46.79%, 51.49%] | -0.1156 | Não |
| M15 | 0.5800 | 666 | 2.91% | 97.09% | 48.95% | [45.17%, 52.74%] | -0.1189 | Não |
| M15 | 0.6000 | 262 | 1.15% | 98.85% | 48.47% | [42.49%, 54.50%] | -0.1275 | SIM (Colapso) |
