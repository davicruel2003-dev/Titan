# CICLO 110 — INVESTIGAÇÃO DE FRONTEIRA: SINAL REAL VS. LIMITE INFORMACIONAL (TITAN VISION AI)

**Data:** 2026-12-26 (America/Sao_Paulo, UTC-3)  
**Branch:** `dev/cycle101-110-frontier-signal-investigation-2026-12-26`  
**Base:** PR #66 (DRAFT) — `dev/post-cycle100-reopening-gate-hardening-2026-12-26` (`73605e26`)  
**Modo de Execução:** `OFFLINE_DIAGNOSTIC_ONLY` (estritamente offline/diagnóstico sobre `dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`)  
**Decisão Final:** **`AGUARDAR`**

---

## 1. Resumo Executivo e Travas Preservadas

Os Ciclos 101–110 investigaram **3 frentes inéditas** sobre o baseline congelado (`MINIMAL_FROZEN_BASELINE`), sem repetir tuning de indicadores esgotados nos Ciclos 1–100:

1. **Frente 1 (Ciclos 101–103):** Estratificação ex-ante por decis (`Q1–Q10`) de volatilidade/instabilidade prevista (`volatility_engine.py` usado exclusivamente como estratificador ex-ante, com bordas ajustadas estritamente no fold de treino).
2. **Frente 2 (Ciclos 104–105):** Acoplamento causal inter-ativos OTC (`t - k`, `k >= 1` com embargo de sobreposição; zero features contemporâneas `k=0` e zero normalização cross-sectional futura).
3. **Frente 3 (Ciclos 106–107):** Modelo causal de 3 classes (`UP / DOWN / NO_EDGE`) e filtro de duração/exaustão de regime por drift (`BOCPD + SimplifiedCausalHMM + RegimeDurationSurvival`), comparando a curva `EV80 × cobertura` contra o baseline binário com guarda anti-colapso (`cobertura >= 1%` e `n >= 30`).

**Resultado consolidado:** **0 descobertas estatisticamente defensáveis** nas 3 frentes (**0/300** e **0/30** na Frente 1; **0/30** na Frente 2; **0/456** pontos válidos na Frente 3 após correção BH/FDR e Bonferroni). O limite informacional do OHLCV OTC público da XGlobal fica formalmente comprovado, e a decisão operacional permanece em **`AGUARDAR`**.

| Trava Inegociável | Status |
|---|---|
| `REAL_ORDERS` | `0` |
| `LIVE_EXECUTION` | `DISABLED` |
| `HOLDOUT` | `FROZEN_AND_UNTOUCHED` (`dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`) |
| `LIVE_COLLECTION_ENABLED` | `False` |
| `LIVE_BROKER_CONNECTION_ENABLED` | `False` |
| `SYNTHETIC_DATA` | `PROHIBITED` |
| `MARTINGALE` | `1.0x_HARD_BLOCKED` |
| Gate em `/workspace/gb70-audit/union_obs.json` | `BLOCKED_AGUARDAR` (`audit_sha256 = 6a2754a03e390af0bf8d0bbb03039f7d5d4930296cf692f00631fa982ac2ea2f`) |

---

## 2. Tabela Completa das 3 Frentes Experimentais

*Breakeven teórico no payout 80% (custo zero): **55,56%** (`1 / 1,80 = 0,555556`).*  
*Inferência: Moving Block Bootstrap determinístico (`EV_LCB 95%`) combinado com p-valor conservador `max(p_MBB, p_binomial_exato)` contra `H0: EV80 <= 0`, seguido de correção Benjamini-Hochberg (`q_BH < 0,05`) e Bonferroni (`p_Bonf < 0,05`).*

