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
