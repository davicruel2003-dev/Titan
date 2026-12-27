// Frente R — Testes automatizados da Camada Visual Exclusiva do TITAN (R1–R5)
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const BACKEND_DIR = path.resolve(process.cwd(), "backend");

const appJs = fs.readFileSync(path.join(FRONTEND_DIR, "app.js"), "utf8");
const appCss = fs.readFileSync(path.join(FRONTEND_DIR, "app.css"), "utf8");
const bridgePy = fs.readFileSync(path.join(BACKEND_DIR, "app", "bridge_routes.py"), "utf8");

// 1. Separação absoluta TITAN vs XGlobal
assert.ok(appJs.includes('data-render-target="TITAN_INTERNAL_UI_ONLY"'), "Camada visual deve ser restrita ao TITAN");
assert.ok(appJs.includes("SOMENTE TITAN · SEM XGLOBAL"), "Badge explícito de escopo TITAN ausente");
for (const forbidden of ["xglobal.com", "document.querySelector('.xglobal", "GM_addStyle", "unsafeWindow"]) {
  assert.ok(!appJs.includes(forbidden), "Código proibido de injeção na XGlobal encontrado: " + forbidden);
}
for (const forbidden of ["visual-layer-svg", "front-r-visual-section", "v2-visual-card"]) {
  assert.ok(!bridgePy.includes(forbidden), "Ponte somente leitura não pode conter overlays visuais: " + forbidden);
}

// 2. Presença de todos os controles R1–R5 e estilos responsivos
for (const id of [
  "front-r-visual-section",
  "visual-layer-svg",
  "visual-layer-empty",
  "visual-layer-legend",
  "visual-scanner-panel",
  "visual-explanation-panel",
  "vr-scan-trend",
  "vr-scan-regime",
  "vr-scan-slope",
  "vr-scan-vol",
  "vr-scan-struct",
  "vr-scan-align",
  "vr-scan-sup",
  "vr-scan-res",
  "vr-scan-qual",
  "vr-exp-why",
  "vr-exp-identified",
  "vr-exp-agree",
  "vr-exp-diverge",
  "vr-exp-missing",
  "vr-exp-foot",
]) {
  assert.ok(appJs.includes(id), "Elemento obrigatório da Frente R ausente em app.js: " + id);
}

for (const tf of ["M1", "M5", "M15"]) {
  assert.ok(appJs.includes('data-visual-tf="' + tf + '"'), "Seletor de timeframe ausente: " + tf);
}
for (const ov of ["moving_averages", "trend_channel", "swings"]) {
  assert.ok(appJs.includes('data-overlay="' + ov + '"'), "Toggle de overlay ausente: " + ov);
  assert.ok(appJs.includes('data-overlay-layer="' + ov + '"'), "Camada SVG de overlay ausente: " + ov);
}
assert.ok(appJs.includes("clearVisualLayerOverlays()"), "Limpeza explícita de overlays ausente");
assert.ok(appJs.includes("influência preditiva=DESABILITADA"), "Aviso de influência preditiva desabilitada ausente");
assert.ok(appCss.includes(".v2-visual-card"), "Estilos da Frente R ausentes em app.css");
assert.ok(appCss.includes(".vr-panels"), "Grid responsivo de painéis R4/R5 ausente em app.css");
assert.ok(appCss.includes(".vr-scan-grid"), "Grid responsivo do scanner R4 ausente em app.css");

console.log("FRONT_R_VISUAL_LAYER_CONTRACT_TESTS_PASSED: 100%");
