# TITAN VISION AI — Ciclo 70: Certificação Independente e Relatório Final (16 Pontos)

**Data:** 2026-12-26  
**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/cycle61-70-engine-evolution-edge-discovery-2026-12-26` (a partir da PR #60)  
**Decisão Final:** **`AGUARDAR`**

---

## 1. Motores Conectados
No runtime (`backend/app/service.py` + `backend/app/engine_pipeline.py`), **14 / 14 motores** do grafo `ENGINE_DEPENDENCY_GRAPH` possuem execução mapeada e rastreável:
- **Core upstream/pipeline (11):** `1_trend`, `2_momentum`, `3_volatility_context`, `4_price_action_microstructure`, `5_support_resistance`, `6_pattern_recognition` (via `4_micro` + módulo C64), `8_ai_prediction`, `10_probability_calibration`, `11_consensus_mtf`, `12_risk_filter`, `14_timeframe_guard`.
- **Conectados em modo experimental fail-closed no Ciclo 62 (3):** `7_market_regime_hmm` (`compute_experimental_hmm_params`), `9_meta_label` (`evaluate_meta_label`, candles fechados) e `13_loss_analyzer` (`build_ex_ante_loss_risk_context`, apenas liquidações anteriores `settled_at_ms <= now_ms`).

## 2. Motores Ainda Isolados em Pesquisa (Sem Promoção a Produção)
Embora conectados em desenvolvimento com `experimental=True, auto_approved=False` para rastreabilidade e testes, os módulos de pesquisa `market_pattern_engine.py` (Ciclo 64), `probabilistic_forecast.py` (Ciclo 66) e `consensus_optimizer.py` (Ciclo 68), bem como os pesos experimentais dos motores `7`, `9` e `13`, permanecem **estritamente isolados de produção** (sem merge, sem deploy, `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `LIVE_COLLECTION_ENABLED=False`).

## 3. Contribuição Individual de Cada Motor (Ablation OOS)
- `trend_momentum`: M1 `49,92%`, M5 `50,19%`, M15 `50,21%` (LOO `-0,12 pp` M1, `+0,02 pp` M5, `-0,25 pp` M15).
- `volatility_context`: M1 `49,97%`, M5 `49,94%`, M15 `49,63%` (sinal não direcional útil apenas como guarda de risco).
- `microstructure`: M1 `50,06%`, M5 `50,07%`, M15 `49,80%`.
- `market_patterns` (9 padrões C64): M1 `50,02%`, M5 `49,92%`, M15 `50,15%` (LOO `-0,22 pp` em M1).
- `hmm_regime`: M1 `50,07%`, M5 `49,70%`, M15 `49,92%` (LOO `+0,09 pp` M1, `+0,19 pp` M5).
- `mtf_context` (HTF fechado): M1 `50,05%`, M5 `50,14%`, M15 `50,03%` (ganho incremental de `+0,06` a `+0,29 pp` sobre local-only).

## 4. Melhor Combinação Experimental
Entre as 15 configurações avaliadas por timeframe, as maiores taxas pontuais foram `loo_minus_hmm` em M1 (`50,29%`, `EV80 = -0,0948`), `loo_minus_hmm` em M5 (`50,38%`, `EV80 = -0,0932`) e `loo_minus_mtf` em M15 (`50,47%`, `EV80 = -0,0915`). **Nenhuma combinação gerou EV positivo** nem sobreviveu a Benjamini-Hochberg ou Bonferroni (`0 / 45`).

## 5. Melhor Modelo M1
- `loo_minus_hmm`: `N = 342.534`, WR `50,29%`, `EV80 = -0,0948`, Brier `0,25050`, AUC `0,5021`.
- `full_pipeline`: `N = 342.534`, WR `50,20%`, IC 95% Wilson `[50,03%, 50,37%]`, IC MBB `[50,04%, 50,37%]`, `EV80 = -0,0964`.

## 6. Melhor Modelo M5
- `loo_minus_hmm`: `N = 69.011`, WR `50,38%`, `EV80 = -0,0932`, Brier `0,25190`, AUC `0,5035`.
- `full_pipeline`: `N = 69.011`, WR `50,19%`, IC 95% Wilson `[49,82%, 50,57%]`, IC MBB `[49,77%, 50,55%]`, `EV80 = -0,0965`.

## 7. Melhor Modelo M15
- `loo_minus_mtf`: `N = 22.911`, WR `50,47%`, `EV80 = -0,0915`, Brier `0,25476`, AUC `0,5023`.
- `full_pipeline`: `N = 22.911`, WR `50,31%`, IC 95% Wilson `[49,66%, 50,96%]`, IC MBB `[49,67%, 50,95%]`, `EV80 = -0,0944`.

