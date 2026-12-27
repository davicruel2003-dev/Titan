"""Frente AA — Consolidação Final de Evidências, Governança Preditiva e Prontidão Web.

Consolida de forma auditável e rastreável as evidências das Frentes B até Z em
davicruel2003-dev/Titan, implementa o Contrato de Evidências (7 estados independentes
sem promoção automática), registra a Correção Metodológica da Latência (sem alterar os
resultados originais da Frente Z), define a Matriz de Prontidão (7 dimensões separando
prontidão web de prontidão financeira/operacional) e fornece o payload auditado da
Central de Evidências e Governança (GET /api/evidence-center).

VEREDITO OBRIGATÓRIO: DECISION = "AGUARDAR".
"""

from __future__ import annotations

import hashlib
from copy import deepcopy
from pathlib import Path
from typing import Any

FRONT_AA_VERSION = "1.0.0-front-aa"
FRONT_AA_BRANCH = "dev/front-aa-final-evidence-governance-web-readiness-2026-12-27"
FRONT_AA_BASE_BRANCH = "dev/front-z-economic-robustness-uncertain-costs-2026-12-27"
FRONT_AA_BASE_COMMIT = "41d9f5b69fd3e310585e1cc50c95973aa2f7ca8a"
FRONT_AA_PR_NUMBER = 98
FRONT_AA_AUDIT_DATE = "2026-12-27"

APPROVED_RESEARCH_DOMAIN = "CRYPTO_FUTURES"
PROHIBITED_EXTRAPOLATION_DOMAINS = (
    "CRYPTO_SPOT",
    "FX_SPOT",
    "CONVENTIONAL_OTHER",
    "XGLOBAL_OTC",
)

FRONT_AA_LOCK_STATE: dict[str, Any] = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

PROTECTED_FILES_EXPECTED_SHA256: dict[str, str] = {
    "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
    "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
    "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    "/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json": "feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af",
    "/workspace/gb70-audit/union_obs.json": "0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551",
}

# =============================================================================
# SEÇÃO 3 — CONSOLIDAÇÃO AUDITADA DAS FRENTES B ATÉ Z (PR #74 A PR #97)
# Nota histórica: não existe Frente F na cadeia de PRs/commits do repositório.
# =============================================================================

REQUIRED_FRONT_RECORD_FIELDS: tuple[str, ...] = (
    "front_id",
    "pr_number",
    "commit",
    "objective",
    "datasets_used",
    "domain",
    "observation_count",
    "methodology",
    "result",
    "limitations",
    "approval_status",
    "dependencies",
    "reproduction_evidence",
)

