# Ciclos 77–78 — Dependência Causal Entre Ativos, Assimetria de Latência e Microestrutura OHLCV

**Módulo implementado:** `backend/app/cross_asset_latency.py` (`CrossAssetCausalCoupler`, `LatencyAsymmetryAuditor`, `compute_causal_ohlcv_microstructure`).  
**Verificação anti-leakage (+25% perturbação futura):** `cross_asset_k1_max_diff = 0.0`, `microstructure_max_diff = 0.0`.

---

## 1. Cross-Asset Causal Coupling (`k >= 1` e `k >= 2` em M1; `k = 0` proibido)

Alinhamento estrito de timestamps entre os 10 ativos XGlobal OTC, com `ValueError` explícito para `lag_k < 1`. Comparação contra modelo individual e controle por permutação temporal circular (`temporal_permutation_baseline`).

| Timeframe | Variante | N | WR | EV80 | p-valor bruto vs BE80 |
|---|---|---:|---:|---:|---:|
| 1m | `individual` | 321269 | 49.99% | -0.1002 | 1 |
| 1m | `cross_k1` | 321269 | 50.05% | -0.0991 | 1 |
| 1m | `permuted_k1` | 321269 | 49.95% | -0.1009 | 1 |
| 1m | `cross_k2` | 321269 | 50.03% | -0.0994 | 1 |
| 5m | `individual` | 64855 | 49.89% | -0.1020 | 1 |
| 5m | `cross_k1` | 64855 | 49.68% | -0.1058 | 1 |
| 5m | `permuted_k1` | 64855 | 50.09% | -0.0984 | 1 |
| 15m | `individual` | 21648 | 49.49% | -0.1091 | 1 |
| 15m | `cross_k1` | 21648 | 49.56% | -0.1079 | 1 |
| 15m | `permuted_k1` | 21648 | 49.85% | -0.1027 | 1 |

**Conclusão Cross-Asset:** adicionar retornos defasados dos 9 pares peers (`k=1` ou `k=2`) produz variação entre `-0,21 pp` e `+0,07 pp`, indistinguível do controle permutado temporalmente (`permuted_k1`) e com `EV80 ~ -0,10`. Hipótese classificada como **`FAILED`** e abandonada para fins direcionais.

---

## 2. Auditoria de Assimetria de Latência

Separação formal de `event_time_ms`, `arrival_time_ms`, `processing_time_ms` e `decision_time_ms`.
- **Auditoria do schema CSV histórico (`/workspace/titan-archive/m1/*.csv`):** colunas = `["t", "o", "h", "l", "c", "v"]`. **`arrival_time_available = False`** (`ARRIVAL_TIME_NOT_PRESENT_IN_HISTORICAL_OHLCV_CSV_DO_NOT_FABRICATE`). Nenhum timestamp de chegada foi fabricado.
- **Auditoria das observações reais (`union_obs.json`, 51 registros):** `arrival_time_present_count = 0`. Os atrasos observáveis entre decisão e fechamento do candle (`mediana = -236.891 ms`) decorrem do bug pré-Ciclo 53; nos 45 registros WIN/LOSS, a correlação entre offset de entrada e acerto foi `r = +0,1040` (`p_perm = 0,5300`, não significativo). Hipótese de latência direcional classificada como **`FAILED`** (limitada pela ausência de `arrival_time` histórico real).

---

## 3. Microestrutura Causal OHLCV

Features causais normalizadas implementadas: `wick_asymmetry`, `clv`, `body_to_range`, `upper_wick_ratio`, `lower_wick_ratio`, `norm_range`, `local_range_ratio`.
- **Limitação explícita:** `order_book_reconstructible = False` — candles OHLCV **não permitem reconstruir livro de ofertas (order book), bid/ask ou fluxo real de ordens**.
- **Contribuição OOS (ablation `no_microstructure` vs `full_pipeline`):** M1 `+0,07 pp`, M5 `-0,33 pp`, M15 `+0,02 pp`, sem superar breakeven em nenhum timeframe (`EV80 ~ -0,10`).
