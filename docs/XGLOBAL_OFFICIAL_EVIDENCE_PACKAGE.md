# TITAN VISION AI — Pacote Oficial de Evidências XGlobal (Frente E)

> **AVISO OBRIGATÓRIO DE GOVERNANÇA:** **NÃO ENVIAR AUTOMATICAMENTE.** Este pacote destina-se exclusivamente ao envio manual pelo usuário ao suporte técnico oficial da XGlobal. Nenhum endpoint, credencial ou resposta da corretora foi presumido ou inventado (`invented_endpoints_count = 0`, `LIVE_BROKER_CONNECTION_ENABLED = False`).

## 1. Estado Atual dos Bloqueios XGlobal

| Indicador | Atual | Meta Mínima | Status |
|---|---|---|---|
| Documentos técnicos oficiais recebidos | **0/8** | **8/8** | `BLOCKED_AGUARDAR` |
| Recibos oficiais conciliados 1:1 com proveniência SHA-256 | **0/30** | **>= 30/30** | `BLOCKED_AGUARDAR` |
| Conexão ao vivo / ordens reais | Desabilitadas (`REAL_ORDERS=0`) | Bloqueadas até validação | `AGUARDAR` |

## 2. Matriz Unificada dos 8 Requisitos Documentais (Mapeamento Cruzado)

| # | Requisito Técnico (Frente D) | ID no Protocolo de Evidências (`evidence_acquisition_protocol.py`) | Status |
|---|---|---|---|
| 1 | Documentação técnica oficial da API | `official_price_history` | `MISSING_EXTERNAL` |
| 2 | Especificação oficial do API Token (**somente leitura**) | `operation_identifiers` | `MISSING_EXTERNAL` |
| 3 | Endpoints e métodos oficialmente autorizados | `divergence_policy` | `MISSING_EXTERNAL` |
| 4 | Formato oficial dos registros de operações (JSON/CSV, UTC/epoch ms) | `entry_and_settlement_timestamps` | `MISSING_EXTERNAL` |
| 5 | Identificadores oficiais `broker_operation_id` (unicidade e imutabilidade) | `operation_identifiers` | `MISSING_EXTERNAL` |
| 6 | Preços oficiais de abertura e liquidação | `settlement_rules` | `MISSING_EXTERNAL` |
| 7 | Payout efetivo, custos/taxas e regras de liquidação (incl. empate/DOJI) | `payout_history`, `costs_and_fees`, `settlement_rules` | `MISSING_EXTERNAL` |
| 8 | Disponibilidade oficial de cotações, ticks, bid/ask e spread | `official_price_history`, `expiration_rules` | `MISSING_EXTERNAL` |

## 3. Solicitação Técnica Formal — Português (Envio Manual)

```text
Assunto: Solicitação Técnica Oficial — Documentação de API (Somente Leitura), Recibos Auditáveis e Especificação de Cotações

Prezados(as) da Equipe Técnica da XGlobal,

Para fins exclusivos de auditoria técnica offline, conciliação 1:1 de operações históricas e validação estatística independente (sem execução automatizada de ordens reais), solicitamos oficialmente os seguintes documentos e especificações:

1. Documentação técnica oficial da API (manual/OpenAPI versionado, autenticação, rate limits e códigos de erro).
2. Especificação oficial do API Token com escopo estritamente SOMENTE LEITURA (read-only), formato de envio, rotação e confirmação de isolamento entre conta demo e conta real.
3. Lista oficial de endpoints e métodos autorizados para consulta de histórico e recibos, incluindo restrições contratuais de uso automatizado e política de contestação de divergências.
4. Formato oficial completo (schema JSON/CSV) dos registros/recibos de operações, incluindo fuso horário (UTC/epoch ms) e precisão decimal.
5. Especificação do identificador oficial único e imutável de cada operação (broker_operation_id) e vínculo com o extrato oficial do cliente.
6. Regras oficiais de formação do preço de abertura (entrada) e do preço oficial de liquidação (expiração), incluindo critérios de arredondamento para ativos OTC.
7. Tabela/histórico oficial de payout efetivo por ativo e horário, eventuais custos/taxas/spreads e regra oficial de liquidação em caso de empate (DRAW/DOJI).
8. Confirmação oficial sobre disponibilidade de histórico de cotações em ticks reais, bid/ask, spread, profundidade de mercado, timestamp do servidor de origem e regras de expiração.

Requisitos de integridade para auditoria:
- Cada recibo oficial deve permitir verificação 1:1 com broker_operation_id, timestamps UTC/epoch ms, preço de abertura, preço de liquidação, resultado oficial, payout efetivo e custos.
- Registros de conta demo ou simulados não serão utilizados como evidência oficial.
- Solicita-se confirmação de canal oficial para exportação com verificação de integridade (SHA-256).

Atenciosamente,
Equipe TITAN VISION AI
```

