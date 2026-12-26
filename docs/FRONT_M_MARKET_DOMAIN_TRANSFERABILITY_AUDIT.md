# FRENTE M — Auditoria de Compatibilidade de Mercado, Evidência Gratuita e Limites de Aplicabilidade

- **Repositório:** `davicruel2003-dev/Titan`
- **Base obrigatória:** PR #83 — Frente L (`a19ca5817e5738645361d16c9474a53cac0d4470`)
- **Branch:** `dev/front-m-market-domain-transferability-free-evidence-2026-12-26`
- **Estado operacional obrigatório:** `DECISION = AGUARDAR`
- **Escopo estrito:** Nenhum novo indicador, motor direcional, filtro ou estratégia foi criado nesta frente.

---

## 1. Travas de Governança e Integridade

Todas as travas obrigatórias foram preservadas integralmente:

- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `DECISION = AGUARDAR`

Os cinco arquivos SHA-256 protegidos permaneceram 100% íntegros antes e depois das alterações:
1. `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
2. `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
3. `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
4. `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
5. `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

---

## 2. Matriz de Domínios e Evidências (Seção 3)

| Domínio | OHLCV | Trades | Bid/Ask | Spread Histórico | Profundidade | Custos Conhecidos | Simulação de Execução | Status do Domínio |
|---|---|---|---|---|---|---|---|---|
| `CRYPTO_FUTURES` | Sim | Sim | Parcial (2024-01/03) | Parcial (2024-01/03) | L1 parcial | Taxa VIP0 (10 bps RT) + L1 spread (2024); L2+/slippage UNKNOWN | Parcial (somente 2024-01/03) | `RESEARCH_VALIDATED_NEGATIVE_NET_EDGE` |
| `CRYPTO_SPOT` | Sim | Sim | Live snapshot apenas | Não (`bookTicker` HTTP 404) | Não | Taxa VIP0 (20 bps RT), spread UNKNOWN | **Bloqueada** | `DATA_BLOCKED_FOR_EXECUTION_COST` |
| `FX_SPOT` | Diário / restrito | Não | Não (fontes livres limpas) | Não | Não | UNKNOWN | **Bloqueada** | `DATA_BLOCKED` |
| `CONVENTIONAL_OTHER` | Diário / 5d restrito | Não | Não | Não | Não | UNKNOWN | **Bloqueada** | `DATA_BLOCKED` |
| `XGLOBAL_OTC` | Não | Não | Não | Não | Não | UNKNOWN | **Bloqueada** | `DATA_BLOCKED` |

> **Regra de evidência:** A existência de candles (OHLCV) nunca comprova simulabilidade de execução nem substitui dados de outro mercado.

---

## 3. Inventário de Fontes Públicas Gratuitas Investigadas (Seção 4)

Todas as 15 fontes candidatas foram verificadas tecnicamente (sonda HTTP real em 2026-12-26, licença, procedência, resolução e custos):

### 3.1 Fontes Efetivamente Utilizáveis

| Fonte | URL Pública | Mercado | HTTP | Classificação Final | Limitações |
|---|---|---|---|---|---|
| **Binance Public Data Vision — UM Futures (2024-01/03 com bookTicker)** | `https://data.binance.vision/data/futures/um/daily/` | `CRYPTO_FUTURES` | `200` | `USABLE_FOR_EXECUTION_SIMULATION` | `bookTicker` descontinuado após ~2024-04 (HTTP 404 em 2026-12); sem L2+/slippage real nem latência de fill. |
| **Binance Public Data Vision — UM Futures (2026-12 sem bookTicker)** | `https://data.binance.vision/data/futures/um/daily/aggTrades/` | `CRYPTO_FUTURES` | `200` (`bookTicker` `404`) | `USABLE_FOR_RESEARCH` | Sem spread histórico em 2026-12; retorno líquido `DATA_BLOCKED`. |
| **Binance Public Data Vision — Spot** | `https://data.binance.vision/data/spot/daily/` | `CRYPTO_SPOT` | `200` (`bookTicker` `404`) | `USABLE_FOR_RESEARCH` | Binance não publica `bookTicker` histórico de Spot; retorno líquido `DATA_BLOCKED`. |
| **Bybit Public Data (`trading/` e `spot/`)** | `https://public.bybit.com/` | `CRYPTO_FUTURES` / `CRYPTO_SPOT` | `200` | `USABLE_FOR_RESEARCH` | Diretório raiz expõe apenas `kline_for_metatrader4/`, `premium_index/`, `spot_index/`, `trading/`, `spot/` — sem orderbook/bid-ask histórico. |
| **Kraken Public REST (`/0/public/Trades`)** | `https://api.kraken.com/0/public/Trades?pair=XBTUSD` | `CRYPTO_SPOT` | `200` | `USABLE_FOR_RESEARCH` | Trades paginados com rate-limit; apenas snapshot live de book, sem spread histórico. |

