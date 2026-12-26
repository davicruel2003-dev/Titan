# TITAN VISION AI — Plano de Aquisição de Dados de Microestrutura (Frente E)

> **REGRA DE OURO:** **NUNCA presumir que preços de mercado convencional (Spot/FX/Futuros) representam preços de liquidação OTC da XGlobal.** Qualquer fonte convencional que alegue equivalência de liquidação com OTC é automaticamente rejeitada (`INVALID_SETTLEMENT_EQUIVALENCE_CLAIM`). `LIVE_COLLECTION_ENABLED = False`.

## 1. Separação Estrita: Disponível vs Indisponível vs Incompatível

### A. DISPONÍVEL (para pesquisa offline independente em mercado convencional — NÃO substituto de liquidação OTC)

Fontes institucionais/exchanges licenciadas candidatas para avaliação sob `backend/app/provider_qualification_matrix.py` e `backend/app/front_d_evidence_infrastructure.py` (`DataProvenance`, `OrderBookSnapshot`, `TickQuoteRecord`):

| Classe de Mercado | Fontes Legítimas Candidatas | Campos Esperados | Custo | Uso Permitido |
|---|---|---|---|---|
| **Cripto Spot/Perp (Exchange)** | Binance / Coinbase / Kraken / OKX / Bybit (dados históricos oficiais / Tardis.dev / Kaiko) | Ticks reais, best bid/ask, spread, L2 order book, timestamp de origem + recebimento | `UNVERIFIED_REQUIRES_OFFICIAL_QUOTE` | Pesquisa independente de microestrutura e referência de basis (`ReferenceMarketQuote`) |
| **FX Institucional** | Dukascopy (histórico tick oficial), LMAX, TrueFX / HistData institucional licenciado, Polygon.io / Databento (FX/Futuros) | Bid/ask tick-a-tick, spread real, timestamp UTC ms, proveniência verificável | `UNVERIFIED_REQUIRES_OFFICIAL_QUOTE` | Pesquisa independente de microestrutura FX e detecção de mudança de regime |
| **Futuros Regulados (CME)** | Databento (CME MDP 3.0 MBO/MBP-10) | Profundidade L2/L3 real, latência, trades agressivos, proveniência SHA-256 | `UNVERIFIED_REQUIRES_OFFICIAL_QUOTE` | Pesquisa independente de microestrutura em mercado regulado |

*Nota:* Nenhuma contratação, coleta ao vivo ou ingestão externa foi ativada nesta etapa (`LIVE_COLLECTION_ENABLED = False`). Toda fonte exige documentação oficial com SHA-256 e licença de armazenamento histórico verificada antes da qualificação.

### B. INDISPONÍVEL Atualmente

- **Ticks reais, bid/ask, spread e profundidade do feed OTC da XGlobal:** `MISSING_REQUIRES_LEGITIMATE_SOURCE` (`0/8` documentos oficiais da XGlobal recebidos).
- **Latência real origem→recebimento da XGlobal** (`receive_timestamp_ms - source_timestamp_ms`).
- **Preços oficiais de abertura/liquidação e `broker_operation_id` da XGlobal** (`0/30` recibos conciliados).

### C. INCOMPATÍVEL (Estritamente Proibido)

- Utilizar feed Spot/FX/Futuros convencional como substituto de preço de liquidação de opções binárias OTC da XGlobal (`is_settlement_substitute=True` é bloqueado por código).
- Utilizar dados sintéticos, simulados, interpolados ou de conta demo como evidência de desempenho (`SYNTHETIC_DATA=PROHIBITED`).
- Ativar coleta ao vivo antes de qualificação formal e autorização humana (`LIVE_COLLECTION_ENABLED=False`).

## 2. Contrato de Ingestão e Qualificação (Já Implementado nas Frentes C e D)

Qualquer lote futuro de microestrutura deve passar por `validate_microstructure_infrastructure_batch()` exigindo:
1. `DataProvenance` com provedor identificado, licença verificada, SHA-256 válido de 64 hex e ausência de tokens sintéticos/demo.
2. `TickQuoteRecord` com `ask >= bid > 0`, timestamps monotônicos e sem preenchimento artificial.
3. `OrderBookSnapshot` com bids estritamente decrescentes, asks estritamente crescentes, `best_ask >= best_bid > 0` e latência limitada.
4. `ReferenceMarketQuote` com `is_settlement_substitute=False` (exclusivamente para medição de basis OTC vs convencional).
