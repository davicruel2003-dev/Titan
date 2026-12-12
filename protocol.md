# Protocolo de decisão

Um caminho só, para cada ativo e cada ciclo. Nenhum estágio abre uma operação. Qualquer estágio pode vetar, e o veredito vira AGUARDAR.

As cartas dos 10 agentes estão em `backend/app/agents_registry.json`. O código lê a carta na hora do voto (`decision_protocol.run_protocol`). BUY no cartão é COMPRA, SELL é VENDA, ABSTAIN não tem lado.

## Ordem

1. **a. Snapshot.** Velas reais e o regime. Sem preço, sem feed fresco ou com Operar desligado, veta.
2. **b. Votos.** Cada agente lê a própria carta: missão, ferramentas, regimes em que é ouvido ou fica mudo, e o peso. O voto leva confiança e uma frase.
3. **c. Consenso.** Soma dos pesos aprendidos fora da amostra, por regime. Sem amostra bastante, vale o peso da carta.
4. **d. Rede e aprendizado.** A probabilidade calibrada tem de apontar o mesmo lado do consenso. Lados diferentes vetam. Abstenção não é discordância.
5. **e. Quarentena.** Contexto bloqueado veta.
6. **f. Pausa adaptativa.** Depois de um loss o ativo fica PAUSADO até a expectativa passar da margem (a margem sobe com losses seguidos e cai depois de um win), o contexto não estar bloqueado ou ter mudado, e uma vela da expiração ter fechado.
7. **g. Risco.** Stop diário de 3% é regra dura. Também vetam o limite de operações abertas e uma operação já aberta no ativo.
8. **h. Expectativa.** `E = p·payout − (1−p)`, com `p` no limite inferior de Wilson. `E<=0` veta. Sem `p`, não se inventa E.
9. **i. Veredito.** COMPRA, VENDA ou AGUARDAR. A expiração, se houver lado, é a melhor entre 1m, 5m, 15m e 30m.

## Rastro e retorno

Cada veredito guarda o rastro: voto e frase de cada agente, consenso, probabilidade da rede, passa ou falha de cada portão, e o motivo final.

Depois da liquidação o resultado volta para todos: peso dos agentes, utilidade das ferramentas, amostras do aprendizado, quarentena e pausa. Isso fecha o ciclo. A rede congelada do estudo não é reajustada neste pedido.