### 3.2 Fontes Insuficientes ou Bloqueadas

| Fonte | Mercado | HTTP | Classificação Final | Motivo do Bloqueio |
|---|---|---|---|---|
| **OKX Public REST & Bulk CDN** | `CRYPTO_SPOT` | `200` / CDN `404` | `INSUFFICIENT_DATA` | Apenas OHLCV paginado; bulk trades CDN retornou HTTP 404; sem bid/ask histórico. |
| **Coinbase Exchange Public REST** | `CRYPTO_SPOT` | `200` | `INSUFFICIENT_DATA` | Apenas snapshot L1 live e 300 candles/req; sem arquivo histórico de bid/ask. |
| **ECB Eurofxref** | `FX_SPOT` | `200` | `INSUFFICIENT_DATA` | Fixing oficial diário (16:00 CET), sem intraday, sem bid/ask, não executável. |
| **FRED (`DEXUSEU`)** | `FX_SPOT` | `200` | `INSUFFICIENT_DATA` | Taxa diária NY Fed (1 ponto/dia), sem intraday, sem bid/ask, não executável. |
| **Stooq CSV** | `CONVENTIONAL_OTHER` | `timeout (0)` | `INSUFFICIENT_DATA` | OHLC diário apenas, sem bid/ask, timeout na sonda HTTP. |
| **Dukascopy Public Datafeed (`.bi5`)** | `FX_SPOT` | `timeout (0)` | `LICENSE_BLOCKED` | Timeout na sonda HTTP direta + termos restringem redistribuição/uso comercial + custos de terceiros desconhecidos. |
| **TrueFX** | `FX_SPOT` | `200` (home) | `LICENSE_BLOCKED` | Exige criação de conta e aceitação de termos (proibido pela Seção 4). |
| **HistData** | `FX_SPOT` | `200` (home) | `LICENSE_BLOCKED` | Download manual via formulário web, procedência de corretora não auditada, termos restritivos e custos desconhecidos. |
| **Yahoo Finance Chart API** | `CONVENTIONAL_OTHER` | `200` | `LICENSE_BLOCKED` | API não oficial restrita a uso pessoal não comercial; 1m limitado a ~5–7 dias e sem bid/ask. |
| **XGlobal OTC** | `XGLOBAL_OTC` | `N/A` | `DATA_BLOCKED` | Nenhuma fonte pública independente existe; `XGLOBAL_DEPENDENCY_ENABLED = False`. |

---

## 4. Matriz de Transferência de Evidências (Seção 5)

| Resultado (Frentes H–L) | Mercado Original | Domínios Reutilizáveis | Exige Reteste | Transferência Proibida |
|---|---|---|---|---|
| **H5 Microestrutura (WR ~53,1–53,8% bruto, EV líquido negativo)** | `CRYPTO_FUTURES` | `CRYPTO_FUTURES` | `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` | `XGLOBAL_OTC` |
| **Spread L1 Binance (0,02–0,46 bps)** | `CRYPTO_FUTURES` | `CRYPTO_FUTURES` | — | `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC` |
| **Taxa Taker VIP0 Binance (10/20 bps RT)** | `CRYPTO_FUTURES` | `CRYPTO_FUTURES` | — | `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC` |
| **Microestrutura Crypto Spot (sem book)** | `CRYPTO_SPOT` | `CRYPTO_SPOT` | — | `CRYPTO_FUTURES`, `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC` |
| **Economia Linear Futuros vs Opção Binária (80% -> 55,56% BE)** | `CRYPTO_FUTURES` | `CRYPTO_FUTURES` | — | `XGLOBAL_OTC` |
| **AUC de Previsão de Magnitude (`|r|`)** | `CRYPTO_FUTURES` | `CRYPTO_FUTURES`, `CRYPTO_SPOT` (apenas magnitude!) | `FX_SPOT`, `CONVENTIONAL_OTHER` | `XGLOBAL_OTC` (e **nunca** como direção em nenhum domínio) |
| **Metodologia Estatística e Travas Causais (PWF, embargo, BH/FDR, MBB)** | Agnóstico de domínio | `CRYPTO_FUTURES`, `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` | — | Não substitui evidência empírica de domínio; `XGLOBAL_OTC` permanece bloqueado |

---

## 5. Matriz de Capacidade do TITAN — 11 Funcionalidades × 5 Domínios (Seção 7)

