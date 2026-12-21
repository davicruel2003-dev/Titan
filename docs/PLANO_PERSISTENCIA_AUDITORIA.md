# Plano de persistência e auditoria — TITAN VISION AI

**Estado:** preparação técnica; nenhuma alteração de infraestrutura ou produção foi aplicada.  
**Base auditada:** `main` em `1d97a3147fcd85bd91070154a470713acca2ec05`.  
**Branch isolada:** `fix/persistencia-auditoria-2026-12-21`.

## 1. Diagnóstico confirmado

- O serviço Render associado ao endereço `https://titan-vision-ai.onrender.com` aponta para `davicruel2003-dev/Titan`, branch `main`, runtime Python e plano `free`.
- O backend instancia `Store(DATA)` em `backend/app/main.py`.
- O caminho padrão é `backend/data/titan.db`; a variável `TITAN_DATA_DIR` pode substituí-lo.
- `backend/app/store.py` usa SQLite local e mantém candles, decisões, operações paper/auto/experimentais, observações de filtros, versões e trilhas de auditoria.
- O código executa commits SQLite, mas isso não torna o arquivo durável quando o filesystem do serviço é efêmero.
- O serviço consultado não apresenta disco persistente configurado. Portanto, não há garantia de sobrevivência do banco após substituição/recriação da instância.
- Não foi identificado no código desta revisão um destino remoto de backup nem uma rotina comprovada de restauração.

## 2. Risco e impacto

A perda do arquivo SQLite pode apagar a continuidade necessária para:
- reconstruir cada candle recebido e identificar lacunas/duplicações;
- ligar uma decisão à operação e ao resultado correspondente;
- analisar LOSS/WIN por ativo, timeframe, regime e versão de modelo;
- medir calibração e desempenho prospectivo sem misturar sessões;
- preservar evidências e trilhas de auditoria entre deploys.

O risco é de perda de histórico e rastreabilidade. Não se conclui, sem logs e cópias do banco, que todos os dados já foram perdidos.

## 3. Opções técnicas

### Opção A — disco persistente anexado ao serviço

Manter SQLite e apontar `TITAN_DATA_DIR` para o ponto de montagem do disco. É a alteração de menor impacto no código e preserva a semântica atual do `Store`.

Pré-requisitos: confirmar elegibilidade e custo do disco/plano Render, definir ponto de montagem, confirmar estratégia de backup externo e janela de manutenção. Não executar sem aprovação explícita do custo e do plano final.

### Opção B — PostgreSQL gerenciado

Migrar o `Store` para PostgreSQL, adaptar SQL/DDL, transações, tipos, inicialização, concorrência, testes e migração dos dados SQLite existentes. É uma mudança maior e exige avaliar custo, disponibilidade, retenção, backups e compatibilidade.

Não escolher nem provisionar banco pago automaticamente.

## 4. Requisitos obrigatórios antes de produção

1. Backup consistente do SQLite atual, com tamanho, hash SHA-256, data e teste de leitura.
2. Migração idempotente e verificação de contagens por tabela.
3. Escrita atômica/transacional e tratamento de falhas de armazenamento.
4. Política de retenção e backup externo com restauração testada.
5. Monitoramento de espaço, falhas de escrita, integridade SQLite e idade do último backup.
6. Testes para reinício, reimplantação, banco vazio, migração, duplicidade de candle e recuperação de backup.
7. Endpoint/relatório operacional que diferencie armazenamento durável de armazenamento efêmero; não declarar persistência quando ela não estiver comprovada.
8. Nunca sobrescrever ou descartar o banco original durante a migração.

## 5. Plano de validação da auditoria vela por vela

Cada observação deverá permitir rastrear:
- símbolo, intervalo, horário de abertura e recebimento;
- OHLCV, origem, estado completo/incompleto, integridade e hash;
- identificador da decisão, preço de entrada, horizonte e preço de saída;
- probabilidades, confiança, consenso, regime, qualidade dos dados;
- versão do modelo, features e votos congelados no instante da decisão;
- resultado WIN/LOSS/TIE, horário de resolução e motivo de bloqueio, quando aplicável.

A análise deve separar resultados reais, paper, experimentais e observações hipotéticas. Não misturar fontes nem preencher dados ausentes por suposição. Testes devem ser cronológicos, fora da amostra e sem vazamento de candles futuros.

## 6. Limites desta preparação

- Nenhuma mudança foi feita em `main`.
- Nenhum deploy foi disparado.
- Nenhum disco, banco ou recurso pago foi criado.
- Nenhuma variável de ambiente foi alterada.
- A branch contém somente este plano de implementação e validação.
- A implementação da persistência depende da escolha e aprovação da infraestrutura. O próximo passo é apresentar a opção, o custo informado pelo Render e o desenho de migração antes de tocar nos dados.


## 4.1 Alternativas gratuitas pesquisadas em 21/12/2026

A exigência do projeto é custo mensal zero. As opções abaixo são apenas candidatas; nenhuma conta, banco ou credencial foi criada.

### Opção C — Turso Free (candidato inicial)

A página oficial informa plano Free de US$ 0, até 100 bancos, 5 GB de armazenamento, 500 milhões de linhas lidas e 10 milhões de linhas gravadas por mês, além de restauração pontual de 1 dia. A documentação Python apresenta o driver remoto `turso_serverless` com interface DB-API.

Fontes:
- https://turso.tech/pricing
- https://github.com/tursodatabase/turso-docs/blob/main/sdk/python/quickstart.mdx

**Limitação técnica:** o `Store` atual usa diretamente `sqlite3`, `sqlite3.Row` e `Connection.backup()`. O driver remoto não deve ser tratado como substituição automática. É necessário adaptar a conexão e a exportação/snapshot, validar transações, ordenação, concorrência, latência, limites e restauração. Não habilitar overages pagos.

### Opção D — Cloudflare D1 Free

A documentação oficial informa 500 MB por banco, 5 GB totais por conta, 5 milhões de linhas lidas por dia, 100 mil linhas gravadas por dia e Time Travel de 7 dias no plano gratuito.

Fontes:
- https://developers.cloudflare.com/d1/platform/limits/
- https://developers.cloudflare.com/d1/platform/pricing/

**Limitação técnica:** D1 é acessado por binding de Worker/API; o serviço Render não pode apontar o driver `sqlite3` diretamente para D1. Seria necessário criar uma camada intermediária e adaptar as operações do `Store`. Ao atingir limites gratuitos, consultas podem falhar até a renovação da quota; não migrar sem testes de carga e de falha.

### Opção E — Supabase Free

A documentação oficial informa 500 MB por projeto e pausa de projetos Free após uma semana de baixa atividade. Isso é um risco para um serviço contínuo e não oferece, no Free, os mesmos recursos de backup automático do plano pago.

Fontes:
- https://supabase.com/pricing
- https://supabase.com/kb/faqs/platform/free-postgres-for-side-projects

**Conclusão provisória:** testar Turso Free primeiro é o caminho com menor distância conceitual do SQLite atual, mas ainda exige adaptação e prova de compatibilidade. Cloudflare D1 fica como alternativa com maior refatoração. Supabase Free não é a primeira escolha para operação contínua.

Nenhuma alternativa foi provisionada. A migração só pode começar depois de existir uma conta gratuita controlada pelo usuário, credenciais criadas pelo próprio usuário e autorização específica para conectar o serviço. Não inserir segredos no repositório e não ativar qualquer cobrança.
