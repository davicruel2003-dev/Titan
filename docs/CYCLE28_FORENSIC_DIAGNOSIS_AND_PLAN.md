# Diagnóstico Técnico Forense e Plano de Validação — Ciclo 28 (TITAN VISION AI)

**Veredito Final:** `AGUARDAR`  
**Travas Obrigatórias Preservadas:** `XGLOBAL_ONLY=ACTIVE`, `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `LIVE_COLLECTION_ENABLED=False`.  
**Base Empírica Reproduzível:** `/workspace/gb83-cycles24-28/run_cycles24_28_forensic.py` -> `cycles24_28_results.json` (estritamente `dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`, semente fixa `42`).

---

## Resposta Direta à Prioridade Absoluta
> **Onde está o problema do TITAN: nos dados, na metodologia, na execução do algoritmo ou na ausência real de capacidade preditiva?**

**Conclusão comprovada por evidência independente:** existem defeitos pontuais de dados/execução corrigíveis por engenharia (40 lacunas no feed M1 e 31/51 entradas registradas no meio do candle histórico), mas **eles NÃO explicam a ausência de vantagem**. Mesmo em dados OOS estritamente limpos, contíguos, sem lacunas, sem atraso de entrada e sem vazamento temporal, **todos os 7 modelos testados em M1, M5 e M15 permanecem entre `49,42%` e `50,90%` de WR**, com `AUC ~ 0,491–0,514`, `BSS <= -0,00003` e `EV80 <= -0,0838` — muito abaixo do breakeven matemático de `55,56%` (payout 80%, custo 0%). A causa raiz dominante é a **ausência real de capacidade preditiva suficiente em retornos direcionais de 1 barra OHLCV nos 10 ativos XGlobal OTC**.

---

## Diagnóstico Técnico em 9 Pontos (Ciclo 28)

### 1. Problemas de dados encontrados (Ciclo 24 — sem alteração silenciosa de históricos)
- **Séries M1 (`435.860` barras em 10 ativos, `dev < 43.586`):** `0` duplicações, `0` timestamps fora de ordem, `0` desalinhamentos UTC, `0` preços não finitos/negativos, `0` violações de geometria OHLC e `0` barras flat (`high == low`).
- **Lacunas sincronizadas no feed:** **40 lacunas** (`4` por ativo, total de **110 minutos ausentes**, `11` por ativo; completude `99,975%`).
- **Impacto na agregação HTF:** uma agregação ingênua por bucket (`M5_raw` / `M15_raw`) geraria **60 candles M5 incompletos** (de `87.200`) e **50 candles M15 incompletos** (de `29.070`). O agregador estrito `aggregate_closed_htf` já elimina **100%** dos blocos incompletos (`0` incompletos em `87.140` M5 e `29.020` M15).
- **Observações históricas reais (`51` registros em `union_obs.json`):** `0` erros de classificação WIN/LOSS/TIE, `0` divergências de PnL hipotético, `0` liquidações antecipadas e `0` preços inválidos; porém **31/51 registros (`60,8%`)** apresentam entrada deslocada no meio do candle (`decided_at_ms - bucket_ms > 5.000 ms`, com offsets observados de `+22,4s` a `+118,5s`).

### 2. Problemas metodológicos encontrados (Ciclo 25)
- **Breakeven verificado:** `1 / 1,80 = 55,5556%` a payout 80% / custo 0%. Com custos de `1%` e `2%`, sobe para `56,1111%` / `56,6667%` (custo aditivo) ou `55,8659%` / `56,1798%` (redução de payout).
- **Dependência serial (`ACF` e `N_eff`):** autocorrelação lag-1 dos retornos binários próxima de zero (`M1: +0,00193`, `M5: +0,00131`, `M15: -0,00677`), com razão `N_eff / N` de `98,02%` (M1), `96,55%` (M5) e `95,82%` (M15); nos resultados OOS do Modelo 6, `N_eff / N` é `99,54%` (M1), `98,32%` (M5) e `98,80%` (M15).
- **Vazamento e contaminação:** `strict_chronological_all_folds = True` e `max_dev_ts < DEV_CUTOFF_MS` em M1/M5/M15 com `purge=5` e `embargo=5`.
- **Vieses de ativo e horário:** taxa-base de alta centrada perto de `50%` entre os 10 ativos (`sd = 0,37%–0,69%`) e entre as 24 horas UTC (`sd = 0,41%–0,78%` em M1/M5; `1,96%` em M15 por menor `N` por hora).

### 3. Problemas de runtime encontrados
- **Bloqueio de abstenção (corrigido no Ciclo 19):** `Hub.live_decisions()` operava com `enforce_abstention=False`; agora todas as rotas impõem `signal="AGUARDAR"` e `approved=False` quando `should_abstain=True`.
- **Timing de decisão histórico (identificado no Ciclo 24/26):** `31/51` observações históricas (`15/25` LOSS) foram registradas no meio do candle e `6/25` LOSS tiveram atraso de liquidação `> 15s`.

### 4. Erros de previsão corrigíveis por engenharia
- `ENTRADA_ATRASADA` (sincronizar decisão estritamente ao fechamento/abertura da vela fechada).
- `FEED_ATRASADO` (bloqueio `DELAYED_FEED` já endurecido no Ciclo 20).
- `CANDLE_INCONSISTENTE` e agregação HTF incompleta (garantido por `aggregate_closed_htf` + `audit_candle_series_forensics`).
- `FALHA_DE_INTEGRACAO`, `EXPIRACAO_INCORRETA` e `ERRO_DE_CLASSIFICACAO_DO_RESULTADO` (auditados por `verify_label_causality_and_settlement` e `verify_prospective_chain_consistency`).

### 5. Limitações que NÃO podem ser resolvidas por código
- **Baixa relação sinal-ruído em 1 barra OHLCV OTC:** retornos direcionais de curto prazo (`M1/M5/M15`) comportam-se quase como passeio aleatório (`|ACF(1)| < 0,007`, `AUC ~ 0,50`).
- **Barreira estrutural do payout binário (80%):** exige `WR > 55,56%` líquido antes de custos; mesmo um ganho estatisticamente real de `+0,7%` sobre `50%` (`WR = 50,69%`) ainda gera `EV80 = -0,0875`.
- **Trade-off de abstenção sem vantagem subjacente:** filtrar sinais reduz drawdown proporcionalmente ao volume, mas não eleva o WR acima do breakeven (`7a_strict`: M1 `49,47%`, M5 `50,90%`, M15 `49,57%`).

### 6. Modelos que devem ser descartados
- `1_random_baseline`, `2_persistence_baseline` e `3_simple_rules` (sem poder discriminativo, `WR ~ 49,78%–50,21%`, `EV80 <= -0,0962`).
- `5_combined_model` sem calibração (pior `Brier` e `ECE` por sobreconfiança: M5 `ECE=0,03837`, M15 `ECE=0,05948`).
- Qualquer regra ad-hoc de empilhamento de indicadores OHLCV visando retorno direcional de 1 barra.

### 7. Modelos que merecem novos testes (apenas sob novas fontes de informação ou horizontes)
- **Pipeline calibrado + abstenção (`6_calibrated_model` / `7_calibrated_abstention`):** a arquitetura de calibração Platt reduziu `ECE` drasticamente (`M1: 0,00368`, `M5: 0,01768`) e reduziu eventos de sobreconfiança (`0,77%` dos LOSS em M5), sendo a base correta caso surjam **novas features genuinamente informativas** (ex.: microestrutura de ticks/orderbook, spreads reais, eventos exógenos) ou **outro desenho de contrato/horizonte** com breakeven compatível.

### 8. Requisitos para validação prospectiva (infraestrutura pronta, `LIVE_COLLECTION_ENABLED=False`)
- Manter coleta desativada em produção até decisão explícita do operador.
- Quando autorizada, registrar exclusivamente em sombra (`REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`), separando `LIVE_WS` de `BACKFILL`, validando os 8 elos via `verify_prospective_chain_consistency`, impondo decisão apenas em fechamento de vela (`offset <= 5.000 ms`) e auditando cada LOSS via `autopsy_prediction_error`.

### 9. Critérios objetivos para eventual certificação futura
Nenhum modelo poderá sair de `AGUARDAR` sem cumprir **simultaneamente** em validação OOS + prospectiva (`LIVE_WS` puro, `N >= 500` por timeframe/ativo-alvo):
1. Limite inferior do IC 95% (Bootstrap em Blocos) de `WR > breakeven` aplicável (`> 55,56%` a payout 80% / custo 0%; `> 56,11%` com custo 1%).
2. `EV_liquido > 0` com estabilidade entre ativos e folds temporais.
3. `BSS > 0` (melhor que a taxa-base climatológica), `Brier < 0,245` e `ECE <= 0,03`.
4. Zero inconsistências nos 8 elos prospectivos (`0` label mismatches, `0` mid-candle entries, `0` vazamentos).
5. Avaliação única e final no holdout congelado **somente após** aprovação em todas as etapas anteriores.