## 8. Resultados por Ativo (`full_pipeline`, `dev < 43.586`)
| Ativo | M1 WR / EV80 | M5 WR / EV80 | M15 WR / EV80 |
|---|---:|---:|---:|
| `ADAUSDT.OTC` | 50,31% / -0,0945 | 49,99% / -0,1003 | 51,30% / -0,0766 |
| `BTCUSDT.OTC` | 50,75% / -0,0864 | 51,75% / -0,0684 | 51,22% / -0,0781 |
| `ETHUSDT.OTC` | 50,32% / -0,0942 | 50,47% / -0,0916 | 51,98% / -0,0644 |
| `EURGBP.OTC` | 50,17% / -0,0970 | 50,74% / -0,0866 | 50,57% / -0,0898 |
| `EURUSD.OTC` | 50,31% / -0,0944 | 49,72% / -0,1051 | 48,95% / -0,1189 |
| `GBPUSD.OTC` | 50,16% / -0,0971 | 49,65% / -0,1063 | 50,31% / -0,0945 |
| `GOOGLUSDT.OTC` | 50,23% / -0,0958 | 50,43% / -0,0923 | 48,45% / -0,1278 |
| `SOLUSDT.OTC` | 49,81% / -0,1034 | 50,60% / -0,0893 | 49,74% / -0,1047 |
| `USDJPY.OTC` | 50,21% / -0,0963 | 49,45% / -0,1098 | 48,83% / -0,1211 |
| `XRPUSDT.OTC` | 49,73% / -0,1049 | 49,15% / -0,1154 | 51,79% / -0,0679 |

**0 / 30** combinações ativo × timeframe atingiram o breakeven de **55,56%**.

## 9. Assertividade e Intervalos de Confiança (95%)
- **M1:** `50,20%` — Wilson `[50,03%, 50,37%]` / Block Bootstrap `[50,04%, 50,37%]`.
- **M5:** `50,19%` — Wilson `[49,82%, 50,57%]` / Block Bootstrap `[49,77%, 50,55%]`.
- **M15:** `50,31%` — Wilson `[49,66%, 50,96%]` / Block Bootstrap `[49,67%, 50,95%]`.

## 10. EV Líquido
- Em payout 80% / custo 0: **`-0,0964` (M1)**, **`-0,0965` (M5)** e **`-0,0944` (M15)**.
- Na grade completa de sensibilidade (payouts `75% / 80% / 85%` × custos `0% / 1% / 2%`): **0 / 27** células positivas.

## 11. Brier Score e Calibração
- **M1:** Brier `0,25056` (`BSS = -0,00225`), `ECE = 0,01690`.
- **M5:** Brier `0,25217` (`BSS = -0,00869`), `ECE = 0,03618`.
- **M15:** Brier `0,25570` (`BSS = -0,02282`), `ECE = 0,05505`.
- Simplex 3-classes (`p_up + p_down + p_tie == 1,0`): erro máximo `0.0`.

## 12. Cobertura
De `100%` (`tau=0,50`) até `0,20%` (`tau=0,60` em M1): mesmo filtrando 94,7%–99,8% das oportunidades, o WR permaneceu entre `49,92%` e `51,49%` (`EV80` sempre negativo), com alerta automático `COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK` abaixo de 2% de cobertura.

## 13. Comparação com Baselines e Ciclos 36–60
- `baseline_simple`: M1 `50,01%`, M5 `49,95%`, M15 `49,33%`.
- `full_pipeline` (C61–70): M1 `50,20%` (`+0,19 pp`), M5 `50,19%` (`+0,24 pp`), M15 `50,31%` (`+0,98 pp`).
- Consistência histórica: Ciclos 36–50 (`50,06% / 50,18% / 50,19%`), Ciclos 51–60 (`49,78% / 50,13% / 49,88%`), Ciclos 61–70 (`50,20% / 50,19% / 50,31%`).

## 14. Análise de Perdas (Ciclo 67)
- Nos 25 LOSSes reais de `union_obs.json`, **25/25 (100%)** foram `erro_de_sincronizacao` (`DUE_AT_DESALINHADO`, já corrigido no Ciclo 53).
- No histórico `dev < 43.586`, condições estruturais (`falso_rompimento` AUC `0,916–0,956`, `reversao` AUC `0,674–0,739`) são observáveis ex-ante, mas o evento de perda direcional geral (`erro_de_classificacao`) apresentou `AUC = 0,4994–0,5007` (`BSS < -0,14`), confirmando ausência de previsibilidade direcional.

## 15. Limitações
1. O feed atual da XGlobal OTC fornece apenas OHLCV (sem ticks reais, sem bid/ask e sem livro de ofertas).
2. Recibos oficiais de liquidação da corretora ainda não foram auditados contra o relógio local.
3. A coleta prospectiva permanece desligada (`LIVE_COLLECTION_ENABLED=False`) aguardando autorização específica.
4. O holdout permanece congelado e intocado (`HOLDOUT=FROZEN_AND_UNTOUCHED`).

## 16. Decisão Final
**`AGUARDAR`**

| Critério de Aprovação | Status | Evidência |
|---|---|---|
| Vantagem estatística independente | **FALHOU** | 0/45 modelos sobrevivem a BH ou Bonferroni (`min_q_bh = 1,0`) |
| EV líquido positivo (payout 80%) | **FALHOU** | `EV80` entre `-0,0965` e `-0,0915` (0/27 na grade payout × custo) |
| Calibração com skill positivo | **FALHOU** | `BSS` negativo em todos os timeframes (`-0,002` a `-0,023`) |
| Estabilidade temporal acima do breakeven | **FALHOU** | 0/10 ativos, 0/4 faixas horárias e 0/2 regimes acima de 55,56% |
| Cobertura minimamente útil com EV > 0 | **FALHOU** | Nenhum limiar atingiu EV > 0 |
| Ausência de leakage e dados sintéticos | **APROVADO** | `max_diff = 0.0`, 0% sintético, holdout intocado |
| Evidência prospectiva | **PENDENTE** | `LIVE_COLLECTION_ENABLED=False` |

Nenhuma alteração foi promovida para produção. Todas as travas de segurança permanecem 100% ativas.
