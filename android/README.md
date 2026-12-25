# TITAN VISION AI — aplicativo Android nativo

Módulo Kotlin independente do backend PWA.

## Recursos desta primeira base
- Captura de tela somente após consentimento explícito via MediaProjection.
- Serviço em primeiro plano para manter a sessão de captura visível e interrompível.
- OCR local com ML Kit; o texto reconhecido é apresentado no aplicativo e não é gravado em disco.
- Extração básica de ativo, período, temporizador, valor decimal e rótulos de compra/venda do texto OCR, sem gerar sinais.
- Bolha flutuante JARVIS, habilitada somente após permissão de sobreposição do Android e mantida por serviço em primeiro plano com notificação visível e ação para fechar.
- Reconhecimento de voz em português iniciado pelo usuário; o parser reconhece a palavra JARVIS dentro da sessão ativa.
- Memória e lista de tarefas locais e privadas, armazenadas nas preferências do aplicativo.

## Limites desta versão
- Não há escuta contínua em segundo plano nem palavra de ativação sempre ativa. A captura de voz é iniciada pelo botão e depende da permissão de microfone.
- Não há integração automática com IQ Option, execução de ordens, leitura de credenciais ou automação de cliques.
- A homologação física no Galaxy S24 FE ainda é necessária.
- O app não armazena imagens nem texto OCR bruto; só os campos estruturados extraídos ficam salvos localmente para que o resultado continue disponível ao voltar do Firefox. Os quadros são processados em memória e fechados após o processamento.

## Compilação
Abra a pasta `android` em um ambiente Android com Gradle 8.9+ e JDK 17; compile a variante `debug`.
