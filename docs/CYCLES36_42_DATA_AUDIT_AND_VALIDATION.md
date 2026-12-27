# Ciclos 36–42 — Auditoria de Fontes XGlobal, Viabilidade, Infraestrutura Experimental, Microestrutura e Validação Estatística

## Ciclo 36 — Auditoria Completa das Fontes de Dados XGlobal
Inspeção direta de `backend/app/xglobal.py`, `backend/app/safety.py`, `backend/app/volume_diagnostics.py`, `/workspace/titan-archive/m1/*.csv` e `/workspace/gb70-audit/union_obs.json`:

- **REST (`https://symbol-prices-aggregator.mybrokerdev.com/candles` e `/symbols`, `slot=mybroker-8`)**: retorna candles OHLCV agregados (`time`, `openPrice`, `highPrice`, `lowPrice`, `closePrice`, `volume`).
- **WebSocket (`wss://symbol-ws.mybrokerdev.com/ws?slot=mybroker-8`)**: evento observado/implementado `symbol.price.update`. O parser exige `openPrice`, `highPrice`, `lowPrice`, `closePrice` e `volume` — trata-se de **microbarra OHLCV**, e **não** de ticks bid/ask nem livro de ofertas.
- **Ticks, Bid/Ask, Spread, Profundidade L2**: **NÃO documentados nem disponíveis** no feed atual.
- **Semântica de `volume`**: oficialmente **DESCONHECIDA** (`volume_diagnostics.py` e `VOLUME_SEMANTICS_STATUS = "UNKNOWN_DO_NOT_INFER_TRADED_VOLUME"`). Proibido inferir volume financeiro negociado.
- **Distinção fato vs. hipótese**: fatos comprovados limitam-se ao contrato REST/WS acima e aos 10 CSVs M1 históricos (`54.483` linhas por ativo; `dev = 43.586` estritamente `< 1797021420000`; `holdout = 10.897` congelado). Qualquer disponibilidade de ticks L1/L2 na XGlobal é **hipótese não comprovada**.

## Ciclo 37 — Viabilidade da Integração XGlobal e Perguntas ao Suporte
Nenhuma credencial foi usada nem chamada externa não autorizada foi feita. Bloqueios formais registrados:
- Ausência de documentação oficial de endpoints para o API Token informado pelo usuário.
- Ausência de especificação de escopos somente leitura, histórico de ticks, cotações bid/ask, limites de requisição (rate limits), autenticação e SLA de continuidade do WebSocket.

**Perguntas técnicas objetivas para o suporte da XGlobal:**
1. Qual é a documentação oficial (OpenAPI/PDF/portal) do API Token disponível na conta OTC?
2. O API Token oferece permissões estritamente **somente leitura** (market data) sem capacidade de envio de ordens?
3. Existe endpoint REST ou canal WebSocket oficial para **ticks individuais** com campos `bid`, `ask`, `sequence` e `event_time_ms` em UTC?
4. Há histórico de ticks/cotações disponível? Qual a retenção máxima e quais os rate limits por minuto/IP/token?
5. Qual é a semântica exata do campo `volume` retornado em `/candles` e `symbol.price.update` (tick count, volume sintético OTC ou volume negociado)?
6. Qual preço exato (bid, ask, mid ou close do feed exibido) a corretora usa como **referência oficial de liquidação** para WIN/LOSS/EMPATE em M1, M5 e M15?

## Ciclo 38 — Infraestrutura Experimental de Dados
Como não há fonte oficial documentada de ticks, implementou-se em `backend/app/market_data_infra.py` (reutilizando `quote_tick_contract.py` sem duplicação):
- `RawMarketEventEnvelope` + `canonical_payload_sha256`: preservação imutável do evento bruto, timestamps do provedor e de recebimento local, e hash SHA-256 determinístico.
- `ExperimentalDataCollector`: coletor isolado em memória (`LIVE_COLLECTION_ENABLED=False`), que detecta duplicações exatas/regressivas, lacunas de sequência, lacunas temporais, latência (min/p50/p95/max/skew negativo) e desconexões/reconexões. Recusa eventos sintéticos por padrão.
- `DeterministicQuoteTestSimulator`: rotulado explicitamente `SYNTHETIC_TEST_ONLY = True`, exclusivo para testes unitários — **nunca** utilizado em validação preditiva.

## Ciclo 39 — Pesquisa de Microestrutura
Implementados dois extratores causais em `backend/app/market_data_infra.py`:
- `extract_quote_microstructure(ticks)`: pronto para quando houver `QuoteTick` reais com bid/ask (spread, variação de spread, taxa de chegada, velocidade, aceleração, pressão direcional, razão de reversão rápida), sem inferir volume nem profundidade L2.
- `extract_ohlcv_microstructure_proxies(o, h, l, c)`: 9 proxies 100% causais em OHLC real (ignorando `volume` por semântica desconhecida). Testado OOS em `dev < 43586`:
  - **M1** (`N=88.433`): WR `50,12%`, `EV80 = -0,0979`, `AUC = 0,5003`, `q_BH = 1,0`.
  - **M5** (`N=51.871`): WR `50,22%`, `EV80 = -0,0961`, `AUC = 0,5008`, `q_BH = 1,0`.
  - **M15** (`N=17.325`): WR `50,18%`, `EV80 = -0,0968`, `AUC = 0,5042`, `q_BH = 1,0`.
  - **Conclusão**: proxies de microestrutura derivados apenas de OHLCV não geram vantagem direcional acima do breakeven (`55,56%`).

## Ciclos 40–42 — Novos Modelos Experimentais, Validação Estatística e Certificação Independente
Avaliação estritamente em `dev < 43586` (`DEV_CUTOFF_MS = 1797021420000`, **HOLDOUT congelado e intocado**), via **Purged Walk-Forward** (4 folds cronológicos, purge=30, embargo=30) nos 10 ativos OTC XGlobal e em M1, M5 e M15.
- **Verificação anti-leakage**: perturbação de `+25%` nas últimas 100 barras produziu diferença máxima `0.0` em todas as features anteriores (`zero_leakage_verified = True`).
- **39 combinações (13 modelos × 3 timeframes)** avaliadas contra os 8 critérios obrigatórios (EV80 > 0, significância BH-FDR `q < 0,05`, `>= 3/4` folds, `>= 6/10` ativos, zero leakage, `Brier < 0,25` e `ECE <= 0,05`, cobertura `>= 2%`, superioridade `+1 p.p.` sobre baselines).
- **Resultado Ciclo 42**: **0 / 39 APROVADO**, **39 / 39 AGUARDAR**.
