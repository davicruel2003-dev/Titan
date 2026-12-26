# Ciclo 35 — Certificação Independente, Integração Segura e Decisão Técnica Final (TITAN VISION AI)

## Critérios Objetivos de Certificação (8 Requisitos Obrigatórios)
Um modelo só pode receber `APROVADO PARA VALIDAÇÃO PROSPECTIVA` se cumprir **simultaneamente** todos os 8 critérios:
1. EV positivo após custos (`EV80 > 0`).
2. Evidência estatística suficiente (`N >= 200`, `WR > 55,56%` e `q_BH < 0,05`).
3. Estabilidade temporal (`>= 3/4` folds acima do breakeven).
4. Robustez por ativo e regime (`>= 6/10` ativos acima do breakeven).
5. Ausência de vazamento temporal (Purged Walk-Forward com embargo, normalização/calibração in-fold).
6. Calibração adequada (`Brier < 0,25` e `ECE <= 0,05`).
7. Cobertura operacionalmente útil (`>= 2,0%`).
8. Superioridade comprovada sobre os baselines (`WR > melhor_baseline + 1,0 p.p.`).

## Resultado da Certificação (30 Modelos Avaliados)
- **`APROVADO PARA VALIDAÇÃO PROSPECTIVA`:** **0 / 30**
- **`EXPERIMENTAL`:** **0 / 30**
- **`INCONCLUSIVO`:** **0 / 30**
- **`REPROVADO`:** **30 / 30** (todos cumprindo apenas 1/8 ou 2/8 critérios: zero vazamento + cobertura, falhando em EV positivo, significância BH-FDR, estabilidade temporal/ativos e calibração `Brier < 0,25`).

## Modelos Descartados e Motivos
- **Baselines (B1–B4) e Horizontes M1/M5/M15 (Ciclo 29):** WR entre `49,60%` e `50,22%`, `EV80 <= -0,0940`, `Brier > 0,250`.
- **Novas Features Causais (Ciclo 30) e Filtro de Regime (Ciclo 31):** ganho marginal em M5 (`+0,22` a `+0,36 p.p.` sobre 50%), sem significância estatística (`q_BH = 0,9085`) e com `EV80 <= -0,0936`.
- **7 Modelos Especializados por Movimento (Ciclo 32):** mesmo o maior WR pontual (`2_reversal_strict`, `52,81%`, `N=623`, cobertura `1,08%`) teve `IC 95% = [49,12%, 56,91%]`, `EV80 = -0,0494`, `q_BH = 1,0` vs `55,56%`, e EV negativo em 9/9 cenários de payout/custo.
- **Estruturas por Ativo/Regime/Hierárquico (Ciclo 33):** `5_per_asset_regime` sofreu sobreajuste (`Brier 0,25544`), e `6_hierarchical_shrinkage` reduziu variância mas permaneceu em `49,84%` (`EV80 = -0,1029`).

## O que Foi Integrado ao Runtime (Apenas Travas Seguras e Justificadas)
- `backend/app/engine_pipeline.py`: adicionada trava fail-closed `regime_uncertain=True` e estado `TRANSICAO_DE_REGIME` em `evaluate_smart_abstention()` -> aciona `UNFAVORABLE_REGIME` -> **`AGUARDAR`**.
- `backend/app/forensic_audit.py`: aprimorado motor de autópsia de LOSS com separação em 4 níveis (`fato_comprovado`, `hipotese`, `causa_provavel`, `causa_desconhecida`) e agrupamento dimensional `summarize_loss_autopsies_by_dimensions()`.
- Módulos de pesquisa (`horizon_research.py`, `causal_edge_features.py`, `regime_classifier.py`, `movement_models.py`) permanecem isolados como infraestrutura auditável e testada, **sem** gerar ordens nem liberar sinais em produção.

## Travas de Segurança Preservadas
- `REAL_ORDERS=0`
- `LIVE_EXECUTION=DISABLED`
- `HOLDOUT=FROZEN_AND_UNTOUCHED` (`SHA-256 = feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`)
- `LIVE_COLLECTION_ENABLED=False`

## Decisão Técnica Final
**`AGUARDAR`**. Após 35 ciclos de auditoria forense, multi-horizonte, novas features causais, classificação de 9 regimes, 7 modelos especializados, modelagem hierárquica e validação walk-forward purgada com controle de múltiplas comparações, **não existe evidência estatística independente de vantagem preditiva rentável nos dados OHLCV históricos dos 10 ativos XGlobal OTC frente ao breakeven de 55,56%**. Nenhuma estratégia está certificada para validação prospectiva nem para operação real.
