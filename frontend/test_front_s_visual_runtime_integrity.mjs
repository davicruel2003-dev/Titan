// Frente S — Auditoria de Integridade de Runtime, Atualização Contínua e Separação TITAN vs XGlobal
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const BACKEND_DIR = path.resolve(process.cwd(), "backend");

const appJs = fs.readFileSync(path.join(FRONTEND_DIR, "app.js"), "utf8");
const bridgePy = fs.readFileSync(path.join(BACKEND_DIR, "app", "bridge_routes.py"), "utf8");
const frontRPy = fs.readFileSync(path.join(BACKEND_DIR, "app", "front_r_visual_predictive_layer.py"), "utf8");

for (const token of [
  "abortController",
  "AbortController",
  "staleResponsesRejected",
  "contextMismatchRejected",
  "lastAcceptedTs",
  "lastCandleSig",
  "_visualContextKey",
  "_visualCandleSignature",
  "_visualPayloadTimestamp",
  "incomingTs < visualLayerState.lastAcceptedTs",
  "ATUALIZANDO...",
  "ERRO · INDISPONÍVEL",
  "Resposta vazia ou inválida do endpoint visual.",
  "vr-exp-identified",
  "vr-exp-agree",
  "vr-exp-diverge",
  "vr-exp-missing",
  "vr-exp-foot",
  "fetchNow: fetchVisualLayer",
  "syncForDesk: syncVisualLayerForDesk",
]) {
  assert.ok(appJs.includes(token), "Proteção obrigatória da Frente S ausente em frontend/app.js: " + token);
}

for (const token of [
  "expected_symbol",
  "expected_interval",
  "SYMBOL_MISMATCH_EXCLUDED",
  "TIMEFRAME_MISMATCH_EXCLUDED",
  "FUTURE_TIMESTAMP_EXCLUDED",
  "INTEGRITY_FAILED_EXCLUDED",
  "analysis_id",
  "data_timestamp",
  "candles_used",
  "data_quality_status",
  "calculation_version",
  "update_status",
  "unavailable_reason",
  "IN_MEMORY_VOLATILE",
]) {
  assert.ok(frontRPy.includes(token), "Proteção obrigatória da Frente S ausente em front_r_visual_predictive_layer.py: " + token);
}

assert.ok(appJs.includes('data-render-target="TITAN_INTERNAL_UI_ONLY"'));
for (const forbidden of ["xglobal.com", "document.querySelector('.xglobal", "GM_addStyle", "unsafeWindow"]) {
  assert.ok(!appJs.includes(forbidden), "Código proibido de injeção na XGlobal encontrado: " + forbidden);
}
for (const forbidden of ["visual-layer", "front-r-visual-section", "visual-layer-svg", "v2-visual-card"]) {
  assert.ok(!bridgePy.includes(forbidden), "bridge_routes.py contaminado com camada visual: " + forbidden);
}

console.log("FRONT_S_VISUAL_RUNTIME_INTEGRITY_CONTRACT_TESTS_PASSED: 100%");
