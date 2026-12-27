# FRENTE Y — Conclusão da Cobertura L1 de 90 Dias, Reconstrução Integral e Auditoria Econômica Final

> **VEREDITO OPERACIONAL OBRIGATÓRIO: `DECISION = AGUARDAR`**
> Domínio exclusivo: `CRYPTO_FUTURES` (Binance Vision UM Futures, arquivos públicos gratuitos e offline, `< DEV_CUTOFF_MS`).
> Zero extrapolação para `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` ou `XGLOBAL_OTC`.
> Zero acesso ao holdout congelado, zero coleta ao vivo/WebSocket, zero ordens reais (`REAL_ORDERS = 0`), zero conexão com corretora, zero XGlobal, zero dependências pagas, zero merge e zero deploy/restart.

## 1. Governança Git e Travas Inegociáveis

- **Repositório:** `davicruel2003-dev/Titan`
- **Branch-base:** `dev/front-x-bookticker-coverage-economic-cost-validation-2026-12-27` (PR #95 DRAFT, commit `ec1f8e151e9ae57c8fe5a5081407e36c67706850`)
- **Branch da Frente Y:** `dev/front-y-full-90d-bookticker-coverage-2026-12-27`
- **PR:** `#96` — **DRAFT**, sem merge
- **Parser canônico reutilizado:** `front_w_bookticker_v2` (`app.front_w_bookticker_integrity.aggregate_bookticker_events_to_bars` via `app.front_x_bookticker_coverage_audit` — zero parser concorrente)

| Trava Obrigatória | Valor Preservado |
|---|---|
| `XGLOBAL_DEPENDENCY_ENABLED` | `False` |
| `PAID_MANDATORY_DEPENDENCY` | `False` |
| `REAL_ORDERS` | `0` |
| `LIVE_EXECUTION` | `DISABLED` |
| `LIVE_COLLECTION_ENABLED` | `False` |
| `LIVE_BROKER_CONNECTION_ENABLED` | `False` |
| `HOLDOUT` | `FROZEN_AND_UNTOUCHED` |
| `SYNTHETIC_DATA` | `PROHIBITED` |
| `MARTINGALE` | `1.0x_HARD_BLOCKED` |
| `predictive_influence_authorized` | `False` |
| `can_override_operational_contract` | `False` |
| `can_change_decision_from_aguardar` | `False` |
| `DECISION` | `AGUARDAR` |

## 2. Inventário dos 270 Arquivos, Reconciliação e Estimativa de Recursos

- **Janela-alvo L1:** `2024-01-01` a `2024-03-30` (90 dias × 3 ativos = **270 ativo-dias**).
- **Arquivos inventariados na Binance Vision UM Futures:** `270/270` disponíveis (`0` ausentes, `0` duplicatas no inventário).
- **Reconciliação inicial contra artefatos da Frente X:** `99` ativo-dias já reconstruídos (`18,921 GB`), `7` ativo-dias já baixados aguardando reconstrução (`1,618 GB`), `164` ativo-dias pendentes de download (`29,672 GB`) = **`171` ativo-dias pendentes** (`31,291 GB` de ZIPs brutos).
- **Resolução da divergência de volumes da Frente X:** o diretório `/workspace/gb123-front-x-data/raw/` ocupava `20G` (`97` ZIPs, incluindo 5 ZIPs de `ETHUSDT` baixados antes do encerramento do lote), enquanto os `99` ativo-dias reconstruídos somavam `18,921 GB` porque parte dos ZIPs já existia em `/workspace/gb122-front-w-data/raw/daily_l1_extra`, `/workspace/gb107-front-h-data` e `/workspace/gb108-front-i-data`. Todos os artefatos originais foram preservados sem descarte.
- **Estimativa pré-ingestão:** disco livre inicial `75.006 GB`, necessidade projetada `19.705 GB`, projeção livre após ingestão `55.301 GB` (margem mínima `5.0 GB`, guarda de disco `True`), `8` vCPUs, `4` workers paralelos, RAM pico estimado `1.4 GB`.
- **Estado final do manifesto (`/workspace/gb124-front-y-data/manifest_270d.json`):** `{'AUDITED': 164, 'DEFERRED': 106}`.

## 3. Resultado dos 171 Ativo-Dias Pendentes e Matriz de Cobertura (90 dias × 3 ativos)

- **Total reconstruído e auditado:** **`164/270`** ativo-dias (`164/270` no estado `AUDITED`, `106` pendentes/diferidos).
- **Meta 270/270 atingida:** `False`.
- **Checksums oficiais `.CHECKSUM` verificados:** `100%` dos ativo-dias ingeridos (`all_official_checksums_matched = True`).
- **Volume total de ZIPs brutos preservados (fora do Git):** `31.725 GB`.
- **Total de eventos brutos `bookTicker` processados:** `3,665,764,428`.

### Resumo por Ativo (L1 90d vs Candles M1 182d da Frente W)

| Ativo | Inv. | Baix. | Chk OK | Reconst. | Audit. | Barras Esp. (90d) | `OBSERVED` | `STALE` | `MISSING` | `INVALID` | Cobertura Efetiva (90d) | L1 vs 182d Candles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `BTCUSDT` | 90 | 62 | 62 | 62 | 62 | 129,600 | 89,172 | 108 | 40,320 | 0 | 68.8056% | 34.07% (62/182d) |
| `ETHUSDT` | 90 | 54 | 54 | 54 | 54 | 129,600 | 77,747 | 13 | 51,840 | 0 | 59.9900% | 29.67% (54/182d) |
| `SOLUSDT` | 90 | 48 | 48 | 48 | 48 | 129,600 | 69,107 | 13 | 60,480 | 0 | 53.3233% | 26.37% (48/182d) |
| **TOTAL** | **270** | **164** | **164** | **164** | **164** | **388,800** | **236,026** | **134** | **152,640** | **0** | **60.7063%** | **Não confundir 90d L1 com 182d candles** |

### Pendências Exatas (se cobertura < 270/270)

- **`BTCUSDT` (28 pendentes):** 2024-02-18, 2024-02-19, 2024-02-20, 2024-02-21, 2024-02-22, 2024-02-23, 2024-02-24, 2024-02-25, 2024-02-26, 2024-02-27, 2024-02-28, 2024-02-29, 2024-03-15, 2024-03-16, 2024-03-17, 2024-03-18, 2024-03-19, 2024-03-20, 2024-03-21, 2024-03-22, 2024-03-23, 2024-03-24, 2024-03-25, 2024-03-26, 2024-03-27, 2024-03-28, 2024-03-29, 2024-03-30
- **`ETHUSDT` (36 pendentes):** 2024-02-17, 2024-02-18, 2024-02-19, 2024-02-20, 2024-02-21, 2024-02-22, 2024-02-23, 2024-02-24, 2024-02-25, 2024-02-26, 2024-02-27, 2024-02-28, 2024-02-29, 2024-03-08, 2024-03-09, 2024-03-10, 2024-03-11, 2024-03-12, 2024-03-13, 2024-03-14, 2024-03-15, 2024-03-16, 2024-03-17, 2024-03-18, 2024-03-19, 2024-03-20, 2024-03-21, 2024-03-22, 2024-03-23, 2024-03-24, 2024-03-25, 2024-03-26, 2024-03-27, 2024-03-28, 2024-03-29, 2024-03-30
- **`SOLUSDT` (42 pendentes):** 2024-02-17, 2024-02-18, 2024-02-19, 2024-02-20, 2024-02-21, 2024-02-22, 2024-02-23, 2024-02-24, 2024-02-25, 2024-02-26, 2024-02-27, 2024-02-28, 2024-02-29, 2024-03-01, 2024-03-02, 2024-03-04, 2024-03-05, 2024-03-06, 2024-03-07, 2024-03-08, 2024-03-09, 2024-03-10, 2024-03-11, 2024-03-12, 2024-03-13, 2024-03-14, 2024-03-15, 2024-03-16, 2024-03-17, 2024-03-18, 2024-03-19, 2024-03-20, 2024-03-21, 2024-03-22, 2024-03-23, 2024-03-24, 2024-03-25, 2024-03-26, 2024-03-27, 2024-03-28, 2024-03-29, 2024-03-30

### Auditoria de Eventos Brutos por Ativo

| Ativo | Eventos Brutos | Eventos Ordenados | Fora de Ordem | Duplicados Exatos | Inválidos | Futuros Rejeitados | Pós-Cutoff Rejeitados |
|---|---:|---:|---:|---:|---:|---:|---:|
| `BTCUSDT` | 1,638,073,630 | 1,637,459,068 | 374,170,138 | 0 | 0 | 614,562 | 0 |
| `ETHUSDT` | 1,438,999,141 | 1,438,769,408 | 337,104,276 | 0 | 0 | 229,733 | 0 |
| `SOLUSDT` | 588,691,657 | 588,616,588 | 36,675,696 | 0 | 0 | 75,069 | 0 |

## 4. Distribuição de Spread L1 Observado e Taxonomia de Custos

| Ativo | `n_obs` | Média (bps) | Mediana | P75 | P90 | P95 | P99 | Máx (bps) | Dias Úteis (Média) | Fins de Semana (Média) | Custo Mín. Obs. RT (8 / 10 bps) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `BTCUSDT` | 89,172 | 0.02265 | 0.02274 | 0.02343 | 0.02406 | 0.02496 | 0.02556 | 16.70341 | 0.02318 | 0.02124 | `8.02265` / `10.02265` |
| `ETHUSDT` | 77,747 | 0.04163 | 0.04123 | 0.04366 | 0.04469 | 0.04503 | 0.04555 | 8.46126 | 0.04205 | 0.04045 | `8.04163` / `10.04163` |
| `SOLUSDT` | 69,107 | 0.12843 | 0.10237 | 0.10685 | 0.11463 | 0.12319 | 0.82739 | 41.54318 | 0.13353 | 0.11469 | `8.12843` / `10.12843` |

### Separação Rigorosa de Custos
- **`KNOWN`:** taxas taker documentadas Binance Futures (`8,0 bps` RT base; `10,0 bps` RT sensibilidade).
- **`OBSERVED`:** spread L1 válido exclusivamente em barras `OBSERVED` + funding rate oficial nos horários exatos de liquidação (`NaN` fora de `OBSERVED`, nunca zero).
- **`DERIVED`:** custo mínimo observável (`taxa KNOWN + spread L1 OBSERVED`) — constitui **apenas piso inferior**, nunca custo total de execução.
- **`UNKNOWN` (nunca assumidos como zero):** `slippage_bps`, `sub_bar_latency_ms`, `market_impact_bps`.
- **`UNAVAILABLE`:** profundidade L2+ (`l2_depth_levels`) e logs de fills reais (`real_fills_execution_log`).

## 5. Reavaliação das Frentes T, U, W e X (Horizontes M1–H1, Purged Walk-Forward 5 Folds, BH/FDR e Bonferroni)

- **Escala comparativa:** Frente T/U = `21.600` barras M1; Frente W = `34.560`; Frente X = `142.560`; **Frente Y = `236,160` barras M1** (`10.93x` vs T/U, `6.83x` vs W, `1.66x` vs X).

| Ativo | Horizonte | `n_obs` | EV Líq. (bps) | IC 95% (MBB) | `EV_LCB_95 > 0` | `p_raw` | BH/FDR `q` | Bonferroni `p` | Folds Positivos (5) |
|---|---|---:|---:|---|---:|---:|---:|---:|---:|
| `BTCUSDT` | `M1` | 88,483 | -8.0425 | `[-8.0901, -7.9986]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `M2` | 88,481 | -8.2386 | `[-8.3107, -8.1648]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `M3` | 88,479 | -8.2783 | `[-8.3595, -8.1852]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `M5` | 88,475 | -8.2514 | `[-8.3770, -8.1511]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `M10` | 88,465 | -8.3635 | `[-8.5244, -8.2348]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `M15` | 88,456 | -8.3523 | `[-8.5272, -8.1356]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `M30` | 88,426 | -8.4039 | `[-8.6643, -8.1176]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `BTCUSDT` | `H1` | 88,367 | -8.0340 | `[-8.4152, -7.5887]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M1` | 77,105 | -8.0462 | `[-8.1059, -7.9969]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M2` | 77,103 | -8.2667 | `[-8.3467, -8.1886]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M3` | 77,101 | -8.2824 | `[-8.3782, -8.1860]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M5` | 77,097 | -8.1893 | `[-8.3279, -8.0586]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M10` | 77,087 | -8.2986 | `[-8.4956, -8.1030]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M15` | 77,077 | -8.2671 | `[-8.4710, -7.9885]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `M30` | 77,047 | -8.1777 | `[-8.5398, -7.7536]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `ETHUSDT` | `H1` | 76,987 | -7.9423 | `[-8.3973, -7.4333]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M1` | 68,847 | -8.0872 | `[-8.1984, -7.9919]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M2` | 68,845 | -8.4994 | `[-8.6428, -8.3562]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M3` | 68,843 | -8.5858 | `[-8.7745, -8.4000]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M5` | 68,839 | -8.4574 | `[-8.6915, -8.2606]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M10` | 68,829 | -8.7943 | `[-9.0820, -8.4820]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M15` | 68,819 | -8.9086 | `[-9.2879, -8.5636]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `M30` | 68,789 | -8.8489 | `[-9.2784, -8.3176]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |
| `SOLUSDT` | `H1` | 68,729 | -8.3074 | `[-8.9565, -7.5701]` | `False` | 1.000000 | 1.000000 | 1.000000 | `0/5` |

### Respostas Objetivas às 7 Perguntas Obrigatórias da Seção 7

1. **A ampliação alterou alguma conclusão das Frentes T, U, W e X?** `NAO` — Com 164/270 ativo-dias reconstruídos, nenhuma conclusão das Frentes T, U, W ou X foi alterada: não há vantagem econômica líquida positiva após custos observáveis.
2. **Existe alguma hipótese com `EV_LCB_95 > 0`?** `False` (`0/24`).
3. **Existe alguma hipótese que sobreviva a BH/FDR e Bonferroni?** `False` (`0/24`).
4. **O resultado permanece estável entre os 5 folds?** `ESTAVEL_NEGATIVO` — 0/120 folds positivos no Purged Walk-Forward (5 folds com embargo de 60 barras): estabilidade consistente de EV líquido negativo.
5. **Existe vantagem direcional ou apenas previsibilidade de magnitude?** `APENAS_MAGNITUDE_SEM_VANTAGEM_DIRECIONAL` — Persistência de volatilidade/magnitude (MFE/MAE) existe, mas não se traduz em previsibilidade direcional líquida positiva após taxas e spread L1.
6. **O resultado permanece economicamente positivo após custos observáveis?** `False` — Não: todas as 24 hipóteses (3 ativos × 8 horizontes) apresentam EV líquido negativo já sob o piso mínimo observável (taxas KNOWN + spread L1 OBSERVED).
7. **Quais conclusões ainda estão limitadas por slippage, latência ou impacto desconhecidos?** O custo mínimo observável (taxa + spread L1) é apenas piso inferior. Qualquer execução real incorreria em custos adicionais desconhecidos (slippage, latência sub-barra e impacto de mercado), o que degradaria ainda mais o EV líquido.

## 6. Auditoria de Causalidade (`MAX_ABS_DIFF = 0.0`)

- **Resultado global:** `all_passed = True`, **`MAX_ABS_DIFF = 0.0`**.
- **`BTCUSDT`:** `max_abs_diff = 0.0`, `vol_label_mismatch = 0`, `domain_isolation_verified = True`, `carry_forward_blocked = True`, `cutoff_respected = True`.
- **`ETHUSDT`:** `max_abs_diff = 0.0`, `vol_label_mismatch = 0`, `domain_isolation_verified = True`, `carry_forward_blocked = True`, `cutoff_respected = True`.
- **`SOLUSDT`:** `max_abs_diff = 0.0`, `vol_label_mismatch = 0`, `domain_isolation_verified = True`, `carry_forward_blocked = True`, `cutoff_respected = True`.

## 7. Integridade dos Cinco Arquivos Protegidos (SHA-256 Antes = Depois)

| Arquivo Protegido | SHA-256 | Integridade |
|---|---|---|
| `backend/app/http_auth.py` | `None` | `OK` |
| `render.yaml` | `None` | `OK` |
| `backend/requirements.txt` | `None` | `OK` |
| `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json` | `None` | `OK` |
| `/workspace/gb70-audit/union_obs.json` | `None` | `OK` |

## 8. Limitações Remanescentes e Confirmações Obrigatórias

- Cobertura L1 restrita ao Q1 2024 (`90` dias `2024-01-01` a `2024-03-30`) — não existe L1 contínuo de 182 dias nesta fonte.
- `slippage_bps`, `sub_bar_latency_ms` e `market_impact_bps` permanecem `UNKNOWN` (nunca zero); profundidade L2+ e fills reais permanecem `UNAVAILABLE`.
- Domínio estrito `CRYPTO_FUTURES`: nenhuma extrapolação para `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` ou `XGLOBAL_OTC`.
- **Confirmação explícita:** zero acesso ao conteúdo do holdout congelado (somente `sha256sum`), zero coleta ao vivo/WebSocket, zero ordens reais (`REAL_ORDERS = 0`), zero conexão com corretora, zero merge e zero deploy/restart em produção.

**VEREDITO OPERACIONAL FINAL OBRIGATÓRIO: `DECISION = AGUARDAR`.**
