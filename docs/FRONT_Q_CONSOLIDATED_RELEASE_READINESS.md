# FRENTE Q — Auditoria Consolidada da Cadeia de PRs, Reprodutibilidade, Integração e Readiness de Release — TITAN VISION AI

- **Repositório exclusivo:** `davicruel2003-dev/Titan`
- **Aplicação alvo (referência, sem deploy/restart):** `https://titan-vision-ai.onrender.com`
- **Base obrigatória:** PR #87 — Frente P (`dev/front-p-browser-visual-resilience-trace-audit-2026-12-26`, commit `74f82cc90ba5ee23f67304a27dd679f8a21d13c4`)
- **Branch da Frente Q:** `dev/front-q-consolidated-integration-release-readiness-2026-12-26`
- **Escopo estrito:** Nenhum novo motor, indicador, estratégia, filtro, dependência paga ou persistência em banco/disco foi introduzido. Nenhum arquivo protegido ou holdout foi alterado.
- **Decisão operacional obrigatória:** **`DECISION = AGUARDAR`**

---

## 1. Branch e Commit

- **Branch:** `dev/front-q-consolidated-integration-release-readiness-2026-12-26`
- **Commit-base (Frente P / PR #87):** `74f82cc90ba5ee23f67304a27dd679f8a21d13c4`
- **Base de PR:** `dev/front-p-browser-visual-resilience-trace-audit-2026-12-26` (PRs `#73–#87` preservadas 100% intactas; sem merge, sem deploy, sem restart).

## 2. Link da PR DRAFT

- **PR DRAFT:** aberta via GitHub apontando `dev/front-q-consolidated-integration-release-readiness-2026-12-26` → `dev/front-p-browser-visual-resilience-trace-audit-2026-12-26` (referenciada na descrição da PR e no relatório de entrega).

---

## 3. Auditoria Completa da Cadeia de PRs (#73–#87)

Todas as 15 PRs da cadeia (`#73` a `#87`) foram inspecionadas individualmente via `gh pr view` e `git merge-base` / `git merge-tree`.

| PR | Branch (Head) | Commit | Branch-Base | Estado / Mergeable | Arquivos Mod. | Testes Adic. | CI Remoto | Dep. Anterior | Conflitos (`merge-tree`) | Funcionalidades Introduzidas | Integração Efetiva no Runtime | Limitações Conhecidas |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **#73** | `dev/titan-post-pr72-technical-closure-2026-12-26` | `53e0beb` | `dev/titan-pr37-71-consolidation-audit-2026-12-26` (#72) | `OPEN / DRAFT` / `MERGEABLE` | 6 (`+1319/-21`) | 1 (`test_post_pr72_technical_closure.py`) | `backend-tests:SUCCESS` | Baseia-se em #72 | **0 conflitos** (`clean_mt=True`) | Port cobertura candles PR #38 + `neon_persistence_guard.py` | **Integrada** (`main.py`, `service.py`) | Neon real depende de provisionamento humano opt-in |
| **#74** | `dev/front-b-selective-abstention-calibration-loss-regimes-2026-12-26` | `a7e7d8a` | `dev/titan-post-pr72-technical-closure-2026-12-26` (#73) | `OPEN / DRAFT` / `MERGEABLE` | 5 (`+1873/-1`) | 2 (`test_front_b_...`, `test_gb71_candles_quarantine.py`) | `backend-tests:SUCCESS` | Depende de #73 | **0 conflitos** | `UncertaintyCalibrator`, `CausalLossRegimeDetector`, `SelectiveAbstentionGate` | **Offline/pesquisa** (não ligada a `main.py`) | `EV_LCB_95 <= 0` em M1/M5/M15 OTC; apenas `AGUARDAR` |
| **#75** | `dev/front-c-microstructure-loss-diagnosis-edge-discovery-2026-12-26` | `5d4aa72` | `dev/front-b-...` (#74) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+1996/-0`) | 1 (`test_front_c_edge_discovery.py`) | `backend-tests:SUCCESS` | Importa `front_b` | **0 conflitos** | Triagem OOS de 10 motores + diagnóstico estrutural de LOSS | **Offline/pesquisa** | `0/10` motores promovidos; `0/21` sobreviventes BH/FDR e Bonferroni |
| **#76** | `dev/front-d-xglobal-reconciliation-microstructure-prospective-2026-12-26` | `05c7150` | `dev/front-c-...` (#75) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2232/-0`) | 1 (`test_front_d_evidence_infrastructure.py`) | `backend-tests:SUCCESS` | Importa `front_b`, `front_c` | **0 conflitos** | Matriz XGlobal (8 reqs), reconciliação 1:1, harness Neon offline, ledger SHA-256 | **Offline/pesquisa** | `0/8` docs XGlobal e `0/30` recibos oficiais (bloqueio externo) |
| **#77** | `dev/front-e-consolidated-audit-staging-prospective-readiness-2026-12-26` | `029a1fe` | `dev/front-d-...` (#76) | `OPEN / DRAFT` / `MERGEABLE` | 8 (`+1432/-0`) | 2 (`test_front_e_...`, `test_neon_staging_integration.py`) | `backend-tests:SUCCESS` | Importa `front_b/c/d` | **0 conflitos** | Consolidação B–D, fixtures CI, planos Neon/XGlobal/Microestrutura | **Offline/pesquisa** | `staging_validated=False` (teste Neon é opt-in) |
| **#78** | `dev/front-g-independent-predictive-edge-loss-engine-2026-12-26` | `4666f7f` | `dev/front-e-...` (#77) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2300/-0`) | 1 (`test_front_g_independent_edge_and_loss.py`) | `backend-tests:SUCCESS` | Importa `front_b/c` | **0 conflitos** | Pesquisa independente M1/M5/M15, motor LOSS 12 categorias, gate 3-way | **Offline/pesquisa** | Nenhum edge líquido positivo; holdout preservado |
| **#79** | `dev/front-h-market-microstructure-orderflow-predictive-edge-2026-12-26` | `91f257f` | `dev/front-g-...` (#78) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2717/-0`) | 1 (`test_front_h_microstructure_orderflow.py`) | `backend-tests:SUCCESS` | Importa `front_b/c/g` | **0 conflitos** | Microestrutura/orderflow H1–H8 em Binance Futures/Spot | **Offline/pesquisa** | `H5` AUC `0,5394` mas `EV_LCB_95 = -0,0697`; `bookTicker` ausente em Spot e 2026 |
| **#80** | `dev/front-i-edge-persistence-regime-generalization-2026-12-26` | `7aa8f23` | `dev/front-h-...` (#79) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2216/-0`) | 1 (`test_front_i_edge_persistence.py`) | `backend-tests:SUCCESS` | Importa `front_b/c/g/h` | **0 conflitos** | Persistência H5 em 3 ativos (`BTC/ETH/SOL`) e 2 janelas 2024 | **Offline/pesquisa** | Retorno bruto pequeno (`+0,14 bps` BTC), líquido negativo (`-9,89 bps`) |
| **#81** | `dev/front-j-economic-feasibility-predictive-horizons-2026-12-26` | `18ef90b` | `dev/front-i-...` (#80) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2552/-0`) | 1 (`test_front_j_economic_feasibility.py`) | `backend-tests:SUCCESS` | Importa `front_b/c/g/h/i` | **0 conflitos** | Fronteira de viabilidade econômica, horizontes e decay de latência | **Offline/pesquisa** | Sob VIP0 (10 bps RT), sinais M1–M15 ficam abaixo do breakeven econômico |
| **#82** | `dev/front-k-opportunity-prediction-movement-feasibility-2026-12-26` | `b845d9f` | `dev/front-j-...` (#81) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2798/-0`) | 1 (`test_front_k_opportunity_prediction.py`) | `backend-tests:SUCCESS` | Importa `front_b/g/h/i/j` | **0 conflitos** | Previsão de magnitude `|r|` e detecção de oportunidades | **Offline/pesquisa** | Previsão de magnitude tem correlação positiva, mas direção líquida permanece negativa |
| **#83** | `dev/front-l-experimental-falsification-audit-2026-12-26` | `a19ca58` | `dev/front-k-...` (#82) | `OPEN / DRAFT` / `MERGEABLE` | 5 (`+1964/-9`) | 1 (`test_front_l_experimental_falsification.py`) | `backend-tests:SUCCESS` | Importa `front_b/c/g/h/i/j/k` | **0 conflitos** | 15 sondas de falsificação experimental + correções `L-D1/L-D2/L-D3` | **Offline/pesquisa** | Confirma causalidade rigorosa sem revelar edge líquido positivo |
| **#84** | `dev/front-m-market-domain-transferability-free-evidence-2026-12-26` | `08e86d4` | `dev/front-l-...` (#83) | `OPEN / DRAFT` / `MERGEABLE` | 4 (`+2176/-0`) | 1 (`test_front_m_market_domain_transferability.py`) | `backend-tests:SUCCESS` | Baseia-se em #83 | **0 conflitos** | Matriz dos 5 domínios, auditoria de 15 fontes gratuitas, guardas de domínio | **Integrada via Frente N** (`front_n` importa `front_m`) | 4 de 5 domínios `DATA_BLOCKED`; `CRYPTO_FUTURES` com edge líquido negativo |
| **#85** | `dev/front-n-operational-domain-contract-ui-safety-2026-12-26` | `913bf1b` | `dev/front-m-...` (#84) | `OPEN / DRAFT` / `MERGEABLE` | 9 (`+2022/-34`) | 2 (`test_front_n_...`, `test_front_n_ui_contract.mjs`) | `backend-tests:SUCCESS` | Importa `front_m` | **0 conflitos** | Contrato operacional canônico (16 campos), propagação backend→API→UI, preservação `.OTC` | **Integrada em runtime** (`main.py`, `service.py`, `candles.py`, `frontend/app.js`) | Registro `trace_id` volátil em memória |
| **#86** | `dev/front-o-independent-e2e-acceptance-audit-2026-12-26` | `69d32db` | `dev/front-n-...` (#85) | `OPEN / DRAFT` / `MERGEABLE` | 7 (`+1338/-9`) | 2 (`test_front_o_e2e_acceptance.py/.mjs`) | `backend-tests:SUCCESS` | Estende `front_n` | **0 conflitos** | Aceitação E2E independente (12 fluxos A–L), propagação completa em `/api/candles`, `CONTRACT_VERSION = "1.1.0-front-o"` | **Integrada em runtime** (`main.py`, `front_n`, `frontend/app.js`) | Sem teste visual em navegador real na Frente O |
| **#87** | `dev/front-p-browser-visual-resilience-trace-audit-2026-12-26` | `74f82cc` | `dev/front-o-...` (#86) | `OPEN / DRAFT` / `MERGEABLE` | 9 (`+1750/-23`) | 3 (`test_front_p_trace_resilience.py`, `test_front_p_resilience.mjs`, `test_front_p_browser_acceptance.mjs`) | `backend-tests:SUCCESS` | Estende `front_n/o` | **0 conflitos** | Validação visual em Chrome real (3 viewports), 16 cenários resiliência A–P, hardening `acceptPayloadDecisions` e `trace_id` (500 volátil) | **Integrada em runtime** (`main.py`, `front_n`, `frontend/app.js`, `frontend/app.css`) | Persistência durável de `trace_id` fora de escopo (volátil em RAM) |

---

## 4. Grafo de Dependências da Cadeia

```text
origin/main (a2540ccfb1d8)
  └─ ... (histórico acumulado de 486 commits até a Frente P; merge-tree vs origin/main = 0 conflitos)
      └─ PR #72 (af06b32, dev/titan-pr37-71-consolidation-audit-2026-12-26)
          └─ PR #73 (53e0beb, Post-PR72 Closure: neon_persistence_guard + PR #38 candles) [RUNTIME]
              └─ PR #74 (a7e7d8a, Frente B: Calibration & Selective Abstention) [OFFLINE RESEARCH]
                  └─ PR #75 (5d4aa72, Frente C: 10-Engine OOS & LOSS Diagnosis) [OFFLINE RESEARCH]
                      └─ PR #76 (05c7150, Frente D: XGlobal Matrix, Neon Offline & Ledger) [OFFLINE RESEARCH]
                          └─ PR #77 (029a1fe, Frente E: Consolidated B-D Audit & Staging Plans) [OFFLINE RESEARCH]
                              └─ PR #78 (4666f7f, Frente G: Independent M1/M5/M15 Edge & LOSS) [OFFLINE RESEARCH]
                                  └─ PR #79 (91f257f, Frente H: Microstructure & Orderflow H1-H8) [OFFLINE RESEARCH]
                                      └─ PR #80 (7aa8f23, Frente I: H5 Persistence & Generalization) [OFFLINE RESEARCH]
                                          └─ PR #81 (18ef90b, Frente J: Economic Feasibility Frontier) [OFFLINE RESEARCH]
                                              └─ PR #82 (b845d9f, Frente K: Opportunity & Magnitude Prediction) [OFFLINE RESEARCH]
                                                  └─ PR #83 (a19ca58, Frente L: Experimental Falsification + L-D1/D2/D3) [OFFLINE RESEARCH]
                                                      └─ PR #84 (08e86d4, Frente M: 5 Domains & Free Evidence Matrix) [RUNTIME VIA N]
                                                          └─ PR #85 (913bf1b, Frente N: Operational Contract & UI Safety) [RUNTIME]
                                                              └─ PR #86 (69d32db, Frente O: Independent E2E Acceptance) [RUNTIME]
                                                                  └─ PR #87 (74f82cc, Frente P: Real Chrome Visual, Resilience & trace_id) [RUNTIME]
                                                                      └─ PR DRAFT Frente Q (Consolidação, Checkout Limpo & Release Readiness)
```

**Constatação arquitetural crítica:** a cadeia é 100% linear (`base_is_ancestor_of_head = True`, `is_ancestor_of_front_p = True`, `merge_tree_clean = True` em todos os 15 elos e contra `origin/main`), porém **apenas as PRs `#73`, `#84` (via `#85`), `#85`, `#86` e `#87` compõem o runtime da aplicação**. Os módulos `front_b` a `front_l` são bibliotecas de pesquisa/auditoria offline não acopladas ao loop de produção (`main.py`/`service.py`), o que é intencional e seguro dado que nenhum motor direcional atingiu `EV_LCB_95 > 0`.

---

## 5 e 6. Checkout Limpo e Teste de Integração Acumulada

Um checkout limpo independente foi clonado em `/workspace/gb116-front-q-audit/clean-checkout` diretamente a partir da branch commitada da Frente Q (sem nenhum arquivo local não versionado) e validado integralmente:

- **Dependências (`backend/requirements.txt`):** verificado sem alterações (SHA-256 intacto), sem dependências pagas obrigatórias.
- **Inicialização do backend real:** `uvicorn` / `build_app(store=Store(tmp_sqlite))` com `TITAN_CONNECT=0` sobe sem erros, sem depender de arquivos externos, credenciais novas, serviços pagos ou resposta da XGlobal.
- **Endpoints verificados:** `/healthz`, `/api/state`, `/api/domain-contract`, `/api/probabilities`, `/api/candles`, `/api/decisions`, `/api/decisions/validate`, `/api/domain-contract/guard` (HTTP 403), `/api/traces`, `/api/traces/{trace_id}` (HTTP 400/404), `/api/bridge/status` (`real_broker_orders_from_backend = 0`).
- **Contrato operacional e 5 domínios:** propagados integralmente com `CONTRACT_VERSION = "1.1.0-front-o"`, `.OTC` preservado, custos desconhecidos bloqueados, caminhos de execução bloqueados e `DECISION = "AGUARDAR"`.
- **Inicialização do frontend e navegador real:** servidos localmente em `127.0.0.1` e validados em Google Chrome `157.0.8103.78` no checkout limpo.
- **Limitação de reprodutibilidade documentada honestamente:** 15 referências em testes antigos (Ciclos 91–140, Frentes C, H, I, K) apontam para artefatos locais sob `/workspace/gb70-audit/union_obs.json`, `/workspace/titan-archive/...`, ou `/workspace/gb107-front-h-data/...`. Esses testes usam `skipif` / `pytest.skip` quando os artefatos locais não estão montados (como no CI remoto do GitHub Actions), portanto a suíte **passa integralmente em qualquer máquina limpa**, mas os 9 testes específicos de artefatos locais são ignorados fora da máquina de auditoria.

---

## 7. Regressão Consolidada e Auditoria da Qualidade dos Testes

- **Inventário:** 70 arquivos `backend/tests/test_*.py` (incluindo o novo `test_front_q_consolidated_integration.py`) e 5 suítes JS (`test_front_n_ui_contract.mjs`, `test_front_o_e2e_acceptance.mjs`, `test_front_p_resilience.mjs`, `test_front_p_browser_acceptance.mjs`, `test_front_q_product_acceptance.mjs`).
- **Testes removidos ou enfraquecidos:** **0**. Contagem estritamente crescente ao longo de todas as PRs `#73–#87` → Frente Q (`1071` na Frente P → `1076 passed, 1 skipped, 0 failed` localmente na Frente Q).
- **Testes duplicados:** apenas **3 nomes de função repetidos** em arquivos distintos com propósitos independentes (`test_wrong_password_is_401` em `test_auth.py` e `test_bridge_routes.py`; `test_anti_leakage_preserved` e `test_protected_files_sha256_unchanged` em `test_cycle121_130_...` e `test_cycle131_140_...`). Nenhuma colisão real.
- **Auditoria do `1 skipped` local vs `10 skipped` no CI remoto:**
  - **Local (`1 skipped`):** exclusivamente `backend/tests/test_neon_staging_integration.py:55::test_real_neon_isolated_staging_roundtrip_opt_in`, que exige autorização humana explícita (`TITAN_RUN_NEON_STAGING_TESTS=1` + `TITAN_NEON_STAGING_URL`). **Não mascara nenhuma falha.**
  - **CI Remoto (`10 skipped`):** o mesmo teste opt-in Neon + 9 testes que verificam artefatos locais fora do Git (`/workspace/gb70-audit/union_obs.json`, `/workspace/titan-archive/...`).
- **Fixtures sintéticas vs código real:** testes de contrato, HTTP, resiliência UI e navegador real exercitam o **código real** (`build_app`, `main.py`, `front_n_operational_domain_contract.py`, `frontend/app.js`, `frontend/app.css`) usando fixtures determinísticas de teste de software — **nunca usadas como evidência preditiva**.
- **Observação de qualidade de teste:** `backend/tests/test_bridge_routes.py::test_protected_files_untouched` valida que `git diff --name-only HEAD` e `git ls-files --others` estejam limpos, exigindo árvore commitada limpa para passar.

---

## 8. Testes em Navegador Real

Executado no repositório principal e no **checkout limpo** (`/workspace/gb116-front-q-audit/clean-checkout`) com **Google Chrome `157.0.8103.78`** (`--headless=new`, CDP nativo em Node `v24.24.0`):

- `desktop-1440x900`: **PASS** (`overlaps = 0`, `overflowX = -15px`)
- `mobile-390x844`: **PASS** (`overlaps = 0`, `overflowX = 0px`)
- `mobile-360x740`: **PASS** (`overlaps = 0`, `overflowX = 0px`)
- `reload` (`Page.reload` sem cache): **PASS**
- `radar` (`#view-radar`): **PASS**
- `delayedApi350ms` (latência artificial 350 ms): **PASS**
- `apiUnavailable500` (HTTP 500 → `AGUARDAR`, `API_UNAVAILABLE`, `trace_id = AUSENTE`): **PASS**

---

## 9. Auditoria de Funcionalidade do Produto (16 Itens × 5 Níveis de Evidência)

Legenda: **1** = Implementada | **2** = Testada automaticamente | **3** = Testada em navegador real | **4** = Testada com dados reais somente leitura | **5** = Ainda não comprovada (lacuna específica).

| # | Funcionalidade | 1. Impl. | 2. Auto | 3. Chrome Real | 4. Dados Reais RO | 5. Lacuna / Ainda Não Comprovada |
|---|---|---|---|---|---|---|
| 1 | Inicialização | Sim | Sim | Sim | Parcial (offline/local) | Boot pós-merge em produção Render (proibido nesta frente) |
| 2 | Carregamento de dados | Sim | Sim | Sim | Parcial (Binance/arquivo dev) | Feed ao vivo contínuo validado em produção para 5 domínios |
| 3 | Atualização de candles | Sim | Sim | Sim | Parcial (M1 histórico) | Reconexão longa WS real sob quedas prolongadas |
| 4 | Identificação do mercado | Sim | Sim | Sim | Sim (regras canônicas) | Feed ao vivo multi-mercado além de OTC/Binance |
| 5 | Identificação do ativo (`.OTC`) | Sim | Sim | Sim | Sim | — (preservação `.OTC` comprovada em backend + Chrome) |
| 6 | Timeframe | Sim | Sim | Sim | Sim (M1/M5/M15) | — |
| 7 | Horizonte | Sim | Sim | Sim | Sim | — |
| 8 | Painel de probabilidades | Sim | Sim | Sim | Parcial (contrato) | Probabilidades calibradas com `EV_LCB_95 > 0` em produção |
| 9 | Radar | Sim | Sim | Sim | Parcial (contrato) | Stress visual com alta frequência real em produção |
| 10 | Decisão operacional (`AGUARDAR`) | Sim | Sim | Sim | Sim | Decisão direcional `COMPRAR/VENDER` **bloqueada por falta de edge** |
| 11 | Motivo de abstenção | Sim | Sim | Sim | Sim | — |
| 12 | Custos | Sim | Sim | Sim | Parcial (`CRYPTO_FUTURES` 2024) | Custos reais/spread histórico em 4 domínios + slippage L2+ |
| 13 | Validação de domínio | Sim | Sim | Sim | Sim | Nenhum domínio possui status `AUTHORIZED` |
| 14 | `trace_id` | Sim | Sim | Sim | Sim (volátil) | Persistência durável pós-restart e acima de 500 registros |
| 15 | Estado de indisponibilidade | Sim | Sim | Sim | Parcial (simulado HTTP 500) | Queda real de rede/Render em produção |
| 16 | Extensão Tampermonkey | Sim | Sim (RO) | Não (extensão externa) | Não (sem sessão real) | Execução real da extensão no browser do usuário (somente leitura preservado) |

---

## 10. Auditoria Consolidada da Qualidade Preditiva (Frentes B–M, Sem Uso do Holdout)

> **Regra obrigatória:** nenhum resultado foi otimizado ou selecionado sobre o holdout (`HOLDOUT = FROZEN_AND_UNTOUCHED`). Correlação ou AUC nunca comprovam vantagem financeira. Aprovação exige evidência independente, prospectiva, líquida de custos e com `EV_LCB_95 > 0`.

| Campo | `CRYPTO_FUTURES` | `CRYPTO_SPOT` | `FX_SPOT` | `CONVENTIONAL_OTHER` | `XGLOBAL_OTC` |
|---|---|---|---|---|---|
| **1. Evidência disponível** | Parcial (Frentes H–M, 2024-01/03 com L1 book + 2026-12 sem book) | Parcial OHLCV/trades (Frentes H–M); sem book histórico | `INSUFFICIENT_EVIDENCE` (apenas fixing diário) | `INSUFFICIENT_EVIDENCE` (apenas diário/5d restrito) | Histórico dev M1/M5/M15 sem bid/ask (Frentes B, C, G) |
| **2. Origem dos dados** | Binance Public Data Vision UM Futures (`data.binance.vision`) | Binance Public Data Vision Spot, Bybit, Kraken | ECB Eurofxref, FRED (`DEXUSEU`); Dukascopy/TrueFX/HistData bloqueados por licença | Stooq (timeout), Yahoo Finance (`LICENSE_BLOCKED`) | Arquivo local `dev < 43.586` (`/workspace/titan-archive/m1/*.csv`), 10 ativos OTC |
| **3. Cobertura** | `BTCUSDT`, `ETHUSDT`, `SOLUSDT`: 4.320 M1 (2024-01) + 2.880 M1 (2024-03) + 7.200 M1 (2026-12) | `BTCUSDT`, `ETHUSDT`, `SOLUSDT`: 7.200 M1 (2026-12-16..20) | Diário apenas (não executável intraday) | Diário / 5 dias apenas | 10 ativos × 43.586 barras M1 = 435.860 barras (`dev`, 2026-11-11..12-11) |
| **4. Timeframes estudados** | M1, M5, M15 (horizontes h1–h15) | M1, M5, M15 (pesquisa apenas) | Nenhum intraday válido | Nenhum intraday válido | M1 (`342.723` OOS), M5 (`69.201` OOS), M15 (`23.101` OOS) |
| **5. Resultados direcionais** | `H5` BTC 2024-01: WR `53,37%`, AUC `0,5394`; BTC 2024-03: WR `53,84%`, AUC `0,5524` (reprodução exata `abs_diff=0`) | `DATA_BLOCKED` para decisão direcional executável | `INSUFFICIENT_EVIDENCE` | `INSUFFICIENT_EVIDENCE` | WR OOS ~`49,8%–50,2%` (breakeven payout 80% = `55,56%`); `0/10` motores promovidos |
| **6. Custos considerados** | Taxa VIP0 `10 bps` RT + spread L1 real (`~0,025 bps` BTC 2024); slippage L2+ `UNKNOWN` | Taxa VIP0 `20 bps` RT; spread histórico `UNKNOWN` (`bookTicker` 404) | `UNKNOWN` | `UNKNOWN` | Payout/custos oficiais `UNKNOWN` (`0/8` docs XGlobal, `0/30` recibos) |
| **7. EV líquido** | **Negativo** (ex.: BTC H5 2024-01 bruto `+0,14 bps`, líquido **`-9,89 bps`**; `EV_80 = -0,0393`) | `DATA_BLOCKED` (não calculável sem spread histórico) | `DATA_BLOCKED` | `DATA_BLOCKED` | **Negativo** sob payout 80% em todos os 10 motores e 3 timeframes |
| **8. `EV_LCB_95`** | **`-0,0697` (< 0)** em H5 BTC 2024-01; **nenhum ativo/horizonte > 0** | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | **`< 0`** em 100% das combinações testadas (Frentes B, C, G) |
| **9. Estabilidade temporal** | Sinal de magnitude/volatilidade persiste (`R² +0,018..+0,089`), mas retorno líquido permanece negativo em 2024-01 e 2024-03; 2026 sem L1 book | Não comprovada | Não comprovada | Não comprovada | Instável/ruído (`~62%–64%` regime CHOP em M1) |
| **10. BH/FDR + Bonferroni** | **0 sobreviventes** com `EV_LCB_95 > 0` | Não aplicável (`DATA_BLOCKED`) | Não aplicável (`DATA_BLOCKED`) | Não aplicável (`DATA_BLOCKED`) | **`0/21` sobreviventes BH/FDR** e **`0/21` Bonferroni** com `EV_LCB_95 > 0` |
| **11. Limitações** | `bookTicker` gratuito descontinuado após 2024-03 (404); sem L2+/latência real de fill; custos VIP0 > retorno bruto | Sem `bookTicker` histórico público gratuito | Sem fonte gratuita intraday com bid/ask e licença clara | Sem fonte gratuita intraday com bid/ask e licença clara | Sem bid/ask, sem recibos oficiais, sem prova de liquidação, `XGLOBAL_DEPENDENCY_ENABLED=False` |
| **12. Estado de autorização** | **`INSUFFICIENT_EVIDENCE` — NÃO AUTORIZADO (`AGUARDAR`)** | **`INSUFFICIENT_EVIDENCE` / `DATA_BLOCKED` — NÃO AUTORIZADO (`AGUARDAR`)** | **`INSUFFICIENT_EVIDENCE` / `DATA_BLOCKED` — NÃO AUTORIZADO (`AGUARDAR`)** | **`INSUFFICIENT_EVIDENCE` / `DATA_BLOCKED` — NÃO AUTORIZADO (`AGUARDAR`)** | **`INSUFFICIENT_EVIDENCE` / `DATA_BLOCKED` — NÃO AUTORIZADO (`AGUARDAR`)** |

---

## 11. Matriz Única de Pendências (10 Categorias × 7 Campos)

| ID | Categoria | Descrição | Evidência | Gravidade | Dependências | Critério Objetivo de Resolução | Estado |
|---|---|---|---|---|---|---|---|
| **Q-01** | Engenharia concluída | Contrato operacional de 16 campos, isolamento dos 5 domínios, preservação `.OTC`, bloqueio de execução e testes E2E/resiliência/Chrome real | PRs `#85–#87` + Frente Q (1076 testes Python, 5 suítes JS, Chrome 157 PASS) | Baixa (concluída) | Nenhuma | Mantido verde em regressão local e CI remoto | **CONCLUÍDO** |
| **Q-02** | Engenharia parcialmente concluída | Módulos `front_b`–`front_l` existem apenas como bibliotecas offline; integração de motor preditivo no runtime não existe | Auditoria estática de imports (`main.py`/`service.py` só importam `front_n`) | Média | Evidência preditiva positiva (Q-07) | Integrar apenas se surgir hipótese com `EV_LCB_95 > 0` líquido de custos | **PARCIAL (BLOQUEADO POR EVIDÊNCIA)** |
| **Q-03** | Integração não comprovada | Cadeia de 16 PRs DRAFT (`#72–#87` + Q) nunca foi mergeada na `main` nem validada em deploy/restart real no Render | `git rev-list origin/main..HEAD = 486` commits; todas PRs `OPEN/DRAFT` | Alta | Aprovação humana de merge e janela de deploy | Merge ordenado em `main` + smoke test pós-deploy em staging/produção | **PENDENTE (PROIBIDO NESTA FRENTE)** |
| **Q-04** | Interface não comprovada | Extensão Tampermonkey real em navegador com sessão de usuário e renderização sob tráfego live contínuo não foram testadas | Testes de browser usaram servidor local isolado e mocks de API | Média | Sessão controlada somente leitura autorizada | Teste end-to-end somente leitura com extensão real sem envio de ordens | **PENDENTE** |
| **Q-05** | Observabilidade limitada | Registro de `trace_id` é estritamente volátil em RAM (`max_entries=500`, FIFO); reinicializações e eviction apagam histórico | `get_trace_registry_metadata()`: `IN_MEMORY_VOLATILE`, `persistent=False` | Alta (para auditoria de produção) | Autorização de persistência (fora de escopo em Q) | Implementar persistência append-only durável (ver Seção 12) | **PENDENTE (FORA DE ESCOPO EM Q)** |
| **Q-06** | Qualidade de dados insuficiente | Ausência de bid/ask histórico gratuito em `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC` e em `CRYPTO_FUTURES` pós-2024-03 | Sonda HTTP real de 15 fontes na Frente M (`bookTicker` 404) | Crítica | Fonte de dados com licença clara e microestrutura L1/L2 | Obter histórico auditável com bid/ask, timestamps e procedência verificável | **BLOQUEADO** |
| **Q-07** | Evidência preditiva insuficiente | Nenhum dos 5 domínios atingiu `EV_LCB_95 > 0` líquido de custos com sobrevivência BH/FDR e Bonferroni | Frentes B–M: `0/10` motores OTC, H5 Futures `-9,89 bps` líquido (`EV_LCB_95=-0,0697`) | **Crítica (Bloqueador de Release Operacional)** | Q-06 e Q-08 | Estudo independente prospectivo com `EV_LCB_95 > 0` líquido de custos e estabilidade | **BLOQUEADO (`INSUFFICIENT_EVIDENCE`)** |
| **Q-08** | Custos desconhecidos | Custos totais (spread histórico, slippage L2+, taxas/payouts reais) desconhecidos em 4 domínios e incompletos (sem L2+) em `CRYPTO_FUTURES` | Matriz de custos da Frente M e contratos `COST_UNKNOWN`/`COST_DATA_BLOCKED` | Crítica | Q-06 | Modelagem empírica de custos totais comprovada por dados reais de execução/book | **BLOQUEADO** |
| **Q-09** | Segurança e governança | Travas de segurança ativas (`REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, 5 SHA-256 intactos, holdout congelado) | `test_front_q_consolidated_integration.py` + verificação SHA-256 antes/depois | Baixa (sob controle) | Preservação contínua em CI | Manter 100% das travas até aprovação formal de todos os critérios | **CONCLUÍDO / ATIVO** |
| **Q-10** | Pendências externas proibidas ou não necessárias | Documentação/recibos XGlobal (`0/8` docs, `0/30` recibos), Neon staging real opt-in (`TITAN_RUN_NEON_STAGING_TESTS=1`), feeds pagos | Regras de governança (`XGLOBAL_DEPENDENCY_ENABLED=False`, `PAID_MANDATORY_DEPENDENCY=False`) | Informativa | Decisão externa/humana futura (não obrigatória para governança offline) | Não bloquear validação técnica offline por dependências proibidas | **FORA DE ESCOPO / PROIBIDO** |

---

## 12. Auditoria de Observabilidade (Limite Volátil de 500 Registros de `trace_id`)

Auditado empiricamente em `backend/app/front_n_operational_domain_contract.py` e validado em `backend/tests/test_front_q_consolidated_integration.py`:

- **O que pode ser reconstruído enquanto em memória:** até **500 decisões mais recentes** no processo atual (`OrderedDict` protegido por `_TRACE_REGISTRY_LOCK`), contendo todos os 16 campos canônicos (`market_domain`, `contract_type`, `symbol`, `timeframe`, `horizon`, `data_source`, `source_timestamp`, `available_timestamp`, `decision_timestamp`, `cost_status`, `market_validation_status`, `decision`, `decision_reason`, `trace_id`, `candle_status`, `contract_version`), além de metadados de colisão (`collision_detected`, `collision_count`).
- **O que desaparece após reinicialização:** **100% dos registros** (`storage_mode = "IN_MEMORY_VOLATILE"`, `persistent = False`). Qualquer consulta posterior a `GET /api/traces/{trace_id}` retorna HTTP `404`.
- **O que acontece após eviction FIFO:** ao inserir o registro `501`, o registro mais antigo é descartado imediatamente e irreversivelmente (`_TRACE_EVICTED_COUNT` é incrementado). Em 10 ativos operando em M1 (10 decisões/minuto), a janela de retenção é de apenas **~50 minutos**.
- **Quais informações não podem ser recuperadas:** histórico pós-restart, decisões mais antigas que a janela de 500 entradas, payload bruto original pré-normalização caso não tenha sido logado externamente, e correlação multi-worker (se houver mais de 1 processo uvicorn).
- **Consequências para auditoria e investigação de incidentes:** suficiente para depuração imediata em ambiente isolado e demonstração do contrato, mas **insuficiente para trilha de auditoria regulatória, análise post-mortem após crash/restart ou reconciliação histórica de decisões**.
- **Alternativas arquiteturais futuras (documentadas apenas — NÃO implementadas nesta frente):**
  1. **Append-only JSONL rotacionado com hash encadeado (SHA-256)** em volume persistente dedicado, mantendo o cache de 500 entradas em RAM para leitura rápida.
  2. **Tabela dedicada `decision_traces` em PostgreSQL/Neon isolado** (com índice em `trace_id`, `symbol`, `decision_timestamp` e política de retenção/particionamento), ativada somente após aprovação humana de infraestrutura.
  3. **Exportação estruturada assíncrona (OpenTelemetry / log sink JSON)** para observabilidade centralizada sem acoplar o caminho crítico de decisão ao banco de dados.

---

## 13. Guia de Reprodutibilidade em Ambiente Limpo

Procedimento **efetivamente executado e comprovado** em `/workspace/gb116-front-q-audit/clean-checkout`:

### Pré-requisitos e Versões Verificadas
- **SO:** Linux x86_64
- **Git:** `2.47.3`
- **Python:** `3.13.5` (CI remoto usa `3.14`) + `pytest 9.2.0`
- **Node.js:** `v24.24.0`
- **Navegador (opcional para teste visual real):** Google Chrome `157.0.8103.78` (`/usr/bin/google-chrome`)
- **Credenciais / Serviços Pagos / XGlobal:** **Nenhum necessário.**

### Sequência Exata de Comandos
```bash
# 1. Checkout limpo na branch da Frente Q
git clone --branch dev/front-q-consolidated-integration-release-readiness-2026-12-26 --single-branch https://github.com/davicruel2003-dev/Titan.git clean-checkout
cd clean-checkout

# 2. Instalar dependências existentes (sem alterar backend/requirements.txt)
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt pytest==9.2.0

# 3. Validar sintaxe e suítes JavaScript + navegador real (Chrome headless)
node --check frontend/app.js
node --check frontend/sw.js
node frontend/test_front_n_ui_contract.mjs
node frontend/test_front_o_e2e_acceptance.mjs
node frontend/test_front_p_resilience.mjs
node frontend/test_front_q_product_acceptance.mjs
node frontend/test_front_p_browser_acceptance.mjs

# 4. Executar suíte completa Python (sem conexão externa)
PYTHONPATH=backend APP_PASSWORD=teste-limpo-sem-segredo TITAN_CONNECT=0 .venv/bin/pytest -q backend/tests

# 5. (Opcional) Inicializar backend isolado localmente
PYTHONPATH=backend APP_PASSWORD=teste-limpo-sem-segredo TITAN_CONNECT=0 .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8089
```

### Resultado Esperado e Limitações
- **JS + Chrome real:** 100% PASS em todas as 5 suítes JS e 3 viewports (`1440×900`, `390×844`, `360×740`).
- **Python:** `0 failed` (`1076 passed, 1 skipped` na máquina com artefatos de auditoria montados; `~1067 passed, 10 skipped` em runner limpo sem `/workspace/gb70-audit` e `/workspace/titan-archive`).
- **Limitação explícita:** o teste de Neon staging real (`test_neon_staging_integration.py`) permanece `skipped` por design opt-in, e os 9 testes de artefatos locais fazem `skip` quando os arquivos externos não existem no ambiente.

---

## 14. Integridade dos Cinco Arquivos Protegidos (SHA-256 Antes e Depois)

Todos verificados 100% idênticos antes e depois da Frente Q:

| Arquivo Protegido | SHA-256 Esperado e Verificado | Status |
|---|---|---|
| `backend/app/http_auth.py` | `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` | **INTACTO** |
| `render.yaml` | `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` | **INTACTO** |
| `backend/requirements.txt` | `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` | **INTACTO** |
| `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json` | `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` | **INTACTO** |
| `/workspace/gb70-audit/union_obs.json` | `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` | **INTACTO** |

---

## 15. Estado de Todas as Travas Obrigatórias

- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- **`DECISION = AGUARDAR`**

---

## 16. Decisão Final e Respostas Definitivas (Seção 14)

1. **O que está realmente construído?**
   Uma arquitetura de governança, contrato operacional de 16 campos, isolamento dos 5 domínios de mercado, proteção visual/temporal de frontend validada em Chrome real, bloqueio hard de execução (`REAL_ORDERS=0`), registro volátil de `trace_id` (500 entradas), e um corpo completo de auditoria científica offline (Frentes B–M) sobre dados históricos e microestrutura pública.
2. **O que funciona quando as PRs são combinadas?**
   A cadeia `#73–#87` + Frente Q combina-se linearmente sem um único conflito (`merge-tree` limpo inclusive contra `origin/main`), inicializa backend e frontend sem dependências externas/pagas/XGlobal, expõe todos os endpoints esperados e passa em 100% dos testes Python, JS e Chrome real mantendo `AGUARDAR`.
3. **O que foi testado em ambiente limpo?**
   Checkout limpo em `/workspace/gb116-front-q-audit/clean-checkout` com boot real do backend, verificação de endpoints, suíte completa Python, todas as 5 suítes JS e validação visual/resiliência em Google Chrome `157.0.8103.78` (3 viewports + reload + radar + atraso 350 ms + HTTP 500).
4. **O que ainda não foi comprovado?**
   (a) Qualquer vantagem preditiva líquida de custos (`EV_LCB_95 > 0`) em qualquer dos 5 domínios; (b) custos reais completos (spread histórico/L2+/slippage) em 4 domínios e L2+ em `CRYPTO_FUTURES`; (c) persistência durável de `trace_id` após restart/eviction; (d) merge real na `main`, deploy em staging/produção e teste live somente leitura da extensão Tampermonkey.
5. **Quais pendências impedem a liberação do produto?**
   Para **liberação operacional/financeira**: bloqueio crítico em `Q-06` (dados/microestrutura), `Q-07` (`EV_LCB_95 <= 0` em todos os domínios) e `Q-08` (custos desconhecidos). Para **liberação como ferramenta somente-observação/governança (`AGUARDAR`)**: `Q-03` (merge ordenado e validação em staging) e `Q-05` (persistência durável de `trace_id`).
6. **Existe alguma evidência preditiva independente de vantagem líquida?**
   **NÃO.** Em todos os 5 domínios o veredito consolidado é **`INSUFFICIENT_EVIDENCE`** (ou `DATA_BLOCKED`). Os testes verdes comprovam integridade de engenharia e governança, **não** assertividade ou lucratividade.
7. **Quais são os próximos passos mínimos e necessários?**
   (1) **Não** habilitar operações reais nem criar novos motores especulativos; (2) se o objetivo for apenas consolidar a plataforma em modo observação/governança (`AGUARDAR`), planejar merge controlado da cadeia e especificar persistência append-only para `trace_id`; (3) se o objetivo futuro for buscar vantagem preditiva real, resolver primeiro `Q-06` e `Q-08` (fonte de dados com bid/ask e custos auditáveis) antes de qualquer novo experimento, preservando o holdout congelado.

**`DECISION = AGUARDAR`**
