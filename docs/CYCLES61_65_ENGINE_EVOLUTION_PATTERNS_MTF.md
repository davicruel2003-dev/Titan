# TITAN VISION AI — Ciclos 61–65: Evolução dos Motores, Ablation, Padrões Causais e Contexto MTF

**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/cycle61-70-engine-evolution-edge-discovery-2026-12-26` (base: PR #60)  
**Travas preservadas:** `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED` (`dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`), `LIVE_COLLECTION_ENABLED=False`, `SYNTHETIC_DATA=PROHIBITED`, `MARTINGALE=1.0x_HARD_BLOCKED`.

---

## Ciclo 61 — Auditoria dos Motores Desconectados e Mapa de Dependências

Antes do Ciclo 62, a auditoria do grafo `ENGINE_DEPENDENCY_GRAPH` (`backend/app/engine_pipeline.py`) e do runtime `Hub._enrich_decision_with_integrated_engines` (`backend/app/service.py`) mostrou:

| # | Motor | Módulo | Estado pré-C62 | Estado pós-C62 | Causal | Influencia Decisão |
|---|---|---|---|---|---|---|
| 1 | `1_trend` | `engine.py` | Conectado upstream | Conectado upstream | Sim | Sim |
| 2 | `2_momentum` | `engine.py` | Conectado upstream | Conectado upstream | Sim | Sim |
| 3 | `3_volatility_context` | `timeframe_guards.py` | Conectado no pipeline | Conectado no pipeline | Sim | Sim (contexto/filtro) |
| 4 | `4_price_action_microstructure` | `microstructure.py` | Conectado no pipeline | Conectado no pipeline | Sim | Sim (veto falso romp.) |
| 5 | `5_support_resistance` | `engine.py` | Conectado upstream | Conectado upstream | Sim | Sim |
| 6 | `6_pattern_recognition` | `market_pattern_engine.py` | Embutido em `4_micro` | Embutido + motor C64 (pesquisa) | Sim | Sim (via `4_micro`) |
| 7 | `7_market_regime_hmm` | `hmm.py` | **Desconectado em `service.py`** | **Conectado experimental (C62)** | Sim | Sim (regime + fail-closed) |
| 8 | `8_ai_prediction` | `engine.py` | Conectado upstream | Conectado upstream | Sim | Sim |
| 9 | `9_meta_label` | `meta_labeling.py` | **Desconectado em `service.py`** | **Conectado experimental (C62)** | Sim | Sim (veto `< 0.55`) |
| 10 | `10_probability_calibration` | `stratified_calibration.py` | Conectado no pipeline | Conectado no pipeline | Sim | Sim |
| 11 | `11_consensus_mtf` | `mtf_confluence.py` | Conectado no pipeline | Conectado no pipeline | Sim | Sim (veto divergência) |
| 12 | `12_risk_filter` | `engine_pipeline.py` | Conectado no pipeline | Conectado no pipeline | Sim | Sim |
| 13 | `13_loss_analyzer` | `loss_analyzer.py` | **Apenas ex-post** | **Ex-post + contexto ex-ante (C62)** | Sim | Sim (veto cluster perdas) |
| 14 | `14_timeframe_guard` | `timeframe_guards.py` | Conectado no pipeline | Conectado no pipeline | Sim | Sim |

---

## Ciclo 62 — Integração Experimental dos Motores no Runtime

Implementada integração estritamente causal e fail-closed em `backend/app/engine_pipeline.py` e `backend/app/service.py`:
- **Engine 7 (`hmm_params`):** `compute_experimental_hmm_params(close)` ajusta o HMM exclusivamente sobre candles fechados anteriores `close[:-1]` (mínimo 30 barras), marcado com `experimental=True, auto_approved=False`. Qualquer erro cai em `AGUARDAR` (`HMM_ENGINE_ERROR`).
- **Engine 9 (`meta_label`):** `evaluate_meta_label(...)` chamado em `service.py` apenas com candles fechados (`forming=None`, `settled_trades=()`), sem dados futuros.
- **Engine 13 (`loss_analyzer`):** `build_ex_ante_loss_risk_context(...)` filtra estritamente `settled_at_ms <= now_ms` (zero informação futura) e registra `trace["stages"]["13_loss_analyzer"]`, vetando fail-closed em `LOSS_RISK_CONTEXT_INVALID` ou `EX_ANTE_LOSS_CLUSTER_VETO`.
- **Nenhuma auto-aprovação:** os motores experimentais só podem informar ou vetar (`AGUARDAR`), jamais contornar `CandleSyncGuard`, `min_prob_edge` ou `signal_selector`.

---

## Ciclo 63 — Ablation Testing (Purged Walk-Forward, 4 Folds, Purge=30, Embargo=30, 10 Ativos, `dev < 43.586`)

Breakeven exato para payout de 80% e custo zero: **55,56%**.

| Configuração | M1 (N=342.534–342.723) WR / EV80 / AUC | M5 (N=69.011–69.201) WR / EV80 / AUC | M15 (N=22.911–23.101) WR / EV80 / AUC |
|---|---:|---:|---:|
| `baseline_simple` | 50,01% / -0,0998 / 0,5006 | 49,95% / -0,1008 / 0,4973 | 49,33% / -0,1120 / 0,4936 |
| `iso_trend_momentum` | 49,92% / -0,1015 / 0,4997 | 50,19% / -0,0966 / 0,5010 | 50,21% / -0,0961 / 0,5018 |
| `iso_volatility_context` | 49,97% / -0,1006 / 0,4997 | 49,94% / -0,1011 / 0,4996 | 49,63% / -0,1067 / 0,4934 |
| `iso_microstructure` | 50,06% / -0,0989 / 0,5003 | 50,07% / -0,0988 / 0,5015 | 49,80% / -0,1037 / 0,4986 |
| `iso_market_patterns` | 50,02% / -0,0997 / 0,5008 | 49,92% / -0,1015 / 0,4997 | 50,15% / -0,0973 / 0,5027 |
| `iso_hmm_regime` | 50,07% / -0,0988 / 0,5007 | 49,70% / -0,1055 / 0,4960 | 49,92% / -0,1015 / 0,4989 |
| `iso_mtf_context` | 50,05% / -0,0990 / 0,5010 | 50,14% / -0,0974 / 0,5033 | 50,03% / -0,0994 / 0,5026 |
| `full_pipeline` | **50,20% / -0,0964 / 0,5017** | **50,19% / -0,0965 / 0,5029** | **50,31% / -0,0944 / 0,5016** |
| `loo_minus_trend_mom` | 50,08% / -0,0985 / 0,5015 | 50,22% / -0,0961 / 0,5030 | 50,06% / -0,0989 / 0,5007 |
| `loo_minus_vol` | 50,20% / -0,0964 / 0,5018 | 50,30% / -0,0946 / 0,5027 | 50,16% / -0,0971 / 0,5012 |
| `loo_minus_micro` | 50,20% / -0,0964 / 0,5020 | 50,24% / -0,0957 / 0,5021 | 50,09% / -0,0984 / 0,5022 |
| `loo_minus_patterns` | 49,98% / -0,1004 / 0,5010 | 50,24% / -0,0957 / 0,5033 | 50,34% / -0,0939 / 0,5023 |
| `loo_minus_hmm` | 50,29% / -0,0948 / 0,5021 | 50,38% / -0,0932 / 0,5035 | 50,21% / -0,0963 / 0,5026 |
| `loo_minus_mtf` | 50,12% / -0,0978 / 0,5009 | 50,05% / -0,0992 / 0,5011 | 50,47% / -0,0915 / 0,5023 |
| `combo_patterns_mtf_vol` | 50,23% / -0,0959 / 0,5023 | 50,21% / -0,0962 / 0,5019 | 50,10% / -0,0982 / 0,5003 |

**Achado de ablação:** todas as 15 configurações nos 3 timeframes (45 modelos) permaneceram entre **49,33% e 50,47%** de WR (`EV80` entre `-0,1120` e `-0,0915`), com Brier Score piorando levemente conforme mais features são empilhadas (`BSS` negativo de `-0,00008` a `-0,02282`). Nenhum componente isolado ou combinado atingiu vantagem econômica positiva; remover `hmm_regime` reduziu marginalmente o ruído em M1 (`+0,09 pp`) e M5 (`+0,19 pp`), mas manteve `EV80 ~ -0,094`. Todos os componentes foram preservados no histórico sem exclusão destrutiva.

---

## Ciclo 64 — Motor Causal de Padrões de Mercado (`backend/app/market_pattern_engine.py`)

Verificação anti-leakage: perturbação de `+25%` nas últimas 100 barras produziu `max_diff = 0.0` em todas as barras anteriores.

| Padrão Matemático | M1 WR / EV80 / AUC | M5 WR / EV80 / AUC | M15 WR / EV80 / AUC |
|---|---:|---:|---:|
| `pat_trend_continuation` | 49,99% / -0,1001 / 0,5000 | 50,15% / -0,0973 / 0,5011 | 50,16% / -0,0971 / 0,5013 |
| `pat_reversal` | 49,92% / -0,1014 / 0,4989 | 49,78% / -0,1040 / 0,4970 | 49,65% / -0,1064 / 0,4954 |
| `pat_true_breakout` | 50,00% / -0,1000 / 0,4995 | 49,84% / -0,1029 / 0,4983 | 49,99% / -0,1002 / 0,4972 |
| `pat_false_breakout` | 49,93% / -0,1013 / 0,4981 | 49,83% / -0,1030 / 0,4998 | 49,81% / -0,1035 / 0,4992 |
| `pat_compression` | 50,06% / -0,0990 / 0,4986 | 49,90% / -0,1018 / 0,4994 | 49,66% / -0,1061 / 0,4944 |
| `pat_expansion` | 50,08% / -0,0985 / 0,5006 | 49,78% / -0,1039 / 0,4982 | 49,74% / -0,1047 / 0,4973 |
| `pat_retest` | 49,91% / -0,1015 / 0,4981 | 49,80% / -0,1035 / 0,4985 | 50,10% / -0,0982 / 0,5022 |
| `pat_exhaustion` | 50,01% / -0,0998 / 0,4988 | 49,72% / -0,1050 / 0,4973 | 49,67% / -0,1059 / 0,4967 |
| `pat_regime_change` | 50,14% / -0,0974 / 0,5005 | 49,83% / -0,1031 / 0,4991 | 50,24% / -0,0957 / 0,5037 |
| `combined_9_patterns` | 50,02% / -0,0997 / 0,5008 | 49,92% / -0,1015 / 0,4997 | 50,15% / -0,0973 / 0,5027 |

Nenhum dos 9 padrões isolados ou combinados superou `50,24%` OOS.

---

## Ciclo 65 — Motor de Contexto Multitemporal (HTF Estritamente Fechado)

Verificação anti-leakage: perturbação de `+25%` nos últimos 100 candles M1 (incluindo candles M5/M15 em formação) produziu `max_diff = 0.0` em todas as barras anteriores (`htf_close_ms <= ltf_close_ms`).

| Configuração MTF | M1 WR / dWR / AUC | M5 WR / dWR / AUC | M15 WR / dWR / AUC |
|---|---:|---:|---:|
| `local_only` | 49,99% / 0,00 pp / 0,5002 | 50,04% / 0,00 pp / 0,5021 | 50,12% / 0,00 pp / 0,5015 |
| `local_plus_m5` | 50,06% / +0,06 pp / 0,5015 | 50,33% / +0,29 pp / 0,5041 | 50,28% / +0,17 pp / 0,5030 |
| `local_plus_m15` | 50,16% / +0,17 pp / 0,5009 | 50,19% / +0,15 pp / 0,5023 | 50,09% / -0,02 pp / 0,5016 |
| `local_plus_m5_m15` | 50,11% / +0,12 pp / 0,5015 | 50,20% / +0,16 pp / 0,5037 | 50,19% / +0,07 pp / 0,5027 |

O contexto MTF fechado trouxe ganhos marginais de `+0,06 pp` a `+0,29 pp` (`dAUC` de `+0,0001` a `+0,0020`), mantendo todos os timeframes em `EV80 ~ -0,095` — muito distante do breakeven de `55,56%`.
