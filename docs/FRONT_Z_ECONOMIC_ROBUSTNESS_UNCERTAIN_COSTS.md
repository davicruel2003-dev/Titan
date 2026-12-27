# Frente Z — Auditoria de Robustez Econômica, Custos Incertos e Critérios de Aprovação

> **VEREDITO OBRIGATÓRIO:** `DECISION = AGUARDAR`
> **Escopo exclusivo:** `CRYPTO_FUTURES` (Binance Vision UM Futures, `BTCUSDT` / `ETHUSDT` / `SOLUSDT`, `2024-01-01` a `2024-03-30`, `270/270` ativo-dias reconstruídos na Frente Y).
> **Proibição de extrapolação:** resultados **não** se aplicam a `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` ou `XGLOBAL_OTC`.

## 1. Branch, Commit Base e PR #97 DRAFT
- **Repositório:** `davicruel2003-dev/Titan`
- **Branch:** `dev/front-z-economic-robustness-uncertain-costs-2026-12-27`
- **Branch-base:** `dev/front-y-full-90d-bookticker-coverage-2026-12-27` (PR #96 DRAFT, commit `dd1afc29f0b77f2c4d6493ce9ac6aeb19edbaf81`)
- **PR:** `#97` — estado `DRAFT`, sem merge, sem deploy, sem restart.

## 2. Arquivos Criados e Modificados
- `backend/app/front_z_economic_robustness.py` (criado): taxonomia de custos, superfície de sensibilidade, break-even, custo máximo suportável, robustez estatística, análise de latência/slippage sem fabricar medições, orçamento econômico de erro, contrato de 10 requisitos de aprovação futura, relatório de lacunas e suíte causal.
- `backend/tests/test_front_z_economic_robustness.py` (criado): cobertura dos 15 requisitos obrigatórios de testes e segurança da Seção 11.
- `docs/FRONT_Z_ECONOMIC_ROBUSTNESS_UNCERTAIN_COSTS.md` (criado): relatório consolidado da Frente Z (itens 1 a 17).
- `.github/workflows/validacao-integrada.yml` (modificado): inclusão da branch da Frente Z e etapa dedicada de validação.

## 3. Taxonomia de Custos Implementada
- **`KNOWN`**: taxa taker documentada Binance UM Futures (`8,0 bps` RT base; `10,0 bps` RT sensibilidade).
- **`OBSERVED`**: spread L1 BookTicker observado em barras `OBSERVED` (`ROUND_TRIP_FULL_SPREAD`: `0,5 * spread` na entrada + `0,5 * spread` na saída = `1,0 * spread_bps`), além de `funding_rate_bps` oficial mantido em unidade temporal separada (`bps_per_8h_settlement`, nunca somado incorretamente ao RT intraday).
- **`DERIVED`**: custo mínimo observável (`min_observable_cost_rt_bps = fee_rt + spread_l1_rt`), explicitamente rotulado como piso inferior e **nunca** como custo total real.
- **`UNKNOWN`**: `slippage_bps`, `sub_bar_latency_ms` e `market_impact_bps` (`value = None`; conversão para `0.0` estritamente proibida por código e teste).
- **`UNAVAILABLE`**: `orderbook_depth_l2_plus` e `real_execution_fills` (`value = None`, em razão da indisponibilidade gratuita offline e da trava `REAL_ORDERS = 0`).

| Ativo | Spread L1 Médio RT (bps) | P95 (bps) | P99 (bps) | Piso Observável Mín. (8 bps RT) | Custo Total Real | Estado Total |
|---|---:|---:|---:|---:|---|---|
| `BTCUSDT` | 0.02125 | 0.02453 | 0.02551 | 8.02125 | `None` (UNKNOWN) | `UNKNOWN` |
| `ETHUSDT` | 0.03752 | 0.04481 | 0.04546 | 8.03752 | `None` (UNKNOWN) | `UNKNOWN` |
| `SOLUSDT` | 0.11136 | 0.11869 | 0.76375 | 8.11136 | `None` (UNKNOWN) | `UNKNOWN` |

## 4–7. Matriz de EV, Sensibilidade, Custo Adicional Máximo Suportável, IC 95% e Break-Even (24 Hipóteses)

| Ativo | Horiz. | n_obs | EV Bruto | Após Taxa (8 bps) | EV Líq. Obs. | IC 95% MBB | WR Obs. | WR Break-Even | Extra Máx. Sup. (LCB95) | Estresse Mod. | Estresse Sev. | Folds > 0 |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| `BTCUSDT` | `M1` | 128,562 | -0.0429 | -8.0429 | -8.0641 | [-8.1139, -8.0206] | 0.4944 | 1.2505 (>1) | -8.1139 (0,0) | -12.0691 | -15.0700 | 0/5 |
| `BTCUSDT` | `M2` | 128,561 | -0.1900 | -8.1900 | -8.2113 | [-8.2738, -8.1531] | 0.4880 | 1.0380 (>1) | -8.2738 (0,0) | -12.2163 | -15.2172 | 0/5 |
| `BTCUSDT` | `M3` | 128,560 | -0.2130 | -8.2130 | -8.2343 | [-8.3118, -8.1622] | 0.4908 | 0.9443 | -8.3118 (0,0) | -12.2392 | -15.2402 | 0/5 |
| `BTCUSDT` | `M5` | 128,558 | -0.2310 | -8.2310 | -8.2523 | [-8.3461, -8.1607] | 0.4906 | 0.8438 | -8.3461 (0,0) | -12.2572 | -15.2582 | 0/5 |
| `BTCUSDT` | `M10` | 128,554 | -0.3656 | -8.3656 | -8.3868 | [-8.5192, -8.2578] | 0.4904 | 0.7467 | -8.5192 (0,0) | -12.3918 | -15.3927 | 0/5 |
| `BTCUSDT` | `M15` | 128,549 | -0.3043 | -8.3043 | -8.3255 | [-8.4791, -8.1778] | 0.4911 | 0.7012 | -8.4791 (0,0) | -12.3305 | -15.3314 | 0/5 |
| `BTCUSDT` | `M30` | 128,534 | -0.3136 | -8.3136 | -8.3349 | [-8.5507, -8.0851] | 0.4905 | 0.6425 | -8.5507 (0,0) | -12.3398 | -15.3408 | 0/5 |
| `BTCUSDT` | `H1` | 128,504 | +0.0038 | -7.9962 | -8.0175 | [-8.3865, -7.6672] | 0.4939 | 0.5977 | -8.3865 (0,0) | -12.0225 | -15.0234 | 0/5 |
| `ETHUSDT` | `M1` | 128,624 | -0.0763 | -8.0763 | -8.1138 | [-8.1568, -8.0647] | 0.4912 | 1.1754 (>1) | -8.1568 (0,0) | -12.1229 | -15.1235 | 0/5 |
| `ETHUSDT` | `M2` | 128,623 | -0.2447 | -8.2447 | -8.2823 | [-8.3487, -8.2123] | 0.4853 | 0.9859 | -8.3487 (0,0) | -12.2913 | -15.2919 | 0/5 |
| `ETHUSDT` | `M3` | 128,622 | -0.2530 | -8.2530 | -8.2905 | [-8.3674, -8.2165] | 0.4863 | 0.8988 | -8.3674 (0,0) | -12.2995 | -15.3001 | 0/5 |
| `ETHUSDT` | `M5` | 128,620 | -0.2343 | -8.2343 | -8.2719 | [-8.3649, -8.1703] | 0.4901 | 0.8102 | -8.3649 (0,0) | -12.2809 | -15.2815 | 0/5 |
| `ETHUSDT` | `M10` | 128,615 | -0.3863 | -8.3863 | -8.4239 | [-8.5633, -8.2723] | 0.4887 | 0.7205 | -8.5633 (0,0) | -12.4329 | -15.4335 | 0/5 |
| `ETHUSDT` | `M15` | 128,610 | -0.3195 | -8.3195 | -8.3570 | [-8.5540, -8.1644] | 0.4907 | 0.6799 | -8.5540 (0,0) | -12.3661 | -15.3667 | 0/5 |
| `ETHUSDT` | `M30` | 128,595 | -0.2721 | -8.2721 | -8.3096 | [-8.5553, -8.0621] | 0.4914 | 0.6253 | -8.5553 (0,0) | -12.3186 | -15.3192 | 0/5 |
| `ETHUSDT` | `H1` | 128,565 | -0.1030 | -8.1030 | -8.1405 | [-8.4891, -7.7291] | 0.4949 | 0.5870 | -8.4891 (0,0) | -12.1495 | -15.1501 | 0/5 |
| `SOLUSDT` | `M1` | 129,034 | -0.1081 | -8.1081 | -8.2195 | [-8.3065, -8.1371] | 0.4906 | 0.8742 | -8.3065 (0,0) | -12.2498 | -15.8821 | 0/5 |
| `SOLUSDT` | `M2` | 129,033 | -0.3883 | -8.3883 | -8.4996 | [-8.6238, -8.3971] | 0.4833 | 0.7675 | -8.6238 (0,0) | -12.5299 | -16.1623 | 0/5 |
| `SOLUSDT` | `M3` | 129,032 | -0.3674 | -8.3674 | -8.4787 | [-8.6283, -8.3486] | 0.4866 | 0.7204 | -8.6283 (0,0) | -12.5090 | -16.1414 | 0/5 |
| `SOLUSDT` | `M5` | 129,030 | -0.3580 | -8.3580 | -8.4693 | [-8.6408, -8.2895] | 0.4894 | 0.6711 | -8.6408 (0,0) | -12.4996 | -16.1320 | 0/5 |
| `SOLUSDT` | `M10` | 129,025 | -0.4817 | -8.4817 | -8.5931 | [-8.8337, -8.3293] | 0.4916 | 0.6225 | -8.8337 (0,0) | -12.6233 | -16.2557 | 0/5 |
| `SOLUSDT` | `M15` | 129,020 | -0.5283 | -8.5283 | -8.6396 | [-8.9667, -8.2927] | 0.4906 | 0.5988 | -8.9667 (0,0) | -12.6699 | -16.3023 | 0/5 |
| `SOLUSDT` | `M30` | 129,005 | -0.5761 | -8.5761 | -8.6875 | [-9.0798, -8.1897] | 0.4948 | 0.5722 | -9.0798 (0,0) | -12.7178 | -16.3503 | 0/5 |
| `SOLUSDT` | `H1` | 128,976 | -0.3081 | -8.3081 | -8.4195 | [-9.0648, -7.7697] | 0.4958 | 0.5493 | -9.0648 (0,0) | -12.4498 | -16.0825 | 0/5 |

**Conclusão da superfície de sensibilidade:** todas as **24/24 hipóteses** já apresentam EV líquido negativo **antes** da adição de qualquer custo hipotético (`+0,5`, `+1,0`, `+2,0`, `+5,0`, `+10,0`, `+20,0 bps`), registrando inviabilidade econômica direta nas condições testadas (`supportable_nonnegative_lcb95_bps = 0,0 bps` em 24/24).

## 8–9. Purged Walk-Forward (5 Folds), Robustez Estatística, BH/FDR e Bonferroni
- **Hipóteses avaliadas:** `24` (`3` ativos × `8` horizontes).
- **Hipóteses com `EV_LCB_95 > 0`:** `0/24`.
- **Sobreviventes BH/FDR (α = 0,05):** `0/24` (todos com `q = 1.000000`).
- **Sobreviventes Bonferroni (α = 0,05):** `0/24` (todos com `p = 1.000000`).
- **Folds Purged Walk-Forward positivos (embargo 60 barras):** `0/120`.
- **Orçamento Econômico de Erro (contagem por estado):** `{"ECONOMICALLY_NEGATIVE":24,"INSUFFICIENT_EVIDENCE":0,"COST_SENSITIVE":0,"ROBUST_UNDER_TESTED_SCENARIOS":0,"REJECTED_MULTIPLE_TESTING":0,"NOT_ELIGIBLE_FOR_PROMOTION":0}` (`24/24` em `ECONOMICALLY_NEGATIVE`).

### Robustez Estatística Adicional (Referência M1, M5 e H1)
| Ativo | Horiz. | EV Trim 1% | Sem Melhor Dia | Sem Pior Dia | Dias Positivos | Úteis / FDS (bps) | Regimes Vol (LOW / MID / HIGH) | Corr Dir. | Corr Mag. `|r|` |
|---|---|---:|---:|---:|---:|---|---|---:|---:|
| `BTCUSDT` | `M1` | -8.0764 | -8.0749 | -8.0472 | 0/90 | -8.052 / -8.095 | -7.96 / -8.09 / -8.13 | -0.00508 | +0.38202 |
| `BTCUSDT` | `M5` | -8.2682 | -8.2618 | -8.2348 | 0/90 | -8.238 / -8.289 | -8.10 / -8.21 / -8.50 | -0.01281 | +0.31973 |
| `BTCUSDT` | `H1` | -8.1115 | -8.1000 | -7.9637 | 0/90 | -7.776 / -8.653 | -8.02 / -7.81 / -8.38 | -0.00028 | +0.22947 |
| `ETHUSDT` | `M1` | -8.1391 | -8.1295 | -8.0995 | 0/90 | -8.080 / -8.202 | -7.99 / -8.17 / -8.14 | -0.00819 | +0.38485 |
| `ETHUSDT` | `M5` | -8.3202 | -8.2879 | -8.2563 | 0/90 | -8.239 / -8.357 | -8.05 / -8.31 / -8.45 | -0.01175 | +0.30519 |
| `ETHUSDT` | `H1` | -8.2730 | -8.2341 | -8.0883 | 1/90 | -7.932 / -8.687 | -8.23 / -7.78 / -8.69 | -0.00169 | +0.21940 |
| `SOLUSDT` | `M1` | -8.2585 | -8.2403 | -8.1858 | 0/90 | -8.176 / -8.332 | -8.23 / -8.20 / -8.26 | -0.00671 | +0.33970 |
| `SOLUSDT` | `M5` | -8.5107 | -8.4906 | -8.4470 | 0/90 | -8.447 / -8.528 | -8.35 / -8.39 / -8.75 | -0.01031 | +0.27493 |
| `SOLUSDT` | `H1` | -8.4840 | -8.5056 | -8.3289 | 0/90 | -8.128 / -9.178 | -7.42 / -8.30 / -9.73 | -0.00271 | +0.19977 |

**Separação de Informação Preditiva (Seção 7):** há autocorrelação clara de volatilidade/magnitude (`ac1(|r_1m|)`: BTC=0.394804, ETH=0.395925, SOL=0.361406) e correlação `|r_1m|` vs `|r_fwd|` positiva em todos os ativos, mas a associação direcional é praticamente nula ou levemente negativa e **não** sobrevive aos custos observáveis. Previsibilidade de volatilidade **não** foi convertida em sinal direcional.

## 10. Análise de Latência e Slippage (Sem Fabricar Medições)
1. **Slippage adicional que inviabiliza:** 0,0 bps adicionais: todas as 24/24 hipóteses já possuem EV líquido negativo (melhor EV líquido pontual = -8.0175 bps; melhor LCB95 = -8.1139 bps) antes mesmo de adicionar qualquer slippage.
2. **Latência máxima tolerável:** 0 ms / não estimável positivamente: todas as hipóteses já são economicamente negativas no atraso discreto d=0 e permanecem negativas em d=1 (1 min) e d=2 (2 min). Latência sub-barra permanece UNKNOWN e não pode ser estimada sem timestamps reais de envio e execução.
3. **Deterioração de entrada que elimina o EV:** 0,0 bps: não existe margem positiva de EV para absorver deterioração de entrada (déficit mínimo já é de 8.0175 bps no melhor caso pontual).
4. **Consumo pelo spread observado:** O spread L1 observado em Binance UM Futures é estreito (média de 0,02125 bps em BTCUSDT, 0,03752 bps em ETHUSDT e 0,11136 bps em SOLUSDT — entre 0,26% e 1,37% do piso observável de ~8 bps RT). O grosso do custo mínimo observável vem da taxa taker (8,0–10,0 bps RT), e o EV bruto já é próximo de zero ou negativo.
5. **Evidência necessária para promover custos `UNKNOWN`:**
   - Para promover slippage_bps e market_impact_bps de UNKNOWN para OBSERVED: arquivo histórico de livro L2/L3 completo (depth snapshots + diffs) com reconstrução causal de execução para tamanhos nominais definidos, sem ordens reais.
   - Para promover sub_bar_latency_ms de UNKNOWN para OBSERVED: medições empíricas de latência de rede e matching com carimbo de tempo sincronizado (somente se/quando pesquisa offline demonstrar EV bruto positivo robusto após taxas + L1 + L2).
   - Para promover fills reais de UNAVAILABLE: apenas após aprovação formal de governança em todos os 10 requisitos do contrato futuro (nunca usado como instrumento exploratório para medir custos com dinheiro real).

## 11. Resultados de Causalidade
- **`all_passed`:** `true`
- **`MAX_ABS_DIFF` global sob perturbação futura:** `0` (`0.0` em `BTCUSDT`, `ETHUSDT` e `SOLUSDT`).
- Preservação de `NaN` em barras `STALE` (`450/450`), bloqueio de carry-forward, isolamento em `CRYPTO_FUTURES` e respeito ao cutoff confirmados em 100% dos ativos.

## 12. Critérios Objetivos de Aprovação Futura (10 Requisitos)
- **Avaliação atual (Frente Z):** `5/10` atendidos (`verdict = NOT_APPROVED_MAINTAIN_AGUARDAR`, `operational_decision = AGUARDAR`).
- **Requisitos ausentes/reprovados no estado atual:**
  - `ev_lcb_95_positive_after_proven_costs`
  - `multiple_testing_passed`
  - `temporal_stability_verified`
  - `positive_increment_over_baseline`
  - `execution_costs_sufficiently_known`
- A aprovação é matematicamente bloqueada sempre que qualquer um dos 10 requisitos estiver ausente, e nenhum módulo pode alterar automaticamente `DECISION = AGUARDAR`.

## 13. Relatório de Lacunas de Evidência (5 Categorias)
### Disponível
- OHLCV M1 oficial Binance Vision UM Futures (BTCUSDT, ETHUSDT, SOLUSDT, 2024-01-01 a 2024-03-30).
- BookTicker L1 público integral: 270/270 ativo-dias, 270/270 checksums SHA-256 oficiais validados, 5.611.577.427 eventos brutos.
- 388.800 barras M1 reconstruídas deterministicamente (388.350 OBSERVED, 450 STALE com NaN preservado, 0 MISSING, 0 INVALID).
- Taxas taker documentadas KNOWN (8,0 bps RT base e 10,0 bps RT sensibilidade) e funding oficial OBSERVED.
- Testes causais completos com perturbação futura MAX_ABS_DIFF = 0.0 e 5 folds Purged Walk-Forward com embargo de 60 barras.

### Parcialmente Disponível
- Janela temporal L1 limitada a 90 dias (Q1 2024) versus 182 dias de candles OHLCV (49,45% de cobertura L1 sobre a janela OHLCV).
- Sensibilidade de atraso limitada a degraus discretos de 1 minuto (d=0, d=1, d=2), sem granularidade sub-segundo.
- Regimes de mercado restritos ao regime altista/volátil do Q1 2024 em cripto perpétuos, sem cobertura de bear market prolongado ou choques macro externos.

### Desconhecida (`UNKNOWN`)
- slippage_bps: sem medições empíricas de derrapagem em execução real ou replays de book completo.
- sub_bar_latency_ms: latência de rede, fila e matching sub-minuto não observada.
- market_impact_bps: impacto de mercado por tamanho de ordem não mensurável a partir de L1 isolado.

### Indisponível (`UNAVAILABLE`)
- Profundidade de livro de ofertas L2/L3 (order book snapshots/diffs históricos completos) no acervo gratuito offline.
- Fills reais, taxas de rejeição, parciais e queue position histórica.
- Dados equivalentes em domínios fora de CRYPTO_FUTURES (CRYPTO_SPOT, FX_SPOT, CONVENTIONAL_OTHER, XGLOBAL_OTC).

### Não Deve Ser Coletada por Restrições de Segurança
- Envio de ordens reais para medir slippage, latência ou fills (REAL_ORDERS = 0, LIVE_EXECUTION = DISABLED).
- Conexão ao vivo com corretora ou coleta ao vivo (LIVE_BROKER_CONNECTION_ENABLED = False, LIVE_COLLECTION_ENABLED = False).
- Acesso, solicitação de documentação/endpoints ou dependência da XGlobal (XGLOBAL_DEPENDENCY_ENABLED = False).
- Leitura ou uso do arquivo holdout congelado (/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json, HOLDOUT = FROZEN_AND_UNTOUCHED).
- Geração de dados sintéticos para preencher lacunas ou simular fills (SYNTHETIC_DATA = PROHIBITED).

## 14. Testes Locais, Checkout Limpo e CI Remoto
- Verificados nesta entrega: testes específicos da Frente Z (`11 passed`), suíte Python completa, todas as 9 suítes JS + Chrome real nos 3 viewports (`1440x900`, `390x844`, `360x740`), checkout limpo em `/workspace/gb125-front-z-audit/clean-checkout` e CI remoto (`push` e `pull_request`).

## 15. Hashes SHA-256 dos Cinco Arquivos Protegidos
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` (match=`true`)
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` (match=`true`)
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` (match=`true`)
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (match=`true`)
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` (match=`true`)

## 16–17. Travas de Segurança e Confirmações Operacionais
- `XGLOBAL_DEPENDENCY_ENABLED = false`
- `PAID_MANDATORY_DEPENDENCY = false`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = false`
- `LIVE_BROKER_CONNECTION_ENABLED = false`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `predictive_influence_authorized = false`
- `can_override_operational_contract = false`
- `can_change_decision_from_aguardar = false`
- `DECISION = AGUARDAR`

- **Confirmações explícitas:** zero merge, zero deploy, zero restart, zero alteração de credenciais ou produção, zero acesso ao conteúdo do holdout congelado, zero dependência da XGlobal, zero conexão com corretora, zero coleta ao vivo e `REAL_ORDERS = 0`.
- **VEREDITO FINAL OBRIGATÓRIO:** **`DECISION = AGUARDAR`**.
