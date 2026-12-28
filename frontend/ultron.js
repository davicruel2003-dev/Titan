/* ULTRON AI — Frontend ChatGPT-style, Voz Jarvis (pt-BR), ULTRON VISION & Pesquisa de Modelos */
(function () {
  "use strict";

  const uState = {
    mounted: false,
    subtab: "chat", // chat | research | settings
    conversationId: null,
    conversations: [],
    messages: [],
    historyOpen: false,
    statusLabel: "Pronto",
    statusMode: "ready", // ready | listening | processing | speaking | seeing | stopped
    prefs: {
      voice_preset: "Jarvis (pt-BR calmo)",
      voice_lang: "pt-BR",
      voice_name: "auto",
      voice_rate: 0.96,
      voice_pitch: 0.82,
      voice_auto_speak: true,
      wake_word_enabled: false,
      continuous_conversation: true,
      memory_consent: true,
      vision_external_send_consent: false,
    },
    memoryItems: [],
    statusData: null,
    researchData: null,
    researchLoading: false,
    sending: false,
    // Voz & Wake word
    recognition: null,
    listening: false,
    speaking: false,
    // ULTRON VISION & LIVE VISION
    screenStream: null,
    screenVideo: null,
    screenActive: false,
    screenEverUsed: false,
    liveVisionOn: false,
    liveVisionTimer: null,
    visionSessionId: "vis_" + Date.now(),
  };

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function currentSymbol() {
    try {
      if (typeof window.state !== "undefined" && window.state && window.state.symbol) return window.state.symbol;
    } catch (_) {}
    return "BTCUSDT.OTC";
  }

  async function apiJson(url, opts) {
    const res = await fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}));
    if (!res.ok) {
      let detail = "HTTP " + res.status;
      try {
        const j = await res.json();
        if (j && j.detail) detail = j.detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  // -------------------------------------------------------------------------
  // Voz Jarvis (pt-BR calmo) — SpeechSynthesis + Barge-in
  // -------------------------------------------------------------------------
  function pickJarvisVoice() {
    if (!("speechSynthesis" in window)) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return null;
    if (uState.prefs.voice_name && uState.prefs.voice_name !== "auto") {
      const exact = voices.find((v) => v.name === uState.prefs.voice_name);
      if (exact) return exact;
    }
    const ptVoices = voices.filter((v) => (v.lang || "").toLowerCase().startsWith("pt"));
    const maleHints = ["daniel", "felipe", "antonio", "antônio", "tiago", "ricardo", "google português", "microsoft antonio"];
    for (const hint of maleHints) {
      const found = ptVoices.find((v) => v.name.toLowerCase().includes(hint));
      if (found) return found;
    }
    return ptVoices[0] || voices[0] || null;
  }

  function stopSpeaking() {
    try {
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    } catch (_) {}
    uState.speaking = false;
    if (uState.statusMode === "speaking") setStatus("Pronto", "ready");
  }

  function speakJarvis(text) {
    if (!uState.prefs.voice_auto_speak || !("speechSynthesis" in window) || !text) return;
    stopSpeaking();
    const cleanText = String(text).replace(/[*#`]/g, "").slice(0, 750);
    const utt = new SpeechSynthesisUtterance(cleanText);
    utt.lang = uState.prefs.voice_lang || "pt-BR";
    utt.rate = Number(uState.prefs.voice_rate || 0.96);
    utt.pitch = Number(uState.prefs.voice_pitch || 0.82);
    const v = pickJarvisVoice();
    if (v) utt.voice = v;
    utt.onstart = () => {
      uState.speaking = true;
      setStatus("Respondendo em áudio", "speaking");
    };
    utt.onend = () => {
      uState.speaking = false;
      setStatus(uState.screenActive ? "ULTRON vendo tela" : "Pronto", uState.screenActive ? "seeing" : "ready");
    };
    utt.onerror = () => {
      uState.speaking = false;
    };
    try {
      window.speechSynthesis.speak(utt);
    } catch (_) {}
  }

  function setStatus(label, mode) {
    uState.statusLabel = label;
    uState.statusMode = mode || "ready";
    const pill = document.getElementById("ultron-status-pill");
    const orb = document.getElementById("ultron-orb");
    if (pill) {
      pill.textContent = label;
      pill.className = "ultron-status-pill" + (mode === "seeing" ? " seeing" : mode === "stopped" ? " stopped" : "");
    }
    if (orb) {
      orb.className = "ultron-orb" + (mode === "listening" ? " listening" : mode === "processing" ? " processing" : "");
    }
  }

  // -------------------------------------------------------------------------
  // Reconhecimento de Voz (pt-BR) + Wake Word "Jarvis" + Interrupção (Barge-in)
  // -------------------------------------------------------------------------

  function matchesJarvisWake(transcript) {
    const normalized = String(transcript || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "");
    return /\b(?:jarvis|javis|javes|jarves|ultron|ultro|autron)\b/.test(normalized);
  }

  function startVoiceRecognition(wakeMode) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      appendLocalNote("Seu navegador não expõe a Web Speech API neste ambiente. Use o campo de texto abaixo.");
      return;
    }
    stopSpeaking(); // Barge-in imediato ao iniciar escuta
    if (uState.recognition && uState.listening) {
      try { uState.recognition.stop(); } catch (_) {}
      uState.listening = false;
      setStatus("Pronto", "ready");
      paint();
      return;
    }
    const rec = new SR();
    rec.lang = "pt-BR";
    rec.interimResults = false;
    rec.continuous = Boolean(wakeMode || uState.prefs.continuous_conversation);
    rec.onstart = () => {
      uState.listening = true;
      setStatus(wakeMode ? "Aguardando 'Jarvis'..." : "Ouvindo (pt-BR)...", "listening");
      paint();
    };
    rec.onspeechstart = () => {
      // Interrupção automática da fala se o usuário começar a falar
      if (uState.speaking) stopSpeaking();
    };
    rec.onresult = (event) => {
      const last = event.results[event.results.length - 1];
      if (!last || !last[0]) return;
      const transcript = (last[0].transcript || "").trim();
      if (!transcript) return;
      if (wakeMode && !matchesJarvisWake(transcript)) {
        // Evita falsos acionamentos quando modo wake word está ativo
        return;
      }
      sendMessage(transcript, true);
    };
    rec.onerror = (ev) => {
      uState.listening = false;
      setStatus("Microfone: " + (ev.error || "indisponível"), "stopped");
      paint();
    };
    rec.onend = () => {
      uState.listening = false;
      setStatus(uState.screenActive ? "ULTRON vendo tela" : "Pronto", uState.screenActive ? "seeing" : "ready");
      paint();
    };
    uState.recognition = rec;
    try {
      rec.start();
    } catch (_) {
      uState.listening = false;
    }
  }

  // -------------------------------------------------------------------------
  // ULTRON VISION & ULTRON LIVE VISION (getDisplayMedia + fallback print)
  // -------------------------------------------------------------------------
  async function startScreenShare() {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== "function") {
      appendLocalNote(
        "Este navegador (comum no Chrome Android) restringe compartilhamento direto de tela (getDisplayMedia). " +
        "Use o botão 'Enviar print / foto' ao lado para analisar sua tela com o ULTRON VISION."
      );
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 5 }, audio: false });
      uState.screenStream = stream;
      uState.screenActive = true;
      uState.screenEverUsed = true;
      const video = document.createElement("video");
      video.srcObject = stream;
      video.muted = true;
      await video.play();
      uState.screenVideo = video;
      const track = stream.getVideoTracks()[0];
      if (track) {
        track.onended = () => stopScreenShare(true);
      }
      setStatus("ULTRON vendo tela", "seeing");
      paint();
    } catch (err) {
      setStatus("Captura não autorizada", "stopped");
      appendLocalNote("Compartilhamento de tela cancelado ou não autorizado pelo navegador.");
      paint();
    }
  }

  function stopScreenShare(byBrowser) {
    if (uState.liveVisionTimer) {
      clearInterval(uState.liveVisionTimer);
      uState.liveVisionTimer = null;
    }
    uState.liveVisionOn = false;
    if (uState.screenStream) {
      try { uState.screenStream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    }
    uState.screenStream = null;
    uState.screenVideo = null;
    uState.screenActive = false;
    setStatus(byBrowser ? "Captura interrompida" : "Pronto", byBrowser ? "stopped" : "ready");
    paint();
  }

  async function captureAndAnalyzeScreen(liveMode) {
    if (!uState.screenActive || !uState.screenVideo) {
      appendLocalNote("Ative 'COMPARTILHAR TELA' ou use 'Enviar print / foto' para o ULTRON analisar o gráfico.");
      return;
    }
    const video = uState.screenVideo;
    const w = Math.min(video.videoWidth || 640, 960);
    const h = Math.min(video.videoHeight || 360, 540);
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(video, 0, 0, w, h);
    const dataUrl = canvas.toDataURL("image/png");
    await sendVisionFrame(dataUrl, liveMode);
  }

  async function sendVisionFrame(dataUrl, liveMode) {
    setStatus(liveMode ? "LIVE VISION analisando..." : "ULTRON VISION analisando...", "processing");
    try {
      const res = await apiJson("/api/ultron/vision/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image_base64: dataUrl,
          symbol: currentSymbol(),
          interval: "1m",
          live_mode: Boolean(liveMode),
          session_id: uState.visionSessionId,
        }),
      });
      const text =
        (liveMode ? "[ULTRON LIVE VISION] " : "[ULTRON VISION] ") +
        res.summary +
        " | Classificação analítica: " + res.classification +
        " | OCR: " + (res.ocr ? res.ocr.ocr_status : "indisponível") +
        " | REAL_ORDERS=0.";
      uState.messages.push({
        role: "assistant",
        content: text,
        intent: liveMode ? "live_vision" : "vision",
        latency_ms: res.latency_ms,
        sources: [],
      });
      setStatus(uState.screenActive ? "ULTRON vendo tela" : "Pronto", uState.screenActive ? "seeing" : "ready");
      paint();
      speakJarvis(res.summary + " Classificação analítica: " + res.classification + ".");
    } catch (err) {
      appendLocalNote("Erro ao analisar imagem: " + err.message);
      setStatus("Pronto", "ready");
      paint();
    }
  }

  function toggleLiveVision() {
    if (!uState.screenActive) {
      appendLocalNote("Primeiro clique em 'COMPARTILHAR TELA' para ativar o ULTRON LIVE VISION.");
      return;
    }
    uState.liveVisionOn = !uState.liveVisionOn;
    if (uState.liveVisionOn) {
      captureAndAnalyzeScreen(true);
      uState.liveVisionTimer = setInterval(() => {
        if (uState.screenActive && uState.liveVisionOn) captureAndAnalyzeScreen(true);
      }, 12000);
    } else if (uState.liveVisionTimer) {
      clearInterval(uState.liveVisionTimer);
      uState.liveVisionTimer = null;
    }
    paint();
  }

  function handleImageUpload(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const w = Math.min(img.width || 640, 960);
        const h = Math.max(1, Math.round((img.height || 360) * (w / Math.max(1, img.width || 640))));
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        canvas.getContext("2d").drawImage(img, 0, 0, w, h);
        sendVisionFrame(canvas.toDataURL("image/png"), false);
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  function appendLocalNote(text) {
    uState.messages.push({ role: "assistant", content: text, intent: "local_note", sources: [], latency_ms: 0 });
    paint();
  }

  // -------------------------------------------------------------------------
  // Chat com Streaming SSE Real + Fallback JSON Automático
  // -------------------------------------------------------------------------
  async function sendMessage(rawText, voiceOrigin) {
    const text = String(rawText || "").trim();
    if (!text || uState.sending) return;
    uState.sending = true;
    stopSpeaking();
    uState.messages.push({ role: "user", content: text });
    const draftMsg = { role: "assistant", content: "...", intent: "streaming", sources: [], latency_ms: 0 };
    uState.messages.push(draftMsg);
    setStatus("Processando...", "processing");
    paint();
    scrollFeed();

    const payload = {
      message: text,
      conversation_id: uState.conversationId,
      symbol: currentSymbol(),
      interval: "1m",
      voice_origin: Boolean(voiceOrigin),
    };

    try {
      let finalResult = null;
      const resp = await fetch("/api/ultron/chat/stream", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (resp.ok && resp.body && typeof resp.body.getReader === "function") {
        const reader = resp.body.getReader();
        const dec = new TextDecoder("utf-8");
        let buf = "";
        draftMsg.content = "";
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          const blocks = buf.split("\n\n");
          buf = blocks.pop() || "";
          for (const block of blocks) {
            const evLine = block.split("\n").find((l) => l.startsWith("event:"));
            const dataLine = block.split("\n").find((l) => l.startsWith("data:"));
            if (!dataLine) continue;
            const ev = evLine ? evLine.slice(6).trim() : "message";
            try {
              const obj = JSON.parse(dataLine.slice(5).trim());
              if (ev === "token" && obj.text) {
                draftMsg.content += obj.text;
                paintFeedOnly();
              } else if (ev === "done") {
                finalResult = obj;
              }
            } catch (_) {}
          }
        }
      }
      if (!finalResult) {
        finalResult = await apiJson("/api/ultron/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      }
      uState.conversationId = finalResult.conversation_id || uState.conversationId;
      draftMsg.content = finalResult.reply;
      draftMsg.intent = finalResult.intent;
      draftMsg.sources = finalResult.sources || [];
      draftMsg.latency_ms = finalResult.latency_ms || 0;
      draftMsg.provider = finalResult.provider || "local_deterministic";

      if (finalResult.action === "STOP_SPEECH") stopSpeaking();
      if (finalResult.action === "CAPTURE_SCREEN" && uState.screenActive) captureAndAnalyzeScreen(false);
      if (finalResult.action === "START_LIVE_VISION" && uState.screenActive && !uState.liveVisionOn) toggleLiveVision();
      if (finalResult.action !== "STOP_SPEECH") speakJarvis(finalResult.reply);

      refreshConversations();
    } catch (err) {
      draftMsg.content = "Não consegui completar a resposta agora: " + err.message;
    } finally {
      uState.sending = false;
      setStatus(uState.screenActive ? "ULTRON vendo tela" : "Pronto", uState.screenActive ? "seeing" : "ready");
      paint();
      scrollFeed();
    }
  }

  function scrollFeed() {
    const el = document.getElementById("ultron-feed");
    if (el) el.scrollTop = el.scrollHeight;
  }

  // -------------------------------------------------------------------------
  // Carregamento de Estado, Conversas, Memória e Pesquisa de Modelos
  // -------------------------------------------------------------------------
  async function refreshConversations() {
    try {
      const r = await apiJson("/api/ultron/conversations");
      uState.conversations = r.conversations || [];
    } catch (_) {}
  }

  async function refreshSettingsAndMemory() {
    try {
      const [p, m, s] = await Promise.all([
        apiJson("/api/ultron/preferences"),
        apiJson("/api/ultron/memory"),
        apiJson("/api/ultron/status?symbol=" + encodeURIComponent(currentSymbol())),
      ]);
      if (p.preferences) uState.prefs = Object.assign(uState.prefs, p.preferences);
      uState.memoryItems = m.items || [];
      uState.statusData = s;
    } catch (_) {}
  }

  async function refreshResearch() {
    uState.researchLoading = true;
    paint();
    try {
      uState.researchData = await apiJson("/api/ultron/model-research?symbol=" + encodeURIComponent(currentSymbol()));
    } catch (err) {
      uState.researchData = { ok: false, error: err.message };
    } finally {
      uState.researchLoading = false;
      paint();
    }
  }

  async function runShortlistResearch() {
    uState.researchLoading = true;
    paint();
    try {
      const run = await apiJson("/api/ultron/model-research/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol: currentSymbol(), interval: "1m", max_candidates: 6 }),
      });
      const ov = await apiJson("/api/ultron/model-research?symbol=" + encodeURIComponent(currentSymbol()));
      ov.last_run = run;
      uState.researchData = ov;
    } catch (err) {
      uState.researchData = { ok: false, error: err.message };
    } finally {
      uState.researchLoading = false;
      paint();
    }
  }

  // -------------------------------------------------------------------------
  // Renderização DOM
  // -------------------------------------------------------------------------
  function renderFeedHtml() {
    if (!uState.messages.length) {
      return (
        '<div class="ultron-msg assistant">' +
        'Olá. Sou o <b>ULTRON AI</b>, integrado ao TITAN VISION AI (voz padrão: <i>Jarvis pt-BR calmo</i>).<br/>' +
        'Diga <b>"Jarvis"</b>, pergunte sobre clima, notícias, ativos, motores do TITAN ou clique em <b>COMPARTILHAR TELA</b> para analisar gráficos comigo.' +
        '<div class="ultron-msg-meta"><span>REAL_ORDERS=0 · DECISION=AGUARDAR · Custo R$ 0</span></div></div>'
      );
    }
    return uState.messages
      .map((m, idx) => {
        const srcs = (m.sources || [])
          .map(
            (s) =>
              '<div>Fonte: <a href="' +
              esc(s.url) +
              '" target="_blank" rel="noopener noreferrer">' +
              esc(s.title) +
              "</a> · " +
              esc(s.date || "") +
              "</div>"
          )
          .join("");
        const meta =
          m.role === "assistant"
            ? '<div class="ultron-msg-meta">' +
              (m.latency_ms ? "<span>" + esc(m.latency_ms) + " ms</span>" : "") +
              (m.provider ? "<span>" + esc(m.provider) + "</span>" : "") +
              '<button type="button" data-u-speak="' + idx + '">Ouvir</button>' +
              '<button type="button" data-u-rate="5:' + idx + '">👍</button>' +
              '<button type="button" data-u-rate="2:' + idx + '">👎</button>' +
              "</div>"
            : "";
        return (
          '<div class="ultron-msg ' +
          esc(m.role) +
          '">' +
          esc(m.content) +
          (srcs ? '<div class="ultron-sources">' + srcs + "</div>" : "") +
          meta +
          "</div>"
        );
      })
      .join("");
  }

  function paintFeedOnly() {
    const feed = document.getElementById("ultron-feed");
    if (feed) {
      feed.innerHTML = renderFeedHtml();
      feed.scrollTop = feed.scrollHeight;
    }
  }

  function renderResearchTabHtml() {
    const d = uState.researchData;
    if (uState.researchLoading && !d) return '<div class="ultron-note">Carregando Pesquisa de Modelos...</div>';
    if (!d || d.ok === false) {
      return '<div class="ultron-note">Não foi possível carregar os dados de pesquisa agora.</div>';
    }
    const reg = d.regime || {};
    const cal = d.calibration || {};
    const fb = d.feedback_loop || {};
    const diag = d.diagnosis || {};
    const discarded = d.discarded_ledger || [];
    const lastRun = d.last_run;

    const discardedHtml = discarded.length
      ? discarded
          .slice(0, 10)
          .map(
            (x) =>
              '<div class="ultron-kv"><span><b>' +
              esc(x.config_id) +
              "</b> (" +
              esc(x.symbol) +
              ")</span><span>" +
              esc(x.reason) +
              "</span></div>"
          )
          .join("")
      : '<div class="ultron-note">Nenhum candidato descartado ainda. Modelos reprovados entram aqui para nunca serem repetidos.</div>';

    const lastRunHtml = lastRun
      ? '<div class="ultron-card"><h4>Última Execução (Shortlist Curada)</h4>' +
        '<div class="ultron-kv"><span>Status</span><b>' + esc(lastRun.status) + "</b></div>" +
        '<div class="ultron-kv"><span>Candles reais dev</span><b>' + esc(lastRun.n_candles) + "</b></div>" +
        '<div class="ultron-kv"><span>Testados / Pulados / Descartados</span><b>' +
        esc((lastRun.tested_candidates || []).length) + " / " +
        esc((lastRun.skipped_previously_discarded || []).length) + " / " +
        esc((lastRun.newly_discarded || []).length) + "</b></div>" +
        '<div class="ultron-kv"><span>Anti-lookahead / Sintético / Holdout</span><b>Sim / Não / Intacto</b></div>' +
        (lastRun.note ? '<div class="ultron-note" style="margin-top:6px">' + esc(lastRun.note) + "</div>" : "") +
        "</div>"
      : "";

    return (
      '<div class="ultron-toolbar" style="justify-content:space-between;align-items:center">' +
      '<div class="ultron-note" style="flex:1"><b>Shortlist Curada</b> (eficiência acima de força bruta): avalia apenas ' +
      esc(d.shortlist_size || 6) +
      " famílias focadas em OHLCV dev pré-holdout e descarta falhas permanentemente em SQLite.</div>" +
      '<button type="button" class="ultron-btn primary" id="ultron-run-research">' +
      (uState.researchLoading ? "Avaliando..." : "Executar Shortlist Curada") +
      "</button></div>" +
      '<div class="ultron-card-grid">' +
      '<div class="ultron-card"><h4>1. Detector de Regime Causal</h4>' +
      '<div class="ultron-kv"><span>Regime atual</span><b>' + esc(reg.regime || "INSUFFICIENT_DATA") + "</b></div>" +
      '<div class="ultron-kv"><span>Coerência</span><b>' + esc(reg.coherence ?? 0) + "</b></div>" +
      '<div class="ultron-kv"><span>Efficiency Ratio</span><b>' + esc(reg.efficiency_ratio ?? 0) + "</b></div>" +
      '<div class="ultron-kv"><span>ATR %</span><b>' + esc(reg.atr_pct ?? 0) + "</b></div></div>" +
      '<div class="ultron-card"><h4>2. Calibração de Probabilidades</h4>' +
      '<div class="ultron-kv"><span>Ajustada</span><b>' + (cal.fitted ? "Sim" : "Aguardando amostra") + "</b></div>" +
      '<div class="ultron-kv"><span>Temperatura</span><b>' + esc(cal.temperature ?? 1.0) + "</b></div>" +
      '<div class="ultron-kv"><span>Brier calibrado</span><b>' + esc(cal.brier_calibrated ?? "—") + "</b></div>" +
      '<div class="ultron-kv"><span>ECE calibrado</span><b>' + esc(cal.ece_calibrated ?? "—") + "</b></div></div>" +
      '<div class="ultron-card"><h4>3. Portão de Incerteza (Abstenção)</h4>' +
      '<div class="ultron-kv"><span>Abstenção quando não sabe</span><b>ATIVA (AGUARDAR)</b></div>' +
      '<div class="ultron-kv"><span>Confiança mínima</span><b>' + esc((d.uncertainty_gate_policy || {}).min_calibrated_confidence ?? 0.56) + "</b></div>" +
      '<div class="ultron-kv"><span>Amostra mínima</span><b>' + esc((d.uncertainty_gate_policy || {}).min_sample_size ?? 30) + "</b></div>" +
      '<div class="ultron-kv"><span>ECE máximo</span><b>' + esc((d.uncertainty_gate_policy || {}).max_ece ?? 0.08) + "</b></div></div>" +
      '<div class="ultron-card"><h4>4. Feedback Loop (Sinal → Desfecho)</h4>' +
      '<div class="ultron-kv"><span>Sinais registrados (paper)</span><b>' + esc(fb.total_signals_logged ?? 0) + "</b></div>" +
      '<div class="ultron-kv"><span>Desfechos pareados</span><b>' + esc(fb.resolved_outcomes ?? 0) + "</b></div>" +
      '<div class="ultron-kv"><span>Hit-rate rolling</span><b>' + esc(fb.rolling_hit_rate ?? "—") + "</b></div>" +
      '<div class="ultron-kv"><span>Propostas Shadow Retrain</span><b>' + esc((fb.shadow_retrain_proposals || []).length) + "</b></div></div>" +
      "</div>" +
      lastRunHtml +
      '<div class="ultron-card"><h4>Ledger de Modelos Descartados (Nunca Repetidos)</h4>' + discardedHtml + "</div>" +
      '<div class="ultron-card-grid">' +
      '<div class="ultron-card"><h4>O que o TITAN já possui</h4><ul class="ultron-list">' +
      (diag.already_implemented_in_titan || []).map((t) => "<li>" + esc(t) + "</li>").join("") +
      "</ul></div>" +
      '<div class="ultron-card"><h4>O que ainda falta para alta assertividade</h4><ul class="ultron-list">' +
      (diag.still_missing_for_high_assertiveness || []).map((t) => "<li>" + esc(t) + "</li>").join("") +
      "</ul></div></div>"
    );
  }

  function renderSettingsTabHtml() {
    const voices = "speechSynthesis" in window ? window.speechSynthesis.getVoices() || [] : [];
    const ptVoices = voices.filter((v) => (v.lang || "").toLowerCase().startsWith("pt"));
    const voiceOpts =
      '<option value="auto"' + (uState.prefs.voice_name === "auto" ? " selected" : "") + ">Automático — Jarvis (pt-BR calmo)</option>" +
      ptVoices
        .map(
          (v) =>
            '<option value="' + esc(v.name) + '"' + (uState.prefs.voice_name === v.name ? " selected" : "") + ">" + esc(v.name) + " (" + esc(v.lang) + ")</option>"
        )
        .join("");

    const memRows = uState.memoryItems.length
      ? uState.memoryItems
          .map(
            (it) =>
              '<div class="ultron-kv"><span><b>' + esc(it.key) + "</b>: " + esc(it.value) + '</span>' +
              '<button type="button" class="ultron-btn danger" style="min-height:26px;padding:2px 8px" data-u-delmem="' + esc(it.key) + '">Excluir</button></div>'
          )
          .join("")
      : '<div class="ultron-note">Nenhum item salvo na memória explícita ainda.</div>';

    const mp = (uState.statusData && uState.statusData.models_and_providers) || {};
    const lat = (uState.statusData && uState.statusData.self_improvement && uState.statusData.self_improvement.latency) || {};

    return (
      '<div class="ultron-card-grid">' +
      '<div class="ultron-card"><h4>Voz Jarvis (pt-BR calmo) & Escuta</h4>' +
      '<div class="ultron-form-row"><label>Voz: <select id="u-pref-voice">' + voiceOpts + "</select></label></div>" +
      '<div class="ultron-form-row"><label>Velocidade (<span id="u-rate-val">' + esc(uState.prefs.voice_rate) + '</span>): <input type="range" id="u-pref-rate" min="0.7" max="1.35" step="0.02" value="' + esc(uState.prefs.voice_rate) + '"/></label></div>' +
      '<div class="ultron-form-row"><label>Tom (<span id="u-pitch-val">' + esc(uState.prefs.voice_pitch) + '</span>): <input type="range" id="u-pref-pitch" min="0.65" max="1.2" step="0.02" value="' + esc(uState.prefs.voice_pitch) + '"/></label></div>' +
      '<div class="ultron-form-row">' +
      '<label><input type="checkbox" id="u-pref-autospeak"' + (uState.prefs.voice_auto_speak ? " checked" : "") + '/> Falar respostas automaticamente</label>' +
      '<label><input type="checkbox" id="u-pref-consent"' + (uState.prefs.memory_consent ? " checked" : "") + '/> Autorizar memória contextual</label>' +
      "</div>" +
      '<div class="ultron-form-row">' +
      '<button type="button" class="ultron-btn primary" id="u-save-prefs">Salvar preferências</button>' +
      '<button type="button" class="ultron-btn" id="u-test-jarvis">Testar voz Jarvis</button>' +
      "</div></div>" +
      '<div class="ultron-card"><h4>Arquitetura, Custo e Limitações Reais</h4>' +
      '<div class="ultron-kv"><span>Provedor ativo</span><b>' + esc(mp.provider || "local_deterministic") + "</b></div>" +
      '<div class="ultron-kv"><span>Modelo</span><b>' + esc(mp.model_name || "ultron-hybrid-local-v1") + "</b></div>" +
      '<div class="ultron-kv"><span>Claude usado / Custo</span><b>Não / R$ 0</b></div>' +
      '<div class="ultron-kv"><span>Latência média / p95</span><b>' + esc(lat.avg_ms ?? 0) + " ms / " + esc(lat.p95_ms ?? 0) + " ms</b></div>" +
      '<div class="ultron-note" style="margin-top:6px">No Chrome Android, o wake word "Jarvis" requer aba ativa com permissão explícita de microfone (sem garantia em tela bloqueada).</div>' +
      "</div></div>" +
      '<div class="ultron-card"><h4>Memória Contextual Editável (Zero Senhas/Tokens)</h4>' +
      memRows +
      '<div class="ultron-form-row">' +
      '<input type="text" id="u-mem-key" placeholder="Chave (ex: estilo_analise)" />' +
      '<input type="text" id="u-mem-val" placeholder="Valor (ex: prefiro explicações diretas)" style="flex:1;min-width:160px" />' +
      '<button type="button" class="ultron-btn primary" id="u-mem-save">Salvar item</button>' +
      "</div></div>"
    );
  }

  function paint() {
    const host = document.getElementById("view-ultron");
    if (!host) return;

    const visionBanner = uState.screenActive
      ? '<div class="ultron-vision-banner"><span><b>ULTRON VENDO TELA</b> · Captura autorizada ativa' +
        (uState.liveVisionOn ? " · <b>LIVE VISION ON</b>" : "") +
        '</span><div style="display:flex;gap:6px;flex-wrap:wrap">' +
        '<button type="button" class="ultron-btn primary" id="u-vision-now">Analisar tela agora</button>' +
        '<button type="button" class="ultron-btn ' + (uState.liveVisionOn ? "active" : "") + '" id="u-live-vision">LIVE VISION</button>' +
        '<button type="button" class="ultron-btn danger" id="u-vision-stop">Parar captura</button>' +
        "</div></div>"
      : uState.screenEverUsed
      ? '<div class="ultron-vision-banner stopped"><span>Captura interrompida. Nenhum quadro está sendo visto agora.</span>' +
        '<button type="button" class="ultron-btn" id="u-vision-resume">Retomar compartilhamento</button></div>'
      : "";

    const historyDrawer = uState.historyOpen
      ? '<div class="ultron-history-drawer"><b style="font-size:12px">Histórico de conversas</b>' +
        (uState.conversations.length
          ? uState.conversations
              .map(
                (c) =>
                  '<div class="ultron-history-item"><button type="button" class="link" data-u-openconv="' +
                  esc(c.id) +
                  '">' +
                  esc(c.title) +
                  " (" +
                  esc(c.msg_count || 0) +
                  ')</button><button type="button" class="ultron-btn danger" style="min-height:24px;padding:2px 7px" data-u-delconv="' +
                  esc(c.id) +
                  '">×</button></div>'
              )
              .join("")
          : '<div class="ultron-note">Sem conversas salvas ainda.</div>') +
        "</div>"
      : "";

    let bodyHtml = "";
    if (uState.subtab === "chat") {
      bodyHtml =
        visionBanner +
        historyDrawer +
        '<div id="ultron-feed" class="ultron-feed">' + renderFeedHtml() + "</div>" +
        '<div class="ultron-toolbar">' +
        '<button type="button" class="ultron-btn ' + (uState.listening ? "active" : "") + '" id="u-mic-btn">Microfone</button>' +
        '<button type="button" class="ultron-btn" id="u-wake-btn">Ativar "Jarvis"</button>' +
        '<button type="button" class="ultron-btn ' + (uState.screenActive ? "active" : "") + '" id="u-share-btn">COMPARTILHAR TELA</button>' +
        '<label class="ultron-btn" for="u-print-input" style="cursor:pointer">Enviar print / foto<input type="file" id="u-print-input" accept="image/*" class="ultron-hidden"/></label>' +
        '<button type="button" class="ultron-btn danger" id="u-stop-speech">Interromper fala</button>' +
        "</div>" +
        '<form class="ultron-composer" id="u-chat-form">' +
        '<input type="text" class="ultron-input" id="u-chat-input" placeholder="Fale ou digite para o ULTRON..." autocomplete="off" />' +
        '<button type="submit" class="ultron-btn primary" id="u-send-btn">Enviar</button>' +
        "</form>";
    } else if (uState.subtab === "research") {
      bodyHtml = renderResearchTabHtml();
    } else {
      bodyHtml = renderSettingsTabHtml();
    }

    host.innerHTML =
      '<section class="ultron-shell">' +
      '<header class="ultron-header">' +
      '<div class="ultron-brand"><div id="ultron-orb" class="ultron-orb"></div><div class="ultron-title-wrap">' +
      '<span class="ultron-title">ULTRON AI</span>' +
      '<span class="ultron-subtitle">Assistente Multimodal · Voz Jarvis pt-BR · Custo R$ 0</span>' +
      "</div></div>" +
      '<div class="ultron-header-actions">' +
      '<span id="ultron-status-pill" class="ultron-status-pill">' + esc(uState.statusLabel) + "</span>" +
      '<button type="button" class="ultron-btn" id="u-history-btn">Histórico</button>' +
      '<button type="button" class="ultron-btn primary" id="u-new-conv">Nova conversa</button>' +
      "</div></header>" +
      '<div class="ultron-subtabs">' +
      '<button type="button" class="ultron-subtab ' + (uState.subtab === "chat" ? "on" : "") + '" data-u-tab="chat">Conversa</button>' +
      '<button type="button" class="ultron-subtab ' + (uState.subtab === "research" ? "on" : "") + '" data-u-tab="research">Pesquisa de Modelos</button>' +
      '<button type="button" class="ultron-subtab ' + (uState.subtab === "settings" ? "on" : "") + '" data-u-tab="settings">Memória & Voz</button>' +
      "</div>" +
      bodyHtml +
      "</section>";

    bindEvents(host);
  }

  function bindEvents(host) {
    host.querySelectorAll("[data-u-tab]").forEach((btn) => {
      btn.onclick = () => {
        uState.subtab = btn.dataset.uTab;
        if (uState.subtab === "research") refreshResearch();
        else if (uState.subtab === "settings") { paint(); refreshSettingsAndMemory().then(paint); }
        else paint();
      };
    });

    const histBtn = host.querySelector("#u-history-btn");
    if (histBtn) histBtn.onclick = () => { uState.historyOpen = !uState.historyOpen; refreshConversations().then(paint); };

    const newConvBtn = host.querySelector("#u-new-conv");
    if (newConvBtn) {
      newConvBtn.onclick = () => {
        uState.conversationId = null;
        uState.messages = [];
        uState.subtab = "chat";
        paint();
      };
    }

    host.querySelectorAll("[data-u-openconv]").forEach((b) => {
      b.onclick = async () => {
        try {
          const r = await apiJson("/api/ultron/conversations/" + encodeURIComponent(b.dataset.uOpenconv));
          uState.conversationId = r.conversation.id;
          uState.messages = r.conversation.messages || [];
          uState.historyOpen = false;
          uState.subtab = "chat";
          paint();
        } catch (_) {}
      };
    });

    host.querySelectorAll("[data-u-delconv]").forEach((b) => {
      b.onclick = async () => {
        try {
          await apiJson("/api/ultron/conversations/" + encodeURIComponent(b.dataset.uDelconv), { method: "DELETE" });
          if (uState.conversationId === b.dataset.uDelconv) {
            uState.conversationId = null;
            uState.messages = [];
          }
          refreshConversations().then(paint);
        } catch (_) {}
      };
    });

    const form = host.querySelector("#u-chat-form");
    if (form) {
      form.onsubmit = (e) => {
        e.preventDefault();
        const inp = host.querySelector("#u-chat-input");
        if (!inp || !inp.value.trim()) return;
        const val = inp.value;
        inp.value = "";
        sendMessage(val, false);
      };
    }

    const micBtn = host.querySelector("#u-mic-btn");
    if (micBtn) micBtn.onclick = () => startVoiceRecognition(false);

    const wakeBtn = host.querySelector("#u-wake-btn");
    if (wakeBtn) wakeBtn.onclick = () => startVoiceRecognition(true);

    const shareBtn = host.querySelector("#u-share-btn");
    if (shareBtn) shareBtn.onclick = () => startScreenShare();

    const resumeBtn = host.querySelector("#u-vision-resume");
    if (resumeBtn) resumeBtn.onclick = () => startScreenShare();

    const stopVisBtn = host.querySelector("#u-vision-stop");
    if (stopVisBtn) stopVisBtn.onclick = () => stopScreenShare(false);

    const nowVisBtn = host.querySelector("#u-vision-now");
    if (nowVisBtn) nowVisBtn.onclick = () => captureAndAnalyzeScreen(false);

    const liveVisBtn = host.querySelector("#u-live-vision");
    if (liveVisBtn) liveVisBtn.onclick = () => toggleLiveVision();

    const stopSpeechBtn = host.querySelector("#u-stop-speech");
    if (stopSpeechBtn) stopSpeechBtn.onclick = () => stopSpeaking();

    const fileInput = host.querySelector("#u-print-input");
    if (fileInput) fileInput.onchange = (e) => handleImageUpload(e.target.files && e.target.files[0]);

    host.querySelectorAll("[data-u-speak]").forEach((b) => {
      b.onclick = () => {
        const m = uState.messages[Number(b.dataset.uSpeak)];
        if (m) speakJarvis(m.content);
      };
    });

    host.querySelectorAll("[data-u-rate]").forEach((b) => {
      b.onclick = async () => {
        const parts = b.dataset.uRate.split(":");
        const rating = Number(parts[0]);
        try {
          await apiJson("/api/ultron/feedback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              rating,
              conversation_id: uState.conversationId,
              correction: rating <= 2 ? "Usuário sinalizou resposta abaixo do esperado." : "",
            }),
          });
          b.textContent = rating >= 4 ? "✓ Útil" : "✓ Registrado";
        } catch (_) {}
      };
    });

    const runResBtn = host.querySelector("#ultron-run-research");
    if (runResBtn) runResBtn.onclick = () => runShortlistResearch();

    const savePrefsBtn = host.querySelector("#u-save-prefs");
    if (savePrefsBtn) {
      savePrefsBtn.onclick = async () => {
        const payload = {
          voice_name: (host.querySelector("#u-pref-voice") || {}).value || "auto",
          voice_rate: Number((host.querySelector("#u-pref-rate") || {}).value || 0.96),
          voice_pitch: Number((host.querySelector("#u-pref-pitch") || {}).value || 0.82),
          voice_auto_speak: Boolean((host.querySelector("#u-pref-autospeak") || {}).checked),
          memory_consent: Boolean((host.querySelector("#u-pref-consent") || {}).checked),
        };
        try {
          const r = await apiJson("/api/ultron/preferences", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          uState.prefs = Object.assign(uState.prefs, r.preferences || payload);
          savePrefsBtn.textContent = "Salvo ✓";
        } catch (_) {}
      };
    }

    const rateSlider = host.querySelector("#u-pref-rate");
    if (rateSlider) rateSlider.oninput = () => { const s = host.querySelector("#u-rate-val"); if (s) s.textContent = rateSlider.value; };
    const pitchSlider = host.querySelector("#u-pref-pitch");
    if (pitchSlider) pitchSlider.oninput = () => { const s = host.querySelector("#u-pitch-val"); if (s) s.textContent = pitchSlider.value; };

    const testVoiceBtn = host.querySelector("#u-test-jarvis");
    if (testVoiceBtn) testVoiceBtn.onclick = () => speakJarvis("Estou aqui. Sistemas do TITAN operacionais e prontos. Como posso ajudar?");

    const saveMemBtn = host.querySelector("#u-mem-save");
    if (saveMemBtn) {
      saveMemBtn.onclick = async () => {
        const k = (host.querySelector("#u-mem-key") || {}).value || "";
        const v = (host.querySelector("#u-mem-val") || {}).value || "";
        if (!k.trim() || !v.trim()) return;
        try {
          await apiJson("/api/ultron/memory/" + encodeURIComponent(k.trim()), {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ value: v.trim(), category: "user_preference" }),
          });
          refreshSettingsAndMemory().then(() => { if (uState.subtab === "settings") paint(); });
        } catch (err) {
          alert(err.message);
        }
      };
    }

    host.querySelectorAll("[data-u-delmem]").forEach((b) => {
      b.onclick = async () => {
        try {
          await apiJson("/api/ultron/memory/" + encodeURIComponent(b.dataset.uDelmem), { method: "DELETE" });
          refreshSettingsAndMemory().then(paint);
        } catch (_) {}
      };
    });
  }

  window.renderUltronView = function renderUltronView() {
    if (!uState.mounted) {
      uState.mounted = true;
      refreshSettingsAndMemory().then(paint);
      refreshConversations();
    }
    paint();
  };
})();
