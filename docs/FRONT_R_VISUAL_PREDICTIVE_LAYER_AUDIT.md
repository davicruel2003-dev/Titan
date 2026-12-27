# Frente R — Camada Visual Preditiva, Overlays Inteligentes e Scanner Gráfico Interno (TITAN VISION AI)

## 1. Governança, Base e Travas Obrigatórias
- **Repositório:** `davicruel2003-dev/Titan`
- **Branch da Frente R:** `dev/front-r-visual-predictive-layer-2026-12-26`
- **Branch-base (PR #88 — Frente Q):** `dev/front-q-consolidated-integration-release-readiness-2026-12-26` (`a0c21a5721a17560f40ed3698970e92bcdc436d4`)
- **Tipo de PR:** `DRAFT` direcionada à branch da Frente Q (sem merge, sem deploy, sem restart de produção)
- **Escopo visual:** **100% exclusivo na interface interna do TITAN VISION AI** (`render_target = "TITAN_INTERNAL_UI_ONLY"`, `xglobal_injection = False`). Nenhum overlay, CSS, DOM ou script foi adicionado à XGlobal ou à ponte somente leitura (`bridge_routes.py`).

### Travas Inegociáveis Preservadas
- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `PREDICTIVE_INFLUENCE_AUTHORIZED = False`
- **`DECISION = AGUARDAR`**

---

## 2. Arquitetura em 3 Camadas Estritamente Separadas
Implementada em `backend/app/front_r_visual_predictive_layer.py` e exposta em `GET /api/visual-layer`:

1. **Camada 1 — Visualização (`visualization`):** payload de candles fechados + séries/polígonos/marcadores para o gráfico SVG nativo do TITAN (zero CDN externa, zero dependência paga), com controles individuais (toggles) para R1, R2 e R3, seletor de timeframe (`M1`, `M5`, `M15`), legenda clara e limpeza imediata dos overlays ao trocar ativo/timeframe/domínio.
2. **Camada 2 — Extração de Características Causais (`causal_features`):** higienização rigorosa de qualidade de dados (`INCOMPLETE_CANDLE_EXCLUDED`, `DUPLICATE_TIMESTAMP`, `OUT_OF_ORDER_TIMESTAMP`, `MISSING_GAP`, `STALE_DATA`, `INSUFFICIENT_DATA`), operando **estritamente sobre candles fechados**:
   - **R1 — Médias Móveis Visuais:** EMA 9, EMA 21 e SMA 50 causais, inclinação (`slope_bps`), direção, distância preço↔média, separação entre médias, cruzamentos confirmados em candle fechado (com aviso explícito de que cruzamento isolado não é previsão confiável) e estado de alinhamento/conflito.
   - **R2 — Canal de Tendência Causal:** regressão OLS estritamente sobre janela histórica fechada `[t - W + 1 .. t]`, classificação (`UP_CHANNEL`, `DOWN_CHANNEL`, `SIDEWAYS_CHANNEL`), inclinação, largura, posição do preço no canal (`0..1`), rompimentos confirmados por candle fechado comparando `close[t]` contra o canal projetado até `t-1` (`uses_future_information = False`) e sinalização de candidato a mudança de regime.
   - **R3 — Topos e Fundos Causais:** confirmação estritamente causal com `k = 2` candles fechados à direita (`confirmed_at_index = pivot_index + 2 <= n - 1`), sequência estrutural (`ASCENDING_HH_HL`, `DESCENDING_LH_LL`, `SIDEWAYS_RANGE`, `MIXED_STRUCTURE`), rompimento estrutural (`BOS_UP`/`BOS_DOWN`) e regiões relevantes de suporte/resistência.
   - **R4 — Scanner Gráfico Interno:** tendência, regime de mercado, inclinação, volatilidade realizada, estrutura de preço, proximidade de suportes/resistências, alinhamento ou conflito, qualidade/atualidade dos dados e lista objetiva de condições de `AGUARDAR`. Nunca inventa padrões quando `INSUFFICIENT_DATA`.
   - **R5 — Explicação Visual Rastreável:** elementos identificados, concordâncias, divergências, dados ausentes, condições impeditivas e motivo explícito de `AGUARDAR`, vinculados a `symbol`, `timeframe`, `market_domain`, `contract_type`, `cost_status` e `trace_id`.
3. **Camada 3 — Influência Preditiva (`predictive_influence`):** explicitamente **desabilitada** (`predictive_influence_authorized = False`, `can_override_operational_contract = False`, `can_change_decision_from_aguardar = False`, `calibrated_probability_from_indicators = False`).

---

## 3. Evidência de Separação Absoluta TITAN vs XGlobal
- `frontend/app.js` renderiza `#front-r-visual-section` com `data-render-target="TITAN_INTERNAL_UI_ONLY"` e badge `SOMENTE TITAN · SEM XGLOBAL`.
- `backend/app/bridge_routes.py` permanece inalterado (somente leitura) e sem qualquer referência a overlays, DOM ou CSS da Frente R.
- Nenhuma extensão, userscript ou injeção na XGlobal foi criada ou alterada.

---

## 4. Validação Preditiva Causal vs Baseline (Seção 7)
- **Fontes reais:** Binance Public Data Vision cacheadas fora do Git (`/workspace/gb107-front-h-data/processed/` e `/workspace/gb108-front-i-data/processed/`).
- **Holdout congelado:** **NÃO acessado, NÃO alterado, NÃO utilizado para calibração** (SHA-256 intacto).
- **Protocolo:** separação cronológica, Purged Walk-Forward (5 folds, purge=3 barras, embargo=5 barras), teste de perturbação futura em todos os 6 datasets (`max_abs_diff = 0.0`, `zero_leakage = True`), Moving Block Bootstrap (1000 reamostras, IC 95%), correção BH/FDR (q=0.05) e Bonferroni, sensibilidade a atrasos (`d = 0, 1`) e avaliação líquida após custos conhecidos (`spread_bps` L1 real + taxa Maker VIP0 `4.0 bps` RT em `CRYPTO_FUTURES`; nunca preenchendo custos desconhecidos com zero em `CRYPTO_SPOT`).

### Síntese Estatística (36 Combinações Avaliadas)
- **Zero leakage (perturbação futura):** `6/6 PASS` (`max_abs_diff = 0.0`)
- **Sobreviventes BH/FDR (incremento visual > baseline):** **`0 / 36`**
- **Sobreviventes Bonferroni (incremento visual > baseline):** **`0 / 36`**
- **Sobreviventes com `EV_LCB_95 > 0` líquido após custos conhecidos:** **`0 / 36`**
- **Conclusão estatística:** As características visuais R1–R3 enriquecem a leitura descritiva e a explicabilidade no TITAN, mas **não demonstraram incremento preditivo estatisticamente significativo nem vantagem líquida positiva** após custos. Portanto, `predictive_influence_authorized = False` e `DECISION = AGUARDAR`.

### Resultados Detalhados por Domínio, Ativo, Timeframe e Atraso

| Domínio | Ativo | TF | Atraso | N OOS | Hit Rate (Base → Vis) | Δ Visual − Base (bps, IC 95%) | EV Líquido Visual (bps, IC 95%) | Estab. Folds (Δ>0) | Gates (BH / NetLCB>0) |
|---|---|---|---|---:|---|---|---|---|---|


### Domínios Bloqueados (Sem Transferência Automática de Cripto)
- **`FX_SPOT`:** `DATA_BLOCKED` / `INSUFFICIENT_EVIDENCE` — sem feed histórico L1 com bid/ask e custos reais verificáveis.
- **`CONVENTIONAL_OTHER`:** `DATA_BLOCKED` / `INSUFFICIENT_EVIDENCE` — sem feed histórico com custos completos verificáveis.
- **`XGLOBAL_OTC`:** `DATA_BLOCKED` / `INSUFFICIENT_EVIDENCE` — `XGLOBAL_DEPENDENCY_ENABLED = False`; microestrutura e custos reais não comprovados.

---

## 5. Testes Executados (Python, JS e Navegador Real)
- **Python (`backend/tests/test_front_r_visual_predictive_layer.py`):** 22 testes cobrindo R1–R5, qualidade de dados (ausentes, incompletos, atrasados, duplicados, fora de ordem), ausência de lookahead (`max_abs_diff = 0.0`), isolamento dos 5 domínios × 3 timeframes (`M1`, `M5`, `M15`), endpoint `GET /api/visual-layer`, separação TITAN vs XGlobal e integridade dos 5 SHA-256.
- **JS Contrato Visual (`frontend/test_front_r_visual_layer.mjs`):** 100% PASS.
- **Navegador Real Google Chrome (`frontend/test_front_r_browser_acceptance.mjs`):** 100% PASS nos 3 viewports (`1440×900`, `390×844`, `360×740`), com `overlaps = 0`, `overflowX <= 0`, cliques reais nos toggles R1/R2/R3, troca real de timeframe `M1 → M5 → M15`, limpeza de overlays e estado `INSUFFICIENT_DATA`.
- **Capturas de tela reais fora do Git:**
  - `/workspace/gb117-front-r-audit/screenshots/titan-visual-desktop-1440x900.png`
  - `/workspace/gb117-front-r-audit/screenshots/titan-visual-mobile-390x844.png`
  - `/workspace/gb117-front-r-audit/screenshots/titan-visual-mobile-360x740.png`

---

## 6. Limitações e Pendências Restantes
1. **Sem vantagem preditiva líquida comprovada:** `0` sobreviventes BH/FDR/Bonferroni e `0` com `EV_LCB_95 > 0` líquido; a camada visual permanece estritamente descritiva/explicativa.
2. **Custos desconhecidos em 4 domínios:** `CRYPTO_SPOT` (sem book L1 histórico gratuito), `FX_SPOT`, `CONVENTIONAL_OTHER` e `XGLOBAL_OTC` permanecem bloqueados para autorização operacional.
3. **Observabilidade volátil herdada (Frente P–Q):** registro em memória (`max_entries = 500`), sem persistência em disco/banco nesta frente.
4. **Cadeia de PRs em DRAFT:** requer merge ordenado em etapa futura autorizada pelo proprietário antes de qualquer deploy em staging/produção.

---

## 7. Integridade dos 5 Arquivos Protegidos (SHA-256)
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

**DECISÃO FINAL OBRIGATÓRIA: `AGUARDAR`**