| Funcionalidade | `CRYPTO_FUTURES` | `CRYPTO_SPOT` | `FX_SPOT` | `CONVENTIONAL_OTHER` | `XGLOBAL_OTC` |
|---|---|---|---|---|---|
| 1. Coleta e validação de dados | `VALIDATED` | `VALIDATED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 2. Construção de candles | `VALIDATED` | `VALIDATED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 3. Análise de tendência | `RESEARCH_ONLY` | `RESEARCH_ONLY` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 4. Previsão de magnitude | `RESEARCH_ONLY` | `RESEARCH_ONLY` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 5. Previsão direcional | `INSUFFICIENT_EVIDENCE` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 6. Calibração | `RESEARCH_ONLY` | `RESEARCH_ONLY` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 7. Detecção de oportunidades | `INSUFFICIENT_EVIDENCE` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 8. Cálculo econômico | `VALIDATED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 9. Simulação de execução | `RESEARCH_ONLY` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 10. Diagnóstico de LOSS | `RESEARCH_ONLY` | `RESEARCH_ONLY` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |
| 11. Decisão `COMPRAR`/`VENDER`/`AGUARDAR` | `INSUFFICIENT_EVIDENCE` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` |

---

## 6. Auditoria do Contrato Operacional e Segurança de Produto (Seções 6 e 10)

A inspeção estática do código real (`backend/app/service.py`, `backend/app/candles.py` e `frontend/app.js`) constatou:

1. **Ativos na UI:** `frontend/app.js` declara 10 símbolos `.OTC` (`BTCUSDT.OTC`, `EURUSD.OTC`, etc.), todos pertencentes ao domínio `XGLOBAL_OTC`, enquanto toda a evidência histórica das Frentes H–L provém de `Binance Public Data Vision` (`CRYPTO_FUTURES` / `CRYPTO_SPOT`).
2. **Comportamento seguro existente:** A UI usa `AGUARDAR` como padrão (`decision.signal || "AGUARDAR"`) e desabilita o botão de operação quando `suggestion === "AGUARDAR"`, sem tratar `AGUARDAR` como erro de sistema.
3. **Lacunas documentadas no runtime atual (sem mudanças visuais amplas nesta frente):**
   - `service.py` e `frontend/app.js` ainda não propagam explicitamente `market_domain` (entre os 5 domínios canônicos) nem `contract_type` / `cost_status` na payload de decisão.
   - O helper de rótulo curto em `frontend/app.js` faz `symbol.replace(".OTC", "")`, o que pode obscurecer visualmente que o ativo é OTC.
4. **Guardas executáveis entregues na Frente M:** `identify_operational_domain()`, `evaluate_operational_decision()` e `validate_ui_decision_payload()` impõem obrigatoriamente `AGUARDAR` em qualquer ambiguidade de símbolo/mercado, custo desconhecido ou domínio `DATA_BLOCKED`.

---

## 7. Portão de Novas Oportunidades de Pesquisa (Seção 9)

Nenhum dos 5 domínios passa simultaneamente nos 7 critérios obrigatórios da Seção 9 para abrir uma nova linha de motor direcional com fontes gratuitas:
- `CRYPTO_FUTURES`: passa nos critérios 1–6 (nas janelas 2024 com L1 book), mas falha no critério 7 (as Frentes H–L já exauriram a hipótese direcional taker M1–M15 sob VIP0 com EV líquido negativo).
- `CRYPTO_SPOT`: falha no critério 5 (spread histórico ausente — `bookTicker` HTTP 404).
- `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC`: falham nos critérios 1–7 por ausência de fonte gratuita, sem conta e com licença clara que forneça bid/ask intraday e custos executáveis.

---

## 8. Testes Executados e Evidências Reproduzíveis

- **Módulo implementado:** `backend/app/front_m_market_domain_transferability.py`
- **Suíte de testes da Frente M:** `backend/tests/test_front_m_market_domain_transferability.py` (16 testes, cobrindo integralmente os 14 testes comportamentais obrigatórios da Seção 11 + integridade da matriz 11×5, auditoria do codebase e relatório completo).
- **Artefato reproduzível fora do Git:** `/workspace/gb112-front-m-audit/results.json` (gerado por `/workspace/gb112-front-m-audit/run_front_m_audit.py`).

---

## 9. Recomendações Técnicas e Decisão Final

1. **Nunca** transferir resultados, spreads, taxas ou calibrações de `CRYPTO_FUTURES` (Binance) para `CRYPTO_SPOT`, `FX_SPOT`, `CONVENTIONAL_OTHER` ou `XGLOBAL_OTC`.
2. **Não** criar novos motores direcionais ou indicadores para preencher lacunas de dados em domínios `DATA_BLOCKED`.
3. Antes de qualquer evolução futura de UI/runtime, propagar `market_domain`, `contract_type`, `data_origin` e `cost_status` em `service.py` e remover o stripping visual de `.OTC` em `frontend/app.js`.
4. **Decisão Operacional Final:** **`DECISION = AGUARDAR`**.
