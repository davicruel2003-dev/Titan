# Ciclo 31 — Detecção Estritamente Causal de Regimes e Transições (TITAN VISION AI)

## Objetivo
Implementar classificadores independentes e 100% causais para os **9 estados de regime** (`backend/app/regime_classifier.py`):
`TENDENCIA_ALTA`, `TENDENCIA_BAIXA`, `MERCADO_LATERAL`, `ALTA_VOLATILIDADE`, `BAIXA_VOLATILIDADE`, `COMPRESSAO`, `EXPANSAO`, `REVERSAO`, `TRANSICAO_DE_REGIME`.
Regra inegociável: quando `is_uncertain=True` (baixa confiança ou transição de regime), produzir **`AGUARDAR`**.

## Comparação: Classificador Baseado em Regras vs Estatístico (In-Fold)

| TF | Classificador | Taxa de Transição | Persistência Média (barras) | Estabilidade | Taxa Incerta -> AGUARDAR | Concordância c/ Regras (%) |
|---|---|---:|---:|---:|---:|---:|
| M1 | Regras Causais | 0,4151 | 2,41 | 0,5849 | 49,04% | — |
| M1 | Estatístico (L2 In-Fold) | 0,2910 | 3,44 | 0,7090 | 57,05% | 57,83% |
| M5 | Regras Causais | 0,4146 | 2,41 | 0,5854 | 48,72% | — |
| M5 | Estatístico (L2 In-Fold) | 0,3007 | 3,33 | 0,6993 | 57,62% | 56,78% |
| M15 | Regras Causais | 0,4200 | 2,38 | 0,5800 | 48,50% | — |
| M15 | Estatístico (L2 In-Fold) | 0,3201 | 3,13 | 0,6799 | 60,75% | 54,34% |

## Impacto OOS da Filtragem por Regime Certo (`is_uncertain=False`, H=1)

| TF | Modo | N OOS | Cobertura (%) | WR (%) | EV80 | Brier |
|---|---|---:|---:|---:|---:|---:|
| M1 | Incondicional | 285.483 | 100,00 | 50,01 | -0,0999 | 0,25008 |
| M1 | Apenas Regime Certo | 145.580 | 50,99 | 49,97 | -0,1005 | 0,25010 |
| M5 | Incondicional | 57.645 | 100,00 | 50,22 | -0,0960 | 0,25043 |
| M5 | Apenas Regime Certo | 29.497 | 51,17 | 50,36 | -0,0936 | 0,25036 |
| M15 | Incondicional | 19.247 | 100,00 | 49,60 | -0,1072 | 0,25159 |
| M15 | Apenas Regime Certo | 9.833 | 51,09 | 49,44 | -0,1102 | 0,25177 |

## Integração Segura ao Runtime
A trava fail-closed `regime_uncertain=True` (e estado `TRANSICAO_DE_REGIME`) foi integrada em `evaluate_smart_abstention()` (`backend/app/engine_pipeline.py`), garantindo que incerteza de regime acione `UNFAVORABLE_REGIME` -> `AGUARDAR` sem alterar o comportamento padrão dos testes anteriores. Estatisticamente, filtrar por regime não criou vantagem acima do breakeven de `55,56%`.
