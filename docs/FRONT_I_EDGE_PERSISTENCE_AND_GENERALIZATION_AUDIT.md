# TITAN VISION AI — FRENTE I: AUDITORIA DE PERSISTÊNCIA ESTATÍSTICA, GENERALIZAÇÃO ENTRE ATIVOS, REGIMES CAUSAIS E VANTAGEM LÍQUIDA

- **Repositório exclusivo:** `davicruel2003-dev/Titan`
- **Branch isolada:** `dev/front-i-edge-persistence-regime-generalization-2026-12-26`
- **Branch/PR de origem:** PR #79 (`dev/front-h-market-microstructure-orderflow-predictive-edge-2026-12-26`, commit `91f257f7b62751084f0b3356c049e85d722eb7d8`)
- **Artefato reproduzível (fora do Git):** `/workspace/gb108-front-i-audit/results.json` (1.766.546 bytes)
- **Decisão operacional final:** **`AGUARDAR`**

---

## 1. Governança, Travas de Segurança e Integridade dos 5 SHA-256

Todas as travas obrigatórias foram preservadas e verificadas por código e testes:

| Constante / Trava | Valor Verificado |
|---|---|
| `FRONT_I_MODE` | `OFFLINE_EDGE_PERSISTENCE_AND_GENERALIZATION_ONLY` |
| `XGLOBAL_DEPENDENCY_ENABLED` | `False` |
| `PAID_MANDATORY_DEPENDENCY` | `False` |
| `REAL_ORDERS` | `0` |
| `LIVE_EXECUTION` | `DISABLED` |
| `LIVE_COLLECTION_ENABLED` | `False` |
| `LIVE_BROKER_CONNECTION_ENABLED` | `False` |
| `HOLDOUT` | `FROZEN_AND_UNTOUCHED` |
| `SYNTHETIC_DATA` | `PROHIBITED` |
| `MARTINGALE` | `1.0x_HARD_BLOCKED` |
| `OPERATIONAL_DECISION` | `AGUARDAR` |

**Os 5 arquivos protegidos (SHA-256 idênticos antes e depois):**
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

---

## 2. Auditoria de Reprodutibilidade das Frentes B–H

Todos os artefatos salvos das Frentes B–H (`gb101` a `gb107`) foram auditados sem copiar números como novos experimentos:
- **Reprodução independente do H5 da Frente H (`CRYPTO_FUTURES:BTCUSDT:PERIOD_A_2024_01`, M1, `n_oos = 3.442`):**
  - WR reproduzido: **`53,3701%`** (`abs_diff = 0,0`)
  - AUC reproduzido: **`0,539369`** (`abs_diff = 0,0`)
  - `EV_LCB_95 = -0,0697`, retorno bruto `+0,14 bps`, retorno líquido `-9,89 bps` (`exact_reproduction = True`).
