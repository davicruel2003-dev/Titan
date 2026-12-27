# Ciclo 79 — Modelo Probabilístico de 3 Classes, Calibração, Split Conformal Temporal e Seleção Econômica

**Módulo evoluído:** `backend/app/probabilistic_forecast.py` (`TemporalSplitConformal3Class`, `compute_ev_lower_confidence_bound`, `evaluate_economic_selection`).

---

## 1. Modelo 3-Classes (`UP / DOWN / FLAT_INSUFFICIENT_MOVE`) e Calibração

Invariante do simplex verificada em todos os timeframes: `max |p_up + p_down + p_flat - 1| = 2,22e-16`.

| Timeframe | N (OOS) | Uncal ECE | Uncal Brier | Platt Global ECE | Platt Global Brier | Asset Shrinkage ECE | Asset Shrinkage Brier |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1m | 289932 | 0.01554 | 0.25042 | 0.00634 | 0.25007 | 0.00600 | 0.25006 |
| 5m | 58428 | 0.03504 | 0.25192 | 0.01165 | 0.25021 | 0.00923 | 0.25014 |
| 15m | 19500 | 0.05359 | 0.25502 | 0.02853 | 0.25124 | 0.01740 | 0.25041 |

**Achado:** a calibração com shrinkage por ativo reduziu o ECE em **61%–74%** nos três timeframes (`0,0060` M1, `0,0092` M5, `0,0174` M15), mas calibrar probabilidades próximas de `0,50` apenas confirma honestamente a ausência de vantagem direcional.

---

## 2. Temporal Split Conformal (Estritamente Cronológico)

Conjuntos multi-classe (`{UP, DOWN}`, `{UP, FLAT}`, etc.) são roteados automaticamente para `AGUARDAR`.

| Timeframe | `alpha` | N Operado | Cobertura | WR | EV80 |
|---|---|---:|---:|---:|---:|
| 1m | alpha_0.10 | 32435 | 11.19% | 49.93% | -0.1013 |
| 1m | alpha_0.20 | 91901 | 31.70% | 49.93% | -0.1013 |
| 1m | alpha_0.30 | 152206 | 52.50% | 50.14% | -0.0975 |
| 5m | alpha_0.10 | 9436 | 16.15% | 50.19% | -0.0966 |
| 5m | alpha_0.20 | 21416 | 36.65% | 50.13% | -0.0977 |
| 5m | alpha_0.30 | 33497 | 57.33% | 50.13% | -0.0976 |
| 15m | alpha_0.10 | 3079 | 15.79% | 49.98% | -0.1003 |
| 15m | alpha_0.20 | 6961 | 35.70% | 49.66% | -0.1061 |
| 15m | alpha_0.30 | 10935 | 56.08% | 49.89% | -0.1021 |

---

## 3. Curva EV versus Cobertura e Regra de Seleção Econômica (7 Condições)

A função `evaluate_economic_selection` exige simultaneamente: (1) integridade dos dados, (2) candle fechado, (3) sincronização válida, (4) calibração adequada (`ECE <= 0,05`), (5) limite inferior de confiança do EV líquido positivo (`ev_lcb95 > 0`), (6) cobertura não colapsada (`>= 2%`) e (7) sobrevivência à validação externa.