| Frente | Escopo Avaliado (Purged WF 4 folds, 10 ativos OTC) | Melhor Subgrupo Válido | `n` / Cobertura | Win Rate | `EV80` | `EV_LCB 95%` | `q_BH` / `p_Bonf` | Sobreviventes BH/FDR | Veredito |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| **Frente 1 — Decis de Volatilidade (300 hipóteses)** | M1/M5/M15 × 10 ativos × Q1–Q10 (vol `AUC 0,713–0,734`, `BSS +0,068 a +0,087`) | `M15 XRPUSDT.OTC Q8` | `181` / `8,22%` | `58,01%` | `+0,0442` | `-0,0552` | `1,0000` / `1,0000` | **0 / 300** | **`AGUARDAR`** |
| **Frente 1 — Decis Pooled (30 hipóteses)** | M1/M5/M15 × Q1–Q10 (agregado nos 10 ativos) | `M1 Q4` | `35.444` / `10,20%` | `51,08%` | `-0,0806` | `-0,0884` | `1,0000` / `1,0000` | **0 / 30** | **`AGUARDAR`** |
| **Frente 2 — Acoplamento Inter-Ativos (`k=1`)** | M1/M5/M15 × 10 ativos (retornos + vol defasados dos 9 pares; anti-leakage `0,0`) | `M1 ADAUSDT.OTC` | `34.748` / `100,0%` | `51,88%` | `-0,0662` | `-0,0749` | `1,0000` / `1,0000` | **0 / 30** | **`AGUARDAR`** |
| **Frente 3 — 3 Classes (`UP/DOWN/NO_EDGE`) & Drift** | 540 pontos totais (`456` válidos + `84` rejeitados por colapso `< 1%` ou `n < 30`) | `M15 XRPUSDT.OTC 3c_ne<=0.25` | `43` / `1,95%` | `62,79%` | `+0,1302` | `-0,0791` | `1,0000` / `1,0000` | **0 / 456** | **`AGUARDAR`** |

### Detalhamento por Frente

#### Frente 1 (Ciclos 101–103) — Volatilidade é Previsível, Direção Não
- O motor causal de volatilidade confirmou forte habilidade out-of-sample como estratificador ex-ante:
  - **M1 (`N = 347.480`):** `Vol AUC = 0,7335`, `Vol BSS = +0,0874`
  - **M5 (`N = 68.520`):** `Vol AUC = 0,7293`, `Vol BSS = +0,0833`
  - **M15 (`N = 22.030`):** `Vol AUC = 0,7126`, `Vol BSS = +0,0683`
- Contudo, condicionar a assertividade direcional em qualquer decil de volatilidade prevista (`Q1–Q10`) não gera borda econômica: todos os 30 decis agregados por timeframe permanecem com `EV80 <= -0,0806` e `EV_LCB <= -0,0884`, e nenhuma das 300 combinações `(TF, ativo, decil)` sobrevive a BH/FDR ou apresenta `EV_LCB > 0`.

#### Frente 2 (Ciclos 104–105) — Acoplamento Causal Inter-Ativos OTC (`k = 1`)
- **Anti-leakage (+25% perturbação futura nas últimas 100 barras em todos os ativos):** `max_diff == 0.0` em M1, M5 e M15.
- **Deltas médios contra `MINIMAL_FROZEN_BASELINE` (Purged WF 4 folds):**

| Timeframe | Barras Alinhadas | `ΔAUC (Dir)` | `ΔBSS (Dir)` | `ΔEV80 (Dir)` | `ΔAUC (Vol)` | `ΔBSS (Vol)` | WR Médio Acoplado | `EV80` Médio | `EV_LCB` Médio |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M1** | 43.586 | `-0,00184` | `-0,00056` | `-0,00416` | `-0,00089` | `-0,00069` | `50,52%` | `-0,0906` | `-0,0988` |
| **M5** | 8.717 | `-0,00041` | `-0,00224` | `-0,00021` | `-0,00506` | `-0,00618` | `50,06%` | `-0,0989` | `-0,1166` |
| **M15** | 2.905 | `+0,00214` | `-0,00569` | `+0,00508` | `-0,01089` | `-0,01391` | `49,90%` | `-0,1019` | `-0,1317` |

- Retornos e volatilidade defasados (`t - 1`) dos 9 pares OTC não superam o baseline nem na direção nem na previsão de regime/volatilidade (reduzindo BSS em todos os timeframes por adição de ruído dimensional).

#### Frente 3 (Ciclos 106–107) — 3 Classes (`UP/DOWN/NO_EDGE`) e Filtro de Drift/Exaustão
- Comparação da curva média `EV80 × cobertura` (média nos 10 ativos):
  - **M1:** Baseline binário (`100%`: WR `50,75%`, EV `-0,0865`; `44,9%`: WR `50,80%`, EV `-0,0856`) vs. 3-classes (`100%`: WR `49,86%`, EV `-0,1026`; `50,4%`: WR `49,90%`, EV `-0,1018`; `3c_ne<=0.25` colapsa para `0,0%`, `n=3`) vs. filtro de drift (`84,6%→23,9%`: WR `50,72–50,80%`, EV `-0,0870 a -0,0857`).
  - **M5:** Baseline binário (`100%`: WR `50,07%`, EV `-0,0987`) vs. 3-classes (`49,6%`: WR `49,63%`, EV `-0,1066`; `3c_ne<=0.25` colapsa para `0,4%`) vs. filtro de drift (`24,1%`: WR `50,58%`, EV `-0,0896`, LCB `-0,1253`).
  - **M15:** Baseline binário (`100%`: WR `49,61%`, EV `-0,1069`) vs. 3-classes (`49,4%`: WR `49,71%`, EV `-0,1053`; `3c_ne<=0.25`: `n=492`, cobertura `2,2%`, WR `50,43%`, EV `-0,0923`, LCB `-0,4086`) vs. filtro de drift (`24,7%`: WR `49,53%`, EV `-0,1084`).
