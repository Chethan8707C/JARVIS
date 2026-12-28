(() => {
  const STATE_PROFILES = {
    STANDBY: {
      rgb: [111, 227, 255],
      speed: 0.45,
      pulseSpeed: 1.8,
      pulseDepth: 0.14,
      coreText: "READY",
      heroTitle: "Standby",
      subtext: 'Say "Jarvis" or click the core to talk',
      badgeClass: "state-standby",
    },
    LISTENING: {
      rgb: [145, 244, 255],
      speed: 1.9,
      pulseSpeed: 5.5,
      pulseDepth: 0.28,
      coreText: "LISTENING",
      heroTitle: "I\u2019m listening",
      subtext: "Go ahead — I\u2019m listening",
      badgeClass: "state-listening",
    },
    THINKING: {
      rgb: [255, 174, 0],
      speed: 2.9,
      pulseSpeed: 6.0,
      pulseDepth: 0.22,
      coreText: "COMPUTING",
      heroTitle: "Computing\u2026",
      subtext: "COMPUTING RESPONSE...",
      badgeClass: "state-thinking",
    },
    SPEAKING: {
      rgb: [111, 227, 255],
      speed: 1.5,
      pulseSpeed: 4.5,
      pulseDepth: 0.32,
      coreText: "TALKING",
      heroTitle: "Speaking",
      subtext: "Chatting with you...",
      badgeClass: "state-speaking",
    },
  };

  const canvas = document.getElementById("arc-reactor-canvas");
  const ctx = canvas.getContext("2d");

  const statusBadge = document.getElementById("status-badge");
  const statusLabel = document.getElementById("status-label");
  const statusSubtext = document.getElementById("status-subtext");
  const coreReadout = document.getElementById("reactor-core-readout");
  const transcriptLog = document.getElementById("transcript-log");
  const historySearchInput = document.getElementById("history-search-input");
  const clearHistoryBtn = document.getElementById("btn-clear-history");
  const commandForm = document.getElementById("command-form");
  const commandInput = document.getElementById("command-input");
  const reactorTrigger = document.getElementById("reactor-trigger");
  const micToggleBtn = document.getElementById("btn-mic-toggle");
  const micLabel = document.getElementById("mic-label");
  const micSelect = document.getElementById("mic-select");
  const outputSelect = document.getElementById("output-select");
  const voiceSelect = document.getElementById("voice-select");
  const personaSelect = document.getElementById("persona-select");
  const wakeWordsInput = document.getElementById("wake-words-input");
  const saveWakeWordsBtn = document.getElementById("btn-save-wake-words");
  const trainWakeBtn = document.getElementById("btn-train-wake");
  const clearWakeTrainBtn = document.getElementById("btn-clear-wake-train");
  const wakeTrainStatus = document.getElementById("wake-train-status");
  const echoGuardBtn = document.getElementById("btn-echo-guard");
  const memoryKindSelect = document.getElementById("memory-kind-select");
  const memoryKeyInput = document.getElementById("memory-key-input");
  const memoryValueInput = document.getElementById("memory-value-input");
  const saveMemoryBtn = document.getElementById("btn-save-memory");
  const memoryListEl = document.getElementById("memory-list");
  const apiKeyInput = document.getElementById("api-key-input");
  const toggleApiMaskBtn = document.getElementById("btn-toggle-api-mask");
  const saveApiKeyBtn = document.getElementById("btn-save-api-key");
  const apiVaultStatus = document.getElementById("api-vault-status");
  const ollamaModeSelect = document.getElementById("ollama-mode-select");
  const ollamaModelSelect = document.getElementById("ollama-model-select");
  const ollamaUrlInput = document.getElementById("ollama-url-input");
  const ollamaThinkBtn = document.getElementById("btn-ollama-think");
  const refreshOllamaBtn = document.getElementById("btn-refresh-ollama");
  const saveOllamaBtn = document.getElementById("btn-save-ollama");
  const ollamaStatusText = document.getElementById("ollama-status-text");
  const sttModeSelect = document.getElementById("stt-mode-select");
  const sttStatusText = document.getElementById("stt-status-text");
  const routingModeSelect = document.getElementById("routing-mode-select");
  const aiStatsText = document.getElementById("ai-stats-text");
  const autoMemoryBtn = document.getElementById("btn-auto-memory");
  const lanSyncBtn = document.getElementById("btn-lan-sync");
  const lanSyncInfoEl = document.getElementById("lan-sync-info");
  const lanQrBoxEl = document.getElementById("lan-qr-box");
  const lanSyncQrEl = document.getElementById("lan-sync-qr");
  const lanSyncFpEl = document.getElementById("lan-sync-fp");
  const lanPairRequestsEl = document.getElementById("lan-pair-requests");
  const lanPhoneStatusEl = document.getElementById("lan-phone-status");
  const lanPhoneActionsEl = document.getElementById("lan-phone-actions");
  const pushClipPhoneBtn = document.getElementById("btn-push-clip-phone");
  const ringPhoneBtn = document.getElementById("btn-ring-phone");
  const regenSyncTokenBtn = document.getElementById("btn-regen-sync-token");
  const tabTelemetryBtn = document.getElementById("tab-telemetry");
  const tabNotesBtn = document.getElementById("tab-notes");
  const paneTelemetry = document.getElementById("pane-telemetry");
  const paneNotes = document.getElementById("pane-notes");
  const timersListEl = document.getElementById("timers-list");
  const notesEditor = document.getElementById("notes-editor");
  const saveNotesBtn = document.getElementById("btn-save-notes");
  const cancelAllTimersBtn = document.getElementById("btn-cancel-all-timers");
  const settingsBtn = document.getElementById("btn-settings");
  const closeSettingsBtn = document.getElementById("btn-close-settings");
  const settingsDrawer = document.getElementById("settings-drawer");
  const drawerBackdrop = document.getElementById("drawer-backdrop");
  const keepAwakeBtn = document.getElementById("btn-keep-awake");
  const safeGuardBtn = document.getElementById("btn-safe-guard");
  const confirmBannerEl = document.getElementById("confirm-banner");
  const confirmBannerMsgEl = document.getElementById("confirm-banner-msg");
  const confirmYesBtn = document.getElementById("btn-confirm-yes");
  const confirmNoBtn = document.getElementById("btn-confirm-no");
  const healthBannerEl = document.getElementById("health-banner");
  const healthBannerTitleEl = document.getElementById("health-banner-title");
  const healthBannerMsgEl = document.getElementById("health-banner-msg");
  const healthActionBtn = document.getElementById("btn-health-action");
  const healthDismissBtn = document.getElementById("btn-health-dismiss");
  const micMeterFillEl = document.getElementById("mic-meter-fill");
  const micMeterThreshEl = document.getElementById("mic-meter-threshold");
  const micMeterLabelEl = document.getElementById("mic-meter-label");
  const chipGamingModeBtn = document.getElementById("chip-gaming-mode");
  const chipAwake1hBtn = document.getElementById("chip-awake-1h");
  const chipMuteMicBtn = document.getElementById("chip-mute-mic");
  const chipReadClipboardBtn = document.getElementById("chip-read-clipboard");
  const chipDailyBriefingBtn = document.getElementById("chip-daily-briefing");
  const chipTeachMeBtn = document.getElementById("chip-teach-me");
  const chipLookScreenBtn = document.getElementById("chip-look-screen");
  const heroStateTitle = document.getElementById("hero-state-title");
  const navConnectionPill = document.getElementById("nav-connection-pill");
  const compactStatusPill = document.getElementById("compact-status-pill");
  const heroTimerClock = document.getElementById("hero-timer-clock");
  const heroTimerLabel = document.getElementById("hero-timer-label");
  const comingUpListEl = document.getElementById("coming-up-list");
  const pcSummaryLine = document.getElementById("pc-summary-line");
  const navRoutinesMirror = document.getElementById("nav-routines-mirror");
  const navTimersMirror = document.getElementById("nav-timers-mirror");
  const navNotesMirror = document.getElementById("nav-notes-mirror");
  const btnNavSaveNotes = document.getElementById("btn-nav-save-notes");
  const navMemoryMirror = document.getElementById("nav-memory-mirror");
  const activityTracesText = document.getElementById("activity-traces-text");
  const activityOllamaText = document.getElementById("activity-ollama-text");
  const activitySttText = document.getElementById("activity-stt-text");
  const activityLanText = document.getElementById("activity-lan-text");
  const navItemBtns = document.querySelectorAll(".nav-item[data-nav]");
  const centerViewEls = document.querySelectorAll(".center-view");
  const uiThemeSelect = document.getElementById("ui-theme-select");
  const themeHeroBanner = document.getElementById("theme-hero-banner");
  const lastActionTextEl = document.getElementById("last-action-text");
  const themeChipBtns = document.querySelectorAll(".theme-chip-btn[data-theme]");
  const hotkeysToggleBtn = document.getElementById("btn-hotkeys-toggle");
  const hotkeyPttInput = document.getElementById("hotkey-ptt-input");
  const hotkeyMuteInput = document.getElementById("hotkey-mute-input");
  const hotkeyHudInput = document.getElementById("hotkey-hud-input");
  const saveHotkeysBtn = document.getElementById("btn-save-hotkeys");
  const hotkeyStatusText = document.getElementById("hotkey-status-text");
  const alarmTimeInput = document.getElementById("alarm-time-input");
  const alarmRepeatSelect = document.getElementById("alarm-repeat-select");
  const alarmLabelInput = document.getElementById("alarm-label-input");
  const saveAlarmBtn = document.getElementById("btn-save-alarm");
  const routineNameInput = document.getElementById("routine-name-input");
  const routineActionsInput = document.getElementById("routine-actions-input");
  const saveRoutineBtn = document.getElementById("btn-save-routine");
  const routinesListEl = document.getElementById("routines-list");
  const cpuValue = document.getElementById("cpu-value");
  const cpuBar = document.getElementById("cpu-bar");
  const ramValue = document.getElementById("ram-value");
  const ramBar = document.getElementById("ram-bar");
  const powerBadge = document.getElementById("power-badge");
  const clockReadout = document.getElementById("clock-readout");
  const miniModeBtn = document.getElementById("btn-mini-mode");
  const miniStatusStripEl = document.getElementById("mini-status-strip");
  const miniLastReplyEl = document.getElementById("mini-last-reply");
  const minimizeBtn = document.getElementById("btn-minimize");
  const trayBtn = document.getElementById("btn-tray");
  const closeBtn = document.getElementById("btn-close");

  let currentState = "STANDBY";
  let currentUiTheme = "default";
  let targetAudioLevel = 0;
  let smoothAudioLevel = 0;
  const renderedMessageIds = new Set();

  // Smoothly interpolated visual parameters for fluid ring transitions.
  const anim = {
    r: 111,
    g: 227,
    b: 255,
    speed: 0.45,
    angleOuter: 0,
    angleMid: 0,
    angleInner: 0,
    lastFrame: performance.now(),
  };

  let latestOllamaCfg = {};

  function refreshConnectionPills() {
    const mode = String(latestOllamaCfg.mode || "local_first").toLowerCase();
    const avail = Boolean(latestOllamaCfg.available);
    let label = "\u25cf Ready";
    if (currentState === "LISTENING") {
      label = "\u25cf Listening";
    } else if (currentState === "THINKING") {
      label = "\u25cf Computing";
    } else if (currentState === "SPEAKING") {
      label = "\u25cf Speaking";
    } else if (mode === "always" || (mode === "local_first" && avail)) {
      label = avail ? "\u25cf Local model \u00b7 ready" : "\u25cf Local model \u00b7 offline";
    } else if (mode === "off") {
      label = "\u25cf Cloud AI \u00b7 online";
    } else {
      label = avail ? "\u25cf Hybrid AI \u00b7 ready" : "\u25cf Cloud fallback";
    }
    if (navConnectionPill) navConnectionPill.textContent = label;
    if (compactStatusPill) compactStatusPill.textContent = currentState === "STANDBY" ? (avail ? "\u25cf Online" : "\u25cf Offline") : label;
  }

  function setupCanvasDPI() {
    const dpr = Math.max(window.devicePixelRatio || 1, 2);
    const isMini = document.body.classList.contains("mini-mode");
    const isHolo = currentUiTheme === "jarvis" || currentUiTheme === "ultron";
    const size = isMini ? (isHolo ? 184 : 180) : (isHolo ? 224 : 172);
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    const scale = size / 256;
    ctx.setTransform(dpr * scale, 0, 0, dpr * scale, 0, 0);
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function rgba(r, g, b, alpha) {
    return `rgba(${Math.round(r)}, ${Math.round(g)}, ${Math.round(b)}, ${alpha})`;
  }

  // Precomputed 3D Fibonacci constellation sphere + neighbor web + spark seeds (zero GC per frame)
  const ORB_NODES = [];
  const ORB_EDGES = [];
  const SPARK_SEEDS = [];
  (() => {
    const n = 76;
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < n; i++) {
      const y = 1 - (i / (n - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      ORB_NODES.push({ x: Math.cos(theta) * r, y, z: Math.sin(theta) * r });
    }
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = ORB_NODES[i].x - ORB_NODES[j].x;
        const dy = ORB_NODES[i].y - ORB_NODES[j].y;
        const dz = ORB_NODES[i].z - ORB_NODES[j].z;
        const distSq = dx * dx + dy * dy + dz * dz;
        if (distSq < 0.34) {
          ORB_EDGES.push([i, j, ((i * 7 + j * 13) % 10) / 10]);
        }
      }
    }
    for (let k = 0; k < 42; k++) {
      const ph = ((k * 137.5) % 360) * (Math.PI / 180);
      const rad = 0.56 + ((k * 29) % 44) / 100;
      const spd = 0.35 + ((k * 17) % 50) / 45;
      const sz = 0.9 + ((k * 11) % 16) / 10;
      SPARK_SEEDS.push({ ph, rad, spd, sz, dir: k % 2 === 0 ? 1 : -1 });
    }
  })();

  function projectSphere(node, ry, rx, radius, cx, cy) {
    const cyR = Math.cos(ry);
    const syR = Math.sin(ry);
    const cxR = Math.cos(rx);
    const sxR = Math.sin(rx);
    const x1 = node.x * cyR - node.z * syR;
    const z1 = node.x * syR + node.z * cyR;
    const y2 = node.y * cxR - z1 * sxR;
    const z2 = node.y * sxR + z1 * cxR;
    const persp = 1 / (1 - z2 * 0.24);
    return {
      sx: cx + x1 * radius * persp,
      sy: cy + y2 * radius * persp,
      depth: (z2 + 1) * 0.5,
    };
  }

  function drawTiltedGyroRing(cx, cy, rx, ry, tiltRad, spinAngle, cRgb, tracerRgb, width, tracerCount) {
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(tiltRad);
    ctx.strokeStyle = rgba(cRgb[0], cRgb[1], cRgb[2], 0.42);
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
    ctx.stroke();

    // Bright partial swept arc
    ctx.strokeStyle = rgba(tracerRgb[0], tracerRgb[1], tracerRgb[2], 0.88);
    ctx.lineWidth = width + 0.7;
    ctx.beginPath();
    ctx.ellipse(0, 0, rx, ry, 0, spinAngle, spinAngle + 1.1);
    ctx.stroke();

    // Orbital tracer satellites
    for (let i = 0; i < tracerCount; i++) {
      const a = spinAngle + (i * Math.PI * 2) / tracerCount;
      const px = Math.cos(a) * rx;
      const py = Math.sin(a) * ry;
      ctx.fillStyle = rgba(255, 255, 255, 0.95);
      ctx.beginPath();
      ctx.arc(px, py, 2.2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  function drawSonarPlatform(cx, baseY, colorRgb, pulse) {
    const scales = [
      { rx: 34, ry: 4.5, a: 0.72 },
      { rx: 66, ry: 8.5, a: 0.44 },
      { rx: 98, ry: 12.5, a: 0.22 + pulse * 0.10 },
    ];
    for (let i = 0; i < scales.length; i++) {
      const s = scales[i];
      ctx.save();
      ctx.strokeStyle = rgba(colorRgb[0], colorRgb[1], colorRgb[2], s.a);
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.ellipse(cx, baseY + i * 4.5, s.rx, s.ry, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
  }

  function drawJarvisOrb(cx, cy, tSec, pulse, waveBoost, profile) {
    const holo = currentState === "THINKING" ? [255, 165, 65] : [53, 184, 255];
    const bright = currentState === "THINKING" ? [255, 232, 188] : [205, 244, 255];
    const goldRim = [255, 206, 112];
    const oy = cy - 8;

    ctx.save();
    ctx.globalCompositeOperation = "lighter";

    // Ambient spherical bloom
    const haloR = 114 + pulse * 5 + waveBoost * 10;
    const halo = ctx.createRadialGradient(cx, oy, 6, cx, oy, haloR);
    halo.addColorStop(0, rgba(bright[0], bright[1], bright[2], 0.34 + waveBoost * 0.24));
    halo.addColorStop(0.45, rgba(holo[0], holo[1], holo[2], 0.14 + waveBoost * 0.10));
    halo.addColorStop(1, rgba(holo[0], holo[1], holo[2], 0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, oy, haloR, 0, Math.PI * 2);
    ctx.fill();

    // Rotating volumetric holographic scan beam (from Age of Ultron reference 1)
    ctx.save();
    ctx.translate(cx, oy);
    ctx.rotate(tSec * 0.42 * Math.max(0.7, anim.speed * 0.7));
    const cone = ctx.createRadialGradient(0, 0, 4, 0, 0, 96);
    cone.addColorStop(0, rgba(255, 236, 180, 0.42 + waveBoost * 0.25));
    cone.addColorStop(0.45, rgba(bright[0], bright[1], bright[2], 0.18));
    cone.addColorStop(1, rgba(holo[0], holo[1], holo[2], 0));
    ctx.fillStyle = cone;
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.arc(0, 0, 96, 0.65, 1.12);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    // 3D Fibonacci Neural Constellation Sphere
    const rotY = tSec * 0.42 * Math.max(0.6, anim.speed * 0.6);
    const rotX = 0.28 + Math.sin(tSec * 0.35) * 0.18;
    const sphereR = 54 + waveBoost * 5;
    const proj = ORB_NODES.map((nd) => projectSphere(nd, rotY, rotX, sphereR, cx, oy));
    ctx.lineWidth = 0.8;
    for (let e = 0; e < ORB_EDGES.length; e++) {
      const [i, j, phase] = ORB_EDGES[e];
      const p1 = proj[i];
      const p2 = proj[j];
      const depthA = Math.min(p1.depth, p2.depth);
      if (depthA < 0.18) continue;
      const shimmer = 0.65 + 0.35 * Math.sin(tSec * 2.4 + phase * 6.28);
      ctx.strokeStyle = rgba(holo[0], holo[1], holo[2], (0.14 + depthA * 0.42) * shimmer);
      ctx.beginPath();
      ctx.moveTo(p1.sx, p1.sy);
      ctx.lineTo(p2.sx, p2.sy);
      ctx.stroke();
    }
    for (let i = 0; i < proj.length; i++) {
      const p = proj[i];
      if (p.depth < 0.22) continue;
      const isStar = i % 5 === 0;
      ctx.fillStyle = rgba(isStar ? 255 : bright[0], isStar ? 255 : bright[1], 255, 0.28 + p.depth * 0.68);
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, isStar ? 1.7 : 1.0, 0, Math.PI * 2);
      ctx.fill();
    }

    // 72 Precision equatorial gauge ticks (r = 65..74)
    ctx.save();
    ctx.translate(cx, oy);
    ctx.rotate(-anim.angleOuter * 0.35);
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2;
      const major = i % 6 === 0;
      const rIn = 64;
      const rOut = major ? 74 + waveBoost * 8 : 69 + waveBoost * 4;
      ctx.strokeStyle = rgba(bright[0], bright[1], bright[2], major ? 0.85 : 0.42);
      ctx.lineWidth = major ? 1.8 : 0.9;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * rIn, Math.sin(a) * rIn);
      ctx.lineTo(Math.cos(a) * rOut, Math.sin(a) * rOut);
      ctx.stroke();
    }
    ctx.restore();

    // Inner bright holo dashed collar (r = 79) + Warm Gold gimbal brackets (r = 90)
    ctx.save();
    ctx.translate(cx, oy);
    ctx.rotate(anim.angleMid * 0.8);
    ctx.strokeStyle = rgba(bright[0], bright[1], bright[2], 0.88);
    ctx.lineWidth = 3.2;
    ctx.setLineDash([28, 12, 6, 12]);
    ctx.beginPath();
    ctx.arc(0, 0, 79, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();

    // Contrasting warm gold outer stabilizer brackets (from Reference 1 left orb)
    ctx.save();
    ctx.translate(cx, oy);
    ctx.rotate(anim.angleOuter * 0.45);
    ctx.strokeStyle = rgba(goldRim[0], goldRim[1], goldRim[2], 0.78);
    ctx.lineWidth = 2.6;
    for (const angOff of [0, Math.PI]) {
      ctx.beginPath();
      ctx.arc(0, 0, 90, angOff - 0.52, angOff + 0.52);
      ctx.stroke();
    }
    ctx.strokeStyle = rgba(holo[0], holo[1], holo[2], 0.58);
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.arc(0, 0, 95, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    // Twin Tilted 3D Gyroscope Orbits
    drawTiltedGyroRing(cx, oy, 108, 28, -0.34, tSec * 1.15, holo, bright, 1.2, 2);
    drawTiltedGyroRing(cx, oy, 102, 26, 0.42, -tSec * 0.92, bright, goldRim, 1.0, 2);

    // Outward orbiting micro-sparks
    for (let k = 0; k < 24; k++) {
      const sd = SPARK_SEEDS[k];
      const a = sd.ph + tSec * sd.spd * sd.dir;
      const rr = (60 + sd.rad * 50) * (1 + waveBoost * 0.08);
      ctx.fillStyle = rgba(k % 4 === 0 ? 255 : holo[0], 240, 255, 0.55);
      ctx.beginPath();
      ctx.arc(cx + Math.cos(a) * rr, oy + Math.sin(a) * rr, sd.sz * 0.75, 0, Math.PI * 2);
      ctx.fill();
    }

    // Super-bright lens flare core
    const coreRadius = 22 + pulse * profile.pulseDepth * 6 + waveBoost * 7;
    const coreGrad = ctx.createRadialGradient(cx, oy, 1, cx, oy, coreRadius * 1.45);
    coreGrad.addColorStop(0, "rgba(255, 255, 255, 1)");
    coreGrad.addColorStop(0.28, rgba(bright[0], bright[1], bright[2], 0.88));
    coreGrad.addColorStop(0.65, rgba(holo[0], holo[1], holo[2], 0.28));
    coreGrad.addColorStop(1, rgba(holo[0], holo[1], holo[2], 0));
    ctx.fillStyle = coreGrad;
    ctx.beginPath();
    ctx.arc(cx, oy, coreRadius * 1.45, 0, Math.PI * 2);
    ctx.fill();

    ctx.restore();
    drawSonarPlatform(cx, 224, holo, pulse);
  }

  function drawUltronOrb(cx, cy, tSec, pulse, waveBoost, profile) {
    const ember = [255, 118, 28];
    const gold = [255, 214, 138];
    const oy = cy - 8;

    ctx.save();
    ctx.globalCompositeOperation = "lighter";

    // Ambient turbulent plasma nebula glow
    const haloR = 116 + pulse * 6 + waveBoost * 12;
    const halo = ctx.createRadialGradient(cx, oy, 4, cx, oy, haloR);
    halo.addColorStop(0, rgba(gold[0], gold[1], gold[2], 0.34 + waveBoost * 0.24));
    halo.addColorStop(0.45, rgba(ember[0], ember[1], ember[2], 0.16 + waveBoost * 0.12));
    halo.addColorStop(1, rgba(ember[0], ember[1], ember[2], 0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, oy, haloR, 0, Math.PI * 2);
    ctx.fill();

    // 3D Chaotic Neural Web & Synaptic Branches (References 2 & 3)
    const rotY = -tSec * 0.56 * Math.max(0.65, anim.speed * 0.65);
    const rotX = -0.22 + Math.cos(tSec * 0.48) * 0.24;
    const webR = 72 + waveBoost * 7;
    const proj = ORB_NODES.map((nd) => projectSphere(nd, rotY, rotX, webR, cx, oy));

    ctx.lineWidth = 0.85;
    for (let e = 0; e < ORB_EDGES.length; e++) {
      const [i, j, phase] = ORB_EDGES[e];
      const p1 = proj[i];
      const p2 = proj[j];
      const depthA = Math.min(p1.depth, p2.depth);
      if (depthA < 0.15) continue;
      const flicker = 0.55 + 0.45 * Math.sin(tSec * 5.2 + phase * 18.0);
      ctx.strokeStyle = rgba(e % 3 === 0 ? gold[0] : ember[0], e % 3 === 0 ? gold[1] : ember[1], e % 3 === 0 ? gold[2] : ember[2], (0.18 + depthA * 0.44) * flicker);
      ctx.beginPath();
      ctx.moveTo(p1.sx, p1.sy);
      // Slight organic lightning kink midpoint (neural storm aesthetic)
      const mx = (p1.sx + p2.sx) * 0.5 + Math.sin(tSec * 7 + phase * 9) * 3.5;
      const my = (p1.sy + p2.sy) * 0.5 + Math.cos(tSec * 6 + phase * 11) * 3.5;
      ctx.lineTo(mx, my);
      ctx.lineTo(p2.sx, p2.sy);
      ctx.stroke();
    }

    // Structural Tension Laser Struts & Radial Plasma Filaments (Reference 4!)
    ctx.save();
    ctx.translate(cx, oy);
    ctx.rotate(tSec * 0.16);
    for (let s = 0; s < 8; s++) {
      const a = (s / 8) * Math.PI * 2 + Math.sin(s * 1.9) * 0.18;
      const len = 84 + (s % 2) * 16 + waveBoost * 8;
      ctx.strokeStyle = rgba(gold[0], gold[1], gold[2], 0.46 + waveBoost * 0.34);
      ctx.lineWidth = s % 2 === 0 ? 1.5 : 0.85;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * 16, Math.sin(a) * 16);
      ctx.lineTo(Math.cos(a) * len, Math.sin(a) * len);
      ctx.stroke();
    }
    ctx.restore();

    // Jagged multi-ring counter-rotating Ember Armor & Storm Corona
    const armorRings = [
      { r: 34, w: 2.2, dash: [18, 12, 6, 10], dir: 1.4, c: gold, a: 0.72 },
      { r: 48, w: 3.4, dash: [28, 22, 10, 18], dir: -1.1, c: ember, a: 0.68 },
      { r: 66, w: 2.0, dash: [42, 24], dir: 0.85, c: gold, a: 0.62 },
      { r: 82, w: 4.2, dash: [44, 30, 12, 20], dir: -0.75, c: ember, a: 0.58 },
      { r: 94, w: 1.6, dash: [64, 36], dir: 0.55, c: gold, a: 0.54 },
    ];
    for (const rg of armorRings) {
      ctx.save();
      ctx.translate(cx, oy);
      ctx.rotate(tSec * rg.dir * Math.max(0.6, anim.speed * 0.6));
      ctx.strokeStyle = rgba(rg.c[0], rg.c[1], rg.c[2], rg.a);
      ctx.lineWidth = rg.w;
      ctx.setLineDash(rg.dash);
      ctx.beginPath();
      ctx.arc(0, 0, rg.r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.restore();
    }

    // Dual Tilted 3D Gyros with Molten Tracer Beads (Reference 1 right!)
    drawTiltedGyroRing(cx, oy, 110, 30, -0.44, tSec * 1.4, ember, gold, 1.4, 3);
    drawTiltedGyroRing(cx, oy, 102, 25, 0.52, -tSec * 1.1, gold, [255, 245, 220], 1.1, 2);

    // Swirling Molten Sparks / Micro-Shards
    for (let k = 0; k < SPARK_SEEDS.length; k++) {
      const sd = SPARK_SEEDS[k];
      const a = sd.ph + tSec * sd.spd * sd.dir;
      const rr = (44 + sd.rad * 64) * (1 + waveBoost * 0.12);
      const sx = cx + Math.cos(a) * rr;
      const sy = oy + Math.sin(a) * rr;
      ctx.fillStyle = rgba(k % 3 === 0 ? 255 : gold[0], k % 3 === 0 ? 245 : gold[1], 190, 0.68);
      ctx.beginPath();
      ctx.arc(sx, sy, sd.sz * 0.85, 0, Math.PI * 2);
      ctx.fill();
    }

    // Hollowed Molten Ultron Eye-Nucleus (Reference 4!)
    const eyeR = 15 + pulse * 3 + waveBoost * 5;
    const coreGlow = ctx.createRadialGradient(cx, oy, 2, cx, oy, eyeR * 2.1);
    coreGlow.addColorStop(0, "rgba(255, 250, 232, 0.92)");
    coreGlow.addColorStop(0.38, rgba(gold[0], gold[1], gold[2], 0.72));
    coreGlow.addColorStop(0.72, rgba(ember[0], ember[1], ember[2], 0.25));
    coreGlow.addColorStop(1, rgba(ember[0], ember[1], ember[2], 0));
    ctx.fillStyle = coreGlow;
    ctx.beginPath();
    ctx.arc(cx, oy, eyeR * 2.1, 0, Math.PI * 2);
    ctx.fill();

    // Crisply sculpted double eye rings around glowing iris pupil
    ctx.strokeStyle = rgba(255, 245, 210, 0.95);
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.arc(cx, oy, eyeR, 0, Math.PI * 2);
    ctx.stroke();

    ctx.strokeStyle = rgba(ember[0], ember[1], ember[2], 0.88);
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.arc(cx, oy, eyeR * 0.58, 0, Math.PI * 2);
    ctx.stroke();

    ctx.restore();
    drawSonarPlatform(cx, 224, ember, pulse);
  }

  let reactorRafId = 0;
  let pendingUpdateRafId = 0;
  const pendingMessageUpdates = new Map();

  function drawReactor(now) {
    if (document.hidden) {
      reactorRafId = 0;
      return;
    }
    const dt = Math.min(0.05, (now - anim.lastFrame) / 1000);
    anim.lastFrame = now;

    const profile = STATE_PROFILES[currentState] || STATE_PROFILES.STANDBY;
    const blend = Math.min(1, dt * 6.5);

    anim.r = lerp(anim.r, profile.rgb[0], blend);
    anim.g = lerp(anim.g, profile.rgb[1], blend);
    anim.b = lerp(anim.b, profile.rgb[2], blend);
    anim.speed = lerp(anim.speed, profile.speed, blend);
    smoothAudioLevel = lerp(smoothAudioLevel, targetAudioLevel, Math.min(1, dt * 14));

    anim.angleOuter += dt * 0.45 * anim.speed;
    anim.angleMid -= dt * 0.72 * anim.speed;
    anim.angleInner += dt * 1.15 * anim.speed;

    const w = 256;
    const h = 256;
    const cx = w / 2;
    const cy = h / 2;
    const tSec = now / 1000;
    const pulse = 0.5 + 0.5 * Math.sin(tSec * profile.pulseSpeed);
    const waveBoost =
      currentState === "SPEAKING" || currentState === "LISTENING" ? smoothAudioLevel : 0;

    ctx.clearRect(0, 0, w, h);

    if (currentUiTheme === "jarvis") {
      drawJarvisOrb(cx, cy, tSec, pulse, waveBoost, profile);
      reactorRafId = requestAnimationFrame(drawReactor);
      return;
    }
    if (currentUiTheme === "ultron") {
      drawUltronOrb(cx, cy, tSec, pulse, waveBoost, profile);
      reactorRafId = requestAnimationFrame(drawReactor);
      return;
    }

    // Default Glass Core Ambient radial halo
    const haloRadius = 114 + pulse * 6 + waveBoost * 12;
    const halo = ctx.createRadialGradient(cx, cy, 18, cx, cy, haloRadius);
    halo.addColorStop(0, rgba(anim.r, anim.g, anim.b, 0.24 + waveBoost * 0.22));
    halo.addColorStop(0.55, rgba(anim.r, anim.g, anim.b, 0.08));
    halo.addColorStop(1, rgba(anim.r, anim.g, anim.b, 0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, haloRadius, 0, Math.PI * 2);
    ctx.fill();

    // Audio-reactive waveform ring (prominent during SPEAKING, subtle in other states)
    const numBars = 64;
    const baseWaveR = 108;
    ctx.save();
    for (let i = 0; i < numBars; i++) {
      const theta = (i / numBars) * Math.PI * 2 + anim.angleOuter * 0.35;
      const harmonic =
        Math.abs(Math.sin(theta * 5 + tSec * 7.5)) * 0.6 +
        Math.abs(Math.cos(theta * 9 - tSec * 11.0)) * 0.4;
      const barLen =
        currentState === "SPEAKING"
          ? 3 + waveBoost * 18 * harmonic
          : currentState === "LISTENING"
          ? 3 + (0.28 * pulse + waveBoost * 1.15) * 16 * harmonic
          : 2.5;

      const x1 = cx + Math.cos(theta) * baseWaveR;
      const y1 = cy + Math.sin(theta) * baseWaveR;
      const x2 = cx + Math.cos(theta) * (baseWaveR + barLen);
      const y2 = cy + Math.sin(theta) * (baseWaveR + barLen);

      ctx.strokeStyle = rgba(anim.r, anim.g, anim.b, 0.4 + waveBoost * 0.55);
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    }
    ctx.restore();

    // Ring 1: Outer segmented telemetry arc
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(anim.angleOuter);
    ctx.shadowBlur = 12;
    ctx.shadowColor = rgba(anim.r, anim.g, anim.b, 0.75);
    ctx.lineWidth = 3;
    ctx.strokeStyle = rgba(anim.r, anim.g, anim.b, 0.72);
    const outerSegs = [
      [0.12, 1.35],
      [1.65, 2.95],
      [3.25, 4.55],
      [4.85, 6.05],
    ];
    for (const [start, end] of outerSegs) {
      ctx.beginPath();
      ctx.arc(0, 0, 96, start, end);
      ctx.stroke();
    }
    ctx.restore();

    // Ring 2: Counter-rotating technical dashed ring + 2 orbital satellites
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(anim.angleMid);
    ctx.lineWidth = 4.2;
    ctx.setLineDash([12, 8, 4, 8]);
    ctx.strokeStyle = rgba(anim.r, anim.g, anim.b, 0.58 + pulse * 0.25);
    ctx.beginPath();
    ctx.arc(0, 0, 81, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(81, 0, 3.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = rgba(anim.r, anim.g, anim.b, 0.95);
    ctx.beginPath();
    ctx.arc(-81, 0, 2.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Ring 3: Inner arc-reactor turbine coils
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(anim.angleInner);
    ctx.shadowBlur = 14;
    ctx.shadowColor = rgba(anim.r, anim.g, anim.b, 0.9);
    for (let i = 0; i < 10; i++) {
      const a = (i / 10) * Math.PI * 2;
      ctx.strokeStyle = rgba(anim.r, anim.g, anim.b, 0.85);
      ctx.lineWidth = 3.2;
      ctx.beginPath();
      ctx.arc(0, 0, 64, a, a + 0.34);
      ctx.stroke();
    }
    ctx.restore();

    // Ring 4: Luminous glowing additive core
    const coreRadius = 42 + pulse * profile.pulseDepth * 7 + waveBoost * 5;
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    ctx.shadowBlur = 22 + waveBoost * 16;
    ctx.shadowColor = rgba(anim.r, anim.g, anim.b, 0.95);
    ctx.lineWidth = 2.4;
    ctx.strokeStyle = rgba(anim.r, anim.g, anim.b, 0.95);
    const coreGrad = ctx.createRadialGradient(cx, cy, 4, cx, cy, coreRadius);
    if (currentState === "THINKING") {
      coreGrad.addColorStop(0, "rgba(255, 245, 220, 0.95)");
      coreGrad.addColorStop(0.45, "rgba(255, 195, 77, 0.60)");
      coreGrad.addColorStop(1, "rgba(255, 174, 0, 0.08)");
    } else {
      coreGrad.addColorStop(0, "rgba(255, 255, 255, 0.96)");
      coreGrad.addColorStop(0.42, "rgba(185, 243, 255, 0.68)");
      coreGrad.addColorStop(1, "rgba(111, 227, 255, 0.08)");
    }
    ctx.fillStyle = coreGrad;
    ctx.beginPath();
    ctx.arc(cx, cy, coreRadius, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.restore();

    reactorRafId = requestAnimationFrame(drawReactor);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !reactorRafId) {
      anim.lastFrame = performance.now();
      reactorRafId = requestAnimationFrame(drawReactor);
    }
  });

  function setState(state) {
    const normalized = String(state || "STANDBY").toUpperCase();
    if (!STATE_PROFILES[normalized]) return;
    currentState = normalized;
    const profile = STATE_PROFILES[normalized];

    statusBadge.className = `status-badge ${profile.badgeClass}`;
    statusLabel.textContent = normalized;
    statusSubtext.textContent = profile.subtext;
    coreReadout.textContent = profile.coreText;
    if (heroStateTitle) {
      heroStateTitle.textContent = profile.heroTitle || normalized;
    }
    refreshConnectionPills();
    if (normalized !== "SPEAKING") {
      targetAudioLevel = 0;
    }
  }

  function copyTextWithFeedback(textToCopy, btnEl) {
    const clean = String(textToCopy || "");
    if (!clean) return;
    const origLabel = btnEl ? btnEl.textContent : "";
    const finishFeedback = () => {
      if (!btnEl) return;
      btnEl.textContent = "COPIED";
      setTimeout(() => {
        btnEl.textContent = origLabel || "COPY";
      }, 1200);
    };
    const fallbackExecCopy = () => {
      try {
        const ta = document.createElement("textarea");
        ta.value = clean;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        finishFeedback();
      } catch (_err) {
        // Ignore clipboard denial in restricted frames.
      }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(clean).then(finishFeedback).catch(fallbackExecCopy);
    } else {
      fallbackExecCopy();
    }
  }

  function appendInlineRichText(parentEl, text) {
    const str = String(text || "");
    const tokenRe = /(`[^`\n]+`|\*\*[^*\n]+?\*\*|https?:\/\/[^\s<>()]+)/g;
    let lastIdx = 0;
    let match;
    while ((match = tokenRe.exec(str)) !== null) {
      if (match.index > lastIdx) {
        parentEl.appendChild(document.createTextNode(str.slice(lastIdx, match.index)));
      }
      const tok = match[0];
      if (tok.startsWith("`") && tok.endsWith("`") && tok.length >= 2) {
        const codeEl = document.createElement("code");
        codeEl.className = "md-inline-code";
        codeEl.textContent = tok.slice(1, -1);
        parentEl.appendChild(codeEl);
      } else if (tok.startsWith("**") && tok.endsWith("**") && tok.length >= 4) {
        const strongEl = document.createElement("strong");
        strongEl.textContent = tok.slice(2, -2);
        parentEl.appendChild(strongEl);
      } else if (tok.startsWith("http://") || tok.startsWith("https://")) {
        const cleanUrl = tok.replace(/[.,;:!?)]+$/, "");
        const trailing = tok.slice(cleanUrl.length);
        const linkEl = document.createElement("a");
        linkEl.className = "md-link";
        linkEl.href = "#";
        linkEl.textContent = cleanUrl;
        linkEl.addEventListener("click", (ev) => {
          ev.preventDefault();
          if (window.pywebview && window.pywebview.api && window.pywebview.api.open_external_url) {
            window.pywebview.api.open_external_url(cleanUrl);
          }
        });
        parentEl.appendChild(linkEl);
        if (trailing) {
          parentEl.appendChild(document.createTextNode(trailing));
        }
      } else {
        parentEl.appendChild(document.createTextNode(tok));
      }
      lastIdx = tokenRe.lastIndex;
    }
    if (lastIdx < str.length) {
      parentEl.appendChild(document.createTextNode(str.slice(lastIdx)));
    }
  }

  function renderProseSegment(container, segmentText) {
    const lines = String(segmentText || "").split("\n");
    let paraBuf = [];
    const flushPara = () => {
      if (paraBuf.length === 0) return;
      const p = document.createElement("div");
      p.className = "md-paragraph";
      appendInlineRichText(p, paraBuf.join("\n"));
      container.appendChild(p);
      paraBuf = [];
    };

    for (const line of lines) {
      const headingM = line.match(/^(#{1,3})\s+(.+)$/);
      const bulletM = line.match(/^\s*[-*]\s+(.+)$/);
      const numM = line.match(/^\s*(\d+\.)\s+(.+)$/);
      if (headingM) {
        flushPara();
        const h = document.createElement("div");
        h.className = "md-heading";
        appendInlineRichText(h, headingM[2]);
        container.appendChild(h);
      } else if (bulletM || numM) {
        flushPara();
        const row = document.createElement("div");
        row.className = "md-list-item";
        const marker = document.createElement("span");
        marker.className = "md-list-bullet";
        marker.textContent = bulletM ? "•" : numM[1];
        const content = document.createElement("span");
        appendInlineRichText(content, bulletM ? bulletM[1] : numM[2]);
        row.appendChild(marker);
        row.appendChild(content);
        container.appendChild(row);
      } else {
        paraBuf.push(line);
      }
    }
    flushPara();
  }

  function renderRichMessageBody(bodyEl, rawText) {
    if (!bodyEl) return;
    bodyEl.innerHTML = "";
    const text = String(rawText || "");
    const fenceRe = /```([a-zA-Z0-9_+\-#.]*)\n([\s\S]*?)```/g;
    let lastIdx = 0;
    let match;
    while ((match = fenceRe.exec(text)) !== null) {
      const before = text.slice(lastIdx, match.index).replace(/^\n+|\n+$/g, "");
      if (before) renderProseSegment(bodyEl, before);

      const lang = (match[1] || "CODE").toUpperCase();
      const codeStr = match[2].replace(/\n$/, "");
      const card = document.createElement("div");
      card.className = "code-block-card";
      const hdr = document.createElement("div");
      hdr.className = "code-block-header";
      const langSpan = document.createElement("span");
      langSpan.textContent = lang;
      const copyBtn = document.createElement("button");
      copyBtn.className = "code-copy-btn";
      copyBtn.type = "button";
      copyBtn.textContent = "COPY";
      copyBtn.addEventListener("click", () => copyTextWithFeedback(codeStr, copyBtn));
      hdr.appendChild(langSpan);
      hdr.appendChild(copyBtn);

      const pre = document.createElement("pre");
      pre.className = "code-block-pre";
      const codeEl = document.createElement("code");
      codeEl.textContent = codeStr;
      pre.appendChild(codeEl);

      card.appendChild(hdr);
      card.appendChild(pre);
      bodyEl.appendChild(card);
      lastIdx = fenceRe.lastIndex;
    }

    const tail = text.slice(lastIdx);
    const openFenceIdx = tail.indexOf("```");
    if (openFenceIdx >= 0) {
      const proseBefore = tail.slice(0, openFenceIdx).replace(/^\n+|\n+$/g, "");
      if (proseBefore) renderProseSegment(bodyEl, proseBefore);
      const afterFence = tail.slice(openFenceIdx + 3);
      const nlIdx = afterFence.indexOf("\n");
      const lang = nlIdx >= 0 ? (afterFence.slice(0, nlIdx).trim() || "CODE").toUpperCase() : "CODE";
      const partialCode = nlIdx >= 0 ? afterFence.slice(nlIdx + 1) : afterFence;
      const card = document.createElement("div");
      card.className = "code-block-card";
      const hdr = document.createElement("div");
      hdr.className = "code-block-header";
      const langSpan = document.createElement("span");
      langSpan.textContent = lang;
      hdr.appendChild(langSpan);
      const pre = document.createElement("pre");
      pre.className = "code-block-pre";
      const codeEl = document.createElement("code");
      codeEl.textContent = partialCode;
      pre.appendChild(codeEl);
      card.appendChild(hdr);
      card.appendChild(pre);
      bodyEl.appendChild(card);
    } else if (tail.trim()) {
      renderProseSegment(bodyEl, tail.replace(/^\n+|\n+$/g, ""));
    } else if (bodyEl.childNodes.length === 0) {
      bodyEl.textContent = text;
    }
  }

  function updateMiniStripText(sender, rawText) {
    if (!miniLastReplyEl) return;
    const flat = String(rawText || "").replace(/```[\s\S]*?```/g, " [code] ").replace(/\s+/g, " ").trim();
    if (!flat) return;
    const prefix = sender === "JARVIS" ? "J.A.R.V.I.S.: " : sender === "USER" ? "You: " : "";
    miniLastReplyEl.textContent = `${prefix}${flat}`;
  }

  function attachFeedbackButtons(entry, rightMeta, traceId) {
    if (!traceId || !rightMeta || entry.querySelector(".msg-feedback-group")) return;
    entry.dataset.traceId = String(traceId);
    const grp = document.createElement("span");
    grp.className = "msg-feedback-group";

    const upBtn = document.createElement("button");
    upBtn.className = "msg-feedback-btn";
    upBtn.type = "button";
    upBtn.title = "Helpful response";
    upBtn.textContent = "▲";

    const downBtn = document.createElement("button");
    downBtn.className = "msg-feedback-btn";
    downBtn.type = "button";
    downBtn.title = "Needs improvement";
    downBtn.textContent = "▼";

    const sendRating = async (rating, activeBtn, otherBtn, activeCls) => {
      if (!window.pywebview || !window.pywebview.api || !entry.dataset.traceId) return;
      await window.pywebview.api.submit_feedback(entry.dataset.traceId, rating);
      activeBtn.classList.add(activeCls);
      otherBtn.classList.remove("voted-up", "voted-down");
    };

    upBtn.addEventListener("click", () => sendRating(1, upBtn, downBtn, "voted-up"));
    downBtn.addEventListener("click", () => sendRating(-1, downBtn, upBtn, "voted-down"));
    grp.appendChild(upBtn);
    grp.appendChild(downBtn);
    rightMeta.insertBefore(grp, rightMeta.firstChild);
  }

  function addMessage(sender, text, timestamp, id, emotion, msgDate, traceId) {
    if (id !== undefined && id !== null) {
      if (renderedMessageIds.has(id)) return;
      renderedMessageIds.add(id);
    }

    const normalizedSender = String(sender || "SYSTEM").toUpperCase();
    const moodSuffix = emotion ? ` • ${String(emotion).toUpperCase()}` : "";
    const senderLabel =
      normalizedSender === "USER"
        ? "YOU"
        : normalizedSender === "JARVIS"
        ? `J.A.R.V.I.S.${moodSuffix}`
        : "SYSTEM";

    const entry = document.createElement("div");
    entry.className = `log-entry sender-${normalizedSender.toLowerCase()}`;
    entry.dataset.rawText = String(text || "");
    if (id !== undefined && id !== null) {
      entry.dataset.msgId = String(id);
    }

    const meta = document.createElement("div");
    meta.className = "log-meta";

    const nameSpan = document.createElement("span");
    nameSpan.textContent = senderLabel;

    const rightMeta = document.createElement("span");
    rightMeta.className = "log-meta-right";

    if (normalizedSender === "JARVIS" && traceId) {
      attachFeedbackButtons(entry, rightMeta, traceId);
    }

    if (normalizedSender === "JARVIS" || normalizedSender === "USER") {
      const copyBtn = document.createElement("button");
      copyBtn.className = "msg-copy-btn";
      copyBtn.type = "button";
      copyBtn.title = "Copy message";
      copyBtn.textContent = "COPY";
      copyBtn.addEventListener("click", () => copyTextWithFeedback(entry.dataset.rawText || "", copyBtn));
      rightMeta.appendChild(copyBtn);
    }

    const todayIso = new Date().toISOString().slice(0, 10);
    const timeText = timestamp || new Date().toTimeString().slice(0, 8);
    const datePrefix = msgDate && msgDate !== todayIso ? `${msgDate} ` : "";

    const timeSpan = document.createElement("span");
    timeSpan.className = "log-time";
    timeSpan.textContent = `${datePrefix}${timeText}`;
    rightMeta.appendChild(timeSpan);

    const body = document.createElement("div");
    body.className = "log-body";
    renderRichMessageBody(body, text);

    meta.appendChild(nameSpan);
    meta.appendChild(rightMeta);
    entry.appendChild(meta);
    entry.appendChild(body);
    transcriptLog.appendChild(entry);
    transcriptLog.scrollTop = transcriptLog.scrollHeight;
    if (normalizedSender === "JARVIS" || normalizedSender === "SYSTEM") {
      updateMiniStripText(normalizedSender, text);
    }
    if (lastActionTextEl && (normalizedSender === "USER" || normalizedSender === "JARVIS")) {
      const compactTxt = String(text || "").replace(/```[\s\S]*?```/g, " [code] ").replace(/\s+/g, " ").trim();
      if (compactTxt) {
        lastActionTextEl.textContent = compactTxt.length > 26 ? `${compactTxt.slice(0, 26)}...` : compactTxt;
      }
    }
  }

  function clearMessages() {
    renderedMessageIds.clear();
    if (transcriptLog) {
      transcriptLog.innerHTML = "";
    }
  }

  function flushPendingMessageUpdates() {
    pendingUpdateRafId = 0;
    if (pendingMessageUpdates.size === 0) return;
    const batch = Array.from(pendingMessageUpdates.entries());
    pendingMessageUpdates.clear();
    const entries = transcriptLog.getElementsByClassName("log-entry");
    for (const [key, payload] of batch) {
      for (let i = entries.length - 1; i >= 0; i -= 1) {
        if (entries[i].dataset.msgId === key) {
          entries[i].dataset.rawText = payload.text;
          const body = entries[i].querySelector(".log-body");
          if (body) {
            renderRichMessageBody(body, payload.text);
          }
          if (payload.traceId && entries[i].classList.contains("sender-jarvis")) {
            const rightMeta = entries[i].querySelector(".log-meta-right");
            attachFeedbackButtons(entries[i], rightMeta, payload.traceId);
          }
          updateMiniStripText("JARVIS", payload.text);
          break;
        }
      }
    }
  }

  function updateMessage(id, text, traceId) {
    if (id === undefined || id === null) return;
    const key = String(id);
    const prev = pendingMessageUpdates.get(key);
    pendingMessageUpdates.set(key, {
      text: String(text || ""),
      traceId: traceId || (prev && prev.traceId) || "",
    });
    if (document.hidden) {
      flushPendingMessageUpdates();
      return;
    }
    if (!pendingUpdateRafId) {
      pendingUpdateRafId = requestAnimationFrame(flushPendingMessageUpdates);
    }
  }

  function updateTelemetry(data) {
    if (!data) return;
    const cpu = Number(data.cpu_percent ?? 0);
    const ramPct = Number(data.ram_percent ?? 0);
    const ramUsed = Number(data.ram_used_gb ?? 0);
    const ramTotal = Number(data.ram_total_gb ?? 0);

    cpuValue.textContent = `${cpu.toFixed(1)}%`;
    cpuBar.style.width = `${Math.min(100, Math.max(0, cpu))}%`;
    cpuBar.classList.toggle("warn", cpu >= 80);

    ramValue.textContent = `${ramUsed.toFixed(1)} / ${ramTotal.toFixed(1)} GB (${ramPct.toFixed(0)}%)`;
    ramBar.style.width = `${Math.min(100, Math.max(0, ramPct))}%`;
    ramBar.classList.toggle("warn", ramPct >= 85);
    if (pcSummaryLine) {
      pcSummaryLine.textContent = `CPU ${Math.round(cpu)}% \u00b7 RAM ${Math.round(ramPct)}%`;
    }

    if (data.battery_percent !== null && data.battery_percent !== undefined) {
      const tag = data.battery_plugged ? "CHG" : "BAT";
      powerBadge.textContent = `${tag}: ${Math.round(data.battery_percent)}%`;
    } else {
      powerBadge.textContent = "POWER: AC";
    }
  }

  function setAudioLevel(level) {
    targetAudioLevel = Math.max(0, Math.min(1, Number(level) || 0));
  }

  function setMicState(micEnabled, micAvailable) {
    micToggleBtn.classList.remove("mic-off", "mic-unavailable", "mic-muted");
    if (!micAvailable) {
      micToggleBtn.classList.add("mic-unavailable", "mic-muted");
      micLabel.textContent = "No mic";
    } else if (!micEnabled) {
      micToggleBtn.classList.add("mic-off", "mic-muted");
      micLabel.textContent = "Unmute";
    } else {
      micLabel.textContent = "Mute";
    }
    if (chipMuteMicBtn) {
      chipMuteMicBtn.classList.toggle("active", !micEnabled);
      chipMuteMicBtn.textContent = !micAvailable ? "No mic" : !micEnabled ? "Unmute mic" : "Mute mic";
    }
  }

  function updateClock() {
    clockReadout.textContent = new Date().toTimeString().slice(0, 8);
  }

  // Expose API to Python via evaluate_js
  window.jarvisHUD = {
    setState,
    addMessage,
    updateMessage,
    clearMessages,
    updateTelemetry,
    setAudioLevel,
    setMicState,
    setVoiceProfile,
    setPersona,
    setWakeWords,
    setTrainedWakeWords,
    setWakeTrainStatus,
    setKeepAwake,
    setEchoGuard,
    setMemoryEntries,
    setTimers,
    setNotesText,
    setLanSyncInfo,
    setHotkeysInfo,
    setRoutines,
    setHealthAlerts,
    setGamingMode,
    setSafeGuard,
    setPendingConfirmation,
    setOllamaStatus,
    setSttStatus,
    setAutoMemory,
    setAiStats,
    setUiTheme,
    setMiniMode,
  };

  // UI event handlers
  commandForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = commandInput.value.trim();
    if (!text) return;
    commandInput.value = "";
    if (window.pywebview && window.pywebview.api) {
      await window.pywebview.api.submit_command(text);
    }
  });

  reactorTrigger.addEventListener("click", async () => {
    if (window.pywebview && window.pywebview.api) {
      await window.pywebview.api.trigger_listen();
    }
  });

  micToggleBtn.addEventListener("click", async () => {
    if (window.pywebview && window.pywebview.api) {
      const res = await window.pywebview.api.toggle_mic();
      setMicState(res.mic_enabled, res.mic_available);
    }
  });

  micSelect.addEventListener("change", async () => {
    if (!window.pywebview || !window.pywebview.api) return;
    const raw = micSelect.value;
    const idx = raw === "" ? null : Number(raw);
    await window.pywebview.api.select_mic(idx);
  });

  if (voiceSelect) {
    voiceSelect.addEventListener("change", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.select_voice(voiceSelect.value);
    });
  }

  function populateVoiceProfiles(profiles, activeId) {
    if (!voiceSelect) return;
    if (Array.isArray(profiles) && profiles.length > 0) {
      voiceSelect.innerHTML = "";
      for (const prof of profiles) {
        const opt = document.createElement("option");
        opt.value = prof.id;
        opt.textContent = prof.label;
        if (prof.id === activeId) {
          opt.selected = true;
        }
        voiceSelect.appendChild(opt);
      }
    } else if (activeId) {
      voiceSelect.value = activeId;
    }
  }

  function setVoiceProfile(profileId) {
    if (voiceSelect && profileId) {
      voiceSelect.value = profileId;
    }
  }

  if (personaSelect) {
    personaSelect.addEventListener("change", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.select_persona(personaSelect.value);
    });
  }

  function populatePersonas(personas, activeId) {
    if (!personaSelect) return;
    if (Array.isArray(personas) && personas.length > 0) {
      personaSelect.innerHTML = "";
      for (const per of personas) {
        const opt = document.createElement("option");
        opt.value = per.id;
        opt.textContent = per.label;
        if (per.id === activeId) {
          opt.selected = true;
        }
        personaSelect.appendChild(opt);
      }
    } else if (activeId) {
      personaSelect.value = activeId;
    }
  }

  function setPersona(personaId) {
    if (personaSelect && personaId) {
      personaSelect.value = personaId;
    }
  }

  function formatStandbyHint(words) {
    const clean = Array.isArray(words) && words.length > 0 ? words : ["jarvis"];
    const shown = clean.slice(0, 3).map((w) => `"${String(w)}"`);
    return `Say ${shown.join(" or ")} or click the core to talk`;
  }

  function setWakeWords(words) {
    const list = Array.isArray(words) && words.length > 0
      ? words.map((w) => String(w).trim()).filter(Boolean)
      : ["jarvis"];
    if (wakeWordsInput) {
      wakeWordsInput.value = list.join(", ");
    }
    STATE_PROFILES.STANDBY.subtext = formatStandbyHint(list);
    if (currentState === "STANDBY") {
      statusSubtext.textContent = STATE_PROFILES.STANDBY.subtext;
    }
  }

  async function saveWakeWordsFromInput() {
    if (!wakeWordsInput || !window.pywebview || !window.pywebview.api) return;
    const res = await window.pywebview.api.set_wake_words(wakeWordsInput.value);
    if (res && Array.isArray(res.wake_words)) {
      setWakeWords(res.wake_words);
    }
    if (saveWakeWordsBtn) {
      saveWakeWordsBtn.textContent = "SAVED";
      setTimeout(() => {
        saveWakeWordsBtn.textContent = "SAVE";
      }, 1200);
    }
  }

  if (saveWakeWordsBtn) {
    saveWakeWordsBtn.addEventListener("click", saveWakeWordsFromInput);
  }
  if (wakeWordsInput) {
    wakeWordsInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        saveWakeWordsFromInput();
      }
    });
  }

  function setTrainedWakeWords(summary) {
    if (!wakeTrainStatus) return;
    const entries = summary && typeof summary === "object" ? Object.entries(summary) : [];
    if (entries.length === 0) {
      wakeTrainStatus.textContent = "Acoustic model: not trained yet";
      return;
    }
    const parts = entries.map(([k, n]) => `${k} (${n}/3+)`);
    wakeTrainStatus.textContent = `Trained offline: ${parts.join(", ")}`;
  }

  function setWakeTrainStatus(text) {
    if (wakeTrainStatus && text) {
      wakeTrainStatus.textContent = String(text);
    }
  }

  if (trainWakeBtn) {
    trainWakeBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const raw = wakeWordsInput ? wakeWordsInput.value.trim() : "";
      const parts = raw.split(/[,;\n]+/).map((s) => s.trim()).filter(Boolean);
      const target = parts.length > 0 ? parts[parts.length - 1] : "jarvis";
      setWakeTrainStatus(`Starting 3x training for '${target}'...`);
      await window.pywebview.api.train_wake_word(target);
    });
  }

  if (clearWakeTrainBtn) {
    clearWakeTrainBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.clear_wake_training("all");
      if (res && res.trained_wake_words) {
        setTrainedWakeWords(res.trained_wake_words);
      }
    });
  }

  function renderMemoryIntoContainer(targetEl, list) {
    if (!targetEl) return;
    targetEl.innerHTML = "";
    if (list.length === 0) {
      const empty = document.createElement("div");
      empty.className = "memory-empty";
      empty.textContent = "No saved contacts, shortcuts, or facts yet.";
      targetEl.appendChild(empty);
      return;
    }
    for (const item of list) {
      const row = document.createElement("div");
      row.className = "memory-item";

      const meta = document.createElement("div");
      meta.className = "memory-item-meta";

      const lbl = document.createElement("span");
      lbl.className = "memory-item-label";
      const kindTag = item.kind ? `[${String(item.kind).toUpperCase()}] ` : "";
      const autoTag = item.source === "auto" ? "[AUTO] " : "";
      lbl.textContent = `${kindTag}${autoTag}${item.label || ""}`;
      meta.appendChild(lbl);

      if (item.value) {
        const val = document.createElement("span");
        val.className = "memory-item-value";
        val.textContent = item.value;
        meta.appendChild(val);
      }

      const delBtn = document.createElement("button");
      delBtn.className = "memory-del-btn";
      delBtn.type = "button";
      delBtn.title = "Forget item";
      delBtn.textContent = "\u00d7";
      delBtn.addEventListener("click", async () => {
        if (!window.pywebview || !window.pywebview.api) return;
        const res = await window.pywebview.api.delete_memory_entry(item.id);
        if (res && Array.isArray(res.entries)) {
          setMemoryEntries(res.entries);
        }
      });

      row.appendChild(meta);
      row.appendChild(delBtn);
      targetEl.appendChild(row);
    }
  }

  function setMemoryEntries(entries) {
    const list = Array.isArray(entries) ? entries : [];
    renderMemoryIntoContainer(memoryListEl, list);
    renderMemoryIntoContainer(navMemoryMirror, list);
  }

  async function saveMemoryFromInputs() {
    if (!window.pywebview || !window.pywebview.api) return;
    const kind = memoryKindSelect ? memoryKindSelect.value : "contact";
    const key = memoryKeyInput ? memoryKeyInput.value.trim() : "";
    const val = memoryValueInput ? memoryValueInput.value.trim() : "";
    if (!key && !val) return;
    const res = await window.pywebview.api.save_memory_entry(kind, key, val);
    if (res && Array.isArray(res.entries)) {
      setMemoryEntries(res.entries);
    }
    if (res && res.ok) {
      if (memoryKeyInput) memoryKeyInput.value = "";
      if (memoryValueInput) memoryValueInput.value = "";
      if (saveMemoryBtn) {
        saveMemoryBtn.textContent = "SAVED";
        setTimeout(() => {
          saveMemoryBtn.textContent = "SAVE";
        }, 1200);
      }
    }
  }

  if (saveMemoryBtn) {
    saveMemoryBtn.addEventListener("click", saveMemoryFromInputs);
  }
  if (memoryValueInput) {
    memoryValueInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        saveMemoryFromInputs();
      }
    });
  }

  let currentTimers = [];

  function formatDurationSec(totalSec) {
    const s = Math.max(0, Math.round(totalSec));
    if (s >= 3600) {
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      return `${h}h ${String(m).padStart(2, "0")}m`;
    }
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, "0")}`;
  }

  function renderTimerListInto(container, list) {
    if (!container) return;
    container.innerHTML = "";
    for (const tm of list) {
      const row = document.createElement("div");
      row.className = "timer-row";
      const lbl = document.createElement("span");
      const icon = tm.kind === "alarm" ? "\u23f0" : "\u23f1";
      lbl.textContent = `${icon} ${tm.label || "Timer"} (${formatDurationSec(tm.remaining_seconds || 0)})`;
      const xBtn = document.createElement("button");
      xBtn.className = "memory-del-btn";
      xBtn.type = "button";
      xBtn.textContent = "\u00d7";
      xBtn.title = "Cancel timer";
      xBtn.addEventListener("click", async () => {
        if (!window.pywebview || !window.pywebview.api) return;
        const res = await window.pywebview.api.cancel_timer(tm.id);
        if (res && Array.isArray(res.timers)) {
          setTimers(res.timers);
        }
      });
      row.appendChild(lbl);
      row.appendChild(xBtn);
      container.appendChild(row);
    }
  }

  function renderTimers() {
    const count = currentTimers.length;
    if (tabNotesBtn) {
      tabNotesBtn.textContent = count > 0 ? `Notes (${count})` : "Notes";
    }
    if (cancelAllTimersBtn) {
      cancelAllTimersBtn.classList.toggle("hidden", count === 0);
    }
    if (heroTimerClock && heroTimerLabel) {
      if (count > 0) {
        const sorted = [...currentTimers].sort((a, b) => (a.remaining_seconds || 0) - (b.remaining_seconds || 0));
        const top = sorted[0];
        heroTimerClock.textContent = formatDurationSec(top.remaining_seconds || 0);
        heroTimerClock.classList.remove("idle");
        heroTimerLabel.textContent = top.label || "Active timer";
      } else {
        heroTimerClock.textContent = "00:00";
        heroTimerClock.classList.add("idle");
        heroTimerLabel.textContent = "No active timer";
      }
    }
    renderTimerListInto(timersListEl, currentTimers);
    if (navTimersMirror) {
      renderTimerListInto(navTimersMirror, currentTimers);
      if (count === 0) {
        const empty = document.createElement("div");
        empty.className = "memory-empty";
        empty.textContent = "No active timers or alarms right now.";
        navTimersMirror.appendChild(empty);
      }
    }
  }

  function setTimers(timers) {
    currentTimers = Array.isArray(timers)
      ? timers.map((t) => ({ ...t }))
      : [];
    renderTimers();
  }

  setInterval(() => {
    if (currentTimers.length === 0) return;
    let dirty = false;
    for (const tm of currentTimers) {
      if ((tm.remaining_seconds || 0) > 0) {
        tm.remaining_seconds -= 1;
        dirty = true;
      }
    }
    if (dirty) renderTimers();
  }, 1000);

  function setNotesText(text) {
    const val = String(text || "");
    if (notesEditor && document.activeElement !== notesEditor) {
      notesEditor.value = val;
    }
    if (navNotesMirror && document.activeElement !== navNotesMirror) {
      navNotesMirror.value = val;
    }
  }

  function setApiVaultStatus(configured, masked) {
    if (!apiVaultStatus) return;
    if (configured && masked) {
      apiVaultStatus.textContent = `DPAPI Encrypted: ${masked}`;
    } else if (configured) {
      apiVaultStatus.textContent = "API key active.";
    } else {
      apiVaultStatus.textContent = "No API key set — paste key above and click SAVE.";
    }
  }

  function setAutoMemory(active) {
    if (!autoMemoryBtn) return;
    const isOn = Boolean(active);
    autoMemoryBtn.classList.toggle("active", isOn);
    autoMemoryBtn.textContent = isOn ? "AUTO-EXTRACT MEMORY: ON" : "AUTO-EXTRACT MEMORY: OFF";
  }

  if (autoMemoryBtn) {
    autoMemoryBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_auto_memory();
      if (res) setAutoMemory(res.auto_memory);
    });
  }

  let ollamaThinkEnabled = false;

  function setSttStatus(info) {
    const cfg = info || {};
    if (sttModeSelect && cfg.mode) {
      sttModeSelect.value = cfg.mode;
    }
    if (sttStatusText) {
      const hasFw = Boolean(cfg.faster_whisper_installed);
      const modelSize = cfg.model_size || "base.en";
      const dev = cfg.device || "cpu";
      if (cfg.mode === "local") {
        sttStatusText.textContent = hasFw
          ? `Strict Local STT: faster-whisper (${modelSize} on ${dev}) — no audio leaves PC.`
          : "Strict Local STT ON — faster-whisper missing! Audio is kept local and NOT sent to Google.";
      } else if (cfg.mode === "cloud") {
        sttStatusText.textContent = "Cloud STT: Google EN-IN.";
      } else {
        sttStatusText.textContent = hasFw
          ? `Auto STT: Google online + local faster-whisper (${modelSize} on ${dev}) offline fallback.`
          : "Auto STT: Google online (install faster-whisper for offline fallback).";
      }
      if (activitySttText) {
        activitySttText.textContent = sttStatusText.textContent;
      }
    }
  }

  if (sttModeSelect) {
    sttModeSelect.addEventListener("change", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.set_stt_mode(sttModeSelect.value);
      if (res && res.stt_status) setSttStatus(res.stt_status);
    });
  }

  function setOllamaStatus(info) {
    const cfg = info || {};
    latestOllamaCfg = cfg;
    refreshConnectionPills();
    ollamaThinkEnabled = Boolean(cfg.think);
    if (ollamaThinkBtn) {
      ollamaThinkBtn.classList.toggle("active", ollamaThinkEnabled);
      ollamaThinkBtn.textContent = ollamaThinkEnabled
        ? "QWEN3 THINKING: ON"
        : "QWEN3 THINKING: OFF (FAST TOOLS)";
    }
    if (ollamaModeSelect && cfg.mode) {
      ollamaModeSelect.value = cfg.mode;
    }
    if (ollamaUrlInput && cfg.url && document.activeElement !== ollamaUrlInput) {
      ollamaUrlInput.value = cfg.url;
    }
    if (ollamaModelSelect) {
      const models = Array.isArray(cfg.models) ? cfg.models : [];
      const currentChoice = cfg.configured_model || "";
      ollamaModelSelect.innerHTML = "";
      const autoOpt = document.createElement("option");
      autoOpt.value = "";
      autoOpt.textContent = cfg.selected_model && !currentChoice
        ? `Auto (${cfg.selected_model})`
        : "Auto-select best local model";
      ollamaModelSelect.appendChild(autoOpt);
      for (const m of models) {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        if (m === currentChoice) opt.selected = true;
        ollamaModelSelect.appendChild(opt);
      }
      if (currentChoice && !models.includes(currentChoice)) {
        const customOpt = document.createElement("option");
        customOpt.value = currentChoice;
        customOpt.textContent = `${currentChoice} (custom)`;
        customOpt.selected = true;
        ollamaModelSelect.appendChild(customOpt);
      }
    }
    if (ollamaStatusText) {
      if (cfg.mode === "off") {
        ollamaStatusText.textContent = "Ollama disabled (Gemini cloud only).";
      } else if (cfg.available) {
        const count = Array.isArray(cfg.models) ? cfg.models.length : 0;
        const activeTag = cfg.active_provider === "ollama" ? " [ACTIVE NOW]" : "";
        ollamaStatusText.textContent = `Connected: ${cfg.selected_model || "ready"} (${count} model(s))${activeTag}`;
      } else {
        ollamaStatusText.textContent = `Not detected at ${cfg.url || "http://127.0.0.1:11434"} — run 'ollama serve' & 'ollama pull llama3.2'.`;
      }
      if (activityOllamaText) {
        activityOllamaText.textContent = ollamaStatusText.textContent;
      }
    }
  }

  async function applyOllamaConfig(overrideThink) {
    if (!window.pywebview || !window.pywebview.api) return;
    const mode = ollamaModeSelect ? ollamaModeSelect.value : "auto";
    const url = ollamaUrlInput ? ollamaUrlInput.value.trim() : "";
    const model = ollamaModelSelect ? ollamaModelSelect.value : "";
    const nextThink = overrideThink !== undefined ? Boolean(overrideThink) : ollamaThinkEnabled;
    const res = await window.pywebview.api.configure_ollama(mode, url, model, nextThink);
    if (res && res.ollama_status) {
      setOllamaStatus(res.ollama_status);
    }
    if (saveOllamaBtn) {
      saveOllamaBtn.textContent = "APPLIED";
      setTimeout(() => {
        saveOllamaBtn.textContent = "APPLY";
      }, 1200);
    }
  }

  if (ollamaThinkBtn) {
    ollamaThinkBtn.addEventListener("click", () => applyOllamaConfig(!ollamaThinkEnabled));
  }
  if (ollamaModeSelect) {
    ollamaModeSelect.addEventListener("change", () => applyOllamaConfig());
  }
  if (ollamaModelSelect) {
    ollamaModelSelect.addEventListener("change", () => applyOllamaConfig());
  }
  if (saveOllamaBtn) {
    saveOllamaBtn.addEventListener("click", () => applyOllamaConfig());
  }
  if (refreshOllamaBtn) {
    refreshOllamaBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      if (ollamaStatusText) ollamaStatusText.textContent = "Probing local Ollama server...";
      const res = await window.pywebview.api.refresh_ollama();
      if (res && res.ollama_status) setOllamaStatus(res.ollama_status);
    });
  }

  function setAiStats(stats) {
    const s = stats || {};
    if (routingModeSelect && s.routing_mode) {
      routingModeSelect.value = s.routing_mode;
    }
    if (aiStatsText) {
      const turns = Number(s.total_turns || 0);
      const mcpCnt = Number(s.mcp_servers || 0);
      const mcpSuffix = mcpCnt > 0 ? ` | MCP: ${mcpCnt} srv` : "";
      if (turns === 0) {
        aiStatsText.textContent = `24h traces: 0 turns (${s.routing_mode || "auto"} routing)${mcpSuffix}`;
      } else {
        aiStatsText.textContent =
          `24h: ${turns} turns | ${Number(s.avg_latency_ms || 0).toFixed(0)} ms avg | ` +
          `${Number(s.local_offload_pct || 0).toFixed(0)}% local | ` +
          `Saved $${Number(s.estimated_savings_usd || 0).toFixed(4)}${mcpSuffix}`;
      }
      if (activityTracesText) {
        activityTracesText.textContent = aiStatsText.textContent;
      }
    }
  }

  if (routingModeSelect) {
    routingModeSelect.addEventListener("change", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.set_routing_mode(routingModeSelect.value);
      if (res && res.ai_stats) setAiStats(res.ai_stats);
    });
  }

  function setLanSyncInfo(info) {
    const cfg = info || {};
    const on = Boolean(cfg.enabled);
    if (lanSyncBtn) {
      lanSyncBtn.classList.toggle("active", on);
      lanSyncBtn.textContent = on ? "LAN SYNC: ON (TLS ACTIVE)" : "LAN SYNC: OFF";
    }
    if (lanSyncInfoEl) {
      const scheme = cfg.tls ? "https" : "http";
      lanSyncInfoEl.textContent = on
        ? `${scheme}://${cfg.ip || "127.0.0.1"}:${cfg.port || 49272}  |  Code: ${cfg.token || ""}`
        : "Turn ON to share TLS LAN IP, QR & pairing code with phone.";
    }
    if (lanQrBoxEl && lanSyncQrEl) {
      if (on && cfg.qr_data_uri) {
        lanSyncQrEl.src = cfg.qr_data_uri;
        lanQrBoxEl.classList.remove("hidden");
        if (lanSyncFpEl) {
          const shortFp = cfg.cert_sha256 ? String(cfg.cert_sha256).slice(0, 16) : "";
          lanSyncFpEl.textContent = `Scan QR with phone camera or tap AUTO-PAIR on Android.\nTLS Pin: ${shortFp}...`;
        }
      } else {
        lanQrBoxEl.classList.add("hidden");
      }
    }
    if (lanPhoneStatusEl) {
      if (on && cfg.phone_connected) {
        const batTxt = cfg.phone_battery >= 0 ? ` (${cfg.phone_battery}%)` : "";
        lanPhoneStatusEl.textContent = `Phone online: ${cfg.phone_device || "Android"}${batTxt}`;
      } else if (on) {
        lanPhoneStatusEl.textContent = "Waiting for paired phone on Wi-Fi...";
      } else {
        lanPhoneStatusEl.textContent = "No phone connected yet.";
      }
      if (activityLanText) {
        activityLanText.textContent = on
          ? `${lanPhoneStatusEl.textContent} (${cfg.ip || "LAN"}:${cfg.port || 49272})`
          : "LAN Sync disabled";
      }
    }
    if (lanPhoneActionsEl) {
      lanPhoneActionsEl.classList.toggle("hidden", !on);
    }
    if (lanPairRequestsEl) {
      lanPairRequestsEl.innerHTML = "";
      const reqs = Array.isArray(cfg.pending_pairs) ? cfg.pending_pairs : [];
      for (const req of reqs) {
        const row = document.createElement("div");
        row.className = "memory-item";
        const meta = document.createElement("div");
        meta.className = "memory-item-meta";
        const lbl = document.createElement("span");
        lbl.className = "memory-item-label";
        lbl.textContent = `Pair '${req.device_name || "Phone"}' (${req.verify_code || ""})`;
        meta.appendChild(lbl);

        const actions = document.createElement("div");
        actions.className = "drawer-input-row";
        const okBtn = document.createElement("button");
        okBtn.className = "drawer-mini-btn";
        okBtn.type = "button";
        okBtn.textContent = "APPROVE";
        okBtn.addEventListener("click", async () => {
          if (!window.pywebview || !window.pywebview.api) return;
          const res = await window.pywebview.api.approve_pair_request(req.request_id);
          if (res && res.lan_sync) setLanSyncInfo(res.lan_sync);
        });
        const denyBtn = document.createElement("button");
        denyBtn.className = "memory-del-btn";
        denyBtn.type = "button";
        denyBtn.textContent = "×";
        denyBtn.addEventListener("click", async () => {
          if (!window.pywebview || !window.pywebview.api) return;
          const res = await window.pywebview.api.deny_pair_request(req.request_id);
          if (res && res.lan_sync) setLanSyncInfo(res.lan_sync);
        });
        actions.appendChild(okBtn);
        actions.appendChild(denyBtn);
        row.appendChild(meta);
        row.appendChild(actions);
        lanPairRequestsEl.appendChild(row);
      }
    }
  }

  function switchLeftTab(tab) {
    const isNotes = tab === "notes";
    if (tabTelemetryBtn) tabTelemetryBtn.classList.toggle("active", !isNotes);
    if (tabNotesBtn) tabNotesBtn.classList.toggle("active", isNotes);
    if (paneTelemetry) paneTelemetry.classList.toggle("hidden", isNotes);
    if (paneNotes) paneNotes.classList.toggle("hidden", !isNotes);
  }

  if (tabTelemetryBtn) {
    tabTelemetryBtn.addEventListener("click", () => switchLeftTab("telemetry"));
  }
  if (tabNotesBtn) {
    tabNotesBtn.addEventListener("click", () => switchLeftTab("notes"));
  }
  if (saveNotesBtn && notesEditor) {
    saveNotesBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.save_notes(notesEditor.value);
      if (res && typeof res.notes_text === "string") {
        notesEditor.value = res.notes_text;
      }
      saveNotesBtn.textContent = "SAVED";
      setTimeout(() => {
        saveNotesBtn.textContent = "SAVE NOTES";
      }, 1200);
    });
  }
  if (cancelAllTimersBtn) {
    cancelAllTimersBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.cancel_timer("all");
      if (res && Array.isArray(res.timers)) {
        setTimers(res.timers);
      }
    });
  }
  if (toggleApiMaskBtn && apiKeyInput) {
    toggleApiMaskBtn.addEventListener("click", () => {
      const showing = apiKeyInput.type === "text";
      apiKeyInput.type = showing ? "password" : "text";
      toggleApiMaskBtn.textContent = showing ? "SHOW" : "HIDE";
    });
  }
  if (saveApiKeyBtn && apiKeyInput) {
    saveApiKeyBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.save_api_key(apiKeyInput.value);
      apiKeyInput.value = "";
      if (res) {
        setApiVaultStatus(res.api_configured, res.api_key_masked);
      }
      saveApiKeyBtn.textContent = "SAVED";
      setTimeout(() => {
        saveApiKeyBtn.textContent = "SAVE";
      }, 1200);
    });
  }
  if (lanSyncBtn) {
    lanSyncBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_lan_sync();
      if (res && res.lan_sync) {
        setLanSyncInfo(res.lan_sync);
      }
    });
  }
  if (regenSyncTokenBtn) {
    regenSyncTokenBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.regenerate_sync_token();
      if (res && res.lan_sync) {
        setLanSyncInfo(res.lan_sync);
      }
    });
  }
  if (pushClipPhoneBtn) {
    pushClipPhoneBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.push_clipboard_to_phone();
      pushClipPhoneBtn.textContent = "SENT";
      setTimeout(() => {
        pushClipPhoneBtn.textContent = "CLIP -> PHONE";
      }, 1200);
    });
  }
  if (ringPhoneBtn) {
    ringPhoneBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.ring_phone_now();
      ringPhoneBtn.textContent = "RINGING";
      setTimeout(() => {
        ringPhoneBtn.textContent = "RING PHONE";
      }, 1500);
    });
  }

  function setKeepAwake(active) {
    if (!keepAwakeBtn) return;
    const isOn = Boolean(active);
    keepAwakeBtn.classList.toggle("active", isOn);
    keepAwakeBtn.textContent = isOn ? "STAY AWAKE: ON (NO SLEEP)" : "STAY AWAKE: OFF";
    if (chipAwake1hBtn) {
      chipAwake1hBtn.classList.toggle("active", isOn);
      chipAwake1hBtn.textContent = isOn ? "Awake: ON" : "Awake 1h";
    }
  }

  function setGamingMode(active) {
    const isOn = Boolean(active);
    if (chipGamingModeBtn) {
      chipGamingModeBtn.classList.toggle("active", isOn);
      chipGamingModeBtn.textContent = isOn ? "Gaming: ON" : "Gaming mode";
    }
  }

  let activeHealthTopId = "";

  function setHealthAlerts(alerts) {
    if (!healthBannerEl || !healthBannerTitleEl || !healthBannerMsgEl) return;
    const list = Array.isArray(alerts) ? alerts.filter((a) => a && a.active !== false) : [];
    if (list.length === 0) {
      activeHealthTopId = "";
      healthBannerEl.classList.add("hidden");
      return;
    }
    const top = list[0];
    activeHealthTopId = String(top.id || "");
    healthBannerEl.classList.remove("hidden", "level-error", "level-warn");
    healthBannerEl.classList.add(top.level === "error" ? "level-error" : "level-warn");
    healthBannerTitleEl.textContent = String(top.title || "STATUS");
    healthBannerMsgEl.textContent = String(top.message || "");
    if (healthActionBtn) {
      if (top.action === "open_settings_api") {
        healthActionBtn.textContent = "FIX IN SETTINGS";
        healthActionBtn.classList.remove("hidden");
      } else {
        healthActionBtn.classList.add("hidden");
      }
    }
  }

  if (healthActionBtn) {
    healthActionBtn.addEventListener("click", () => {
      setDrawerOpen(true);
      if (apiKeyInput) apiKeyInput.focus();
    });
  }

  if (healthDismissBtn) {
    healthDismissBtn.addEventListener("click", async () => {
      const targetId = activeHealthTopId;
      if (window.pywebview && window.pywebview.api) {
        const res = await window.pywebview.api.dismiss_health(targetId);
        if (res && Array.isArray(res.health_alerts)) {
          setHealthAlerts(res.health_alerts);
          return;
        }
      }
      if (healthBannerEl) healthBannerEl.classList.add("hidden");
    });
  }

  if (chipGamingModeBtn) {
    chipGamingModeBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.run_macro("gaming_mode");
      if (res) {
        setGamingMode(res.gaming_mode);
        setMicState(res.mic_enabled, res.mic_available);
        setKeepAwake(res.keep_awake);
      }
    });
  }

  if (chipAwake1hBtn) {
    chipAwake1hBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.run_macro("stay_awake_1h");
      if (res) setKeepAwake(res.keep_awake);
    });
  }

  if (chipMuteMicBtn) {
    chipMuteMicBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.run_macro("mute_mic");
      if (res) setMicState(res.mic_enabled, res.mic_available);
    });
  }

  if (chipReadClipboardBtn) {
    chipReadClipboardBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.run_macro("read_clipboard");
    });
  }

  if (chipDailyBriefingBtn) {
    chipDailyBriefingBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.run_macro("daily_briefing");
    });
  }

  if (chipTeachMeBtn) {
    chipTeachMeBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.submit_command("Teach me something interesting or quiz me");
    });
  }

  if (chipLookScreenBtn) {
    chipLookScreenBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.submit_command("Look at my screen and help me");
    });
  }

  if (btnNavSaveNotes && navNotesMirror) {
    btnNavSaveNotes.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.save_notes(navNotesMirror.value);
      if (res && typeof res.notes_text === "string") {
        setNotesText(res.notes_text);
      }
      btnNavSaveNotes.textContent = "Saved";
      setTimeout(() => {
        btnNavSaveNotes.textContent = "Save Notes";
      }, 1200);
    });
  }

  let micMeterTimer = null;

  async function refreshMicMeterOnce() {
    if (!micMeterFillEl || !window.pywebview || !window.pywebview.api) return;
    try {
      const m = await window.pywebview.api.get_mic_level();
      if (!m) return;
      const pct = m.muted ? 0 : Math.min(100, Math.max(0, Math.round((m.level || 0) * 100)));
      micMeterFillEl.style.width = `${pct}%`;
      if (micMeterThreshEl) {
        const thPct = Math.min(95, Math.max(5, Math.round((m.threshold_norm || 0.15) * 100)));
        micMeterThreshEl.style.left = `${thPct}%`;
      }
      if (micMeterLabelEl) {
        if (!m.has_mic) {
          micMeterLabelEl.textContent = "No microphone detected";
        } else if (m.muted) {
          micMeterLabelEl.textContent = "Mic muted — unmute to test pickup";
        } else if (m.capturing) {
          micMeterLabelEl.textContent = `Speech pickup! RMS ${Math.round(m.rms || 0)} (${pct}%)`;
        } else {
          micMeterLabelEl.textContent = `Pickup: ${pct}% (RMS ${Math.round(m.rms || 0)})`;
        }
      }
    } catch (_err) {
      // Ignore transient errors on close
    }
  }

  function startMicMeterPolling() {
    if (micMeterTimer !== null) return;
    refreshMicMeterOnce();
    micMeterTimer = setInterval(refreshMicMeterOnce, 140);
  }

  function stopMicMeterPolling() {
    if (micMeterTimer !== null) {
      clearInterval(micMeterTimer);
      micMeterTimer = null;
    }
  }

  function setEchoGuard(active) {
    if (!echoGuardBtn) return;
    const isOn = Boolean(active);
    echoGuardBtn.classList.toggle("active", isOn);
    echoGuardBtn.textContent = isOn ? "ECHO GUARD: ON" : "ECHO GUARD: OFF";
  }

  function setSafeGuard(active) {
    if (!safeGuardBtn) return;
    const isOn = Boolean(active);
    safeGuardBtn.classList.toggle("active", isOn);
    safeGuardBtn.textContent = isOn ? "SAFE GUARD: ON" : "SAFE GUARD: OFF";
  }

  if (safeGuardBtn) {
    safeGuardBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_safe_guard();
      if (res) setSafeGuard(res.safe_guard);
    });
  }

  let pendingConfirmId = "";

  function setPendingConfirmation(req) {
    if (!confirmBannerEl || !confirmBannerMsgEl) return;
    if (!req || !req.summary) {
      pendingConfirmId = "";
      confirmBannerEl.classList.add("hidden");
      return;
    }
    pendingConfirmId = String(req.id || "");
    confirmBannerMsgEl.textContent = String(req.summary);
    confirmBannerEl.classList.remove("hidden");
  }

  if (confirmYesBtn) {
    confirmYesBtn.addEventListener("click", async () => {
      const reqId = pendingConfirmId;
      setPendingConfirmation(null);
      if (window.pywebview && window.pywebview.api) {
        await window.pywebview.api.resolve_confirmation(reqId, true);
      }
    });
  }

  if (confirmNoBtn) {
    confirmNoBtn.addEventListener("click", async () => {
      const reqId = pendingConfirmId;
      setPendingConfirmation(null);
      if (window.pywebview && window.pywebview.api) {
        await window.pywebview.api.resolve_confirmation(reqId, false);
      }
    });
  }

  let hotkeysEnabledState = true;

  function setHotkeysInfo(info) {
    const cfg = info || {};
    hotkeysEnabledState = Boolean(cfg.enabled !== false);
    if (hotkeysToggleBtn) {
      hotkeysToggleBtn.classList.toggle("active", hotkeysEnabledState);
      hotkeysToggleBtn.textContent = hotkeysEnabledState ? "GLOBAL HOTKEYS: ON" : "GLOBAL HOTKEYS: OFF";
    }
    if (hotkeyPttInput && cfg.ptt) hotkeyPttInput.value = cfg.ptt;
    if (hotkeyMuteInput && cfg.mute) hotkeyMuteInput.value = cfg.mute;
    if (hotkeyHudInput && cfg.hud) hotkeyHudInput.value = cfg.hud;
    if (hotkeyStatusText) {
      if (!hotkeysEnabledState) {
        hotkeyStatusText.textContent = "Global hotkeys disabled.";
      } else {
        const st = cfg.status || {};
        const pttErr = st.ptt && st.ptt.registered === false ? ` (${st.ptt.error || "unavailable"})` : "";
        const muteErr = st.mute && st.mute.registered === false ? ` (${st.mute.error || "unavailable"})` : "";
        hotkeyStatusText.textContent = `Listen: ${cfg.ptt || "Ctrl+Alt+J"}${pttErr} | Mute: ${cfg.mute || "Ctrl+Alt+M"}${muteErr}`;
      }
    }
  }

  async function applyHotkeysFromInputs(overrideEnabled) {
    if (!window.pywebview || !window.pywebview.api) return;
    const en = overrideEnabled !== undefined ? Boolean(overrideEnabled) : hotkeysEnabledState;
    const ptt = hotkeyPttInput ? hotkeyPttInput.value.trim() : "Ctrl+Alt+J";
    const mute = hotkeyMuteInput ? hotkeyMuteInput.value.trim() : "Ctrl+Alt+M";
    const hudHk = hotkeyHudInput ? hotkeyHudInput.value.trim() : "Ctrl+Alt+H";
    const res = await window.pywebview.api.update_hotkeys(en, ptt, mute, hudHk);
    if (res && res.hotkeys) {
      setHotkeysInfo(res.hotkeys);
    }
    if (saveHotkeysBtn && overrideEnabled === undefined) {
      saveHotkeysBtn.textContent = "APPLIED";
      setTimeout(() => {
        saveHotkeysBtn.textContent = "APPLY";
      }, 1200);
    }
  }

  if (hotkeysToggleBtn) {
    hotkeysToggleBtn.addEventListener("click", () => applyHotkeysFromInputs(!hotkeysEnabledState));
  }
  if (saveHotkeysBtn) {
    saveHotkeysBtn.addEventListener("click", () => applyHotkeysFromInputs());
  }

  if (saveAlarmBtn && alarmTimeInput) {
    saveAlarmBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const tVal = alarmTimeInput.value.trim();
      if (!tVal) return;
      const rep = alarmRepeatSelect ? alarmRepeatSelect.value : "once";
      const lbl = alarmLabelInput && alarmLabelInput.value.trim() ? alarmLabelInput.value.trim() : "Alarm";
      const res = await window.pywebview.api.save_alarm(tVal, lbl, rep);
      if (res && Array.isArray(res.timers)) {
        setTimers(res.timers);
      }
      if (res && res.ok) {
        alarmTimeInput.value = "";
        if (alarmLabelInput) alarmLabelInput.value = "";
        saveAlarmBtn.textContent = "ADDED";
        setTimeout(() => {
          saveAlarmBtn.textContent = "ADD";
        }, 1200);
      }
    });
  }

  function renderRoutinesInto(container, list) {
    if (!container) return;
    container.innerHTML = "";
    if (list.length === 0) {
      const empty = document.createElement("div");
      empty.className = "memory-empty";
      empty.textContent = "No custom routines saved yet.";
      container.appendChild(empty);
      return;
    }
    for (const r of list) {
      const row = document.createElement("div");
      row.className = "memory-item";

      const meta = document.createElement("div");
      meta.className = "memory-item-meta";
      const lbl = document.createElement("span");
      lbl.className = "memory-item-label";
      lbl.textContent = r.name || r.id || "Routine";
      const val = document.createElement("span");
      val.className = "memory-item-value";
      const stepLabels = Array.isArray(r.steps) ? r.steps.map((s) => s.raw || s.action) : [];
      val.textContent = stepLabels.join(" -> ");
      meta.appendChild(lbl);
      meta.appendChild(val);

      const actions = document.createElement("div");
      actions.className = "drawer-input-row";
      const runBtn = document.createElement("button");
      runBtn.className = "drawer-mini-btn";
      runBtn.type = "button";
      runBtn.textContent = "RUN";
      runBtn.addEventListener("click", async () => {
        if (!window.pywebview || !window.pywebview.api) return;
        await window.pywebview.api.run_routine_now(r.id || r.name);
      });
      const delBtn = document.createElement("button");
      delBtn.className = "memory-del-btn";
      delBtn.type = "button";
      delBtn.textContent = "\u00d7";
      delBtn.title = "Delete routine";
      delBtn.addEventListener("click", async () => {
        if (!window.pywebview || !window.pywebview.api) return;
        const res = await window.pywebview.api.delete_routine_entry(r.id || r.name);
        if (res && Array.isArray(res.routines)) {
          setRoutines(res.routines);
        }
      });
      actions.appendChild(runBtn);
      actions.appendChild(delBtn);

      row.appendChild(meta);
      row.appendChild(actions);
      container.appendChild(row);
    }
  }

  function setRoutines(routines) {
    const list = Array.isArray(routines) ? routines : [];
    renderRoutinesInto(routinesListEl, list);
    renderRoutinesInto(navRoutinesMirror, list);
    if (comingUpListEl) {
      comingUpListEl.innerHTML = "";
      if (list.length === 0) {
        const empty = document.createElement("div");
        empty.className = "card-muted-line";
        empty.textContent = "No scheduled routines yet";
        comingUpListEl.appendChild(empty);
      } else {
        for (const r of list.slice(0, 4)) {
          const item = document.createElement("div");
          item.className = "coming-up-item";
          const txt = document.createElement("span");
          txt.textContent = r.name || "Routine";
          const runPill = document.createElement("button");
          runPill.className = "drawer-mini-btn";
          runPill.type = "button";
          runPill.textContent = "Run";
          runPill.addEventListener("click", async () => {
            if (!window.pywebview || !window.pywebview.api) return;
            await window.pywebview.api.run_routine_now(r.id || r.name);
          });
          item.appendChild(txt);
          item.appendChild(runPill);
          comingUpListEl.appendChild(item);
        }
      }
    }
  }

  if (saveRoutineBtn) {
    saveRoutineBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const name = routineNameInput ? routineNameInput.value.trim() : "";
      const actions = routineActionsInput ? routineActionsInput.value.trim() : "";
      if (!name || !actions) return;
      const res = await window.pywebview.api.save_routine(name, actions, name);
      if (res && Array.isArray(res.routines)) {
        setRoutines(res.routines);
      }
      if (res && res.ok) {
        if (routineNameInput) routineNameInput.value = "";
        if (routineActionsInput) routineActionsInput.value = "";
        saveRoutineBtn.textContent = "SAVED";
        setTimeout(() => {
          saveRoutineBtn.textContent = "SAVE";
        }, 1200);
      }
    });
  }

  let searchDebounce = null;
  if (historySearchInput) {
    historySearchInput.addEventListener("input", () => {
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(async () => {
        if (!window.pywebview || !window.pywebview.api) return;
        const q = historySearchInput.value.trim();
        const res = await window.pywebview.api.search_history(q);
        if (res && Array.isArray(res.messages)) {
          clearMessages();
          for (const msg of res.messages) {
            addMessage(msg.sender, msg.text, msg.timestamp, msg.id, msg.emotion, msg.date);
          }
        }
      }, 160);
    });
  }

  if (clearHistoryBtn) {
    clearHistoryBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      if (historySearchInput) historySearchInput.value = "";
      await window.pywebview.api.clear_history();
      clearMessages();
    });
  }

  if (echoGuardBtn) {
    echoGuardBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_echo_guard();
      setEchoGuard(res.echo_guard);
    });
  }

  function populateOutputDevices(devices, activeOutput) {
    if (!outputSelect) return;
    outputSelect.innerHTML = "";
    const list = Array.isArray(devices) && devices.length > 0
      ? devices
      : [{ id: "", name: "System Default" }];
    for (const dev of list) {
      const opt = document.createElement("option");
      opt.value = dev.id || "";
      opt.textContent = dev.name;
      if ((dev.id || "") === (activeOutput || "")) {
        opt.selected = true;
      }
      outputSelect.appendChild(opt);
    }
  }

  if (outputSelect) {
    outputSelect.addEventListener("change", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.select_output(outputSelect.value);
    });
  }

  if (keepAwakeBtn) {
    keepAwakeBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_keep_awake();
      setKeepAwake(res.keep_awake);
    });
  }

  function setDrawerOpen(open) {
    if (!settingsDrawer || !drawerBackdrop) return;
    const isOpen = Boolean(open);
    settingsDrawer.classList.toggle("open", isOpen);
    drawerBackdrop.classList.toggle("open", isOpen);
    settingsDrawer.setAttribute("aria-hidden", String(!isOpen));
    if (settingsBtn) {
      settingsBtn.classList.toggle("active", isOpen);
      settingsBtn.setAttribute("aria-expanded", String(isOpen));
    }
    if (isOpen) {
      startMicMeterPolling();
    } else {
      stopMicMeterPolling();
    }
  }

  if (settingsBtn) {
    settingsBtn.addEventListener("click", () => {
      const currentlyOpen = settingsDrawer && settingsDrawer.classList.contains("open");
      setDrawerOpen(!currentlyOpen);
    });
  }
  if (closeSettingsBtn) {
    closeSettingsBtn.addEventListener("click", () => setDrawerOpen(false));
  }
  if (drawerBackdrop) {
    drawerBackdrop.addEventListener("click", () => setDrawerOpen(false));
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      setDrawerOpen(false);
    }
  });

  function populateMicDevices(devices, activeIndex) {
    micSelect.innerHTML = "";
    if (!Array.isArray(devices) || devices.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No Microphone Detected";
      micSelect.appendChild(opt);
      micSelect.disabled = true;
      return;
    }
    micSelect.disabled = false;
    for (const dev of devices) {
      const opt = document.createElement("option");
      opt.value = dev.index === null || dev.index === undefined ? "" : String(dev.index);
      opt.textContent = dev.name;
      if (dev.index === activeIndex || (dev.index === null && activeIndex === null)) {
        opt.selected = true;
      }
      micSelect.appendChild(opt);
    }
  }

  function switchNavView(target) {
    const viewName = target || "chat";
    navItemBtns.forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.nav === viewName);
    });
    centerViewEls.forEach((el) => {
      el.classList.toggle("center-view-active", el.id === `view-${viewName}`);
    });
  }

  navItemBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.nav || "chat";
      if (target === "settings") {
        setDrawerOpen(true);
        return;
      }
      setDrawerOpen(false);
      switchNavView(target);
    });
  });

  document.querySelectorAll(".nav-open-settings").forEach((btn) => {
    btn.addEventListener("click", () => setDrawerOpen(true));
  });

  function setUiTheme(themeId) {
    const raw = String(themeId || "default").trim().toLowerCase();
    const norm = raw === "jarvis" || raw === "ultron" ? raw : "default";
    currentUiTheme = norm;
    document.body.dataset.theme = norm;
    if (uiThemeSelect) {
      uiThemeSelect.value = norm;
    }
    if (themeHeroBanner) {
      themeHeroBanner.textContent = norm === "ultron" ? "ULTRON" : "JARVIS";
    }
    themeChipBtns.forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.theme === norm);
    });
    setupCanvasDPI();
    refreshConnectionPills();
  }

  async function selectUiTheme(themeId) {
    const raw = String(themeId || "default").trim().toLowerCase();
    setUiTheme(raw);
    if (window.pywebview && window.pywebview.api && window.pywebview.api.select_ui_theme) {
      const res = await window.pywebview.api.select_ui_theme(raw);
      if (res && res.ui_theme) setUiTheme(res.ui_theme);
    }
  }

  if (uiThemeSelect) {
    uiThemeSelect.addEventListener("change", () => selectUiTheme(uiThemeSelect.value));
  }
  themeChipBtns.forEach((btn) => {
    btn.addEventListener("click", () => selectUiTheme(btn.dataset.theme || "default"));
  });

  function setMiniMode(enabled) {
    const isMini = Boolean(enabled);
    document.body.classList.toggle("mini-mode", isMini);
    if (miniStatusStripEl) {
      miniStatusStripEl.classList.toggle("hidden", !isMini);
    }
    if (miniModeBtn) {
      miniModeBtn.classList.toggle("active", isMini);
      miniModeBtn.setAttribute("aria-pressed", String(isMini));
      miniModeBtn.title = isMini ? "Expand to Full Home Interface" : "Switch to Compact Floating Window";
      miniModeBtn.textContent = isMini ? "Expand" : "Compact";
    }
    if (commandInput) {
      commandInput.placeholder = isMini ? "Ask anything" : 'Type, or say "Jarvis"';
    }
    if (isMini) {
      setDrawerOpen(false);
      switchNavView("chat");
    }
    setupCanvasDPI();
    refreshConnectionPills();
  }

  if (miniModeBtn) {
    miniModeBtn.addEventListener("click", async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_mini_mode();
      if (res) setMiniMode(res.mini_mode);
    });
  }

  minimizeBtn.addEventListener("click", () => {
    if (window.pywebview && window.pywebview.api) {
      window.pywebview.api.minimize_window();
    }
  });

  if (trayBtn) {
    trayBtn.addEventListener("click", () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.hide_to_tray();
      }
    });
  }

  closeBtn.addEventListener("click", (event) => {
    if (!window.pywebview || !window.pywebview.api) return;
    if (event.shiftKey) {
      window.pywebview.api.close_window();
    } else {
      window.pywebview.api.hide_to_tray();
    }
  });

  async function hydrateInitialState() {
    if (!window.pywebview || !window.pywebview.api) return;
    try {
      const snap = await window.pywebview.api.get_initial_state();
      setState(snap.state);
      setMicState(snap.mic_enabled, snap.mic_available);
      populateMicDevices(snap.mic_devices, snap.active_mic_index);
      populateOutputDevices(snap.output_devices, snap.active_output_device);
      populateVoiceProfiles(snap.voice_profiles, snap.active_voice_profile);
      populatePersonas(snap.personas, snap.active_persona);
      setWakeWords(snap.wake_words);
      setTrainedWakeWords(snap.trained_wake_words);
      setMemoryEntries(snap.memory_entries);
      setTimers(snap.timers);
      setNotesText(snap.notes_text);
      setApiVaultStatus(snap.api_configured, snap.api_key_masked);
      setLanSyncInfo(snap.lan_sync);
      setHotkeysInfo(snap.hotkeys);
      setRoutines(snap.routines);
      setGamingMode(snap.gaming_mode);
      setHealthAlerts(snap.health_alerts);
      setKeepAwake(snap.keep_awake);
      setEchoGuard(snap.echo_guard);
      setSafeGuard(snap.safe_guard !== false);
      setPendingConfirmation(snap.pending_confirmation || null);
      setOllamaStatus(snap.ollama_status);
      setSttStatus(snap.stt_status);
      setAutoMemory(snap.auto_memory !== false);
      setAiStats(snap.ai_stats);
      setUiTheme(snap.ui_theme || "default");
      setMiniMode(snap.mini_mode);
      updateTelemetry(snap.telemetry);
      if (Array.isArray(snap.messages)) {
        for (const msg of snap.messages) {
          addMessage(msg.sender, msg.text, msg.timestamp, msg.id, msg.emotion, msg.date, msg.trace_id);
        }
      }
    } catch (_err) {
      // Ignore bridge hydration errors if closing.
    }
  }

  setupCanvasDPI();
  updateClock();
  setInterval(updateClock, 1000);
  reactorRafId = requestAnimationFrame(drawReactor);

  window.addEventListener("pywebviewready", hydrateInitialState);
  if (window.pywebview && window.pywebview.api) {
    hydrateInitialState();
  }
})();
