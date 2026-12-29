const state = {
  packs: [],
  pack: null,
  lineIndex: 0,
  sessionId: null,
  isRecording: false,
  hasPendingTake: false,
  recordStartMs: 0,
  pacingTimer: null,
};

const els = {
  backendBadge: document.getElementById("backendBadge"),
  deviceSelect: document.getElementById("deviceSelect"),
  packSelect: document.getElementById("packSelect"),
  valSessionToggle: document.getElementById("valSessionToggle"),
  calibrateBtn: document.getElementById("calibrateBtn"),
  importPackInput: document.getElementById("importPackInput"),
  exportKaggleBtn: document.getElementById("exportKaggleBtn"),
  calibrationBanner: document.getElementById("calibrationBanner"),
  statDuration: document.getElementById("statDuration"),
  statClips: document.getElementById("statClips"),
  statPack: document.getElementById("statPack"),
  lineCounter: document.getElementById("lineCounter"),
  currentLine: document.getElementById("currentLine"),
  nextLine: document.getElementById("nextLine"),
  pacingToggle: document.getElementById("pacingToggle"),
  pacingWpm: document.getElementById("pacingWpm"),
  pacingWpmLabel: document.getElementById("pacingWpmLabel"),
  pacingBarWrap: document.getElementById("pacingBarWrap"),
  pacingBar: document.getElementById("pacingBar"),
  dbfsReadout: document.getElementById("dbfsReadout"),
  meterFill: document.getElementById("meterFill"),
  clipAlert: document.getElementById("clipAlert"),
  clipTimer: document.getElementById("clipTimer"),
  recBtn: document.getElementById("recBtn"),
  playbackBtn: document.getElementById("playbackBtn"),
  retakeBtn: document.getElementById("retakeBtn"),
  skipBtn: document.getElementById("skipBtn"),
  flagBtn: document.getElementById("flagBtn"),
  acceptBtn: document.getElementById("acceptBtn"),
  reviewPanel: document.getElementById("reviewPanel"),
  vadSummary: document.getElementById("vadSummary"),
  waveformCanvas: document.getElementById("waveformCanvas"),
  whisperText: document.getElementById("whisperText"),
  ttsText: document.getElementById("ttsText"),
};

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/studio`);
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "meter") {
      updateMeter(msg.peak_dbfs, msg.clipping, msg.elapsed_s);
    }
  };
  ws.onclose = () => setTimeout(connectWS, 1500);
}

function updateMeter(peakDbfs, clipping, elapsedS) {
  const clamped = Math.max(-60, Math.min(0, peakDbfs));
  const pct = ((clamped + 60) / 60) * 100;
  els.meterFill.style.width = `${pct.toFixed(1)}%`;
  els.dbfsReadout.textContent = `${peakDbfs.toFixed(1)} dBFS`;
  els.clipAlert.classList.toggle("hidden", !clipping);

  const mins = Math.floor(elapsedS / 60).toString().padStart(2, "0");
  const secs = (elapsedS % 60).toFixed(1).padStart(4, "0");
  els.clipTimer.textContent = `${mins}:${secs}`;
  els.clipTimer.classList.toggle("amber", elapsedS >= 22 && elapsedS < 27);
  els.clipTimer.classList.toggle("red", elapsedS >= 27);
}

function updateStats(stats) {
  const hrs = stats.total_hours >= 1 ? `${stats.total_hours.toFixed(2)} hr` : `${stats.total_minutes.toFixed(1)} min`;
  els.statDuration.textContent = hrs;
  els.statClips.textContent = `${stats.total_clips} (${stats.train_clips} / ${stats.val_clips})`;
  els.statPack.textContent = `${stats.pack_done} / ${stats.pack_total}`;
}

function renderLine() {
  if (!state.pack) return;
  const lines = state.pack.lines;
  if (state.lineIndex >= lines.length) state.lineIndex = 0;
  const cur = lines[state.lineIndex] || "";
  const nxt = lines[state.lineIndex + 1] || "End of pack";
  els.lineCounter.textContent = `Line ${state.lineIndex + 1} of ${lines.length} (${state.pack.title})`;
  els.currentLine.textContent = cur;
  els.nextLine.textContent = `Next: ${nxt}`;
  els.whisperText.value = cur;
  els.ttsText.value = "";
  els.pacingBar.style.width = "0%";
}

function setReviewVisible(visible) {
  state.hasPendingTake = visible;
  els.reviewPanel.classList.toggle("hidden", !visible);
  els.playbackBtn.disabled = !visible;
  els.retakeBtn.disabled = !visible;
  els.flagBtn.disabled = !visible;
  els.acceptBtn.disabled = !visible;
}

function drawWaveform(peaks, startRatio, endRatio) {
  const canvas = els.waveformCanvas;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  // Shaded kept region
  const xStart = startRatio * w;
  const xEnd = endRatio * w;
  ctx.fillStyle = "rgba(92, 225, 230, 0.08)";
  ctx.fillRect(xStart, 0, Math.max(2, xEnd - xStart), h);

  const barW = w / peaks.length;
  const mid = h / 2;
  peaks.forEach((amp, i) => {
    const ratio = i / peaks.length;
    const kept = ratio >= startRatio && ratio <= endRatio;
    ctx.fillStyle = kept ? "#5ce1e6" : "#475569";
    const bh = Math.max(3, amp * (h * 0.85));
    ctx.fillRect(i * barW, mid - bh / 2, Math.max(1.5, barW - 1.5), bh);
  });
}

function startPacingAnimation() {
  stopPacingAnimation();
  if (!els.pacingToggle.checked || !state.pack) return;
  const line = state.pack.lines[state.lineIndex] || "";
  const words = Math.max(1, line.split(/\s+/).length);
  const wpm = Number(els.pacingWpm.value);
  const targetMs = (words / wpm) * 60000;
  const start = performance.now();
  state.pacingTimer = setInterval(() => {
    const pct = Math.min(100, ((performance.now() - start) / targetMs) * 100);
    els.pacingBar.style.width = `${pct.toFixed(1)}%`;
    if (pct >= 100) stopPacingAnimation();
  }, 50);
}

function stopPacingAnimation() {
  if (state.pacingTimer) {
    clearInterval(state.pacingTimer);
    state.pacingTimer = null;
  }
}

async function selectPack(packId) {
  state.pack = state.packs.find((p) => p.pack_id === packId) || state.packs[0];
  if (!state.pack) return;
  state.lineIndex = state.pack.cursor || 0;
  const res = await api("/api/session/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      pack_id: state.pack.pack_id,
      is_validation_session: els.valSessionToggle.checked,
    }),
  });
  state.sessionId = res.session_id;
  updateStats(res.stats);
  setReviewVisible(false);
  renderLine();
}

async function toggleRecord() {
  if (!state.isRecording) {
    setReviewVisible(false);
    await api("/api/record/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ device_id: els.deviceSelect.value || null }),
    });
    state.isRecording = true;
    els.recBtn.classList.add("recording");
    els.recBtn.innerHTML = 'Stop <kbd>Space</kbd>';
    startPacingAnimation();
  } else {
    stopPacingAnimation();
    const res = await api("/api/record/stop", { method: "POST" });
    state.isRecording = false;
    els.recBtn.classList.remove("recording");
    els.recBtn.innerHTML = 'Record <kbd>Space</kbd>';
    els.vadSummary.textContent =
      `Raw ${res.raw_duration_s.toFixed(2)}s -> Trimmed ${res.trimmed_duration_s.toFixed(2)}s (${res.vad_engine})`;
    drawWaveform(res.waveform_peaks, res.trim_start_ratio, res.trim_end_ratio);
    setReviewVisible(true);
  }
}

async function acceptTake(flagged = false) {
  if (!state.hasPendingTake || !state.pack) return;
  const res = await api("/api/record/accept", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: state.sessionId,
      pack_id: state.pack.pack_id,
      line_index: state.lineIndex,
      whisper_text: els.whisperText.value,
      tts_text: els.ttsText.value,
      flagged,
    }),
  });
  updateStats(res.stats);
  setReviewVisible(false);
  state.lineIndex = Math.min(state.pack.lines.length - 1, state.lineIndex + 1);
  renderLine();
}

async function skipLine() {
  if (!state.pack || state.isRecording) return;
  await api("/api/record/discard", { method: "POST" });
  setReviewVisible(false);
  state.lineIndex = (state.lineIndex + 1) % state.pack.lines.length;
  await api("/api/cursor", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pack_id: state.pack.pack_id, line_index: state.lineIndex }),
  });
  renderLine();
}

async function init() {
  connectWS();
  const devData = await api("/api/devices");
  els.backendBadge.textContent = `Native 48 kHz PCM (${devData.backend})`;
  els.deviceSelect.innerHTML = "";
  devData.devices.forEach((d) => {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name;
    if (d.is_default) opt.selected = true;
    els.deviceSelect.appendChild(opt);
  });

  const packData = await api("/api/packs");
  state.packs = packData.packs;
  els.packSelect.innerHTML = "";
  state.packs.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.pack_id;
    opt.textContent = `${p.title} (${p.line_count})`;
    els.packSelect.appendChild(opt);
  });

  if (state.packs.length > 0) {
    await selectPack(state.packs[0].pack_id);
  }
}

els.packSelect.addEventListener("change", () => selectPack(els.packSelect.value));
els.valSessionToggle.addEventListener("change", () => selectPack(els.packSelect.value));
els.pacingToggle.addEventListener("change", () => {
  els.pacingBarWrap.classList.toggle("hidden", !els.pacingToggle.checked);
});
els.pacingWpm.addEventListener("input", () => {
  els.pacingWpmLabel.textContent = `${els.pacingWpm.value} WPM`;
});

els.calibrateBtn.addEventListener("click", async () => {
  els.calibrateBtn.disabled = true;
  els.calibrationBanner.className = "banner";
  els.calibrationBanner.textContent = "Listening quietly + speaking normally for 5 seconds...";
  try {
    const r = await api("/api/calibrate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ device_id: els.deviceSelect.value || null, seconds: 5.0 }),
    });
    const cls = r.status === "good" ? "good" : r.status === "clipping" ? "bad" : "warn";
    els.calibrationBanner.className = `banner ${cls}`;
    const msgs = [...r.warnings, ...r.recommendations].join(" ");
    els.calibrationBanner.textContent =
      `Mic Check (${r.status.toUpperCase()}): Noise floor ${r.noise_floor_dbfs} dBFS, Peak ${r.peak_dbfs} dBFS. ${msgs}`;
  } catch (err) {
    els.calibrationBanner.className = "banner bad";
    els.calibrationBanner.textContent = err.message;
  } finally {
    els.calibrateBtn.disabled = false;
  }
});

els.importPackInput.addEventListener("change", async (ev) => {
  const file = ev.target.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  const imported = await api("/api/packs/import", { method: "POST", body: fd });
  state.packs.push(imported);
  const opt = document.createElement("option");
  opt.value = imported.pack_id;
  opt.textContent = `${imported.title} (${imported.line_count})`;
  els.packSelect.appendChild(opt);
  els.packSelect.value = imported.pack_id;
  await selectPack(imported.pack_id);
});

els.exportKaggleBtn.addEventListener("click", async () => {
  els.calibrationBanner.className = "banner";
  els.calibrationBanner.textContent = "Validating dataset and creating Kaggle bundle...";
  try {
    const res = await api("/api/kaggle/export", { method: "POST" });
    els.calibrationBanner.className = "banner good";
    els.calibrationBanner.textContent =
      `Kaggle bundle exported: ${res.zip_path} (${res.train_count} train / ${res.val_count} val clips, ${res.total_duration_s}s).`;
  } catch (err) {
    els.calibrationBanner.className = "banner bad";
    els.calibrationBanner.textContent = err.message;
  }
});

els.recBtn.addEventListener("click", toggleRecord);
els.playbackBtn.addEventListener("click", () => api("/api/record/playback", { method: "POST" }));
els.retakeBtn.addEventListener("click", async () => {
  await api("/api/record/discard", { method: "POST" });
  setReviewVisible(false);
  await toggleRecord();
});
els.skipBtn.addEventListener("click", skipLine);
els.flagBtn.addEventListener("click", () => acceptTake(true));
els.acceptBtn.addEventListener("click", () => acceptTake(false));

document.addEventListener("keydown", (ev) => {
  const tag = document.activeElement?.tagName;
  if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
  if (ev.code === "Space") {
    ev.preventDefault();
    toggleRecord();
  } else if (ev.code === "Enter" && state.hasPendingTake) {
    ev.preventDefault();
    acceptTake(false);
  } else if (ev.key.toLowerCase() === "r" && state.hasPendingTake) {
    ev.preventDefault();
    els.retakeBtn.click();
  } else if (ev.key.toLowerCase() === "p" && state.hasPendingTake) {
    ev.preventDefault();
    els.playbackBtn.click();
  } else if (ev.key.toLowerCase() === "s" && !state.isRecording) {
    ev.preventDefault();
    skipLine();
  } else if (ev.key.toLowerCase() === "f" && state.hasPendingTake) {
    ev.preventDefault();
    acceptTake(true);
  }
});

init().catch((err) => {
  els.currentLine.textContent = `Startup error: ${err.message}`;
});
