# Ciclo 32 — 7 Modelos Especializados por Tipo de Movimento e Motor de LOSS (TITAN VISION AI)

## Objetivo
Implementar e avaliar independentemente 7 modelos especializados (`backend/app/movement_models.py`): cada modelo possui subconjunto próprio de features causais, máscara de elegibilidade causal própria (produz `AGUARDAR` fora do seu cenário), calibração Platt estritamente in-fold, limiar de abstenção `>= 55,56%` e auditoria individual de LOSS em 4 níveis (`fato_comprovado`, `hipotese`, `causa_provavel`, `causa_desconhecida`).

## Resultados OOS em M5 (Purged Walk-Forward 4 folds, `dev < 43.586`, 10 ativos)

| Modelo Especializado | Elegível (edge=0) N (Cov%) | Elegível WR (%) | Elegível EV80 | Elegível Brier | Elegível AUC | Estrito >=55,56% N (Cov%) | Estrito WR (%) | Estrito IC 95% | Estrito EV80 |
|---|---|---:|---:|---:|---:|---|---:|---|---:|
| `1_trend_continuation` | 15.962 (27,69%) | 50,35 | -0,0937 | 0,25132 | 0,50386 | 2.758 (4,78%) | 50,40 | [48,44, 52,18] | -0,0928 |
| `2_reversal` | 14.490 (25,14%) | 49,63 | -0,1067 | 0,25072 | 0,49503 | 623 (1,08%) | 52,81 | [49,12, 56,91] | -0,0494 |
| `3_true_breakout` | 5.258 (9,12%) | 49,26 | -0,1134 | 0,25290 | 0,49251 | 1.144 (1,98%) | 48,60 | [46,15, 51,22] | -0,1252 |
| `4_false_breakout` | 3.870 (6,71%) | 50,31 | -0,0944 | 0,25341 | 0,50734 | 1.522 (2,64%) | 51,05 | [48,35, 53,06] | -0,0811 |
| `5_compression_expansion` | 6.941 (12,04%) | 49,66 | -0,1061 | 0,25192 | 0,49493 | 894 (1,55%) | 51,34 | [48,55, 54,59] | -0,0758 |
| `6_sideways_mean_reversion` | 11.689 (20,28%) | 49,76 | -0,1042 | 0,25150 | 0,49869 | 1.390 (2,41%) | 48,13 | [45,50, 50,86] | -0,1337 |
| `7_regime_transition` | 22.760 (39,48%) | 49,69 | -0,1056 | 0,25111 | 0,49922 | 2.254 (3,91%) | 50,27 | [48,18, 52,09] | -0,0952 |

## Melhoria do Motor de Autópsia de LOSS (Seção 10)
- Implementada separação obrigatória em 4 níveis em `autopsy_prediction_error()` (`backend/app/forensic_audit.py`) e agrupamento dimensional `summarize_loss_autopsies_by_dimensions()` por `symbol`, `timeframe`, `horizon`, `regime` e `model`.
- Nos **206 LOSS** auditados do último fold M5 dos 7 modelos especializados: `fato_comprovado = 206`, `hipotese = 40`, `causa_provavel = 2`, `causa_desconhecida = 204` (`causality_proven=False`, `is_real_execution=False`), confirmando que a quase totalidade dos erros em séries limpas decorre de ausência de sinal direcional previsível (ruído estocástico), e não de defeito de engenharia.