FRONTS_B_TO_Z_REGISTRY: list[dict[str, Any]] = [
    {
        "front_id": "B",
        "pr_number": 74,
        "commit": "a7e7d8a4",
        "objective": "Abstenção seletiva, calibração de incerteza e detector causal de regimes de LOSS (M1/M5/M15).",
        "datasets_used": ["Recorte histórico de pesquisa OTC (local /workspace/gb70-audit/union_obs.json)"],
        "domain": "XGLOBAL_OTC",
        "observation_count": "Recorte local OTC (dependente de artefato fora do Git)",
        "methodology": "UncertaintyCalibrator, CausalLossRegimeDetector, SelectiveAbstentionGate com testes causais.",
        "result": "Código testado; EV_LCB_95 <= 0 em M1/M5/M15; decisão mantida em AGUARDAR.",
        "limitations": "Pesquisa offline; sem ligação ao runtime operacional; sem vantagem econômica positiva.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #73"],
        "reproduction_evidence": "backend/app/front_b_predictive_intelligence.py; docs/FRONT_B_PREDICTIVE_INTELLIGENCE_AUDIT.md; pytest",
    },
    {
        "front_id": "C",
        "pr_number": 75,
        "commit": "5d4aa72d",
        "objective": "Auditoria de lacuna de microestrutura, triagem OOS de 10 motores e diagnóstico estrutural de LOSS.",
        "datasets_used": ["Recorte histórico local de pesquisa (offline)"],
        "domain": "XGLOBAL_OTC",
        "observation_count": "21 combinações/hipóteses em 10 motores OOS",
        "methodology": "Triagem OOS de 10 motores, correção múltipla BH/FDR e Bonferroni, diagnóstico de LOSS.",
        "result": "0/10 motores promovidos; 0/21 sobreviventes a BH/FDR e Bonferroni; decisão AGUARDAR.",
        "limitations": "Ausência de microestrutura L2+; artefatos históricos locais fora do Git no CI.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #74 (front_b)"],
        "reproduction_evidence": "backend/app/front_c_edge_discovery.py; docs/FRONT_C_EDGE_DISCOVERY_AND_LOSS_DIAGNOSIS_AUDIT.md",
    },
    {
        "front_id": "D",
        "pr_number": 76,
        "commit": "05c71509",
        "objective": "Matriz XGlobal, reconciliação 1:1, infraestrutura de microestrutura, staging Neon offline e ledger prospectivo.",
        "datasets_used": ["Fixtures determinísticas de reconciliação e harness staging offline"],
        "domain": "MULTI_DOMAIN_INFRA",
        "observation_count": "Infraestrutura de software e reconciliação (sem série econômica aprovada)",
        "methodology": "Harness de staging Neon offline, ledger prospectivo JSONL e validação de integridade.",
        "result": "Infraestrutura offline validada em testes; nenhuma ativação real ou dependência XGlobal.",
        "limitations": "Neon real depende de opt-in humano; sem coleta ao vivo ou execução real.",
        "approval_status": "TECH_TESTED_NOT_OPERATIONAL",
        "dependencies": ["PR #75 (front_c)"],
        "reproduction_evidence": "backend/app/front_d_evidence_infrastructure.py; docs/FRONT_D_EVIDENCE_AND_PROSPECTIVE_INFRASTRUCTURE_AUDIT.md",
    },
    {
        "front_id": "E",
        "pr_number": 77,
        "commit": "029a1fef",
        "objective": "Auditoria consolidada das Frentes B–D, reconciliação de proveniência, ledger JSONL e fixtures de CI.",
        "datasets_used": ["Registros das Frentes B–D e fixtures de CI"],
        "domain": "GOVERNANCE_CONSOLIDATION",
        "observation_count": "Consolidação de artefatos B–D",
        "methodology": "Reconciliação de proveniência e verificação de prontidão prospectiva.",
        "result": "Consolidação B–D concluída com testes verdes; decisão mantida em AGUARDAR.",
        "limitations": "Não gera vantagem preditiva; apenas governança e integridade.",
        "approval_status": "TECH_TESTED_NOT_OPERATIONAL",
        "dependencies": ["PR #74", "PR #75", "PR #76"],
        "reproduction_evidence": "backend/app/front_e_readiness_consolidation.py; docs/FRONT_E_ASSERTIVENESS_AND_CONSOLIDATED_AUDIT.md",
    },
    {
        "front_id": "G",
        "pr_number": 78,
        "commit": "4666f7f3",
        "objective": "Pesquisa independente de edge M1/M5/M15, motor causal de LOSS em 12 categorias e gate experimental 3-way.",
        "datasets_used": ["Dados históricos de pesquisa offline"],
        "domain": "XGLOBAL_OTC",
        "observation_count": "M1/M5/M15 (offline)",
        "methodology": "Motor causal de LOSS de 12 categorias e gate experimental em 3 vias.",
        "result": "Código e testes aprovados; sem edge econômico positivo aprovado; AGUARDAR.",
        "limitations": "Pesquisa offline sem validação de custos reais ou execução.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #77 (front_e)"],
        "reproduction_evidence": "backend/app/front_g_independent_edge_and_loss.py; docs/FRONT_G_INDEPENDENT_PREDICTIVE_EDGE_AUDIT.md",
    },
    {
        "front_id": "H",
        "pr_number": 79,
        "commit": "91f257f7",
        "objective": "Microestrutura de mercado, hipóteses de order-flow H1–H8, novos alvos e auditoria incremental 5-way.",
        "datasets_used": ["Dados públicos históricos de crypto futures (Binance Public Data)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "Recorte de pesquisa H1–H8 (artefatos locais em /workspace/gb107-front-h-data)",
        "methodology": "Avaliação causal de hipóteses H1–H8 e auditoria incremental em 5 vias.",
        "result": "Hipóteses auditadas com testes verdes; sem autorização operacional; AGUARDAR.",
        "limitations": "Alguns testes de artefatos locais são ignorados no CI remoto quando /workspace não está montado.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_UNPROVEN",
        "dependencies": ["PR #78 (front_g)"],
        "reproduction_evidence": "backend/app/front_h_microstructure_orderflow.py; docs/FRONT_H_MICROSTRUCTURE_AND_TARGETS_AUDIT.md",
    },
    {
        "front_id": "I",
        "pr_number": 80,
        "commit": "7aa8f23a",
        "objective": "Persistência de H5, generalização cross-asset, regimes causais, gate seletivo e auditoria de edge líquido.",
        "datasets_used": ["Séries históricas públicas CRYPTO_FUTURES"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "Avaliação cross-asset offline",
        "methodology": "Regimes causais, generalização entre ativos e auditoria de edge líquido.",
        "result": "Sem confirmação de edge líquido sustentável para operação real; AGUARDAR.",
        "limitations": "Custos completos de execução não observados; sem extrapolação para OTC.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #79 (front_h)"],
        "reproduction_evidence": "backend/app/front_i_edge_persistence.py; docs/FRONT_I_EDGE_PERSISTENCE_AND_GENERALIZATION_AUDIT.md",
    },
    {
        "front_id": "J",
        "pr_number": 81,
        "commit": "18ef90b1",
        "objective": "Fronteira de viabilidade econômica, horizontes preditivos, decaimento por latência e limites estruturais.",
        "datasets_used": ["Séries históricas públicas CRYPTO_FUTURES"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "Multi-horizonte offline",
        "methodology": "Análise multi-horizonte de viabilidade econômica e sensibilidade estrutural.",
        "result": "Limites estruturais documentados; sem viabilidade econômica comprovada; AGUARDAR.",
        "limitations": "Latência contínua e slippage reais indisponíveis.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #80 (front_i)"],
        "reproduction_evidence": "backend/app/front_j_economic_feasibility.py; docs/FRONT_J_ECONOMIC_FEASIBILITY_AUDIT.md",
    },
    {
        "front_id": "K",
        "pr_number": 82,
        "commit": "b845d9fe",
        "objective": "Arquitetura preditiva de oportunidades, distribuição de movimento e validade temporal.",
        "datasets_used": ["Séries históricas públicas CRYPTO_FUTURES"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "Avaliação multi-horizonte de amplitude/movimento",
        "methodology": "Análise de distribuição de movimentos e validade temporal causal.",
        "result": "Previsibilidade de magnitude/volatilidade identificada, sem edge direcional líquido; AGUARDAR.",
        "limitations": "Previsibilidade de volatilidade não implica previsibilidade direcional lucrativa.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #81 (front_j)"],
        "reproduction_evidence": "backend/app/front_k_opportunity_prediction.py; docs/FRONT_K_OPPORTUNITY_PREDICTION_AUDIT.md",
    },
    {
        "front_id": "L",
        "pr_number": 83,
        "commit": "a19ca581",
        "objective": "Auditoria experimental de falsificação, 15 sondas adversariais e correções L-D1/L-D2/L-D3.",
        "datasets_used": ["Sondas determinísticas e séries históricas de pesquisa"],
        "domain": "RESEARCH_VALIDATION",
        "observation_count": "15 probes de falsificação",
        "methodology": "Falsificação experimental, testes de leakage, permutação e correções estruturais L-D1/L-D2/L-D3.",
        "result": "15 probes executadas e correções aplicadas; nenhum sinal promovido; AGUARDAR.",
        "limitations": "Validação metodológica não produz rentabilidade.",
        "approval_status": "TECH_TESTED_CAUSALITY_HARDENED",
        "dependencies": ["PR #82 (front_k)"],
        "reproduction_evidence": "backend/app/front_l_experimental_falsification.py; docs/FRONT_L_EXPERIMENTAL_FALSIFICATION_AUDIT.md",
    },
    {
        "front_id": "M",
        "pr_number": 84,
        "commit": "08e86d4f",
        "objective": "Compatibilidade de domínio de mercado, auditoria de evidência gratuita e travas de transferibilidade.",
        "datasets_used": ["Matriz de compatibilidade de 5 domínios de mercado"],
        "domain": "MULTI_DOMAIN_GOVERNANCE",
        "observation_count": "5 domínios de mercado auditados",
        "methodology": "Travas estritas de isolamento entre domínios e proibição de transferência CRYPTO_FUTURES -> OTC.",
        "result": "Isolamento de domínios formalizado; dependência paga bloqueada; AGUARDAR.",
        "limitations": "Bloqueia transferência indevida; não resolve ausência de dados em outros domínios.",
        "approval_status": "TECH_TESTED_GOVERNANCE_ACTIVE",
        "dependencies": ["PR #83 (front_l)"],
        "reproduction_evidence": "backend/app/front_m_market_domain_transferability.py; docs/FRONT_M_MARKET_DOMAIN_TRANSFERABILITY_AUDIT.md",
    },
    {
        "front_id": "N",
        "pr_number": 85,
        "commit": "913bf1b9",
        "objective": "Contrato operacional canônico de domínio, preservação da UI .OTC e guarda backend-first de execução.",
        "datasets_used": ["Contrato operacional + testes de API e UI"],
        "domain": "RUNTIME_CONTRACT",
        "observation_count": "Endpoints /api/domain-contract, /api/traces, /api/decisions/validate e testes JS",
        "methodology": "Contrato canônico de 5 domínios, trace_id obrigatório e bloqueio HTTP 403 para execução.",
        "result": "Contrato operacional integrado ao runtime e validado em Python e JS; REAL_ORDERS=0; AGUARDAR.",
        "limitations": "Garante segurança e rastreabilidade; não autoriza operação financeira.",
        "approval_status": "TECH_TESTED_RUNTIME_INTEGRATED",
        "dependencies": ["PR #84 (front_m)"],
        "reproduction_evidence": "backend/app/front_n_operational_domain_contract.py; frontend/test_front_n_ui_contract.mjs; docs/FRONT_N_OPERATIONAL_DOMAIN_CONTRACT_AUDIT.md",
    },
    {
        "front_id": "O",
        "pr_number": 86,
        "commit": "69d32db1",
        "objective": "Auditoria independente de aceitação E2E, endurecimento de candles/traces e guarda contra decisão obsoleta na UI.",
        "datasets_used": ["Fixtures E2E de runtime e contrato operacional"],
        "domain": "RUNTIME_E2E",
        "observation_count": "Fluxos E2E backend + frontend",
        "methodology": "Testes E2E independentes, rejeição de respostas obsoletas e auditoria de observabilidade.",
        "result": "Aceitação E2E aprovada; decisão operacional travada em AGUARDAR.",
        "limitations": "Fixtures de software validam estabilidade do app, não edge preditivo.",
        "approval_status": "TECH_TESTED_RUNTIME_INTEGRATED",
        "dependencies": ["PR #85 (front_n)"],
        "reproduction_evidence": "frontend/test_front_o_e2e_acceptance.mjs; docs/FRONT_O_INDEPENDENT_E2E_ACCEPTANCE_AUDIT.md",
    },
    {
        "front_id": "P",
        "pr_number": 87,
        "commit": "74f82cc9",
        "objective": "Validação visual em Chromium real, resiliência de frontend A–P e auditoria de trace_id.",
        "datasets_used": ["Execução real em Google Chrome (CDP) nos viewports desktop e mobile"],
        "domain": "WEB_UI_RESILIENCE",
        "observation_count": "Cenários A–P em navegador real",
        "methodology": "Testes em Chrome real (CDP nativo), falhas HTTP 500, offline e verificação visual.",
        "result": "Resiliência web aprovada em Chrome real; AGUARDAR mantido.",
        "limitations": "Prontidão de UI não equivale a prontidão financeira.",
        "approval_status": "TECH_TESTED_WEB_VERIFIED",
        "dependencies": ["PR #86 (front_o)"],
        "reproduction_evidence": "frontend/test_front_p_resilience.mjs; frontend/test_front_p_browser_acceptance.mjs; docs/FRONT_P_BROWSER_TRACE_ACCEPTANCE_AUDIT.md",
    },
    {
        "front_id": "Q",
        "pr_number": 88,
        "commit": "a0c21a57",
        "objective": "Auditoria consolidada da cadeia de PRs (#73–#87), checkout limpo, reprodutibilidade e readiness técnico.",
        "datasets_used": ["Cadeia git PR #73–#87 e checkout limpo independente"],
        "domain": "RELEASE_GOVERNANCE",
        "observation_count": "15 PRs auditadas, 0 conflitos, 1076 testes Python + 5 suítes JS",
        "methodology": "git merge-tree, clone limpo independente, auditoria de testes ignorados e CI remoto.",
        "result": "Reprodutibilidade técnica confirmada; 15 referências locais documentadas; AGUARDAR.",
        "limitations": "9 testes antigos dependem de /workspace local e fazem skip limpo no CI remoto.",
        "approval_status": "TECH_TESTED_GOVERNANCE_VERIFIED",
        "dependencies": ["PR #73..#87"],
        "reproduction_evidence": "frontend/test_front_q_product_acceptance.mjs; docs/FRONT_Q_CONSOLIDATED_RELEASE_READINESS.md",
    },
    {
        "front_id": "R",
        "pr_number": 89,
        "commit": "04c264fe",
        "objective": "Camada visual preditiva causal (R1–R5: EMA9, EMA21, SMA50, canal, swings, scanner interno, explicação).",
        "datasets_used": ["Endpoint /api/visual-layer sobre candles fechados causais"],
        "domain": "WEB_VISUAL_LAYER",
        "observation_count": "5 componentes visuais (R1–R5) estritamente descritivos",
        "methodology": "Cálculo causal sem lookahead, renderização SVG interna TITAN, testes Python/JS/Chrome.",
        "result": "Camada visual R1–R5 validada em Chrome real; puramente descritiva; predictive_influence_authorized=False.",
        "limitations": "Overlays descritivos não possuem validação de vantagem econômica nem geram ordens.",
        "approval_status": "TECH_TESTED_DESCRIPTIVE_ONLY",
        "dependencies": ["PR #88 (front_q)"],
        "reproduction_evidence": "backend/app/front_r_visual_predictive_layer.py; frontend/test_front_r_visual_layer.mjs; frontend/test_front_r_browser_acceptance.mjs; docs/FRONT_R_VISUAL_PREDICTIVE_LAYER_AUDIT.md",
    },
    {
        "front_id": "S",
        "pr_number": 90,
        "commit": "2e22554e",
        "objective": "Auditoria de integração real, atualização contínua, concorrência e confiabilidade em runtime da camada visual.",
        "datasets_used": ["Execução real em Chrome (1440x900, 390x844, 360x740) com respostas fora de ordem e HTTP 500"],
        "domain": "WEB_VISUAL_RUNTIME",
        "observation_count": "3 viewports + testes de concorrência/out-of-order/HTTP 500",
        "methodology": "CDP nativo em Chrome real, controle de race conditions e preservação de AGUARDAR.",
        "result": "Integridade de runtime visual confirmada nos 3 viewports e no CI remoto; AGUARDAR.",
        "limitations": "Estabilidade visual não comprova retorno financeiro.",
        "approval_status": "TECH_TESTED_WEB_VERIFIED",
        "dependencies": ["PR #89 (front_r)"],
        "reproduction_evidence": "frontend/test_front_s_visual_runtime_integrity.mjs; frontend/test_front_s_browser_acceptance.mjs; docs/FRONT_S_VISUAL_RUNTIME_INTEGRITY_AUDIT.md",
    },
    {
        "front_id": "T",
        "pr_number": 91,
        "commit": "1d44e86b",
        "objective": "Auditoria de valor preditivo incremental, diagnóstico WIN/LOSS e avaliação de abstenção.",
        "datasets_used": ["Binance Public Data CRYPTO_FUTURES (recorte inicial)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "21.600 barras M1 (3 ativos × 5 dias)",
        "methodology": "Purged Walk-Forward, MBB IC95%, BH/FDR, Bonferroni e avaliação incremental.",
        "result": "Nenhuma hipótese direcional com EV_LCB_95 > 0; apenas estrutura de magnitude/volatilidade; AGUARDAR.",
        "limitations": "Janela inicial pequena (5 dias), depois expandida nas Frentes W, X e Y.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #90 (front_s)"],
        "reproduction_evidence": "backend/app/front_t_incremental_predictive_audit.py; docs/FRONT_T_INCREMENTAL_PREDICTIVE_INFORMATION_AUDIT.md",
    },
    {
        "front_id": "U",
        "pr_number": 92,
        "commit": "849e87fc",
        "objective": "Auditoria de oportunidades econômicas, horizontes M1–H1 e eficiência de custos.",
        "datasets_used": ["Binance Public Data CRYPTO_FUTURES (BTCUSDT, ETHUSDT, SOLUSDT)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "21.600 barras M1 × 8 horizontes (M1–H1)",
        "methodology": "Avaliação multi-horizonte M1–H1 com custos de taxa e comparação MFE/MAE.",
        "result": "0/24 hipóteses com EV_LCB_95 > 0; custos taker dominam sinais direcionais; AGUARDAR.",
        "limitations": "Sem BookTicker L1 completo (resolvido nas Frentes W–Y).",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #91 (front_t)"],
        "reproduction_evidence": "backend/app/front_u_economic_opportunity_horizon_audit.py; docs/FRONT_U_ECONOMIC_OPPORTUNITY_HORIZON_AUDIT.md",
    },
    {
        "front_id": "V",
        "pr_number": 93,
        "commit": "31c41816",
        "objective": "Auditoria de suficiência, representatividade, proveniência e cobertura histórica dos dados.",
        "datasets_used": ["Inventário Binance Public Data Vision (182d OHLCV vs 90d BookTicker L1 Q1 2024)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "Auditoria de 182 dias OHLCV e inventário L1",
        "methodology": "Verificação de lacunas, proveniência, representatividade temporal e cobertura.",
        "result": "Documentou gap entre 182d de candles e 90d de BookTicker L1 Q1 2024; AGUARDAR.",
        "limitations": "BookTicker L1 público limitado ao Q1 2024 nessa fonte.",
        "approval_status": "TECH_TESTED_DATA_AUDIT",
        "dependencies": ["PR #92 (front_u)"],
        "reproduction_evidence": "backend/app/front_v_data_sufficiency_audit.py; docs/FRONT_V_DATA_SUFFICIENCY_AUDIT.md",
    },
    {
        "front_id": "W",
        "pr_number": 94,
        "commit": "555d57a9",
        "objective": "Integridade do BookTicker, sincronização causal OHLCV × L1 e expansão histórica offline.",
        "datasets_used": ["Binance UM Futures BookTicker L1 + OHLCV (34.560 barras M1)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "34.560 barras M1 (3 ativos × 8 dias)",
        "methodology": "Parser determinístico front_w_bookticker_v2, reordenação causal, bloqueio de carry-forward em STALE.",
        "result": "Integridade L1 validada (MAX_ABS_DIFF=0.0); 0 hipóteses positivas; AGUARDAR.",
        "limitations": "Cobertura parcial de 8 dias antes da expansão das Frentes X e Y.",
        "approval_status": "TECH_TESTED_CAUSALITY_VERIFIED",
        "dependencies": ["PR #93 (front_v)"],
        "reproduction_evidence": "backend/app/front_w_bookticker_integrity.py; docs/FRONT_W_BOOKTICKER_INTEGRITY_HISTORICAL_EXPANSION.md",
    },
    {
        "front_id": "X",
        "pr_number": 95,
        "commit": "ec1f8e15",
        "objective": "Expansão de BookTicker L1, reconstrução de microestrutura e validação inicial de custos.",
        "datasets_used": ["Binance UM Futures BookTicker L1 Q1 2024 (99/270 ativo-dias reconstruídos)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "142.560 barras M1 (99 ativo-dias)",
        "methodology": "Reconstrução L1 causal em escala e validação de spread observado vs taxas taker.",
        "result": "0/24 hipóteses com EV_LCB_95 > 0; causalidade MAX_ABS_DIFF=0.0; AGUARDAR.",
        "limitations": "171 ativo-dias restantes concluídos na Frente Y.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #94 (front_w)"],
        "reproduction_evidence": "backend/app/front_x_bookticker_coverage_audit.py; docs/FRONT_X_BOOKTICKER_COVERAGE_ECONOMIC_COST_VALIDATION.md",
    },
    {
        "front_id": "Y",
        "pr_number": 96,
        "commit": "dd1afc29",
        "objective": "Conclusão da cobertura L1 de 90 dias (270/270 ativo-dias), reconstrução integral e auditoria econômica final.",
        "datasets_used": ["Binance UM Futures BookTicker L1 + OHLCV + Funding (2024-01-01 a 2024-03-30, 270/270 checksums)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "388.800 barras M1 (388.350 OBSERVED, 450 STALE, 0 MISSING, 0 INVALID; 5.611.577.427 eventos L1)",
        "methodology": "Checksums 270/270, Purged Walk-Forward 5 folds (embargo 60), MBB IC95%, BH/FDR, Bonferroni, perturbação futura.",
        "result": "0/24 EV_LCB_95 > 0; 0/24 BH/FDR e Bonferroni; 0/120 folds positivos; MAX_ABS_DIFF=0.0; AGUARDAR.",
        "limitations": "L1 restrito ao Q1 2024 (90d vs 182d OHLCV); slippage/latência/impacto UNKNOWN; L2+/fills UNAVAILABLE.",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #95 (front_x)"],
        "reproduction_evidence": "backend/app/front_y_full_90d_bookticker_audit.py; backend/tests/test_front_y_full_90d_bookticker_audit.py; docs/FRONT_Y_FULL_90D_BOOKTICKER_COVERAGE_AUDIT.md",
    },
    {
        "front_id": "Z",
        "pr_number": 97,
        "commit": "41d9f5b6",
        "objective": "Auditoria de robustez econômica, superfície de sensibilidade de custos incertos e critérios objetivos de aprovação.",
        "datasets_used": ["Reutilização integral dos 270/270 ativo-dias validados na Frente Y (CRYPTO_FUTURES)"],
        "domain": "CRYPTO_FUTURES",
        "observation_count": "388.800 barras M1 × 24 hipóteses (3 ativos × 8 horizontes) × 5 folds (120 folds)",
        "methodology": "Taxonomia de custos (KNOWN/OBSERVED/DERIVED/UNKNOWN/UNAVAILABLE), sensibilidade hipotética, orçamento econômico de erro, 10 critérios de aprovação.",
        "result": "24/24 hipóteses ECONOMICALLY_NEGATIVE já antes de custos UNKNOWN; custo adicional máximo suportável = 0.0 bps; 5/10 critérios atendidos e 5/10 reprovados; AGUARDAR.",
        "limitations": "Ressalva metodológica corrigida na Frente AA sobre latency_max_tolerable = 0 ms (passa a continuous_latency_threshold = NOT_ESTIMABLE).",
        "approval_status": "TECH_TESTED_ECONOMICALLY_REJECTED",
        "dependencies": ["PR #96 (front_y)"],
        "reproduction_evidence": "backend/app/front_z_economic_robustness.py; backend/tests/test_front_z_economic_robustness.py; docs/FRONT_Z_ECONOMIC_ROBUSTNESS_UNCERTAIN_COSTS.md",
    },
]

FRONTS_HISTORICAL_NOTES: dict[str, str] = {
    "F": "NOT_CREATED_IN_HISTORY — a numeração histórica do repositório pulou de Frente E (PR #77) para Frente G (PR #78); nenhum registro foi inventado.",
}


# =============================================================================
# SEÇÃO 4 — CONTRATO DE EVIDÊNCIAS (7 ESTADOS INDEPENDENTES)
# =============================================================================

EVIDENCE_STATE_NAMES: tuple[str, ...] = (
    "CODE_TESTED",
    "DATA_VALIDATED",
    "CAUSALITY_VALIDATED",
    "STATISTICALLY_SUPPORTED",
    "ECONOMICALLY_SUPPORTED",
    "EXECUTION_COSTS_KNOWN",
    "OPERATIONALLY_AUTHORIZED",
)

VALID_STATE_STATUSES: tuple[str, ...] = (
    "SATISFIED",
    "PARTIALLY_SATISFIED",
    "NOT_SATISFIED",
    "BLOCKED",
    "UNVERIFIED",
)

NON_EQUIVALENCE_RULES: list[dict[str, str]] = [
    {
        "id": "R1_CI_NOT_EDGE",
        "rule": "CI verde não significa vantagem preditiva.",
        "from_state": "CODE_TESTED",
        "cannot_promote_to": "STATISTICALLY_SUPPORTED",
    },
    {
        "id": "R2_CAUSALITY_NOT_PROFIT",
        "rule": "Teste causal aprovado não significa rentabilidade.",
        "from_state": "CAUSALITY_VALIDATED",
        "cannot_promote_to": "ECONOMICALLY_SUPPORTED",
    },
    {
        "id": "R3_VOLATILITY_NOT_DIRECTION",
        "rule": "Previsibilidade de volatilidade não significa previsibilidade direcional.",
        "from_state": "DATA_VALIDATED",
        "cannot_promote_to": "ECONOMICALLY_SUPPORTED",
    },
    {
        "id": "R4_GROSS_EV_NOT_NET_EV",
        "rule": "EV bruto positivo não significa EV líquido positivo.",
        "from_state": "STATISTICALLY_SUPPORTED",
        "cannot_promote_to": "ECONOMICALLY_SUPPORTED",
    },
    {
        "id": "R5_POINT_EV_NOT_LCB95",
        "rule": "EV líquido pontual positivo não significa EV_LCB_95 > 0.",
        "from_state": "STATISTICALLY_SUPPORTED",
        "cannot_promote_to": "ECONOMICALLY_SUPPORTED",
    },
    {
        "id": "R6_LCB95_NOT_OPERATIONAL",
        "rule": "EV_LCB_95 > 0 isoladamente não autoriza operações reais.",
        "from_state": "ECONOMICALLY_SUPPORTED",
        "cannot_promote_to": "OPERATIONALLY_AUTHORIZED",
    },
    {
        "id": "R7_CRYPTO_FUTURES_NOT_OTC",
        "rule": "Evidência em CRYPTO_FUTURES não comprova desempenho em OTC.",
        "from_state": "DATA_VALIDATED",
        "cannot_promote_to": "OPERATIONALLY_AUTHORIZED",
    },
]

CURRENT_EVIDENCE_CONTRACT_STATES: dict[str, dict[str, Any]] = {
    "CODE_TESTED": {
        "status": "SATISFIED",
        "auto_promotes_next": False,
        "summary": "Suíte Python completa (1199+ testes), suítes JS e Chrome real (3 viewports) + CI remoto verdes.",
        "reference": "PR #97 / commit 41d9f5b6 + Frente AA",
    },
    "DATA_VALIDATED": {
        "status": "PARTIALLY_SATISFIED",
        "auto_promotes_next": False,
        "summary": "270/270 ativo-dias Q1 2024 CRYPTO_FUTURES com checksums 100% e 388.350 barras OBSERVED (450 STALE), mas limitado a 90d (vs 182d OHLCV) e sem L2+/fills/OTC.",
        "reference": "PR #96 / commit dd1afc29",
    },
    "CAUSALITY_VALIDATED": {
        "status": "SATISFIED",
        "auto_promotes_next": False,
        "summary": "Perturbação futura preservou MAX_ABS_DIFF = 0.0 nos 3 ativos, NaN preservado em STALE, zero carry-forward e cutoff respeitado.",
        "reference": "PR #96 e PR #97",
    },
    "STATISTICALLY_SUPPORTED": {
        "status": "NOT_SATISFIED",
        "auto_promotes_next": False,
        "summary": "0/24 hipóteses com EV_LCB_95 > 0; 0/24 aprovadas após BH/FDR (q=1.0) ou Bonferroni (p=1.0); 0/120 folds positivos.",
        "reference": "PR #96 e PR #97",
    },
    "ECONOMICALLY_SUPPORTED": {
        "status": "NOT_SATISFIED",
        "auto_promotes_next": False,
        "summary": "24/24 hipóteses economicamente negativas já após taxas taker (8–10 bps RT) + spread L1 observado; custo adicional suportável = 0.0 bps.",
        "reference": "PR #97 / commit 41d9f5b6",
    },
    "EXECUTION_COSTS_KNOWN": {
        "status": "NOT_SATISFIED",
        "auto_promotes_next": False,
        "summary": "Slippage, latência sub-barra e impacto de mercado permanecem UNKNOWN (nunca zero); profundidade L2+ e fills reais permanecem UNAVAILABLE.",
        "reference": "PR #97 / commit 41d9f5b6",
    },
    "OPERATIONALLY_AUTHORIZED": {
        "status": "BLOCKED",
        "auto_promotes_next": False,
        "summary": "Bloqueado por ausência de evidência estatística, econômica e de custos completos, além de ausência de aprovação humana explícita. DECISION = AGUARDAR.",
        "reference": "Contrato operacional TITAN (PR #85..#98)",
    },
}


# =============================================================================
# SEÇÃO 5 — CORREÇÃO METODOLÓGICA DA LATÊNCIA E REVISÃO DE CUSTOS
# (Sem modificar retrospectivamente o código ou results.json da Frente Z)
# =============================================================================

LATENCY_METHODOLOGICAL_CORRECTION: dict[str, Any] = {
    "correction_id": "FRONT_AA_LATENCY_CLARIFICATION_001",
    "applies_to_front": "Z",
    "supersedes_statement": "latency_max_tolerable = 0 ms",
    "original_front_z_results_modified": False,
    "latency_measurement_status": "UNKNOWN",
    "tested_discrete_delays": [0, 1, 2],
    "tested_discrete_delay_unit": "M1_bars",
    "all_tested_delay_scenarios_economically_negative": True,
    "continuous_latency_threshold": "NOT_ESTIMABLE",
    "explanation": (
        "A evidência de atrasos discretos d=0, 1, 2 (em barras M1) todos economicamente "
        "negativos demonstra inviabilidade econômica nos cenários discretos avaliados, "
        "mas não mede latência contínua sub-barra em milissegundos e portanto não permite "
        "estabelecer um limite contínuo de latência igual a 0 ms."
    ),
}

COST_INTERPRETATION_REVIEW: dict[str, Any] = {
    "double_counting_prevented": True,
    "unknown_converted_to_zero": False,
    "spread_convention": "ROUND_TRIP_FULL_SPREAD (0.5 * spread_entrada + 0.5 * spread_saida = 1.0 * spread_bps)",
    "funding_unit_policy": "bps_per_8h_settlement — unidade temporal distinta do custo round-trip intraday; nunca somar diretamente sem fator de exposição temporal.",
    "items": {
        "max_supportable_extra_cost": (
            "Calculado matematicamente como max(0.0, EV_liquido_observavel) para ponto e "
            "max(0.0, EV_LCB_95) para limite inferior 95%. Como todas as 24 hipóteses já são "
            "negativas após taxas + spread L1, o custo adicional suportável é 0.0 bps."
        ),
        "break_even": (
            "Retorno bruto médio mínimo necessário apenas para empatar o piso mínimo observável "
            "(BTC: 8.02125 bps, ETH: 8.03752 bps, SOL: 8.11136 bps RT no cenário base de 8 bps taker)."
        ),
        "required_win_rate": (
            "Taxa de acerto de equilíbrio derivada do payoff médio observado. Valores > 1.0 "
            "(ex.: BTC M1 = 1.2505, ETH M1 = 1.1754) indicam inviabilidade matemática sob o payoff "
            "e o piso de custos atuais, não uma probabilidade válida."
        ),
        "min_observable_cost": (
            "Custo DERIVED (KNOWN + OBSERVED) que funciona estritamente como piso inferior "
            "(lower bound), jamais como custo total real de execução."
        ),
        "round_trip_spread": (
            "Convenção única ROUND_TRIP_FULL_SPREAD (= 1.0 * spread_bps) aplicada exatamente uma vez; "
            "dupla contagem explicitamente proibida e testada."
        ),
        "funding_units": (
            "Funding oficial da Binance UM Futures reportado em bps por liquidação de 8h "
            "(bps_per_8h_settlement), mantido separado de custos round-trip por operação."
        ),
        "unknown_costs": (
            "slippage_bps, sub_bar_latency_ms e market_impact_bps permanecem UNKNOWN (valor=None), "
            "proibida qualquer substituição por 0.0."
        ),
    },
}


# =============================================================================
# SEÇÃO 9 — MATRIZ DE PRONTIDÃO (7 DIMENSÕES SEPARADAS)
# =============================================================================

READINESS_DIMENSIONS: tuple[str, ...] = (
    "TECHNICAL_READINESS",
    "DATA_READINESS",
    "PREDICTIVE_READINESS",
    "ECONOMIC_READINESS",
    "EXECUTION_COST_READINESS",
    "OPERATIONAL_READINESS",
    "WEB_PRODUCT_READINESS",
)

READINESS_MATRIX: list[dict[str, Any]] = [
    {
        "dimension": "TECHNICAL_READINESS",
        "classification": "READY_TECHNICAL_AUDIT",
        "evidence": "1199+ testes Python, 9+ suítes JS/Chrome, checkout limpo e CI remoto verdes; 5 arquivos protegidos intactos.",
        "limitations": "Prontidão técnica de engenharia não implica vantagem preditiva nem rentabilidade.",
        "pending_requirements": ["Manter regressão zero em futuras alterações."],
        "reference_commit_or_date": f"{FRONT_AA_BASE_COMMIT[:8]} / {FRONT_AA_AUDIT_DATE}",
    },
    {
        "dimension": "DATA_READINESS",
        "classification": "PARTIAL_CRYPTO_FUTURES_Q1_2024",
        "evidence": "270/270 ativo-dias BookTicker L1 Q1 2024 com checksums 100%, 388.350 barras OBSERVED, 450 STALE, 0 MISSING, 0 INVALID.",
        "limitations": "L1 restrito a 90 dias (vs 182d OHLCV); sem L2/L3 histórico; sem cobertura validada em OTC/FX/Spot.",
        "pending_requirements": ["Ampliar janela histórica L1/L2 fora de Q1 2024", "Obter séries auditáveis específicas para cada domínio-alvo."],
        "reference_commit_or_date": "dd1afc29 / 2026-12-27",
    },
    {
        "dimension": "PREDICTIVE_READINESS",
        "classification": "NOT_READY_NO_DIRECTIONAL_EDGE",
        "evidence": "0/24 hipóteses com EV_LCB_95 > 0; 0/24 aprovadas em BH/FDR e Bonferroni; 0/120 folds positivos; apenas estrutura de volatilidade.",
        "limitations": "Nenhuma hipótese direcional superou o baseline nulo após correção múltipla.",
        "pending_requirements": ["Nova hipótese causal com OOS independente", "EV_LCB_95 > 0", "Sobrevivência a BH/FDR e Bonferroni", "Estabilidade entre folds."],
        "reference_commit_or_date": f"{FRONT_AA_BASE_COMMIT[:8]} / {FRONT_AA_AUDIT_DATE}",
    },
    {
        "dimension": "ECONOMIC_READINESS",
        "classification": "NOT_READY_ECONOMICALLY_NEGATIVE",
        "evidence": "24/24 hipóteses negativas após taxas taker (8–10 bps RT) + spread L1 observado; custo adicional máximo suportável = 0.0 bps.",
        "limitations": "Inviabilidade econômica demonstrada antes mesmo de incluir slippage, latência e impacto de mercado.",
        "pending_requirements": ["EV líquido positivo após todos os custos comprovados", "Margem de segurança econômica positiva sob estresse conservador."],
        "reference_commit_or_date": f"{FRONT_AA_BASE_COMMIT[:8]} / {FRONT_AA_AUDIT_DATE}",
    },
    {
        "dimension": "EXECUTION_COST_READINESS",
        "classification": "NOT_READY_INCOMPLETE_COSTS",
        "evidence": "Taxas taker KNOWN e spread L1 OBSERVED, mas slippage, latência sub-barra e impacto são UNKNOWN; L2+ e fills reais UNAVAILABLE.",
        "limitations": "Custo total real de execução desconhecido (nunca assumir zero).",
        "pending_requirements": ["Dados históricos L2/L3 causais", "Estimativa/medição auditável de slippage, latência e impacto sob governança futura aprovada."],
        "reference_commit_or_date": f"{FRONT_AA_BASE_COMMIT[:8]} / {FRONT_AA_AUDIT_DATE}",
    },
    {
        "dimension": "OPERATIONAL_READINESS",
        "classification": "BLOCKED_AGUARDAR",
        "evidence": "5/10 critérios de aprovação futura reprovados; REAL_ORDERS=0; LIVE_EXECUTION=DISABLED; DECISION=AGUARDAR.",
        "limitations": "Proibida qualquer ordem real, conexão com corretora ou liberação de influência preditiva.",
        "pending_requirements": ["Cumprir 10/10 requisitos objetivos do contrato da Frente Z", "Aprovação humana explícita e formal."],
        "reference_commit_or_date": f"{FRONT_AA_BASE_COMMIT[:8]} / {FRONT_AA_AUDIT_DATE}",
    },
    {
        "dimension": "WEB_PRODUCT_READINESS",
        "classification": "READY_TRANSPARENT_WEB_CONSULTATION_ONLY",
        "evidence": "App web responsivo validado em Chrome real (360x740, 390x844, 1440x900), camada visual R1–R5 descritiva e Central de Evidências integrada sem paywall/APK.",
        "limitations": "Prontidão estritamente de consulta web e transparência; NÃO representa prontidão financeira ou autorização para operar.",
        "pending_requirements": ["Manter separação rigorosa entre consulta web e autorização operacional."],
        "reference_commit_or_date": f"Front AA / {FRONT_AA_AUDIT_DATE}",
    },
]


# =============================================================================
# DADOS AUDITADOS DA FRENTE Y/Z PARA A CENTRAL DE EVIDÊNCIAS (SEM INVENTAR DADOS)
# =============================================================================

AUDITED_HYPOTHESES_SUMMARY: list[dict[str, Any]] = [
    {"symbol": "BTCUSDT", "horizon": "M1", "n_obs": 128562, "ev_gross_bps": -0.0429, "ev_net_bps": -8.0641, "ci95_low_bps": -8.1139, "ci95_high_bps": -8.0206, "ev_lcb_95_bps": -8.1139, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "BTCUSDT", "horizon": "M5", "n_obs": 128558, "ev_gross_bps": -0.2310, "ev_net_bps": -8.2523, "ci95_low_bps": -8.3461, "ci95_high_bps": -8.1607, "ev_lcb_95_bps": -8.3461, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "BTCUSDT", "horizon": "H1", "n_obs": 128504, "ev_gross_bps": 0.0038, "ev_net_bps": -8.0175, "ci95_low_bps": -8.3865, "ci95_high_bps": -7.6672, "ev_lcb_95_bps": -8.3865, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "ETHUSDT", "horizon": "M1", "n_obs": 128562, "ev_gross_bps": -0.0763, "ev_net_bps": -8.1138, "ci95_low_bps": -8.1568, "ci95_high_bps": -8.0647, "ev_lcb_95_bps": -8.1568, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "ETHUSDT", "horizon": "M5", "n_obs": 128558, "ev_gross_bps": -0.2344, "ev_net_bps": -8.2719, "ci95_low_bps": -8.3649, "ci95_high_bps": -8.1703, "ev_lcb_95_bps": -8.3649, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "ETHUSDT", "horizon": "H1", "n_obs": 128504, "ev_gross_bps": -0.1030, "ev_net_bps": -8.1405, "ci95_low_bps": -8.4891, "ci95_high_bps": -7.7291, "ev_lcb_95_bps": -8.4891, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "SOLUSDT", "horizon": "M1", "n_obs": 128562, "ev_gross_bps": -0.1081, "ev_net_bps": -8.2195, "ci95_low_bps": -8.3065, "ci95_high_bps": -8.1371, "ev_lcb_95_bps": -8.3065, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "SOLUSDT", "horizon": "M5", "n_obs": 128558, "ev_gross_bps": -0.3579, "ev_net_bps": -8.4693, "ci95_low_bps": -8.6408, "ci95_high_bps": -8.2895, "ev_lcb_95_bps": -8.6408, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
    {"symbol": "SOLUSDT", "horizon": "H1", "n_obs": 128504, "ev_gross_bps": -0.3081, "ev_net_bps": -8.4195, "ci95_low_bps": -9.0648, "ci95_high_bps": -7.7697, "ev_lcb_95_bps": -9.0648, "max_extra_cost_bps": 0.0, "positive_folds": 0, "n_folds": 5, "bh_fdr_q": 1.0, "bonferroni_p": 1.0, "status": "ECONOMICALLY_NEGATIVE"},
]

EIGHT_CORE_GOVERNANCE_QUESTIONS: list[dict[str, str]] = [
    {
        "q": "1. O que o TITAN já possui?",
        "a": "Backend FastAPI com contrato operacional canônico, travas de segurança, autenticação HTTP, camada visual descritiva R1–R5, Central de Evidências web responsiva e pipeline auditado de pesquisa offline em 270/270 ativo-dias Q1 2024.",
    },
    {
        "q": "2. O que foi efetivamente testado?",
        "a": "24 hipóteses (BTCUSDT, ETHUSDT, SOLUSDT × M1–H1) em 388.800 barras M1 com BookTicker L1, 5 folds Purged Walk-Forward (120 folds), MBB IC95%, BH/FDR, Bonferroni, testes causais (MAX_ABS_DIFF=0.0) e suítes Python/JS/Chrome.",
    },
    {
        "q": "3. O que foi aprovado tecnicamente?",
        "a": "Integridade de código, causalidade dos cálculos, checksums 270/270, resiliência web nos 3 viewports em Chrome real, isolamento de domínios e checkout limpo/CI remoto.",
    },
    {
        "q": "4. O que foi rejeitado estatisticamente?",
        "a": "Todas as 24/24 hipóteses direcionais: 0/24 com EV_LCB_95 > 0, 0/24 aprovadas após BH/FDR ou Bonferroni e 0/120 folds positivos.",
    },
    {
        "q": "5. O que permanece desconhecido?",
        "a": "Slippage real, latência contínua sub-barra (continuous_latency_threshold = NOT_ESTIMABLE) e impacto de mercado (UNKNOWN), além de profundidade L2+ histórica e fills reais (UNAVAILABLE).",
    },
    {
        "q": "6. O que está bloqueado por segurança?",
        "a": "Ordens reais (REAL_ORDERS=0), execução ao vivo, coleta ao vivo, conexão com corretora, dependência de XGlobal, acesso ao holdout congelado, dados sintéticos e martingale (>1.0x).",
    },
    {
        "q": "7. Por que a decisão continua AGUARDAR?",
        "a": "Porque 5/10 critérios objetivos de aprovação estão reprovados: ausência de EV_LCB_95 > 0, falha em correção múltipla, 0/120 folds positivos, custos de execução incompletos e ausência de vantagem sobre baseline.",
    },
    {
        "q": "8. Quais requisitos objetivos faltam para uma futura reavaliação?",
        "a": "Nova evidência OOS independente com EV_LCB_95 > 0 após custos comprovados, sobrevivência a BH/FDR e Bonferroni, estabilidade temporal, incremento positivo sobre baseline, custos de execução conhecidos e aprovação humana explícita.",
    },
]


# =============================================================================
# FUNÇÕES DE VALIDAÇÃO E CONTRATO
# =============================================================================

def verify_protected_files_integrity(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Calcula SHA-256 dos 5 arquivos protegidos sem nunca ler conteúdo do holdout."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    files_report: dict[str, dict[str, Any]] = {}
    all_present_match = True
    for rel_or_abs, expected in PROTECTED_FILES_EXPECTED_SHA256.items():
        path = Path(rel_or_abs) if rel_or_abs.startswith("/") else root / rel_or_abs
        if not path.exists():
            is_external = rel_or_abs.startswith("/")
            files_report[rel_or_abs] = {
                "expected": expected,
                "actual": None,
                "exists": False,
                "match": None if is_external else False,
                "skipped_external_in_ci": is_external,
            }
            if not is_external:
                all_present_match = False
            continue
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        actual = h.hexdigest()
        matched = actual == expected
        if not matched:
            all_present_match = False
        files_report[rel_or_abs] = {
            "expected": expected,
            "actual": actual,
            "exists": True,
            "match": matched,
            "skipped_external_in_ci": False,
        }
    return {
        "all_present_match": all_present_match,
        "files": files_report,
    }


def validate_fronts_registry(registry: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Valida integridade estrutural, rastreabilidade PR/commit e ausência de presunção em UNVERIFIED."""
    items = FRONTS_B_TO_Z_REGISTRY if registry is None else registry
    errors: list[str] = []
    seen_ids: set[str] = set()
    seen_prs: set[int] = set()
    for idx, rec in enumerate(items):
        for field in REQUIRED_FRONT_RECORD_FIELDS:
            if field not in rec:
                errors.append(f"record[{idx}] missing field '{field}'")
        fid = str(rec.get("front_id", ""))
        if not fid or fid in seen_ids:
            errors.append(f"duplicate or empty front_id '{fid}'")
        seen_ids.add(fid)
        pr = rec.get("pr_number")
        if not isinstance(pr, int) or pr <= 0 or pr in seen_prs:
            errors.append(f"invalid or duplicate pr_number '{pr}' for front '{fid}'")
        else:
            seen_prs.add(pr)
        commit = str(rec.get("commit", ""))
        if len(commit) < 7:
            errors.append(f"invalid commit '{commit}' for front '{fid}'")
        if rec.get("approval_status") == "UNVERIFIED" and "APPROVED" in str(rec.get("result", "")).upper():
            errors.append(f"UNVERIFIED record '{fid}' cannot claim APPROVED result")
    return {
        "valid": len(errors) == 0,
        "count": len(items),
        "errors": errors,
    }


def attempt_state_promotion(
    current_states: dict[str, dict[str, Any]],
    target_state: str,
    *,
    explicit_human_approval: bool = False,
) -> dict[str, Any]:
    """Valida tentativa de promoção no Contrato de Evidências.

    Garante:
    - Zero promoção automática entre quaisquer estados.
    - OPERATIONALLY_AUTHORIZED requer todos os 6 estados anteriores == SATISFIED
      E aprovação humana explícita, e permanece bloqueado enquanto o contrato
      operacional mantiver can_change_decision_from_aguardar = False.
    """
    if target_state not in EVIDENCE_STATE_NAMES:
        raise ValueError(f"Estado desconhecido: {target_state}")

    blocking_reasons: list[str] = []
    if not explicit_human_approval:
        blocking_reasons.append("AUTOMATIC_PROMOTION_PROHIBITED: aprovação humana explícita ausente.")

    if target_state == "OPERATIONALLY_AUTHORIZED":
        prereqs = [s for s in EVIDENCE_STATE_NAMES if s != "OPERATIONALLY_AUTHORIZED"]
        for p in prereqs:
            st = (current_states.get(p) or {}).get("status", "UNVERIFIED")
            if st != "SATISFIED":
                blocking_reasons.append(f"PREREQUISITE_NOT_SATISFIED:{p}={st}")
        if not FRONT_AA_LOCK_STATE["can_change_decision_from_aguardar"]:
            blocking_reasons.append("CONTRACT_LOCK: can_change_decision_from_aguardar=False (DECISION=AGUARDAR).")
    else:
        cur = (current_states.get(target_state) or {}).get("status", "UNVERIFIED")
        if cur != "SATISFIED":
            blocking_reasons.append(f"DIRECT_EVIDENCE_REQUIRED:{target_state}={cur}")

    return {
        "target_state": target_state,
        "promoted": False,
        "auto_promotion_allowed": False,
        "explicit_human_approval": explicit_human_approval,
        "blocking_reasons": blocking_reasons,
        "operational_decision": "AGUARDAR",
    }


def validate_no_domain_extrapolation(source_domain: str, target_domain: str) -> dict[str, Any]:
    """Impede que evidências de CRYPTO_FUTURES sejam extrapoladas para OTC ou outros domínios."""
    allowed = source_domain == target_domain
    return {
        "source_domain": source_domain,
        "target_domain": target_domain,
        "transfer_allowed": allowed,
        "reason": (
            "SAME_DOMAIN"
            if allowed
            else f"DOMAIN_ISOLATION_VIOLATION: evidência em {source_domain} não comprova desempenho em {target_domain}."
        ),
    }


def validate_readiness_separation(matrix: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Garante separação explícita entre prontidão web/técnica e prontidão econômica/operacional."""
    items = READINESS_MATRIX if matrix is None else matrix
    by_dim = {m["dimension"]: m for m in items}
    missing = [d for d in READINESS_DIMENSIONS if d not in by_dim]
    web_cls = str(by_dim.get("WEB_PRODUCT_READINESS", {}).get("classification", ""))
    econ_cls = str(by_dim.get("ECONOMIC_READINESS", {}).get("classification", ""))
    op_cls = str(by_dim.get("OPERATIONAL_READINESS", {}).get("classification", ""))
    separated = (
        len(missing) == 0
        and "NOT_READY" in econ_cls
        and "BLOCKED" in op_cls
        and "CONSULTATION_ONLY" in web_cls
    )
    return {
        "valid": separated,
        "missing_dimensions": missing,
        "web_classification": web_cls,
        "economic_classification": econ_cls,
        "operational_classification": op_cls,
        "web_implies_financial_readiness": False,
    }


def build_evidence_center_payload(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Monta o payload auditado completo servido por GET /api/evidence-center."""
    return {
        "center_version": FRONT_AA_VERSION,
        "title": "Central de Evidências e Governança",
        "render_target": "TITAN_INTERNAL_UI_ONLY",
        "xglobal_interface_modified": False,
        "paid_or_paywall_required": False,
        "lock_state": deepcopy(FRONT_AA_LOCK_STATE),
        "decision": "AGUARDAR",
        "visual_overlays_policy": {
            "visual_overlays_descriptive_only": True,
            "predictive_influence_authorized": False,
            "preserved_tools": [
                "EMA9",
                "EMA21",
                "SMA50",
                "Canal de tendência",
                "Swing highs e lows",
                "Estrutura de mercado",
                "Scanner visual",
                "Explicações e divergências",
            ],
            "banner": (
                "Ferramentas visuais R1–R5 são estritamente descritivas, sem validação de "
                "vantagem econômica e sem autorização para gerar sinais executáveis ou ordens."
            ),
        },
        "section_a_general_state": {
            "operational_decision": "AGUARDAR",
            "security_status": "ALL_LOCKS_ACTIVE",
            "last_audited_commit": FRONT_AA_BASE_COMMIT,
            "branch": FRONT_AA_BRANCH,
            "relevant_research_prs": [f"#{r['pr_number']} (Frente {r['front_id']})" for r in FRONTS_B_TO_Z_REGISTRY] + [f"#{FRONT_AA_PR_NUMBER} (Frente AA)"],
            "tests_status": "GREEN_TECHNICAL_ONLY (1199+ Python, 9+ JS/Chrome, CI remoto verde — não comprova edge)",
            "economic_validation_status": "REJECTED (0/24 hipóteses com EV_LCB_95 > 0; 24/24 economicamente negativas)",
        },
        "section_b_predictive_evidence": {
            "hypotheses_evaluated": 24,
            "hypotheses_approved": 0,
            "hypotheses_rejected": 24,
            "ev_lcb_95_positive_count": 0,
            "bh_fdr_approved_count": 0,
            "bonferroni_approved_count": 0,
            "positive_folds_count": 0,
            "total_folds_evaluated": 120,
            "fold_stability": "ESTAVEL_NEGATIVO (0/120 folds positivos em Purged Walk-Forward 5 folds, embargo 60)",
            "directional_vs_volatility_note": (
                "Autocorrelação de magnitude/volatilidade presente (ac1(|r_1m|): BTC 0.3948, "
                "ETH 0.3959, SOL 0.3614), porém zero vantagem direcional líquida após custos observáveis."
            ),
            "audited_highlights": deepcopy(AUDITED_HYPOTHESES_SUMMARY),
        },
        "section_c_data_quality": {
            "historical_coverage": "270/270 ativo-dias BookTicker L1 (2024-01-01 a 2024-03-30, Q1 2024) — 100% checksums validados",
            "bars_expected": 388800,
            "bars_observed": 388350,
            "bars_stale": 450,
            "bars_missing": 0,
            "bars_invalid": 0,
            "coverage_pct": 99.8843,
            "domain": APPROVED_RESEARCH_DOMAIN,
            "prohibited_extrapolation_domains": list(PROHIBITED_EXTRAPOLATION_DOMAINS),
            "source": "Binance Public Data Vision (UM Futures BookTicker L1, OHLCV M1, Funding)",
            "cutoff": "2024-03-31T00:00:00Z",
            "causality_max_abs_diff": 0.0,
            "limitations": [
                "BookTicker L1 restrito ao Q1 2024 (90 dias; 49,45% da janela de 182d de candles).",
                "450 barras STALE mantêm NaN sem carry-forward.",
                "Evidência exclusiva de CRYPTO_FUTURES; proibida extrapolação para OTC, FX ou Spot.",
            ],
        },
        "section_d_costs": {
            "spread_convention": "ROUND_TRIP_FULL_SPREAD (1.0 * spread_bps = 0.5 entrada + 0.5 saída; zero dupla contagem)",
            "unknown_never_zero": True,
            "total_true_cost_bps": None,
            "total_true_cost_status": "UNKNOWN",
            "categories": {
                "KNOWN": [
                    {"name": "Taxa taker RT (cenário base)", "value": 8.0, "unit": "bps_rt", "source": "Binance UM Futures VIP0"},
                    {"name": "Taxa taker RT (sensibilidade)", "value": 10.0, "unit": "bps_rt", "source": "Binance UM Futures sensibilidade"},
                ],
                "OBSERVED": [
                    {"name": "Spread L1 médio BTCUSDT", "value": 0.02125, "unit": "bps_rt", "source": "BookTicker L1 (129.450 barras)"},
                    {"name": "Spread L1 médio ETHUSDT", "value": 0.03752, "unit": "bps_rt", "source": "BookTicker L1 (129.450 barras)"},
                    {"name": "Spread L1 médio SOLUSDT", "value": 0.11136, "unit": "bps_rt", "source": "BookTicker L1 (129.450 barras)"},
                    {"name": "Funding oficial UM Futures", "value": "SEPARADO_POR_8H", "unit": "bps_per_8h_settlement", "source": "Binance Public Data (não somado ao RT intraday)"},
                ],
                "DERIVED": [
                    {"name": "Piso mínimo observável BTCUSDT (base 8 bps)", "value": 8.02125, "unit": "bps_rt", "note": "Piso inferior, nunca custo total"},
                    {"name": "Piso mínimo observável ETHUSDT (base 8 bps)", "value": 8.03752, "unit": "bps_rt", "note": "Piso inferior, nunca custo total"},
                    {"name": "Piso mínimo observável SOLUSDT (base 8 bps)", "value": 8.11136, "unit": "bps_rt", "note": "Piso inferior, nunca custo total"},
                    {"name": "Custo adicional máximo suportável (24/24 hipóteses)", "value": 0.0, "unit": "bps_rt", "note": "Todas já negativas antes de custos UNKNOWN"},
                ],
                "UNKNOWN": [
                    {"name": "slippage_bps", "value": None, "display": "UNKNOWN (nunca 0)", "unit": "bps_rt"},
                    {"name": "sub_bar_latency_ms", "value": None, "display": "UNKNOWN (continuous_latency_threshold = NOT_ESTIMABLE)", "unit": "ms"},
                    {"name": "market_impact_bps", "value": None, "display": "UNKNOWN (nunca 0)", "unit": "bps_rt"},
                ],
                "UNAVAILABLE": [
                    {"name": "orderbook_depth_l2_plus", "value": None, "display": "UNAVAILABLE", "unit": "L2/L3"},
                    {"name": "real_execution_fills", "value": None, "display": "UNAVAILABLE", "unit": "fills"},
                ],
            },
        },
        "section_e_aguardar_reasons": {
            "decision": "AGUARDAR",
            "approval_criteria_passed": 5,
            "approval_criteria_failed": 5,
            "approval_criteria_total": 10,
            "objective_blockers": [
                "Ausência de EV_LCB_95 positivo após custos comprovados (0/24 hipóteses).",
                "Ausência de hipóteses aprovadas após correção de múltiplas hipóteses (BH/FDR 0/24; Bonferroni 0/24).",
                "Ausência de estabilidade econômica positiva entre folds (0/120 folds positivos).",
                "Custos de execução incompletos (slippage, latência sub-barra e impacto UNKNOWN; L2+ e fills UNAVAILABLE).",
                "Ausência de evidência operacional independente e de incremento positivo sobre baseline.",
            ],
        },
        "evidence_contract": {
            "states": deepcopy(CURRENT_EVIDENCE_CONTRACT_STATES),
            "non_equivalence_rules": deepcopy(NON_EQUIVALENCE_RULES),
            "automatic_promotion_enabled": False,
        },
        "latency_methodological_correction": deepcopy(LATENCY_METHODOLOGICAL_CORRECTION),
        "cost_interpretation_review": deepcopy(COST_INTERPRETATION_REVIEW),
        "readiness_matrix": deepcopy(READINESS_MATRIX),
        "fronts_registry": deepcopy(FRONTS_B_TO_Z_REGISTRY),
        "fronts_historical_notes": deepcopy(FRONTS_HISTORICAL_NOTES),
        "eight_core_questions": deepcopy(EIGHT_CORE_GOVERNANCE_QUESTIONS),
        "front_ae_selective_accuracy_audit": _load_audited_front_ae_record(),
        "front_ag_scientific_freeze": _load_front_ag_scientific_freeze_record(),
        "front_am_operational_gate": _load_front_am_operational_gate_record(repo_root),
        "protected_files_integrity": verify_protected_files_integrity(repo_root),
    }


def _load_audited_front_ae_record() -> dict[str, Any]:
    """Carrega o registro auditado da Frente AE/AF (PR #100) sem criar dependência circular."""
    from .front_af_independent_audit import build_audited_front_ae_evidence_record

    return build_audited_front_ae_evidence_record()


def _load_front_ag_scientific_freeze_record() -> dict[str, Any]:
    """Carrega o registro consolidado da Frente AG sem criar dependência circular."""
    from .front_ag_scientific_freeze import build_front_ag_evidence_record

    return build_front_ag_evidence_record()


def _load_front_am_operational_gate_record(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Carrega o registro somente leitura da Frente AM (gate operacional de 8 estados)."""
    from .front_am_operational_gate import build_front_am_evidence_record

    return build_front_am_evidence_record(repo_root)
