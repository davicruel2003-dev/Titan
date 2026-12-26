# Ciclos 36–42 — Viabilidade de Microestrutura e Fontes de Dados

## Estado inicial verificado

A PR #57 está em DRAFT e não mesclada. Seu CI foi verificado em push e pull request. A arquitetura da branch usa `backend/app/xglobal.py` para consumir REST `/candles` e um WebSocket `symbol.price.update`. O parser desse evento exige `openPrice`, `highPrice`, `lowPrice`, `closePrice` e `volume`; portanto, o evento atualmente recebido é uma microbarra OHLCV atualizada pelo provedor, não uma sequência documentada de cotações bid/ask nem um livro de ofertas. O módulo `volume_diagnostics.py` corretamente mantém a semântica do volume como desconhecida.

O README e a arquitetura também declaram que o TITAN não substitui candles XGlobal por preços de terceiros. Essa regra permanece.

## Descoberta externa e distinção de identidade

Há mais de um serviço público com nome semelhante. O domínio `xglobalfx.com` descreve uma oferta MetaTrader 5 e feed ECN; o domínio `xglobalbroker.com` descreve outra interface web e informa que as cotações de referência no site vêm do TradingView e podem diferir da plataforma. Nenhuma dessas páginas públicas, por si só, documenta que a conta OTC usada pelo TITAN exponha API de ticks, bid/ask ou order book.

A informação de suporte já fornecida pelo usuário — token de API sem documentação técnica, endpoints ou orientação de integração — continua sendo a evidência específica disponível para a conta/plataforma em uso. Não se deve confundir APIs de empresas homônimas, nem presumir que um token seja uma API de dados de mercado.

## Contrato de dados introduzido

`backend/app/quote_tick_contract.py` define um contrato puro e isolado para uma cotação verificável:
- símbolo explícito;
- timestamp do evento e timestamp de recebimento;
- bid e ask finitos, positivos e coerentes;
- sequência monotônica;
- identificador da fonte;
- limites de idade e de desvio futuro.

O parser rejeita payload OHLCV como se fosse tick. A auditoria de sequência não reordena, interpola nem corrige dados silenciosamente. O módulo não realiza rede, autenticação, assinatura, scraping ou execução de ordens e não está ligado ao runtime de sinais.

## Plano dos ciclos

1. **Ciclo 36 — Inventário de fontes:** confirmar identidade jurídica/domínio da corretora e obter documentação oficial sobre dados históricos e em tempo real, bid/ask, ticks, profundidade, retenção, timestamps, rate limits e licença de uso.
2. **Ciclo 37 — Viabilidade XGlobal:** solicitar ao suporte especificação formal do token, escopos, endpoints somente leitura e política de dados. Sem documentação e autorização, classificar integração como não comprovada.
3. **Ciclo 38 — Captura experimental:** somente após fonte autorizada, criar coletor isolado e opt-in, inicialmente offline/local, com dados brutos imutáveis, hash, relógio sincronizado e métricas de lacunas.
4. **Ciclo 39 — Microestrutura:** avaliar spread, mid-price, quote arrival rate, desequilíbrio bid/ask e profundidade apenas se os campos correspondentes existirem. Não inferir volume negociado a partir de volume sem semântica.
5. **Ciclo 40 — Modelos:** construir modelos de microestrutura em sandbox separado, sem entrada no motor operacional.
6. **Ciclo 41 — Validação:** walk-forward purgado, custos bid/ask, latência medida, múltiplas comparações e baselines OHLCV anteriores.
7. **Ciclo 42 — Certificação:** aprovar apenas evidência prospectiva independente; caso contrário, manter AGUARDAR e documentar o bloqueio.

## Critério de bloqueio

Sem contrato oficial verificável e sem amostras brutas representativas, os ciclos 38–41 não podem alegar ter implementado nem testado vantagem baseada em microestrutura. Cotações de outro provedor podem ser usadas apenas em estudo separado e claramente identificado; não substituem os candles XGlobal nem validam execução na XGlobal.

## Segurança

Nenhuma credencial foi solicitada, armazenada ou utilizada. Nenhuma variável, conexão ou configuração de produção foi alterada. Sem coleta em produção, ordens reais, merge ou deploy. Holdout congelado e intocado. Estado técnico: **AGUARDAR**.
