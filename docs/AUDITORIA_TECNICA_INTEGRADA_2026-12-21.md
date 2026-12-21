# Auditoria tecnica integrada — 21/12/2026

## Escopo e isolamento

Auditoria executada na branch `integration/audit-combined-2026-12-21`, criada a partir do commit de produção `1d97a3147fcd85bd91070154a470713acca2ec05`. As correções foram mescladas pelo PR #5 no commit `49c41757b07e58fcf66e947ee547534e1328a625` e publicadas no Render pelo deploy `dep-dckjph8u01pc73ffe1dg`, confirmado como LIVE em 21/12/2026.

## Resultado automatizado

- GitHub Actions: execução `50825865582`.
- Python 3.14.11.
- Comando: `python -m pytest -q backend/tests`.
- Resultado: **193 aprovados, 0 reprovados, 1 aviso**, em 12,13 s.
- Aviso restante: `StarletteDeprecationWarning` sobre o uso de `httpx` com `starlette.testclient`.

## Correções incluídas

1. Rejeição de volumes ausentes, não finitos e negativos em candles REST; zero explícito continua válido.
2. Rejeição de volumes não finitos e negativos nos candles.
3. Diagnóstico distingue volume ausente de zero explícito no feed ao vivo sem alterar o valor usado no construtor de candles.
4. Instrumentação de volume protegida por lock; teste concorrente com 5.000 atualizações.
5. Cache LRU limitado para Meta-Labeling, invalidado quando dados, rótulos ou hiperparâmetros mudam.
6. Exportação autenticada, somente leitura, em gzip, cobrindo 19 tabelas.
7. Snapshot SQLite consistente: lock somente durante a cópia, streaming em arquivo independente.
8. Testes de exportação verificam isolamento diante de gravações e atualizações concorrentes.
9. Fechamento da conexão SQLite no encerramento quando o Store pertence à aplicação.
10. Store injetado por chamador não é fechado automaticamente; o chamador mantém sua propriedade.
11. Encerramento aguarda tarefas de monitoramento, ping, feed e socket antes de fechar a conexão.

## Auditoria estática de concorrência do Store

Todos os métodos operacionais que acessam `self._conn` usam `self._lock`. As exceções são `_init` e `_session_columns`, executados durante a construção, antes de o Store ser entregue às rotinas concorrentes. `iter_diagnostic_export` mantém o lock apenas durante `Connection.backup()`, não durante o streaming.

É uma inspeção estática, não uma prova formal de ausência de todas as condições de corrida.

## Limitações restantes

- O endpoint de exportação está publicado em `/api/diagnostics/export`, protegido por HTTP Basic e somente leitura. Os logs do Render registraram uma resposta HTTP 200 para GET nessa rota em 21/12/2026; o conteúdo do arquivo ainda precisa ser anexado e validado.
- O banco de produção não foi exportado; candles, decisões e LOSS reais ainda não foram analisados individualmente.
- A exportação só recupera registros que ainda existam no SQLite.
- O SQLite local do Render continua em filesystem efêmero, com risco de perda após reinício.
- Turso Free é apenas candidato de migração; não houve conta, credencial ou teste de compatibilidade.
- A semântica incremental/acumulada do volume XGlobal continua desconhecida sem amostras reais.
- Não há prova de aumento de assertividade nem nova validação independente da estratégia.
- As correções desta auditoria foram publicadas em produção após o merge do PR #5. A nova correção do volume WebSocket descrita no PR #6 permanece isolada e não publicada.

## Próximas dependências

1. Anexar e validar o arquivo exportado do banco de produção.
2. Preservar os dados recuperados antes de qualquer reinício, migração ou alteração de armazenamento.
3. Obter amostras XGlobal para classificar semântica de volume.
4. Executar análise vela por vela, LOSS por LOSS e validação fora da amostra.
5. Decidir separadamente sobre migração gratuita e liberação em produção.
