# Ciclo 80 — Certificação Independente, Matriz de Hipóteses e Decisão Final

**Repositório:** `davicruel2003-dev/Titan`  
**Aplicação oficial:** `https://titan-vision-ai.onrender.com`  
**Decisão Final:** **`AGUARDAR`**

---

## 1. Travas de Segurança e Integridade (100% Preservadas)
- `REAL_ORDERS=0` | `LIVE_EXECUTION=DISABLED` | `HOLDOUT=FROZEN_AND_UNTOUCHED` (`dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`)
- `LIVE_COLLECTION_ENABLED=False` | `SYNTHETIC_DATA=PROHIBITED` | `MARTINGALE=1.0x_HARD_BLOCKED`
- **Anti-leakage (+25% perturbação futura):** `microstructure = 0.0`, `bocpd = 0.0`, `hmm = 0.0`, `cross_asset_k1 = 0.0`.
- **Arquivos protegidos (SHA-256 inalterado):**
  - `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
  - `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
  - `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
  - `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`

---

## 2. Testes de Múltiplas Comparações, White's Reality Check e Hansen's SPA

- **Benjamini-Hochberg (36 modelos/ablações × 3 TFs):** **`0/36` sobreviventes** (`min_q_bh = 1,0`, `min_p_raw = 1,0` contra breakeven `55,56%`).
- **Bonferroni (`alpha = 0,05`):** **`0/36` sobreviventes**.
- **Moving Block Bootstrap (bloco=30, B=400), White's Reality Check & Hansen's SPA (`H0: max_m E[EV_m] <= 0`):**

| Timeframe | Melhor EV80 (entre 12 modelos) | IC 95% Bloco do Melhor EV80 | White's RC p-valor | Hansen's SPA p-valor |
|---|---:|---|---:|---:|
| 1m | -0.0975 | [-0.1008, -0.0941] | 1 | 0.743142 |
| 5m | -0.0962 | [-0.1033, -0.0902] | 1 | 0.760599 |
| 15m | -0.0938 | [-0.1058, -0.0815] | 1 | 0.708229 |

---

## 3. Desempenho por Ativo, Horário UTC e Sensibilidade a Payout/Custos (`full_pipeline`)

### Por Ativo (10 Pares XGlobal OTC)
| Ativo | M1 WR (EV80) | M5 WR (EV80) | M15 WR (EV80) |
|---|---|---|---|
| `ADAUSDT.OTC` | 50.62% (-0.0888) | 50.30% (-0.0945) | 50.37% (-0.0933) |
| `BTCUSDT.OTC` | 50.58% (-0.0896) | 50.87% (-0.0843) | 48.64% (-0.1244) |
| `ETHUSDT.OTC` | 49.86% (-0.1025) | 49.36% (-0.1116) | 52.07% (-0.0627) |
| `EURGBP.OTC` | 50.16% (-0.0971) | 50.24% (-0.0957) | 49.00% (-0.1179) |
| `EURUSD.OTC` | 50.05% (-0.0992) | 48.90% (-0.1198) | 47.50% (-0.1450) |
| `GBPUSD.OTC` | 50.02% (-0.0997) | 49.78% (-0.1040) | 51.95% (-0.0650) |
| `GOOGLUSDT.OTC` | 50.39% (-0.0930) | 49.20% (-0.1144) | 49.45% (-0.1100) |
| `SOLUSDT.OTC` | 49.91% (-0.1016) | 49.94% (-0.1011) | 49.01% (-0.1179) |
| `USDJPY.OTC` | 50.02% (-0.0997) | 50.15% (-0.0972) | 48.55% (-0.1261) |
| `XRPUSDT.OTC` | 49.60% (-0.1072) | 49.54% (-0.1083) | 51.89% (-0.0660) |

### Por Faixa Horária UTC
| Faixa UTC | M1 WR (EV80) | M5 WR (EV80) | M15 WR (EV80) |
|---|---|---|---|
| 00-05 | 49.93% (-0.1013) | 49.55% (-0.1082) | 50.71% (-0.0872) |
| 06-11 | 50.17% (-0.0969) | 49.23% (-0.1139) | 48.99% (-0.1181) |
| 12-17 | 50.24% (-0.0957) | 50.44% (-0.0920) | 50.22% (-0.0961) |
| 18-23 | 50.13% (-0.0976) | 50.09% (-0.0983) | 49.46% (-0.1098) |

### Sensibilidade a Payout e Custos (Breakeven = `(1 + custo) / (1 + payout)`)
Em todos os 36 cenários (`payout ∈ {75%, 80%, 85%, 90%}`, `custo ∈ {0%, 0,5%, 1,0%}`, breakeven entre `52,63%` e `57,71%`), **0/36 cenários** atingiram EV líquido positivo em M1 (`-0,1329` a `-0,0477`), M5 (`-0,1380` a `-0,0533`) ou M15 (`-0,1377` a `-0,0530`).

---

## 4. Convergência Histórica (Ciclos 36–80)

| Ciclo | M1 WR (EV80) | M5 WR (EV80) | M15 WR (EV80) | Veredito |
|---|---|---|---|---|
| Ciclos 36–50 | 50,06% (-0,0989) | 50,18% (-0,0968) | 50,19% (-0,0966) | `AGUARDAR` |
| Ciclos 51–60 | 49,78% (-0,1040) | 50,13% (-0,0976) | 49,88% (-0,1022) | `AGUARDAR` |
| Ciclos 61–70 | 50,20% (-0,0964) | 50,19% (-0,0965) | 50,31% (-0,0944) | `AGUARDAR` |
| **Ciclos 71–80** | **50,12% (-0,0979)** | **49,83% (-0,1031)** | **49,84% (-0,1028)** | **`AGUARDAR`** |

---

## 5. Classificação Obrigatória de Todas as Hipóteses

| Hipótese | Status | Justificativa Objetiva |
|---|---|---|
| Auditoria de divergência feed vs liquidação + `BROKER_RECEIPT_MISSING` | `ALREADY_IMPLEMENTED` | Implementada em `SettlementDivergenceAuditor`; 25/25 LOSSes pré-C53 confirmados. |
| EV direcional condicionado a decis de volatilidade (nested) | `FAILED` | EV80 negativo em todos os decis e na seleção nested (`-0,0961 / -0,0871 / -0,0799`). |
| Pipeline de 14 motores supera baselines lineares simples | `REDUNDANT` | 10–11 pares `|r| >= 0,70`; indistinguível de `ridge` / `random_baseline`. |
| BOCPD como controle de confiabilidade / detecção de instabilidade | `PROMISING_UNVERIFIED` | Veta `2,45%–2,99%` com baixo falso alerta (`8,7%–12,0%`), útil para risco, sem edge direcional. |
| HMM simplificado (2–3 estados) para previsão direcional | `FAILED` | Separa regimes de volatilidade, mas EV80 negativo em todos os estados. |
| Sobrevivência de duração de regime (Kaplan-Meier) para direção | `FAILED` | Mede persistência de regime (`mediana 3/4/8 barras`), mas AUC direcional `0,499–0,509`. |
| Cross-asset causal coupling (`k >= 1`, `k >= 2`) | `FAILED` | Indistinguível do baseline permutado temporalmente; EV80 `~ -0,10`. |
| Assimetria induzida por latência (`arrival_time`) | `FAILED` | `arrival_time` ausente nos CSVs históricos (não fabricado); `p_perm = 0,53` em `union_obs.json`. |
| Microestrutura causal OHLCV (pavios, CLV, range) | `FAILED` | Sem poder direcional OOS; OHLCV não reconstrói order book/bid-ask. |
| Calibração com shrinkage por ativo (redução de ECE) | `PROMISING_UNVERIFIED` | Reduziu ECE em 61%–74% (melhora calibração de risco, não cria EV positivo). |
| Split conformal temporal para seleção direcional lucrativa | `FAILED` | Reduz cobertura para `11%–57%`, mantendo WR `~50%` e EV80 `~ -0,10`. |
| Regra de seleção econômica de 7 condições (gate `AGUARDAR`) | `ALREADY_IMPLEMENTED` | Bloqueia 100% dos candidatos com `ev_lcb95 <= 0`, preservando capital. |
| Vantagem direcional certificada nos dados OHLCV XGlobal OTC | `FAILED` | `0/36` em BH/Bonferroni, White's RC `p = 1,0`, Hansen's SPA `p = 0,71–0,76`. |

---

## 6. Decisão Final

**`AGUARDAR`** — Nenhuma estratégia cumpriu os critérios de aprovação (EV líquido positivo, LCB > 0, sobrevivência a múltiplas comparações e SPA/Reality Check, estabilidade entre ativos/regimes e auditoria de liquidação com comprovante). A coleta prospectiva permanece desativada (`LIVE_COLLECTION_ENABLED=False`) e o holdout permanece congelado e intocado.