### M1
| `tau` | N | Cobertura | WR | EV80 | EV LCB 95% | Colapso Cobertura? | Decisão Gate |
|---:|---:|---:|---:|---:|---:|---|---|
| 0.50 | 321269 | 100.00% | 50.12% | -0.0979 | -0.1010 | NÃO | `AGUARDAR` |
| 0.51 | 172483 | 53.69% | 50.14% | -0.0974 | -0.1017 | NÃO | `AGUARDAR` |
| 0.52 | 75638 | 23.54% | 49.99% | -0.1003 | -0.1067 | NÃO | `AGUARDAR` |
| 0.53 | 29854 | 9.29% | 49.85% | -0.1028 | -0.1130 | NÃO | `AGUARDAR` |
| 0.54 | 11722 | 3.65% | 50.07% | -0.0988 | -0.1151 | NÃO | `AGUARDAR` |
| 0.55 | 4791 | 1.49% | 50.09% | -0.0983 | -0.1238 | SIM | `AGUARDAR` |
| 0.56 | 2035 | 0.63% | 51.35% | -0.0757 | -0.1148 | SIM | `AGUARDAR` |
| 0.57 | 879 | 0.27% | 49.49% | -0.1092 | -0.1687 | SIM | `AGUARDAR` |
| 0.58 | 360 | 0.11% | 50.56% | -0.0900 | -0.1831 | SIM | `AGUARDAR` |

### M5
| `tau` | N | Cobertura | WR | EV80 | EV LCB 95% | Colapso Cobertura? | Decisão Gate |
|---:|---:|---:|---:|---:|---:|---|---|
| 0.50 | 64855 | 100.00% | 49.83% | -0.1031 | -0.1100 | NÃO | `AGUARDAR` |
| 0.51 | 50351 | 77.64% | 49.92% | -0.1014 | -0.1092 | NÃO | `AGUARDAR` |
| 0.52 | 37265 | 57.46% | 49.95% | -0.1008 | -0.1100 | NÃO | `AGUARDAR` |
| 0.53 | 26537 | 40.92% | 50.16% | -0.0972 | -0.1080 | NÃO | `AGUARDAR` |
| 0.54 | 18296 | 28.21% | 50.34% | -0.0938 | -0.1068 | NÃO | `AGUARDAR` |
| 0.55 | 12259 | 18.90% | 50.61% | -0.0891 | -0.1050 | NÃO | `AGUARDAR` |
| 0.56 | 8257 | 12.73% | 50.90% | -0.0838 | -0.1032 | NÃO | `AGUARDAR` |
| 0.57 | 5504 | 8.49% | 51.13% | -0.0797 | -0.1035 | NÃO | `AGUARDAR` |
| 0.58 | 3675 | 5.67% | 51.27% | -0.0772 | -0.1063 | NÃO | `AGUARDAR` |

### M15
| `tau` | N | Cobertura | WR | EV80 | EV LCB 95% | Colapso Cobertura? | Decisão Gate |
|---:|---:|---:|---:|---:|---:|---|---|
| 0.50 | 21648 | 100.00% | 49.84% | -0.1028 | -0.1148 | NÃO | `AGUARDAR` |
| 0.51 | 18461 | 85.28% | 49.90% | -0.1018 | -0.1148 | NÃO | `AGUARDAR` |
| 0.52 | 15424 | 71.25% | 49.87% | -0.1023 | -0.1165 | NÃO | `AGUARDAR` |
| 0.53 | 12677 | 58.56% | 49.59% | -0.1073 | -0.1230 | NÃO | `AGUARDAR` |
| 0.54 | 10188 | 47.06% | 50.10% | -0.0982 | -0.1157 | NÃO | `AGUARDAR` |
| 0.55 | 8097 | 37.40% | 50.10% | -0.0981 | -0.1177 | NÃO | `AGUARDAR` |
| 0.56 | 6317 | 29.18% | 50.31% | -0.0944 | -0.1166 | NÃO | `AGUARDAR` |
| 0.57 | 4844 | 22.38% | 50.93% | -0.0833 | -0.1086 | NÃO | `AGUARDAR` |
| 0.58 | 3765 | 17.39% | 51.31% | -0.0763 | -0.1051 | NÃO | `AGUARDAR` |

**Conclusão Ciclo 79:** em **27/27 pontos** da curva EV × cobertura, `ev_lcb95` permanece estritamente negativo (`-0,1831` a `-0,1010`), e o gate de 7 condições retorna **`AGUARDAR` em 100% dos casos**.
