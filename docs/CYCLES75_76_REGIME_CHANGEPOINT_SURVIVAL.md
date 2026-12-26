# Ciclos 75–76 — Inteligência de Regime: BOCPD, HMM 2–3 Estados e Sobrevivência (Kaplan-Meier)

**Módulo implementado:** `backend/app/regime_intelligence.py` (`BayesianOnlineChangePointDetector`, `SimplifiedCausalHMM`, `RegimeDurationSurvival`).  
**Verificação anti-leakage (+25% perturbação futura):** `bocpd_max_diff = 0.0`, `hmm_max_diff = 0.0`.

---

## 1. BOCPD — Controle de Confiabilidade (Nunca Sinal de Reversão)

O `BayesianOnlineChangePointDetector` (Adams & MacKay, Normal-Inverse-Gamma conjugado) opera estritamente como controle de confiabilidade (`usage_policy = "RELIABILITY_CONTROL_ONLY_NOT_REVERSAL_SIGNAL"`).

| Timeframe | Taxa de Veto | Cobertura Pós-Veto | N Pós-Veto | WR Pós-Veto | EV80 Pós-Veto | Taxa de Falso Alerta |
|---|---:|---:|---:|---:|---:|---:|
| 1m | 2.45% | 97.55% | 313388 | 50.13% | -0.0976 | 9.88% |
| 5m | 2.74% | 97.26% | 63078 | 49.90% | -0.1018 | 12.04% |
| 15m | 2.99% | 97.01% | 21001 | 49.88% | -0.1022 | 8.66% |

**Interpretação:** o BOCPD veta `2,45%–2,99%` dos eventos mais instáveis com baixa taxa de falso alerta (`8,66%–12,04%`), mas o EV80 pós-veto permanece em `-0,0976` a `-0,1022`. Útil apenas como guarda de risco/estabilidade, **não gera vantagem direcional**.

---

## 2. HMM Causal Simplificado (2 e 3 Estados)

Ajustado exclusivamente nos folds de treino com filtro forward causal `P(s_t | x_{1:t})`.

### HMM 3 Estados (`COMPRESSION / TREND / EXPANSION`)
| Timeframe | Estado | N | Participação | WR | EV80 | Volatilidade Média |
|---|---|---:|---:|---:|---:|---:|
| 1m | COMPRESSION | 86333 | 26.87% | 50.27% | -0.0951 | 0.001128 |
| 1m | TREND | 142513 | 44.36% | 49.96% | -0.1008 | 0.001361 |
| 1m | EXPANSION | 92423 | 28.77% | 50.22% | -0.0960 | 0.001616 |
| 5m | COMPRESSION | 16732 | 25.80% | 49.81% | -0.1034 | 0.002499 |
| 5m | TREND | 27948 | 43.09% | 49.89% | -0.1020 | 0.003026 |
| 5m | EXPANSION | 20175 | 31.11% | 49.76% | -0.1043 | 0.003595 |
| 15m | COMPRESSION | 5444 | 25.15% | 49.25% | -0.1136 | 0.004278 |
| 15m | TREND | 10075 | 46.54% | 50.08% | -0.0985 | 0.005207 |
| 15m | EXPANSION | 6129 | 28.31% | 49.98% | -0.1004 | 0.006237 |

### HMM 2 Estados (`COMPRESSION / EXPANSION`)
| Timeframe | Estado | N | Participação | WR | EV80 |
|---|---|---:|---:|---:|---:|
| 1m | COMPRESSION | 160774 | 50.04% | 50.17% | -0.0970 |
| 1m | EXPANSION | 160495 | 49.96% | 50.07% | -0.0988 |
| 5m | COMPRESSION | 31747 | 48.95% | 49.93% | -0.1012 |
| 5m | EXPANSION | 33108 | 51.05% | 49.73% | -0.1049 |
| 15m | COMPRESSION | 10987 | 50.75% | 49.29% | -0.1127 |
| 15m | EXPANSION | 10661 | 49.25% | 50.41% | -0.0927 |

---

## 3. Análise de Sobrevivência de Duração de Regime (Kaplan-Meier com Censura à Direita)

Episódios em andamento na fronteira dos folds são marcados explicitamente como censurados à direita (`event_observed=False`, `40` episódios censurados por timeframe = 10 ativos × 4 folds).

| Timeframe | Episódios | Censurados | Duração Mediana (barras) | S(5) | S(15) | S(30) | AUC Duração→Transição | AUC Duração→Direção |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1m | 141891 | 40 | 3 | 0.3352 | 0.1124 | 0.0311 | 0.3474 | 0.4990 |
| 5m | 20327 | 40 | 4 | 0.4412 | 0.1986 | 0.0564 | 0.3751 | 0.5013 |
| 15m | 4677 | 40 | 8 | 0.5832 | 0.3186 | 0.1049 | 0.4216 | 0.5086 |

**Conclusão Ciclos 75–76:** os modelos de regime (BOCPD, HMM 2/3 e Kaplan-Meier) distinguem com nitidez níveis de volatilidade e persistência estrutural do regime (ex.: mediana de `3` barras em M1, `4` em M5 e `8` em M15), mas **não melhoram a seleção econômica direcional** (AUC direcional da duração `0,499–0,509`; EV80 negativo em todos os estados).
