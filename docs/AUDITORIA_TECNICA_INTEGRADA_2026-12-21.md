# Auditoria tecnica integrada — 21/12/2026

## Escopo e isolamento

Auditoria executada na branch `integration/audit-combined-2026-12-21`, criada a partir do commit de produção `1d97a3147fcd85bd91070154a470713acca2ec05`. Nenhuma alteração desta branch foi mesclada em `main`.

## Resultado automatizado

- GitHub Actions: execução `50824978688`.
- Python 3.14.11.
- Comando: `python -m pytest -q backend/tests`.
- Resultado: **192 aprovados, 0 reprovados, 1 aviso**, em 14,22 s.
- Aviso restante: `StarletteDeprecationWarning` sobre o uso de `httpx` com `starlette.testclient`.

## Correções incluídas

1. Rejeição de volumes não finitos e negativos nos candles.
2. Diagnóstico distingue volume ausente de zero explícito sem alterar o valor usado no construtor de candles.
3. Instrumentação de volume protegida por lock; teste concorrente com 5.000 atualizações.
4. Cache LRU limitado para Meta-Labeling, invalidado quando dados, rótulos ou hiperparâmetros mudam.
5. Exportação autenticada, somente leitura, em gzip, cobrindo 19 tabelas.
6. Snapshot SQLite consistente: lock somente durante a cópia, streaming em arquivo independente.
7. Testes de exportação verificam isolamento diante de gravações e atualizações concorrentes.
8. Fechamento da conexão SQLite no encerramento quando o Store pertence à aplicação.
9. Store injetado por chamador não é fechado automaticamente; o chamador mantém sua propriedade.
10. Encerramento aguarda tarefas de monitoramento, ping, feed e socket antes de fechar a conexão.

## Auditoria estática de concorrência do Store

Todos os métodos operacionais que acessam `self._conn` usam `self._lock`. As exceções são `_init` e `_session_columns`, executados durante a construção, antes de o Store ser entregue às rotinas concorrentes. `iter_diagnostic_export` mantém o lock apenas durante `Connection.backup()`, não durante o streaming.

É uma inspeção estática, não uma prova formal de ausência de todas as condições de corrida.

## Limitações restantes

- O endpoint de exportação ainda não está publicado.
- O banco de produção não foi exportado; candles, decisões e LOSS reais ainda não foram analisados individualmente.
- A exportação só recupera registros que ainda existam no SQLite.
- O SQLite local do Render continua em filesystem efêmero, com risco de perda após reinício.
- Turso Free é apenas candidato de migração; não houve conta, credencial ou teste de compatibilidade.
- A semântica incremental/acumulada do volume XGlobal continua desconhecida sem amostras reais.
- Não há prova de aumento de assertividade nem nova validação independente da estratégia.
- Nenhuma mudança desta branch foi publicada em produção.

## Próximas dependências

1. Autorização específica para publicação controlada.
2. Exportar e preservar o banco existente.
3. Obter amostras XGlobal para classificar semântica de volume.
4. Executar análise vela por vela, LOSS por LOSS e validação fora da amostra.
5. Decidir separadamente sobre migração gratuita e liberação em produção.