## 4. Formal Technical Request — English (Manual Sending)

```text
Subject: Official Technical Request — Read-Only API Documentation, Auditable Operation Receipts, and Market Quote Specification

Dear XGlobal Technical Support Team,

Strictly for offline technical audit, 1:1 historical operation reconciliation, and independent statistical validation (with zero automated live order execution), we formally request the following official documentation and specifications:

1. Official API technical documentation (versioned manual/OpenAPI spec, authentication policy, rate limits, and error codes).
2. Official API Token specification with strictly READ-ONLY scope, header/signature format, expiration/rotation rules, and confirmation of strict isolation between demo and live accounts.
3. Official list of authorized endpoints and methods for historical queries and operation receipts, including contractual limits on automated access and divergence dispute policy.
4. Complete official schema (JSON/CSV) for exported operation records/receipts, including timezone (UTC/epoch ms) and decimal precision.
5. Specification of the unique, immutable official operation identifier (broker_operation_id) and its auditable link to official client statements.
6. Official rules governing opening (entry) price and settlement (expiry) price formation, including rounding rules for OTC assets.
7. Official effective payout history by asset and time window, applicable costs/fees/spreads, and official settlement rules for ties (DRAW/DOJI).
8. Official confirmation on availability of real tick history, bid/ask quotes, spread, market depth, source-server timestamps, and expiration rules.

Audit integrity requirements:
- Each official receipt must support 1:1 reconciliation with broker_operation_id, UTC/epoch ms timestamps, official open price, official settlement price, official outcome, effective payout, and costs.
- Demo or simulated records will not be accepted as official evidence.
- Please confirm the official export channel supporting integrity verification (SHA-256).

Best regards,
TITAN VISION AI Team
```

## 5. Checklist de Acompanhamento e Critérios de Rejeição

- [ ] **Req 1:** Documentação técnica oficial da API recebida e hash SHA-256 registrado.
- [ ] **Req 2:** Especificação oficial de API Token somente leitura confirmada.
- [ ] **Req 3:** Endpoints/métodos autorizados e política de divergências confirmados.
- [ ] **Req 4:** Schema oficial JSON/CSV de registros de operações validado.
- [ ] **Req 5:** Unicidade e imutabilidade de `broker_operation_id` confirmadas.
- [ ] **Req 6:** Regras de preço oficial de abertura e liquidação confirmadas.
- [ ] **Req 7:** Histórico de payout efetivo, custos e regra de empate confirmados.
- [ ] **Req 8:** Disponibilidade de ticks, bid/ask, spread e regras de expiração confirmadas.
- [ ] **Meta de Conciliação:** >= 30 recibos oficiais conciliados 1:1 com `ReceiptProvenance` (SHA-256 do recibo + SHA-256 do arquivo de origem + canal oficial; rejeição imediata de `DEMO`, `SIMULATED`, `SYNTHETIC`, `UNIT_TEST_FIXTURE_ONLY`).
