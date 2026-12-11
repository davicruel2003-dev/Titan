# Pesquisa

Consulta feita antes de fechar o motor, em dezembro de 2026. O que entrou no código é só o que cabe num contrato de vencimento fixo, com poucos dias de OTC da XGlobal e sem payout autenticado.

## Fontes

1. Bailey, David H.; López de Prado, Marcos. *The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting, and Non-Normality.* The Journal of Portfolio Management 40(5), 2014.  
   https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf  
   https://www.pm-research.com/content/iijpormgmt/40/5/94

2. López de Prado, Marcos. *Advances in Financial Machine Learning.* Wiley, 2018. Rótulo por barreira tripla, meta-labeling e validação com purga e embargo. Resumo do autor:  
   https://www.quantresearch.org/Innovations.htm  
   Excerto didático usado para o enunciado da barreira tripla e do meta-labeling:  
   https://www.garp.org/hubfs/Whitepapers/a1Z1W0000054x6lUAA.pdf

3. Implementação aberta de purga, embargo e CPCV (referência de definição, não dependência):  
   https://github.com/landtml/cpcv-sklearn

4. Gu, Shihao; Kelly, Bryan; Xiu, Dacheng. *Empirical Asset Pricing via Machine Learning.* The Review of Financial Studies, 2020.  
   https://doi.org/10.1093/rfs/hhaa009

5. *Intraday Market Predictability: A Machine Learning Approach.* Journal of Financial Econometrics.  
   https://academic.oup.com/jfec/article-abstract/21/2/485/6400345

6. *How and When Are High-Frequency Stock Returns Predictable?* Management Science.  
   https://pubsonline.informs.org/doi/abs/10.1287/mnsc.2022.02435

7. Hamilton, James D. *A New Approach to the Economic Analysis of Nonstationary Time Series and the Business Cycle.* Econometrica 57(2), 1989.  
   https://doi.org/10.2307/1912559

8. Guo, Chuan; Pleiss, Geoff; Sun, Yu; Weinberger, Kilian Q. *On Calibration of Modern Neural Networks.* ICML 2017.  
   https://arxiv.org/abs/1706.04599

9. Niculescu-Mizil, Alexandru; Caruana, Rich. *Predicting Good Probabilities with Supervised Learning.* ICML 2005.

10. Harvey, Campbell R.; Liu, Yan; Zhu, Heqing. *…and the Cross-Section of Expected Returns.* The Review of Financial Studies, 2016.  
   https://doi.org/10.1093/rfs/hhv059

11. Sculley, D. et al. *Hidden Technical Debt in Machine Learning Systems.* NeurIPS 2015.  
   https://papers.nips.cc/paper/5656-hidden-technical-debt-in-machine-learning-systems

12. Wilson, Edwin B. *Probable Inference, the Law of Succession, and Statistical Inference.* Journal of the American Statistical Association, 1927. Intervalo usado na taxa de acerto.

13. Revisão que separa meta-labeling de fonte de alfa:  
   https://daru.finance/research-review/lopez-de-prado/labeling-and-cross-validation

14. Contexto opcional, nunca candle: Fear & Greed sem chave, https://api.alternative.me/fng/ ; taxas de referência do BCE via Frankfurter, https://frankfurter.dev/providers/ecb/

## Adotado

- Rótulo de barreira vertical: o vencimento fixo liquida no horizonte, não no primeiro toque. O alvo é o sinal de `close[t+h] - close[t]`. Empate fica de fora da taxa de acerto.
- Purga: amostra de treino cujo rótulo invade o bloco seguinte é removida. O embargo é o próprio horizonte, porque o walk-forward só treina no passado.
- Meta-labeling como filtro de abstenção da cadeira (quórum e limiar), não como gerador do lado. O lado vem dos analistas. Sem quórum, AGUARDAR.
- Limiar de abstenção escolhido só na validação, numa grade fixa, maximizando o limite inferior do intervalo de Wilson, com teto de cobertura de 40%.
- Deflated Sharpe Ratio na forma de Bailey e López de Prado, aplicado a retornos unitários +1/-1. Não é Sharpe de dinheiro.
- Correção de Bonferroni entre os dez ativos na aprovação. Escolher o melhor recorte no desenvolvimento e depois olhar só o holdout confirmatório.
- Calibração implícita no peso: membro sem acerto acima de 50% na validação recebe peso zero. Rede neural só entra se ganhar pelo menos 0,01 no limite inferior de Wilson, na validação.
- HMM gaussiano de dois estados, no espírito de Hamilton. A decisão usa o filtro forward, não o suavizador que enxerga o futuro.
- Winsorização 1%/99% com quantis do treino, para o GBM.
- Campeão/desafiante com intervalo mínimo de 24 horas e pelo menos 150 resultados novos. Uma perda não retreina.
- Contexto externo só como série atrasada (dia ou hora já fechados), com rótulo da fonte, e fora do gráfico.

## Rejeitado

- Barreira tripla como rótulo do contrato. O OTC aqui é tratado como vencimento fixo. Um toque no meio do caminho não é a liquidação. Usar o caminho como rótulo mediria outro produto.
- CPCV combinatório. Com cerca de trinta dias, recombinar os mesmos blocos aumenta a seleção sem criar amostra nova.
- Kelly e martingale. Bloqueados por regra de risco, não por resultado.
- Isotônica em amostra curta. Overfit de calibração. Ficou a régua de Wilson e o peso por acerto.
- Rede profunda como padrão. A literatura de retorno diário mostra sinal fraco; a de alta frequência depende de livro de ofertas que este feed não entrega. A rede pequena entra na busca e sai se não melhorar o walk-forward.
- Atualizar peso depois de cada perda. É perseguir ruído.
- Preço de outra fonte no lugar do candle. Fear & Greed, BCE e spot público não desenham o gráfico.
- LLM pago (OpenAI, Anthropic, xAI). Fora do código. LLM gratuito não entra no backtest: o modelo pode ter visto o passado. Peso zero até um teste forward.
- Certificar 80% com payout hipotético ou com amostra pequena.
- Operar os dez ativos por obrigação.
- Declarar monitoramento de 24 horas com o processo parado ou o feed caído.
