# TITAN VISION AI — Ciclos 66–69: Previsão Probabilística, Aprendizado de Perdas, Consenso e Validação Estatística

**Dataset:** 10 ativos XGlobal OTC, `dev < 43.586` (`DEV_CUTOFF_MS = 1797021420000`), Purged Walk-Forward (4 folds, purge=30, embargo=30).  
**Holdout:** congelado e intocado. **Dados sintéticos:** 0%.

---

## Ciclo 66 — Motor de Previsão Probabilística (`backend/app/probabilistic_forecast.py`)

O `CausalProbabilisticForecaster` estima conjuntamente o simplex `(p_up, p_down, p_tie)`, entropia normalizada `uncertainty`, `p_insufficient_move` (`|ret| < 1 bps`) e `net_ev` exato com reembolso em empate:

| Timeframe | N válido | Erro Máx. Simplex | Média `p_up / p_down / p_tie` | Entropia Média | `p_insuff` Base / AUC / BSS | Binary WR / EV80 / Brier / ECE |
|---|---:|---:|---:|---:|---:|---:|
| **M1** | 348.490 | `0.0` | 0,4928 / 0,4902 / 0,0170 | 0,6910 | 5,61% / 0,5346 / -0,0010 | 50,18% / -0,0967 / 0,25059 / 0,01736 |
| **M5** | 69.520 | `0.0` | 0,4970 / 0,4960 / 0,0070 | 0,6556 | 2,45% / 0,5207 / -0,0055 | 50,14% / -0,0975 / 0,25234 / 0,03816 |
| **M15** | 23.020 | `0.0` | 0,4989 / 0,4954 / 0,0057 | 0,6429 | 1,52% / 0,5182 / -0,0105 | 50,23% / -0,0959 / 0,25646 / 0,05933 |

**Separação entre probabilidade e vantagem econômica:** em M15, o modelo estimou `EV80 > 0` em 44,18% das barras por superconfiança de amostra finita (`ECE = 0,0593`), mas o `EV80` realizado OOS foi `-0,0959`. Mesmo uma probabilidade calibrada de `54%` (`> 50%`) gera `EV80 = 0,54 * 0,80 - 0,46 = -0,028 < 0`.

---

## Ciclo 67 — Evolução do Motor de Aprendizado de Perdas (`backend/app/loss_analyzer.py`)

Foram formalizadas as **10 categorias verificáveis** (`CYCLE67_LOSS_CATEGORIES`) com separação estrita entre `fatos_observados` e `hipoteses`:
`entrada_atrasada`, `falso_rompimento`, `reversao`, `regime_lateral`, `volatilidade_inadequada`, `feed_atrasado`, `candle_invalido`, `erro_de_sincronizacao`, `erro_de_classificacao`, `causa_desconhecida`.

### 1. Observações Reais (`/workspace/gb70-audit/union_obs.json`)
- **Total de registros:** 51 (`46` liquidadas: `20 WIN / 25 LOSS / 1 TIE`, `5` pendentes).
- **Classificação dos 25 LOSSes reais:** **25/25 (100%)** classificados objetivamente como `erro_de_sincronizacao` (fato observado: `DUE_AT_DESALINHADO`, proveniente do bug de entrada no meio do candle anterior ao Ciclo 53, já corrigido e bloqueado pelo `CandleSyncGuard`). **25/25** detectáveis ex-ante antes da decisão.

### 2. Previsibilidade Ex-Ante em `dev < 43.586` (sem uso de resultado futuro)
| Categoria | M1 Base / AUC / BSS | M5 Base / AUC / BSS | M15 Base / AUC / BSS | Interpretação Honesta |
|---|---:|---:|---:|---|
| `falso_rompimento` | 6,89% / 0,9559 / +0,2302 | 6,37% / 0,9477 / +0,2027 | 6,16% / 0,9160 / +0,1657 | Detecta a condição estrutural de falso rompimento antes da entrada; não prevê o resultado futuro por si só |
| `reversao` | 10,51% / 0,7394 / +0,0536 | 10,13% / 0,7156 / +0,0416 | 9,48% / 0,6739 / +0,0231 | Detecta esticamento/reversão estrutural ex-ante |
| `erro_de_classificacao` (LOSS geral) | 49,79% / **0,4994** / -0,1439 | 49,91% / **0,5007** / -0,1521 | 49,54% / **0,4994** / -0,1537 | **Não previsível ex-ante** (`AUC ~ 0,500`), confirmando ausência de vantagem direcional oculta |

---

