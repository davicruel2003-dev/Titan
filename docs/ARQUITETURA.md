# Arquitetura

TITAN VISION AI é um serviço local. O navegador do Android fala com um processo Python. Os candles vêm só da XGlobal. O estudo cronológico grava um artefato. A operação paper lê esse artefato e não inventa vantagem.

```
Android (PWA)
    │  HTTP / WebSocket local
    ▼
FastAPI  ── Hub ── WebSocket XGlobal (slot mybroker-8)
    │         └── REST /candles do agregador
    ▼
SQLite (candles, decisões, paper, auditoria)
    ▲
estudo.json  ← walk-forward, aprovação por ativo, DSR unitário
```

## Módulos

| Peça | Função |
| --- | --- |
| `safety.py` | PAPER, sem ordem real, sem Kelly, sem martingale, payout não autenticado |
| `xglobal.py` | Único host de candle e o WebSocket do spec. Ping 20 s, watchdog 45 s |
| `candles.py` | Integridade OHLC, agregação sem balde incompleto, dia em America/Sao_Paulo |
| `committee.py` | Tendência, candle, momentum, volatilidade, suporte/resistência, pullback, cadeira |
| `mlcore.py` | GBM e redes TCN, LSTM e transformer pequenas |
| `walkforward.py` | Purga, limiar na validação, holdout intocado pela escolha |
| `certify.py` | Certificado por ativo. 80% não fecha sem payout autenticado |
| `planner.py` | Reserva, exposição, correlação, estágios 20 → 120 e 1.000 bloqueado |
| `paper.py` | Execução automática só de COMPRA/VENDA em ativo aprovado |
| `champion.py` | Ciclo periódico e promoção com teste de proporções |
| `llm_advisors.py` | Ollama e Gemini gratuito. Peso zero. Sem provedor pago |
| `context_sources.py` | Contexto opcional, nunca candle |

## Fases e o que cada uma arrisca

1. Arquitetura. Risco: misturar contexto externo com preço. O gráfico só aceita `LIVE_WS` e `REST_HISTORICAL`.
2. XGlobal. Risco: tratar 401 como falha a contornar. O cliente não envia credencial e não repete o caminho privado.
3. Dez ativos. Risco: operar os dez por padrão. Aprovação é individual e o padrão é não operar.
4. Banco. Risco: o resultado futuro reescrever a decisão. A resolução só preenche o desfecho.
5. Interface. Risco: parecer certificação. O carimbo diz NOT_CERTIFIED e o payout diz NÃO AUTENTICADO.
6. Modelos. Risco: lookahead. Features são causais, HMM é filtrado, GBM e rede treinam antes do bloco que pontuam.
7. Seleção. Risco: escolher o melhor ativo no holdout. A escolha é no desenvolvimento; o holdout só confirma, com Bonferroni.
8. Plano de 24 h. Risco: aumentar a mão para recuperar perda. A mão não sobe depois de uma derrota e há reserva.
9. Risco multiativo. Risco: entradas correlacionadas. Correlação alta bloqueia a segunda. Exposição tem teto.
10. Backtest. Risco: número inventado. O JSON do estudo é a única fonte dos números do relatório.
11. Paper. Risco: ordem real. Não existe cliente de ordem. `LIVE_EXECUTION=DISABLED`.
12. Monitoramento. Risco: dizer 24 horas com o feed caído. O painel diz MONITORAMENTO INTERROMPIDO.
13. Entrega. Risco: esconder teste que não rodou. O relatório lista passou, falhou e não executado.

## Estágios de capital

- Etapa 1, com US$ 20: só ativo aprovado. Se nenhum passar, zero posições.
- Etapa 2: o plano calcula quanto saldo seria preciso para mais ativos. Não liga a operação só porque há saldo.
- Etapa 3: distribuição só entre aprovados, com reserva de 30% e exposição máxima de 20%.
- Etapa 4, US$ 1.000: objetivo exibido e bloqueado. Não há autorização humana nem certificado de lucro.

## O que o monitoramento não promete

O processo analisa enquanto está ligado e o WebSocket entrega preço. Reiniciar retoma o SQLite. Isso não é uma garantia de 24 horas fora desta máquina.