- **Divergências contratuais documentadas:**
  - Frentes B/C avaliaram observações históricas XGlobal OTC (liquidação binária 80%); Frentes G/H/I avaliam mercados convencionais públicos (`CRYPTO_SPOT` e `CRYPTO_FUTURES`, com taxa taker + spread) e **nunca** apresentam resultados cripto como comprovação de OTC.
  - A Frente H avaliou `H5` em apenas 1 ativo (`BTCUSDT`) e 1 janela de 3 dias (`2024-01-01..03`). A Frente I expande para **3 ativos (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`)** e **2 períodos cronológicos independentes com `bookTicker` real (`2024-01` e `2024-03`)**, além do período `2026-12` (`bookTicker = DATA_BLOCKED`).

---

## 3. Inventário de Dados Reais, Proveniência e Qualidade

Fonte pública, gratuita e read-only: **Binance Public Data Vision**. Períodos cronológicos estritamente separados (`period_separation_check.valid = True`), jamais costurados artificialmente.

| Dataset (`MERCADO:ATIVO:PERIODO`) | Datas | Barras M1 | `aggTrades` Reais | `bookTicker` Reais | Lacunas / Dup / OOO | Status `bookTicker` |
|---|---|---:|---:|---:|---|---|
| `CRYPTO_FUTURES:BTCUSDT:PERIOD_A_2024_01` | `2024-01-01..03` | 4.320 | 4.734.021 | 45.996.821 | 0 / 0 / 0 | `AVAILABLE` |
| `CRYPTO_FUTURES:ETHUSDT:PERIOD_A_2024_01` | `2024-01-01..03` | 4.320 | 3.234.472 | 29.889.599 | 0 / 0 / 0 | `AVAILABLE` |
| `CRYPTO_FUTURES:SOLUSDT:PERIOD_A_2024_01` | `2024-01-01..03` | 4.320 | 5.900.128 | 33.743.896 | 0 / 0 / 0 | `AVAILABLE` |
| `CRYPTO_FUTURES:BTCUSDT:PERIOD_B_2024_03` | `2024-03-01..02` | 2.880 | 2.260.349 | 67.109.868 | 0 / 0 / 0 | `AVAILABLE` |
| `CRYPTO_FUTURES:ETHUSDT:PERIOD_B_2024_03` | `2024-03-01..02` | 2.880 | 1.949.343 | 68.083.898 | 0 / 0 / 0 | `AVAILABLE` |
| `CRYPTO_FUTURES:SOLUSDT:PERIOD_B_2024_03` | `2024-03-01..02` | 2.880 | 2.647.452 | 31.099.518 | 0 / 0 / 0 | `AVAILABLE` |
| `CRYPTO_SPOT:BTCUSDT:PERIOD_C_2026_12` | `2026-12-16..20` | 7.200 | 6.755.308 | 0 | 0 / 0 / 0 | `DATA_BLOCKED` |
| `CRYPTO_SPOT:ETHUSDT:PERIOD_C_2026_12` | `2026-12-16..20` | 7.200 | 3.895.016 | 0 | 0 / 0 / 0 | `DATA_BLOCKED` |
| `CRYPTO_SPOT:SOLUSDT:PERIOD_C_2026_12` | `2026-12-16..20` | 7.200 | 601.420 | 0 | 0 / 0 / 0 | `DATA_BLOCKED` |
| `CRYPTO_FUTURES:BTCUSDT:PERIOD_C_2026_12` | `2026-12-16..20` | 7.200 | 12.021.149 | 0 | 0 / 0 / 0 | `DATA_BLOCKED` |
| `CRYPTO_FUTURES:ETHUSDT:PERIOD_C_2026_12` | `2026-12-16..20` | 7.200 | 7.986.184 | 0 | 0 / 0 / 0 | `DATA_BLOCKED` |
| **TOTAL REAL PROCESSADO** | **11 datasets** | **57.600** | **51.984.842** | **275.923.600** | **0 / 0 / 0** | **327.908.442 eventos** |

*Nota de limitações:* Binance descontinuou o arquivo histórico gratuito de `bookTicker` a partir de abril/2024 (`2024-04-01` retorna HTTP 404); Coinbase e Kraken oferecem apenas snapshots L2 ao vivo sem arquivo histórico L2 multi-dia gratuito; Dukascopy (`FX_SPOT`) segue com timeout no ambiente isolado. Nenhum dado ausente foi fabricado.

---

## 4. Persistência do `H5_LIQUIDITY_IMBALANCE` entre Períodos, Ativos e Timeframes

### 4.1 M1 — Comparação OHLCV vs H5, Estabilidade Paramétrica e Custos

| Ativo / Período (`CRYPTO_FUTURES`, M1) | OHLCV WR (AUC) | H5 WR (AUC) | `ΔWR` vs OHLCV | `EV_LCB_95` | Spread Obs. | Bruto (bps) | Líquido (bps) | Sweep WR Range (9 configs) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `BTCUSDT` — Period A (`2024-01`) | 49,94% (0,5005) | **53,37% (0,5394)** | +3,43 pp | `-0,0697` | 0,0254 bps | +0,14 bps | **-9,89 bps** | 0,70 pp |
| `BTCUSDT` — Period B (`2024-03`) | 50,35% (0,4955) | **53,84% (0,5524)** | +3,49 pp | `-0,0616` | 0,0166 bps | +0,48 bps | **-9,53 bps** | 1,22 pp |
| `ETHUSDT` — Period A (`2024-01`) | 50,61% (0,5113) | **52,88% (0,5341)** | +2,27 pp | `-0,0775` | 0,0515 bps | +0,19 bps | **-9,86 bps** | 1,54 pp |
| `ETHUSDT` — Period B (`2024-03`) | 52,88% (0,5363) | **52,93% (0,5408)** | +0,04 pp | `-0,0811` | 0,0293 bps | +0,12 bps | **-9,91 bps** | 0,66 pp |
| `SOLUSDT` — Period A (`2024-01`) | 51,28% (0,5209) | 50,46% (0,5026) | -0,81 pp | `-0,1188` | 0,3110 bps | -0,19 bps | **-10,50 bps** | 1,42 pp |
| `SOLUSDT` — Period B (`2024-03`) | 49,89% (0,4897) | 50,02% (0,4977) | +0,13 pp | `-0,1302` | 0,0835 bps | +0,10 bps | **-9,99 bps** | 0,91 pp |

### 4.2 Decaimento em M5 e M15 (Persistência por Timeframe)
- **M5:** `BTCUSDT` cai para `47,98%` (Period A, AUC `0,5175`) e `49,86%` (Period B, AUC `0,5070`); `ETHUSDT` vai de `52,60%` para `50,72%` (`ΔAUC = -0,0676`); `SOLUSDT` fica em `48,26%` e `47,83%`. Todos com `EV_LCB_95 <= -0,1158` e retorno líquido entre `-9,04` e `-12,43 bps`.
- **M15:** Period A entre `46,82%` e `50,29%` (`EV_LCB_95 <= -0,1780`, líquido `-13,07` a `-16,88 bps`); Period B (2 dias = 192 barras M15) classificado como `INSUFFICIENT_EVIDENCE` após purga/embargo.

### 4.3 Diagnóstico Científico do H5
1. **Persistência temporal real em BTC e ETH (M1):** o desequilíbrio de topo de livro (`H5`) mantém WR ~53,4–53,8% (AUC 0,539–0,552) em `BTCUSDT` e ~52,9% (AUC 0,534–0,541) em `ETHUSDT` em dois meses completamente independentes, com baixa sensibilidade a parâmetros (`0,66–1,54 pp` em 9 combinações de janela e regularização).
2. **Não generaliza para `SOLUSDT`:** em ambos os períodos, `SOLUSDT` ficou em ~50,0–50,5% (ruído).
3. **Sem viabilidade econômica após custos:** o ganho bruto médio (`+0,12` a `+0,48 bps`) é **20x a 80x menor** que o custo taker VIP0 documentado + spread observado (`10,02` a `10,05 bps` ida-e-volta), gerando retorno líquido entre `-9,53` e `-9,91 bps`. Mesmo em cenários **simulados** (`COST_SIMULATION_NOT_OBSERVED`) de taxa VIP reduzida (`2 bps` ida-e-volta), o retorno líquido permanece negativo.

---

## 5. Motor Causal de Regimes, Interações (INT1–INT8) e Ablation

- **Motor causal de 10 regimes (`CausalMarketRegimeClassifier`):** 100% causal (`max_abs_diff = 0,0`, `label_mismatches = 0` em todos os 11 datasets). Estabilidade a perturbação de limites (`±15%`): `80,6%–84,2%` de concordância em `BTCUSDT`; concordância de estado adverso vs `CausalLossRegimeDetector` (Frente B, OHLCV-only): `24,0%–25,5%` (confirmando que microestrutura captura dimensões distintas do OHLCV puro).
- **Desempenho por regime (`BTCUSDT` M1):** em Period A, nenhum regime atingiu `EV_LCB_95 > 0` (`-0,0523` a `-0,1363`, líquido `-9,50` a `-10,40 bps`). Em Period B, `BUY_PRESSURE` atingiu WR `59,64%` (`n = 166`), porém ainda com **`EV_LCB_95 = -0,0030 < 0`** e retorno líquido **`-8,70 bps`**.
- **Interações (INT1–INT8) e Ablation (`BTCUSDT` M1):**
  - Period A: `INT7_MICROSTRUCTURE_PLUS_MOVE_QUALITY` (WR `53,66%`, AUC `0,5413`, `EV_LCB_95 = -0,0603`, líquido `-9,90 bps`) e `INT8_MULTI_TIMEFRAME` (WR `53,57%`, AUC `0,5404`).
  - Period B: `INT3_LIQUIDITY_PLUS_VOLUME_DELTA` (WR `54,23%`, AUC `0,5516`, `EV_LCB_95 = -0,0600`, líquido `-9,56 bps`) e `INT8_MULTI_TIMEFRAME` (WR `54,14%`, AUC `0,5477`).
  - **Ablation (Simples vs Complexo):** o modelo simples `H5_ONLY` (4 features) superou o modelo complexo `COMPLEX_ALL` (35 features) em **4 de 4** avaliações de `BTCUSDT` e `ETHUSDT` (`BTCUSDT` Period A: AUC `0,5394` vs `0,5243`; Period B: AUC `0,5524` vs `0,5453`). **Nenhum** dos 8 modelos combinados atingiu `EV_LCB_95 > 0` ou retorno líquido positivo.

---

## 6. Gate Seletivo de Abstenção e Análise de Falsos Bloqueios

Em `BTCUSDT` M1 (`H5`), varrendo limiares de confiança de `0,50` a `0,60`:
- **Period A (`2024-01`, `n = 3.442`):** em `thr = 0,5556` (cobertura `36,8%`, abstenção `63,2%`), WR sobe para `55,42%` (`EV_LCB_95 = -0,0424`, líquido `-9,50 bps`, `loss_avoid_rate = 64,9%` vs `false_block_rate = 61,8%`); em `thr = 0,60` (cobertura `7,8%`), WR **cai** para `53,36%` (`EV_LCB_95 = -0,1269`).
- **Period B (`2024-03`, `n = 2.294`):** em `thr = 0,60` (cobertura `17,5%`, `n = 401`), WR sobe para `59,35%`, porém ainda com **`EV_LCB_95 = -0,0037 < 0`** e líquido **`-8,99 bps`** (`loss_avoid_rate = 84,6%` vs `false_block_rate = 80,7%`).
- Quando `coverage = 0,0%`, o módulo emite obrigatoriamente `100%_AGUARDAR_NOT_AN_ASSERTIVENESS_IMPROVEMENT`.

---

## 7. Validação Incremental do Motor de LOSS (10 Fatores Causais)

Todos os 10 fatores (`L01` a `L10`) foram avaliados com separação explícita entre `OBSERVED_CAUSE`, `HYPOTHESIS` e `INFERENCE`, medindo `loss_recall - false_block_risk` entre Period A e Period B (média nos 3 ativos com `bookTicker`):
- Maiores ganhos líquidos médios: `L01_LATE_ENTRY` (`+0,28 pp` Period A / `+1,18 pp` Period B) e `L09_UNFAVORABLE_SPREAD` (`+0,44 pp` / `+1,17 pp`).
- Fatores com sinal negativo em ambos os períodos: `L02_CONTEXT_DIRECTION_DIVERGENCE` (`-1,69 pp` / `-2,32 pp`) e `L08_AGGRESSIVE_FLOW_DETERIORATION` (`-0,94 pp` / `-2,77 pp`).
- **Conclusão:** `any_persistent_loss_filter = False` (nenhum fator alcançou `>= +5,0 pp` persistente sem bloquear WINs em proporção equivalente).

---

## 8. Alvos Contínuos e Período C (`2026-12`)

- **Alvos contínuos (`BTCUSDT` M1):**
  - Period A: retorno 1-barra `R² = -0,0002`, `IC = +0,0217`, bruto `+0,07 bps`, líquido `-9,96 bps`; MFE/MAE (H=5) = `12,03 / 12,76 bps` (`0,94x`); Triple Barrier `AUC = 0,4967`, líquido `-9,71 bps`.
  - Period B: retorno 1-barra `R² = +0,0050`, `IC = +0,0932`, bruto `+0,47 bps`, líquido `-9,54 bps`; MFE/MAE (H=5) = `10,08 / 9,73 bps` (`1,04x`); Triple Barrier `AUC = 0,5126`, líquido `-9,49 bps`.
- **Período C (`2026-12-16..20`, 5 datasets Spot + Futures):** `H5 = DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK`, custos `INCONCLUSIVE_UNKNOWN_COSTS` (sem spread observado), OHLCV e H4 com `EV_LCB_95` entre `-0,0624` e `-0,1188` e piso líquido entre `-9,85` e `-20,19 bps`.

---

## 9. Correção Global de Múltiplas Hipóteses, Anti-Leakage e Decisão Final

- **Total de hipóteses testadas globalmente:** **`453`** (11 datasets × 3 timeframes × H1–H8 + INT1–INT8).
- **Sobreviventes BH/FDR (`q = 0,05`):** **`0 / 453`**
- **Sobreviventes Bonferroni (`α = 0,05`, limiar `0,000110`):** **`0 / 453`**
- **Classificação final (Seção 14):** **`0` promovidas**, **`453` rejeitadas** (`192 NEGATIVE_EDGE`, `171 INSUFFICIENT_EVIDENCE`, `90 NOT_PROMOTED`).
- **Anti-leakage por perturbação futura:** **`11 / 11` aprovados** (`max_abs_diff = 0,0`, `label_mismatches = 0`).
- **Decisão técnica e operacional final:** preservar a baseline congelada e manter **`DECISION = AGUARDAR`**.