- **Nota metodológica de transparência (artefato de amostra pequena):** Em `M15 USDJPY.OTC 3c_ne<=0.25`, observou-se `19/25` (`76,0%`, cobertura `1,13%`). Esse ponto foi corretamente rejeitado por dois controles independentes: (i) guarda de tamanho mínimo (`n = 25 < 30`, sem IC defensável), e (ii) teste binomial exato contra o breakeven (`P(Binom(25, 5/9) >= 19) = 0,0286 → q_BH = 1,0000` após correção de 456+ comparações), confirmado pelo agregado M15 `3c_ne<=0.25` nos 10 ativos (`WR = 50,43%`, `EV80 = -0,0923`).

---

## 3. Comparação Honesta: Melhor Subgrupo vs. Breakeven (55,56%)

- O melhor subgrupo operacionalmente válido entre todas as 3 frentes (`M15 XRPUSDT.OTC 3c_ne<=0.25`, `n=43`, cobertura `1,95%`) registrou WR pontual de `62,79%` (`+7,23 p.p.` acima do breakeven de `55,56%`), porém com intervalo de confiança inferior profundamente negativo (`EV_LCB = -0,0791`, `q_BH = 1,0000`, `p_Bonf = 1,0000`), sendo indistinguível de flutuação aleatória em 456 comparações.
- Em amostras grandes (`n > 10.000`), nenhum método em nenhuma das 3 frentes ultrapassou `51,9%` de win rate — permanecendo **3,7 a 5,7 pontos percentuais abaixo do breakeven de 55,56%** mesmo assumindo custo zero e payout ideal de 80%.

---

## 4. Checklist Exato de Dados Ausentes na XGlobal para Sair do Teto de ~50%

Os resultados dos Ciclos 1–110 demonstram que barras OHLCV OTC públicas já foram exauridas até o limite informacional. Para que qualquer nova investigação direcional faça sentido científico no futuro, é obrigatório obter **todos** os dados abaixo de fonte auditada:

- [ ] **Endpoint oficial documentado de comprovantes de liquidação** (recibos assinados/auditáveis da corretora, com ID único de ordem, ativo, direção, stake, payout efetivo e resultado liquidado).
- [ ] **Timestamp contratual de liquidação e de entrada** (`event_time`, `order_ack_time`, `entry_price_filled`, `expiry_price_official`) para eliminar divergência entre candle público e preço real de liquidação.
- [ ] **Cotações Bid/Ask em nível de tick** (não apenas preço médio/close de candle M1) com carimbo de tempo em milissegundos sincronizado.
- [ ] **Spread efetivo e slippage por horário/ativo** (incluindo variação de payout dinâmico em tempo real, já que quedas de payout abaixo de 80% elevam o breakeven acima de 55,56%).
- [ ] **Order Book / Profundidade L2 ou fluxo real de ordens** (se o instrumento tiver livro real; em OTC sintético/proprietário de corretora, sem livro público, a assimetria estrutural favorece permanentemente o market maker).

---

## 5. Recomendação Objetiva

**Manter `AGUARDAR` no OHLCV OTC atual da XGlobal e não investir mais ciclos em modelos direcionais sobre esse dataset.**  
Caso o projeto decida buscar borda real no futuro, a recomendação técnica objetiva é **migrar a pesquisa offline para uma fonte com microestrutura verificável** (ex.: bolsa regulada ou exchange com feed L2/trades/bid-ask auditáveis e recibos oficiais de execução), mantendo o TITAN atual congelado como arquitetura de referência fail-closed (`REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`) até que o `research_reopening_gate.py` seja legitimamente satisfeito.

---

## 6. Checklist de Auditoria (SHA-256 e Travas)

- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` (inalterado)
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` (inalterado)
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` (inalterado)
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (inalterado)
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` (inalterado)