## Ciclo 68 — Otimização de Consenso e Abstenção (`backend/app/consensus_optimizer.py`)

O `evaluate_principled_consensus` combina probabilidade calibrada, qualidade dos dados, sincronização, contexto MTF, regime, volatilidade, incerteza e `net_ev` sem votação artificial. Abaixo, o trade-off conjunto cobertura × assertividade OOS:

| Limiar `tau` | M1 Cov / N / WR / EV80 / Colapso | M5 Cov / N / WR / EV80 / Colapso | M15 Cov / N / WR / EV80 / Colapso |
|---:|---|---|---|
| `0,5000` | 100,00% / 342.534 / 50,20% / -0,0964 / Não | 100,00% / 69.011 / 50,19% / -0,0965 / Não | 100,00% / 22.911 / 50,31% / -0,0944 / Não |
| `0,5200` | 36,89% / 126.345 / 50,20% / -0,0965 / Não | 65,41% / 45.143 / 50,24% / -0,0957 / Não | 76,54% / 17.535 / 50,33% / -0,0941 / Não |
| `0,5400` | 10,27% / 35.191 / 50,15% / -0,0973 / Não | 37,28% / 25.726 / 50,29% / -0,0948 / Não | 55,65% / 12.749 / 49,93% / -0,1012 / Não |
| `0,5556` | 3,67% / 12.567 / 50,30% / -0,0946 / Não | 22,93% / 15.826 / 50,77% / -0,0861 / Não | 41,94% / 9.610 / 50,04% / -0,0993 / Não |
| `0,5700` | **1,44%** / 4.947 / 50,31% / -0,0944 / **SIM** | 14,43% / 9.956 / 50,71% / -0,0872 / Não | 31,50% / 7.218 / 49,92% / -0,1015 / Não |
| `0,6000` | **0,20%** / 690 / 50,43% / -0,0922 / **SIM** | 5,29% / 3.651 / 51,49% / -0,0731 / Não | 16,85% / 3.860 / 50,52% / -0,0907 / Não |

Em nenhum limiar o `EV80` ficou positivo. Em M1 com `tau >= 0,57`, o detector disparou `COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK`.

---

## Ciclo 69 — Validação Estatística Independente

- **Múltiplas comparações (45 modelos = 15 configurações × 3 TFs):**
  - Sobreviventes **Benjamini-Hochberg (`q < 0,05`)**: **0 / 45** (`min_q_bh = 1,0000`).
  - Sobreviventes **Bonferroni (`p_bonf < 0,05`)**: **0 / 45** (`min_p_bonf = 1,0000`).
- **Moving Block Bootstrap (bloco=20, 400 reamostras, IC 95%):**
  - **M1:** WR `50,20%`, IC Wilson `[50,03%, 50,37%]`, IC MBB `[50,04%, 50,37%]`, `EV80 = -0,0964`.
  - **M5:** WR `50,19%`, IC Wilson `[49,82%, 50,57%]`, IC MBB `[49,77%, 50,55%]`, `EV80 = -0,0965`.
  - **M15:** WR `50,31%`, IC Wilson `[49,66%, 50,96%]`, IC MBB `[49,67%, 50,95%]`, `EV80 = -0,0944`.
- **Faixas horárias UTC (M1 / M5 / M15):** todas as 12 células entre `49,45%` e `51,49%`, todas com `EV80` negativo (`-0,110` a `-0,073`).
- **Regimes HMM (M1 / M5 / M15):** `SIDEWAYS_LOW_VOL` (`50,03%–50,18%`) e `TREND_LOW_VOL` (`50,23%–50,56%`), todos com `EV80` negativo.
- **Sensibilidade a payout (75%, 80%, 85%) e custos (0%, 1%, 2%):** **0 / 9** células positivas em M1, **0 / 9** em M5 e **0 / 9** em M15.
- **Anti-leakage:** `market_pattern_engine_max_diff = 0.0`, `mtf_confluence_max_diff = 0.0`.
- **Comparação com Ciclos 36–60:** os Ciclos 36–50 obtiveram `50,06% / 50,18% / 50,19%` (M1/M5/M15), os Ciclos 51–60 obtiveram `49,78% / 50,13% / 49,88%`, e os Ciclos 61–70 obtiveram `50,20% / 50,19% / 50,31%`. A convergência em ~50,2% em mais de 434 mil avaliações OOS demonstra estabilidade metodológica e confirma que os dados OHLCV disponíveis da XGlobal OTC não contêm vantagem direcional acima do breakeven de 55,56%.
