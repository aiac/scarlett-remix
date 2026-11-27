"use strict";
/* Scarlett ReMix web UI — Scarlett 1st Gen (18i20, 18i8, 18i6, 8i6, 6i6) */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const S = {
  cfg: null, info: {}, model: null, urls: [],
  meters: { inputs: Array(18).fill(-120), mixes: Array(8).fill(-120), outputs: Array(20).fill(-120), daw: Array(20).fill(-120) },
  view: localGet("view", "mixer"), mix: +localGet("mix", 0),
  drag: false, pendingRender: false, online: false, clipboardMix: null,
  ctl: { learn: null, midi_devices: [], midi_open: null, midi_error: null, last_learned: null },
  learnMode: false,
};
const MIN_DB = -128, MAX_DB = 6;
const MIX_COLORS = ["#f2545b", "#ff8a3d", "#f5b93a", "#7bd88f", "#3fb6f2", "#7c8cff", "#c77dff", "#e8edf3"];
const VIEW_TITLES = { mixer: "Mixer", routing: "Routing", inputs: "Inputs", meters: "Metering", watcher: "Watcher", presets: "Presets", settings: "Settings", about: "About" };
const KEY_TARGETS = [["lv+", "Monitor level +"], ["lv-", "Monitor level −"], ["mon:mute", "Mute"], ["mon:dim", "Dim"],
  ["mon:mono", "Mono"], ["mon:l_mute", "L Mute"], ["mon:r_mute", "R Mute"], ["mon:alt", "Main / Alt"], ["talk", "Talkback"]];

function localGet(k, d) { try { return localStorage.getItem("sc." + k) ?? d; } catch { return d; } }
function localSet(k, v) { try { localStorage.setItem("sc." + k, v); } catch { /* ignore */ } }

/* ------------------------------------------------------------------ sources */
const R = () => S.model.ranges;
function srcName(v) {
  const r = R();
  if (v == null || v === S.model.off) return "Off";
  if (v >= r.pcm[0] && v < r.pcm[1]) return `DAW ${v - r.pcm[0] + 1}`;
  if (v >= r.analog[0] && v < r.analog[1]) return `Analogue ${v - r.analog[0] + 1}`;
  if (v >= r.spdif[0] && v < r.spdif[1]) return `S/PDIF ${"LR"[v - r.spdif[0]]}`;
  if (v >= r.adat[0] && v < r.adat[1]) return `ADAT ${v - r.adat[0] + 1}`;
  if (v >= r.mix[0] && v < r.mix[1]) { const i = v - r.mix[0]; return `${mixName(i >> 1)} ${"LR"[i & 1]}`; }
  return `? ${v}`;
}
function pairName(v) {
  const r = R();
  if (v === S.model.off) return "Off";
  if (v >= r.mix[0] && v < r.mix[1]) return mixName((v - r.mix[0]) >> 1);
  if (v >= r.spdif[0] && v < r.spdif[1]) return "S/PDIF L-R";
  const n = srcName(v), m = n.match(/^(.*) (\d+)$/);
  return m ? `${m[1]} ${m[2]}-${+m[2] + 1}` : n;
}
function isPairStart(v) {
  const r = R();
  if (v === S.model.off) return true;
  for (const k of ["pcm", "analog", "spdif", "adat", "mix"]) if (v >= r[k][0] && v < r[k][1]) return (v - r[k][0]) % 2 === 0;
  return false;
}
function mixName(k) { return S.cfg?.mixes[k]?.name || `Mix ${"ABCD"[k]}`; }
function inputMeterIndex(v) { const r = R(); return v >= r.analog[0] && v < r.adat[1] ? v - r.analog[0] : -1; }
/* level of a mixer source: hardware input meters, or hardware DAW playback meters */
function sourceLevel(v) {
  const i = inputMeterIndex(v);
  if (i >= 0) return S.meters.inputs[i];
  const r = R();
  if (v >= r.pcm[0] && v < r.pcm[1]) return (S.meters.daw || [])[v - r.pcm[0]] ?? null;
  return null;
}
function hasSourceMeter(v) { const r = R(); return inputMeterIndex(v) >= 0 || (v >= r.pcm[0] && v < r.pcm[1]); }
function chanLabel(ch) { return S.cfg.channels[ch].name || srcName(S.cfg.routing.mix_in[ch]); }
function linkedLabel(base) {
  const a = S.cfg.routing.mix_in[base], b = S.cfg.routing.mix_in[base + 1];
  if (S.cfg.channels[base].name) return S.cfg.channels[base].name;
  if (b === a + 1 && isPairStart(a) && a !== S.model.off) return pairName(a);
  return `${srcName(a)} / ${srcName(b)}`;
}
// output pairs of the connected model (filled from /api/state)
let OUT_PAIR_NAMES = [], OUT_PAIR_SUB = [];
const ANALOG_PAIRS = () => Array.from({ length: (S.model?.n_analog_out ?? 10) / 2 }, (_, p) => p);
const MIX_IDX = () => S.cfg.mixes.map((_, k) => k);
// front-panel monitor section: verified on the 18i20, experimental on the other models
const hwMonitor = () => !!(S.model?.hw_monitor_verified || S.cfg?.prefs?.hw_monitor_exp);
function outName(b) {
  const custom = S.cfg.output_names[String(b)];
  if (custom) return custom;
  const p = b >> 1, n = OUT_PAIR_NAMES[p].match(/^(.*?)(\d+)-(\d+)$/);
  return n ? `${n[1]}${b % 2 ? n[3] : n[2]}` : OUT_PAIR_NAMES[p];
}
function targetLabel(t) {
  const [k0, a, b] = t.split(":");
  const MON = { dim: "Dim", mute: "Mute", mono: "Mono", l_mute: "L Mute", r_mute: "R Mute", alt: "Main / Alt", hw: "Knob / Software" };
  switch (k0) {
    case "g": return `${mixName(+a)}, ${chanLabel(+b)} fader`;
    case "m": return `${mixName(+a)} master`;
    case "p": return `${mixName(+a)}, ${chanLabel(+b)} pan`;
    case "mute": return `${mixName(+a)}, ${chanLabel(+b)} mute`;
    case "solo": return `${mixName(+a)}, ${chanLabel(+b)} solo`;
    case "pfl": return `${chanLabel(+a)} PFL`;
    case "mixmute": return `${mixName(+a)} mute`;
    case "mon": return `Monitor ${MON[a] || a}`;
    case "talk": return "Talkback";
    case "lv": return "Monitor level";
    case "lv+": return "Monitor level +";
    case "lv-": return "Monitor level −";
  }
  return t;
}
function srcLabel(src) {
  const [t, ch, n] = src.split(":");
  if (t === "cc") return `CC ${n}, channel ${ch}`;
  if (t === "note") return `Note ${n}, channel ${ch}`;
  if (t === "pb") return `Pitch bend, channel ${ch}`;
  return src;
}

/* ------------------------------------------------------------------ scales */
const FADER_PTS = [[-128, 0], [-60, 0.06], [-48, 0.12], [-36, 0.2], [-24, 0.32], [-18, 0.42], [-12, 0.54], [-6, 0.68], [0, 0.84], [6, 1]];
const METER_PTS = [[-60, 0], [-48, 0.08], [-36, 0.18], [-30, 0.25], [-24, 0.34], [-18, 0.46], [-12, 0.6], [-6, 0.78], [0, 1]];
function interp(pts, x, inv) {
  const a = inv ? 1 : 0, b = inv ? 0 : 1;
  if (x <= pts[0][a]) return pts[0][b];
  for (let i = 1; i < pts.length; i++) {
    if (x <= pts[i][a]) { const p = pts[i - 1], q = pts[i]; return p[b] + (q[b] - p[b]) * (x - p[a]) / (q[a] - p[a]); }
  }
  return pts[pts.length - 1][b];
}
const dbToPos = (db) => (db <= MIN_DB ? 0 : interp(FADER_PTS, db, false));
const posToDb = (p) => (p <= 0.004 ? MIN_DB : Math.round(interp(FADER_PTS, p, true) * 2) / 2);
const meterPos = (db) => (db == null || db <= -60 ? 0 : Math.min(1, interp(METER_PTS, db, false)));
const fmtDb = (db) => (db <= MIN_DB ? "-∞" : (db > 0 ? "+" : "") + db.toFixed(1));

/* ------------------------------------------------------------------ server I/O */
const sendQ = new Map(); let sending = false;
function cmd(o, key) {
  sendQ.set(key || JSON.stringify(o) + Math.random(), o);
  return flush();
}
async function flush() {
  if (sending) return;
  sending = true;
  try {
    while (sendQ.size) {
      const [k, o] = sendQ.entries().next().value;
      sendQ.delete(k);
      try {
        const r = await fetch("/api/cmd", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(o) });
        const j = await r.json().catch(() => ({}));
        if (r.status === 401) { location.reload(); return; }
        if (!r.ok) toast(j.error || `Error ${r.status}`, true);
      } catch { toast("No connection to the server", true); }
    }
  } finally { sending = false; }
}
async function cmdNow(o) {
  await flush();
  const r = await fetch("/api/cmd", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(o) });
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { location.reload(); throw new Error("Login required"); }
  if (!r.ok) throw new Error(j.error || `Error ${r.status}`);
  return j;
}

async function loadState() {
  const r = await fetch("/api/state");
  if (r.status === 401) { await showLogin(); return loadState(); }
  const j = await r.json();
  S.cfg = j.config; S.info = j.info; S.model = j.model; S.meters = j.meters; S.urls = j.urls || [];
  OUT_PAIR_NAMES = S.model.pairs.map((p) => p.name); OUT_PAIR_SUB = S.model.pairs.map((p) => p.sub);
  S.auth = j.auth || {}; S.app = j.app || {};
  if (j.controls_rt) S.ctl = j.controls_rt;
  S.watch = j.watcher_rt || {};
  S.ha = j.ha_rt || {};
}
function connectEvents() {
  const es = new EventSource("/api/events");
  es.addEventListener("open", () => { S.online = true; renderBanner(); });
  es.addEventListener("error", () => {
    S.online = false; renderBanner();
    fetch("/api/auth").then((r) => r.json()).then((a) => { if (!a.ok) location.reload(); }).catch(() => {});
  });
  es.addEventListener("state", (e) => {
    S.cfg = JSON.parse(e.data).config;
    if (S.drag || isEditing()) S.pendingRender = true; else render();
  });
  es.addEventListener("info", (e) => {
    S.info = JSON.parse(e.data);
    renderChrome();
    moveKnobFaders();                                            // also the Monitor sheet on phones
  });
  es.addEventListener("meters", (e) => { S.meters = JSON.parse(e.data); });
  es.addEventListener("watcher", (e) => { S.watch = JSON.parse(e.data); updateWatchStatus(); });
  es.addEventListener("controls", (e) => {
    const d = JSON.parse(e.data), prev = S.ctl.last_learned;
    S.ctl = d;
    if (d.last_learned && JSON.stringify(d.last_learned) !== JSON.stringify(prev)) {
      toast(`Assigned ${d.last_learned.src} → ${targetLabel(d.last_learned.target)}`);
    }
    if (!d.learn) $$(".learning").forEach((el) => el.classList.remove("learning"));
    renderBanner();
    if (S.view === "settings" && !isEditing()) render();
  });
}
function isEditing() { const a = document.activeElement; return a && (a.tagName === "TEXTAREA" || (a.tagName === "INPUT" && ["text", "number", "password", "url"].includes(a.type))); }

/* ------------------------------------------------------------------ meters */
const meterEls = []; const peakState = new WeakMap();
const MOBILE = matchMedia("(max-width: 900px)");
function meterHTML(keys, cls = "") {
  return `<div class="meter ${cls}">${keys.map((k) => `<div class="bar" data-mk="${k}"><div class="clip"></div><div class="peak"></div><div class="mask"></div></div>`).join("")}</div>`;
}
function scaleHTML() {
  return `<div class="scale">${[0, -6, -12, -18, -24, -36, -48, -60].map((d) => `<span style="top:${(1 - meterPos(d)) * 100}%">${-d}</span>`).join("")}</div>`;
}
function meterValue(k) {
  const [t, a, b] = k.split(":");
  const m = S.meters;
  if (t === "in") return m.inputs[+a];
  if (t === "mix") return m.mixes[+a];
  if (t === "out") return m.outputs[+a];
  if (t === "daw") return (m.daw || [])[+a] ?? null;
  if (t === "mon") {
    const mon = S.cfg.monitor, act = mon.speaker_switching && mon.speaker_sets[mon.speaker_set];
    const base = act && act.pairs.length ? 2 * act.pairs[0] : 0;
    return m.outputs[base + +a];
  }
  if (t === "ch") {   // mixer channel: ch:<mix>:<channel>:<side>
    const k2 = +a, ch = +b, cfg = S.cfg;
    let db = sourceLevel(cfg.routing.mix_in[ch]);
    if (db == null) return null;
    if (cfg.prefs.meter_mode === "post") {
      const mix = cfg.mixes[k2], st = mix.strips[ch];
      const anySolo = mix.strips.some((s) => s.solo);
      if (mix.mute || st.mute || (anySolo && !st.solo) || st.gain <= MIN_DB) return -120;
      db += st.gain + mix.master;
    }
    return db;
  }
  return null;
}
function collectMeters() {
  meterEls.length = 0;
  for (const el of $$(".bar[data-mk]")) meterEls.push(el);
}
/* Meter animation. The server sends levels at 20 Hz, so ~30 frames a second is plenty for the fall-off;
   styles are written only when they change, the peak line moves with a transform (no layout),
   and meters scrolled out of view are skipped. */
const METER_FRAME_MS = 33;
let meterLast = 0;
const meterSeen = new WeakMap();
const meterIO = "IntersectionObserver" in window
  ? new IntersectionObserver((es) => { for (const e of es) meterSeen.set(e.target, e.isIntersecting); })
  : null;
function tickMeters(now) {
  requestAnimationFrame(tickMeters);
  if (now - meterLast < METER_FRAME_MS) return;
  meterLast = now;
  const hold = (S.cfg?.prefs?.clip_hold ?? 3) * 1000;
  const release = S.cfg?.prefs?.meter_release ?? 36;     // dB/s fall-off, 0 = none
  const mobile = MOBILE.matches;
  for (const el of meterEls) {
    if (!el.isConnected) continue;
    let st = peakState.get(el);
    if (!st) {
      st = { peak: 0, peakT: 0, clipT: -1e9, mask: el.lastChild, peakEl: el.children[1], clipEl: el.firstChild, inOp: !!el.closest("#op-meter"), disp: -120, t: now, mt: "", pt: "", clip: false };
      peakState.set(el, st);
      if (meterIO) { meterSeen.set(el, true); meterIO.observe(el); }
    }
    const v = meterValue(el.dataset.mk);
    const dt = Math.min(0.25, (now - st.t) / 1000);
    st.t = now;
    const target = v ?? -120;
    // ballistics: instant attack, linear fall-off in dB
    st.disp = release <= 0 || target >= st.disp ? target : Math.max(target, st.disp - release * dt);
    if (v != null && v >= -0.2) st.clipT = now;
    if (meterSeen.get(el) === false) continue;           // off screen: keep the state, skip the drawing
    const p = meterPos(st.disp);
    const mt = mobile && st.inOp ? `scaleX(${(1 - p).toFixed(3)})` : `scaleY(${(1 - p).toFixed(3)})`;
    if (mt !== st.mt) { st.mask.style.transform = mt; st.mt = mt; }
    if (p >= st.peak || now - st.peakT > 1500) { st.peak = p; st.peakT = now; }
    const pt = st.peak > 0.01 ? `translateY(${((1 - st.peak) * 100).toFixed(1)}%)` : "translateY(100%)";
    if (pt !== st.pt) { st.peakEl.style.transform = pt; st.pt = pt; }
    const clip = now - st.clipT < hold;
    if (clip !== st.clip) { st.clipEl.classList.toggle("on", clip); st.clip = clip; }
  }
}

/* ------------------------------------------------------------------ controls */
function faderHTML(id, db) {
  const p = dbToPos(db);
  return `<div class="fader" data-f="${id}" style="--p:${p.toFixed(4)}"><div class="track"><div class="glow"></div></div><div class="zero" style="top:calc(10px + ${(1 - dbToPos(0))} * (100% - 20px))"></div><div class="mover"><div class="thumb"></div></div></div>`;
}
function panHTML(id, v) {
  return `<div class="hslider" data-p="${id}" title="Pan"><div class="track"></div><div class="center"></div><div class="knob" style="left:calc(4px + ${(v + 1) / 2} * (100% - 8px))"></div></div>`;
}
function getCtl(id) {
  const [t, k, ch] = id.split(":").map((x, i) => (i ? +x : x));
  const cfg = S.cfg;
  if (t === "g") return cfg.mixes[k].strips[ch].gain;
  if (t === "m") return cfg.mixes[k].master;
  if (t === "p") return cfg.mixes[k].strips[ch].pan;
  if (t === "lv") return cfg.monitor.level;
}
function setCtl(id, v, send = true) {
  const [t, k, ch] = id.split(":").map((x, i) => (i ? +x : x));
  const cfg = S.cfg;
  if (t === "g") {
    const base = ch & ~1, chans = cfg.channels[base].link ? [base, base + 1] : [ch];
    for (const c of chans) cfg.mixes[k].strips[c].gain = v;
    if (send) cmd({ op: "strip", mix: k, ch, field: "gain", value: v }, id);
  } else if (t === "m") {
    cfg.mixes[k].master = v;
    if (send) cmd({ op: "mix", mix: k, field: "master", value: v }, id);
  } else if (t === "p") {
    cfg.mixes[k].strips[ch].pan = v;
    if (send) cmd({ op: "strip", mix: k, ch, field: "pan", value: v }, id);
  } else if (t === "lv") {
    v = Math.min(0, v);                       // monitor level tops out at 0 dB
    cfg.monitor.level = v;
    if (send) cmd({ op: "monitor", field: "level", value: v }, id);
    for (const el of $$(".lv-num")) el.textContent = fmtDb(v);
    $("#op-vol").textContent = fmtDb(v);
  }
  for (const el of $$(`[data-f="${id}"]`)) {
    el.style.setProperty("--p", dbToPos(v).toFixed(4));
    const val = el.closest(".strip")?.querySelector(".val");
    if (val) val.textContent = fmtDb(v);
  }
  for (const el of $$(`[data-p="${id}"]`)) el.querySelector(".knob").style.left = `calc(4px + ${(v + 1) / 2} * (100% - 8px))`;
}

/* ---- MIDI learn ---- */
function learn(target, el) {
  if (!target || target === "x") return;
  $$(".learning").forEach((x) => x.classList.remove("learning"));
  if (el) el.classList.add("learning");
  S.ctl.learn = target;
  cmd({ op: "learn", target });
  renderBanner();
}
function setLearnMode(on) {
  S.learnMode = on;
  document.body.classList.toggle("learn-mode", on);
  if (!on) { cmd({ op: "learn_cancel" }); $$(".learning").forEach((x) => x.classList.remove("learning")); }
  renderBanner();
}
function boundTargets() {
  const c = S.cfg.controls, set = new Set();
  for (const b of Object.values(c.midi.map)) set.add(b.target);
  for (const b of Object.values(c.keys)) set.add(b.target);
  return set;
}
function markBound() {
  const set = boundTargets();
  for (const el of $$("[data-f], [data-p], [data-learn]")) {
    const t = el.dataset.f || el.dataset.p || el.dataset.learn;
    el.classList.toggle("bound", set.has(t));
  }
}

let lastTap = { id: null, t: 0 };
function onPointerDown(e) {
  const talk = e.target.closest('[data-mon="talk"]');
  if (talk && !talk.disabled && !S.learnMode && S.cfg.talkback.mode === "momentary") {
    e.preventDefault();
    cmd({ op: "talkback", field: "on", value: true });
    talk.classList.add("on");
    const release = () => {
      cmd({ op: "talkback", field: "on", value: false });
      talk.classList.remove("on");
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", release);
    };
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", release);
    return;
  }
  const f = e.target.closest(".fader, .hslider");
  if (f?.classList.contains("readonly") && f.dataset.f === "knob" && S.cfg.prefs.auto_sw !== false && !S.learnMode) {
    f.classList.remove("readonly", "grab");
    f.dataset.f = "lv";
    S.cfg.monitor.level = Math.max(MIN_DB, Math.round((S.info.knob_db ?? S.cfg.monitor.level) * 2) / 2);
    toast("Volume taken over in software");
  }
  if (!f || f.classList.contains("readonly")) return;
  e.preventDefault();
  const isF = f.classList.contains("fader");
  const id = isF ? f.dataset.f : f.dataset.p;
  if (S.learnMode) { learn(id, f); return; }
  const now = performance.now();
  if (lastTap.id === id && now - lastTap.t < 320 && id !== "lv") {   // double tap: reset (never on speaker level)
    setCtl(id, 0);
    lastTap = { id: null, t: 0 };
    return;
  }
  lastTap = { id, t: now };
  const start = isF ? dbToPos(getCtl(id)) : getCtl(id);
  const size = isF ? f.clientHeight - 20 : f.clientWidth - 8;
  const x0 = e.clientX, y0 = e.clientY;
  f.setPointerCapture(e.pointerId);
  f.classList.add("active");
  S.drag = true;
  const move = (ev) => {
    const fine = ev.shiftKey || ev.ctrlKey ? 0.25 : 1;
    if (isF) {
      const p = Math.max(0, Math.min(1, start - ((ev.clientY - y0) / size) * fine));
      const db = posToDb(p);
      if (db !== getCtl(id)) setCtl(id, db);
    } else {
      let v = Math.max(-1, Math.min(1, start + ((ev.clientX - x0) / size) * 2 * fine));
      v = Math.abs(v) < 0.04 ? 0 : Math.round(v * 100) / 100;
      if (v !== getCtl(id)) setCtl(id, v);
    }
  };
  const up = () => {
    f.removeEventListener("pointermove", move);
    f.removeEventListener("pointerup", up);
    f.removeEventListener("pointercancel", up);
    f.classList.remove("active");
    S.drag = false;
    flush().then(() => { if (S.pendingRender && !S.drag) { S.pendingRender = false; render(); } });
  };
  f.addEventListener("pointermove", move);
  f.addEventListener("pointerup", up);
  f.addEventListener("pointercancel", up);
}
function onWheel(e) {
  const f = e.target.closest(".fader, .hslider");
  if (!f || S.learnMode) return;
  e.preventDefault();
  const isF = f.classList.contains("fader"), id = isF ? f.dataset.f : f.dataset.p;
  const cur = getCtl(id), dir = e.deltaY < 0 ? 1 : -1;
  if (isF) setCtl(id, Math.max(MIN_DB, Math.min(MAX_DB, cur <= MIN_DB && dir > 0 ? -60 : posToDb(dbToPos(cur) + dir * 0.01))));
  else setCtl(id, Math.max(-1, Math.min(1, Math.round((cur + dir * 0.05) * 100) / 100)));
}

/* ------------------------------------------------------------------ modal / toast */
function openModal(html) {
  const m = $("#modal"), c = $(".modal-card", m);
  c.innerHTML = html;
  m.hidden = false;
  const first = c.querySelector("input.txt, select, button.primary");
  if (first && matchMedia("(pointer:fine)").matches) first.focus();
  return c;
}
function closeModal() { $("#modal").hidden = true; $(".modal-card").innerHTML = ""; if (S.pendingRender && !S.drag) { S.pendingRender = false; render(); } }
function askText(title, value = "", ok = "Save") {
  return new Promise((res) => {
    const c = openModal(`<h3>${esc(title)}</h3><input class="txt" maxlength="40" value="${esc(value)}"><div class="modal-actions"><button class="btn" data-x="cancel">Cancel</button><button class="btn primary" data-x="ok">${esc(ok)}</button></div>`);
    const inp = $("input", c);
    inp.focus(); inp.select();
    const done = (v) => { closeModal(); res(v); };
    c.onclick = (e) => { const x = e.target.closest("[data-x]")?.dataset.x; if (x === "ok") done(inp.value.trim()); if (x === "cancel") done(null); };
    inp.onkeydown = (e) => { if (e.key === "Enter") done(inp.value.trim()); };
  });
}
function confirmBox(title, text, ok = "OK") {
  return new Promise((res) => {
    const c = openModal(`<h3>${esc(title)}</h3><p class="muted">${text}</p><div class="modal-actions"><button class="btn" data-x="cancel">Cancel</button><button class="btn primary" data-x="ok">${esc(ok)}</button></div>`);
    c.onclick = (e) => { const x = e.target.closest("[data-x]")?.dataset.x; if (x) { closeModal(); res(x === "ok"); } };
  });
}
let toastT;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = err ? "err" : ""; t.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => (t.hidden = true), 3200);
}

/* ------------------------------------------------------------------ chrome */
function renderChrome() {
  const i = S.info;
  $("#dc-rate").textContent = i.sample_rate ? `${i.sample_rate / 1000} kHz` : "–";
  const dot = $("#dc-dot");
  dot.className = "dot " + (!i.connected ? "bad" : i.sync ? "ok" : "warn");
  dot.title = !i.connected ? "Device not connected" : i.sync ? "Clock locked" : "Clock not locked";
  $$("#nav button").forEach((b) => b.classList.toggle("on", b.dataset.view === S.view));
  const p = S.cfg?.preset;
  $("#preset-badge").innerHTML = p?.name ? `Preset<br><b>${esc(p.name)}${p.dirty ? " *" : ""}</b>` : `<span class="muted">No preset</span>`;
  $("#preset-chip").innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M6 3h9l4 4v14H6z"/><path d="M9 13h7M9 17h7"/></svg><span>${p?.name ? esc(p.name) + (p.dirty ? " *" : "") : "Presets"}</span>`;
  if (S.model) $(".dc-name").textContent = S.model.name.replace(/^Scarlett /, "");
  const wOff = S.cfg?.watcher?.active === false;
  $("#nav [data-view=watcher]").hidden = wOff;
  if (wOff && S.view === "watcher") S.view = "settings";
  const addr = $("#side-addr"), u = S.urls?.[0];
  addr.hidden = !u;
  if (u && addr.getAttribute("href") !== u) { addr.href = u; const hp = u.replace(/^http:\/\//, "").replace(/\/$/, "").split(":");
    addr.innerHTML = `<small>Phone</small>${esc(hp[0])}<br>:${esc(hp[1] || "")}`; }
  const th = themeOf(S.cfg?.theme);
  applyTheme(th.id);
  $("#theme-chip").innerHTML = `${swatch(th.id)}<span>${th.name}</span>`;
  renderBanner();
  renderOutputsPanel();
}
function renderBanner() {
  const b = $("#banner");
  let msg = "", cls = "";
  if (!S.online) { msg = "No connection to the server — retrying…"; cls = "err"; }
  else if (!S.info.connected) { msg = `Device unavailable${S.info.error ? ` (${esc(S.info.error)})` : ""}. Changes are kept and sent when it reconnects.`; }
  else if (S.info.pending) { msg = "Some changes are waiting to be sent to the device."; }
  if (S.learnMode) {
    const waiting = S.ctl.learn ? `Waiting for MIDI for <b>${esc(targetLabel(S.ctl.learn))}</b> — move a control on your device.` : "Click a fader, pan or button, then move a control on your MIDI device.";
    msg = `<span class="learn-dot"></span><b>MIDI learn:</b> ${waiting} <button class="btn" data-act="learn-off">Done</button>` + (msg ? `<br>${msg}` : "");
    cls = "learn";
  }
  b.hidden = !msg; b.className = cls; b.innerHTML = msg;
}
function renderOutputsPanel() {
  if (!S.cfg) return;
  const mon = S.cfg.monitor, tb = S.cfg.talkback;
  const seg = $("#op-mainalt"), sets = mon.speaker_sets || [];
  seg.hidden = !mon.speaker_switching || sets.length < 2;
  seg.innerHTML = sets.map((st, i) => `<button data-set="${i}" class="${i === mon.speaker_set ? "on" : ""}" title="${esc(st.pairs.map((p) => OUT_PAIR_NAMES[p]).join(", ") || "no outputs")}">${esc(st.name)}</button>`).join("");
  const act = sets[mon.speaker_set];
  $("#op-sub").textContent = mon.speaker_switching && act ? `${act.name}: ${act.pairs.map((p) => OUT_PAIR_NAMES[p]).join(", ") || "—"}` : "Output 1-2";
  for (const k of ["mono", "mute", "dim", "l_mute", "r_mute"]) $$(`[data-mon="${k}"]`).forEach((b) => b.classList.toggle("on", mon[k]));
  const talk = $('[data-mon="talk"]');
  talk.classList.toggle("on", tb.on);
  talk.textContent = tb.mode === "momentary" ? "Push to talk" : "Talk";
  talk.classList.toggle("ptt", tb.mode === "momentary");
  talk.disabled = !tb.mixes.length && !S.learnMode;
  talk.title = tb.mixes.length ? `Talkback: ${chanLabel(tb.channel)} → ${tb.mixes.map(mixName).join(", ")}` : "Set the talkback destinations in Settings";
  const sw = !mon.hw_control;
  $("#op-hwsw").hidden = !hwMonitor();
  $('#op-hwsw [data-mon="hw"]').classList.toggle("on", !sw);
  $('#op-hwsw [data-mon="sw"]').classList.toggle("on", sw);
  const om = $("#op-meter");
  const knobEl = $(".fader.readonly", om);
  if (!sw && knobEl) moveKnobFaders();                 // knob moved: slide the existing thumb (animated)
  else if (!S.drag || !om.firstChild) {
    om.innerHTML = meterHTML(["mon:0", "mon:1"]) + (sw ? faderHTML("lv", mon.level) : knobFaderHTML());
    collectMeters();
  }
  const kd = S.info.knob_db;
  $("#op-level").innerHTML = sw ? `Level <b class="lv-num">${fmtDb(mon.level)}</b> dB` : `Knob <b>${kd == null ? "–" : kd <= -127 ? "-∞" : kd.toFixed(1)}</b> dB`;
  const vol = $("#op-vol");
  vol.textContent = sw ? fmtDb(mon.level) : kd == null ? "Vol" : kd <= -127 ? "-∞" : kd.toFixed(0);
  vol.classList.toggle("sw", sw);
  vol.title = sw ? "Monitor level (software)" : "Volume set by the Monitor knob";
  markBound();
}
/* read-only fader showing the front-panel Monitor knob (knob mode) */
function knobPos() {
  const kd = S.info.knob_db;
  return dbToPos(kd == null || kd <= -127 ? MIN_DB : kd);
}
function moveKnobFaders() {
  for (const f of $$(".fader.readonly")) f.style.setProperty("--p", knobPos().toFixed(4));
}
function knobFaderHTML() {
  const kd = S.info.knob_db;
  return faderHTML("knob", kd == null ? MIN_DB : kd <= -127 ? MIN_DB : kd).replace('class="fader"', S.cfg.prefs.auto_sw !== false
    ? 'class="fader readonly grab" title="Front-panel Monitor knob. Drag to take over the volume in software."'
    : 'class="fader readonly" title="Front-panel Monitor knob"');
}
function volModal() {
  const mon = S.cfg.monitor, sw = !mon.hw_control;
  const tbtn = (k, label, cls) => `<button class="tbtn ${cls} ${mon[k] ? "on" : ""}" data-mon="${k}">${label}</button>`;
  const c = openModal(`<h3>Monitor</h3>
    ${hwMonitor() ? `<div class="seg"><button data-mon="hw" class="${sw ? "" : "on"}">Knob</button><button data-mon="sw" class="${sw ? "on" : ""}">Software</button></div>` : ""}
    ${sw ? `<div class="lv-modal">${faderHTML("lv", mon.level)}${meterHTML(["mon:0", "mon:1"])}</div><div class="lv-val"><span class="lv-num">${fmtDb(mon.level)}</span> dB</div>`
         : `<div class="lv-modal">${knobFaderHTML()}${meterHTML(["mon:0", "mon:1"])}</div><p class="lv-val hw">Knob ${S.info.knob_db == null ? "–" : S.info.knob_db.toFixed(1) + " dB"} — the Monitor knob on the device sets the volume. Switch to “Software” to set it here (it starts from the knob position).</p>`}
    <div class="lr-row">${tbtn("l_mute", "L Mute", "mute")}${tbtn("r_mute", "R Mute", "mute")}</div>
    <div class="lr-row">${tbtn("mono", "Mono", "mono")}${tbtn("mute", "Mute", "mute")}${tbtn("dim", "Dim", "dim")}</div>
    <p class="hint">Affects: ${controlledPairs().map((p) => OUT_PAIR_NAMES[p]).join(", ") || "no outputs (Settings → Monitor)"}</p>
    <div class="modal-actions"><button class="btn primary" data-x="close">Done</button></div>`);
  collectMeters();
  markBound();
  c.onclick = (e) => { if (e.target.closest("[data-x]")) closeModal(); };
}
function controlledPairs() { return ANALOG_PAIRS().filter((p) => S.cfg.monitor.controlled[2 * p]); }

/* ------------------------------------------------------------------ views */
function render() {
  if (!S.cfg) return;
  renderChrome();
  $("#view-title").textContent = VIEW_TITLES[S.view] || "";
  const v = $("#view"), extra = $("#top-extra");
  extra.innerHTML = "";
  const fn = { mixer: viewMixer, routing: viewRouting, inputs: viewInputs, meters: viewMeters, watcher: viewWatcher, presets: viewPresets, settings: viewSettings, about: viewAbout }[S.view] || viewMixer;
  const scroll = { x: $(".strips")?.scrollLeft, y: v.scrollTop };
  const openDetails = $$("details[open]", v).map((d) => d.dataset.k);
  v.classList.toggle("fill", S.view === "mixer");
  fn(v, extra);
  for (const k of openDetails) { const d = $(`details[data-k="${k}"]`, v); if (d) d.open = true; }
  if ($(".strips") && scroll.x != null) $(".strips").scrollLeft = scroll.x;
  v.scrollTop = scroll.y;
  $("#op-meter").innerHTML = "";
  renderOutputsPanel();
  collectMeters();
  markBound();
  if (S.ctl.learn) for (const el of $$(`[data-f="${S.ctl.learn}"], [data-p="${S.ctl.learn}"], [data-learn="${S.ctl.learn}"]`)) el.classList.add("learning");
}

/* ---- mixer ---- */
function destinationsOf(k) {
  const outs = S.cfg.routing.outputs, res = [];
  for (let p = 0; p < OUT_PAIR_NAMES.length; p++) if (outs[2 * p] === S.model.mix_base + 2 * k || outs[2 * p + 1] === S.model.mix_base + 2 * k + 1) res.push(p);
  return res;
}
function viewMixer(v, extra) {
  const cfg = S.cfg, k = Math.min(S.mix, cfg.mixes.length - 1), mix = cfg.mixes[k];
  extra.innerHTML = `<div class="tabs">${cfg.mixes.map((m, i) => `<button data-act="tab-mix" data-k="${i}" class="${i === k ? "on" : ""}"><i class="swatch" style="background:${esc(m.color)}"></i>${esc(m.name)}</button>`).join("")}</div>
    <button class="btn" data-act="channels"><svg aria-hidden="true" viewBox="0 0 24 24" style="vertical-align:-4px"><circle cx="9" cy="12" r="5"/><circle cx="15" cy="12" r="5"/></svg> Channels</button>
    <button class="btn icon" data-act="layout" title="Fader size"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 12h16M7 9l-3 3 3 3M17 9l3 3-3 3M12 4v4M12 16v4"/></svg></button>
    <button class="btn icon" data-act="mixmenu" title="Mix options"><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/></svg></button>`;
  const dests = destinationsOf(k);
  const mon = cfg.monitor;
  let strips = "";
  for (let ch = 0; ch < 18; ch++) {
    const base = ch & ~1, linked = cfg.channels[base].link;
    if (linked && ch !== base) continue;
    if (cfg.channels[ch].hidden) continue;
    const st = mix.strips[ch];
    const src = cfg.routing.mix_in[ch], off = src === S.model.off && (!linked || cfg.routing.mix_in[ch + 1] === S.model.off);
    const label = linked ? linkedLabel(base) : chanLabel(ch);
    const sub = linked ? `Ch ${base + 1}-${base + 2}` : `Ch ${ch + 1}`;
    const mkeys = linked ? [`ch:${k}:${base}:0`, `ch:${k}:${base + 1}:1`] : [`ch:${k}:${ch}:0`];
    const pfl = cfg.channels[linked ? base : ch].pfl;
    const linkBtn = ch % 2 === 0
      ? `<button class="linkbtn ${linked ? "on" : ""}" data-act="link" data-ch="${base}" title="${linked ? `Unlink channels ${base + 1}-${base + 2}` : `Link with channel ${base + 2} as a stereo pair`}"><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="9" cy="12" r="5"/><circle cx="15" cy="12" r="5"/></svg></button>` : "";
    strips += `<div class="strip ${linked ? "stereo" : ""} ${off ? "off" : ""}">
      <div class="sname" data-act="rename-ch" data-ch="${ch}" title="Click to rename" style="border-bottom-color:${mix.color}">${linkBtn}<small>${sub}</small>${cfg.channels[linked ? base : ch].name ? `<span class="sn">${esc(label)}</span>` : ""}
        <select class="srcsel" data-route="mix_in:${linked ? base : ch}:${linked ? 1 : 0}" title="Source of this mixer channel">${linked ? stereoInputOptions(src) : monoOptions(src, false)}</select></div>
      <div class="pan">${panHTML(`p:${k}:${linked ? base : ch}`, linked ? mix.strips[base].pan : st.pan)}</div>
      <div class="fz">${faderHTML(`g:${k}:${ch}`, st.gain)}${meterHTML(mkeys, hasSourceMeter(src) ? "" : "na")}${scaleHTML()}</div>
      <div class="val">${fmtDb(st.gain)}</div>
      <div class="ms"><button class="m ${st.mute ? "on" : ""}" data-act="mute" data-ch="${ch}" data-learn="mute:${k}:${ch}">M</button><button class="s ${st.solo ? "on" : ""}" data-act="solo" data-ch="${ch}" data-learn="solo:${k}:${ch}">S</button></div>
      <div class="ms"><button class="p ${pfl ? "on" : ""}" data-act="pfl" data-ch="${ch}" data-learn="pfl:${ch}" title="Pre-fader listen: hear this channel before its fader on the main outputs">PFL</button></div>
    </div>`;
  }
  const notes = [mon.dim && "Dim", mon.mute && "Mute", mon.mono && "Mono"].filter(Boolean);
  const monNote = notes.length && dests.includes(0) ? `<span class="chip warnchip">${notes.join(" + ")} on</span>` : "";
  v.innerHTML = `<div class="mix-head"><div class="routed">Routed to →
      ${dests.length ? dests.map((p) => `<button class="chip" data-act="routed-edit">${OUT_PAIR_NAMES[p]}${p === 0 ? " (Main)" : ""}</button>`).join("") : `<span class="muted">No outputs assigned</span>`}
      <button class="btn icon ghost" data-act="routed-edit" title="Edit destinations"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg></button>${monNote}</div></div>
    <div class="strips">${strips}
      <div class="strip master">
        <div class="sname" data-act="mixmenu" style="border-bottom-color:${mix.color}"><span class="sn">${esc(mix.name)}</span><small>Mix master</small></div>
        <div class="pan" style="visibility:hidden">${panHTML("x", 0)}</div>
        <div class="fz">${faderHTML(`m:${k}`, mix.master)}${meterHTML([`mix:${2 * k}`, `mix:${2 * k + 1}`])}${scaleHTML()}</div>
        <div class="val">${fmtDb(mix.master)}</div>
        <div class="ms"><button class="m wide ${mix.mute ? "on" : ""}" data-act="mixmute" data-learn="mixmute:${k}">Mute</button></div>
        <div class="ms"><button class="p wide" data-act="copyto-menu" title="Copy this mix's settings to another mix">Copy to…</button></div>
      </div>
    </div>
    ${mix.strips.some((s) => s.solo) ? `<p class="hint">Solo is active — <button class="btn ghost" data-act="clear-solo">clear solo</button></p>` : ""}
    ${cfg.channels.some((c) => c.pfl) ? `<p class="hint">PFL is active — the main outputs play only the PFL channels (pre-fader). <button class="btn ghost" data-act="clear-pfl">PFL off</button></p>` : ""}`;
  applyLayout();
}

/* ---- strip size (stored per device) ---- */
function layoutPrefs() {
  return { w: +localGet("stripW", 0) || 0, fit: localGet("stripFit", "0") === "1", h: +localGet("stripH", 0) || 0 };
}
function applyLayout() {
  const L = layoutPrefs(), strips = $(".strips"), root = document.documentElement;
  if (!strips) return;
  let w = L.w;
  if (L.fit) {
    const els = $$(".strip", strips);
    const weight = els.reduce((a, el) => a + (el.classList.contains("stereo") ? 1.28 : el.classList.contains("master") ? 1.3 : 1), 0);
    const gap = 8 * Math.max(0, els.length - 1);
    w = Math.max(40, Math.floor((strips.clientWidth - gap - 2) / Math.max(1, weight)));
  }
  if (w) root.style.setProperty("--strip-w", `${w}px`); else root.style.removeProperty("--strip-w");
  strips.classList.toggle("narrow", !!w && w < 72);
  strips.classList.toggle("tiny", !!w && w < 54);
  if (L.h) { strips.style.height = `${L.h}px`; strips.style.flex = "none"; strips.style.maxHeight = "none"; }
  else { strips.style.height = strips.style.flex = strips.style.maxHeight = ""; }
}
function layoutEditor() {
  const L = layoutPrefs();
  const c = openModal(`<h3>Fader size</h3>
    <div class="set-row"><label class="k" for="lw">Channel width</label><div class="v"><input id="lw" type="range" min="40" max="170" value="${L.w || 92}" ${L.fit ? "disabled" : ""}><span class="kv" id="lwv">${L.fit ? "fit" : L.w ? L.w + " px" : "auto"}</span></div></div>
    <label class="check"><input type="checkbox" id="lfit" ${L.fit ? "checked" : ""}> Fit to screen width (all channels visible)</label>
    <div class="set-row"><label class="k" for="lh">Fader height</label><div class="v"><input id="lh" type="range" min="240" max="1100" step="10" value="${L.h || 520}" ${L.h ? "" : "disabled"}><span class="kv" id="lhv">${L.h ? L.h + " px" : "auto"}</span></div></div>
    <label class="check"><input type="checkbox" id="lhauto" ${L.h ? "" : "checked"}> Automatic height (fill the screen)</label>
    <p class="hint">Stored separately on each device.</p>
    <div class="modal-actions"><button class="btn" data-x="reset">Defaults</button><button class="btn primary" data-x="ok">Done</button></div>`);
  const upd = () => {
    const fit = $("#lfit", c).checked, hauto = $("#lhauto", c).checked;
    $("#lw", c).disabled = fit; $("#lh", c).disabled = hauto;
    localSet("stripFit", fit ? "1" : "0");
    if (!fit) localSet("stripW", $("#lw", c).value);
    localSet("stripH", hauto ? 0 : $("#lh", c).value);
    $("#lwv", c).textContent = fit ? "fit" : `${$("#lw", c).value} px`;
    $("#lhv", c).textContent = hauto ? "auto" : `${$("#lh", c).value} px`;
    applyLayout();
  };
  c.oninput = upd; c.onchange = upd;
  c.onclick = (e) => {
    const x = e.target.closest("[data-x]")?.dataset.x;
    if (x === "reset") { localSet("stripW", 0); localSet("stripFit", "0"); localSet("stripH", 0); applyLayout(); closeModal(); }
    if (x === "ok") closeModal();
  };
}
window.addEventListener("resize", () => { if (S.view === "mixer") applyLayout(); });

function routedEditor() {
  const k = S.mix, outs = S.cfg.routing.outputs, mb = S.model.mix_base;
  const rows = OUT_PAIR_NAMES.map((n, p) => {
    const cur = outs[2 * p], other = cur >= mb && cur < S.model.off && (cur - mb) >> 1 !== k ? mixName((cur - mb) >> 1) : null;
    const on = cur === mb + 2 * k;
    const ss = S.cfg.monitor.speaker_switching && p === 1;
    return `<label class="dest-row"><input type="checkbox" value="${p}" ${on ? "checked" : ""} ${ss ? "disabled" : ""}><span class="grow">${n}${OUT_PAIR_SUB[p] ? ` <small>(${OUT_PAIR_SUB[p]})</small>` : ""}</span>${ss ? "<small>Alt (speaker switching)</small>" : other ? `<small>now: ${esc(other)}</small>` : !on && cur !== S.model.off ? `<small>now: ${esc(pairName(cur))}</small>` : ""}</label>`;
  }).join("");
  const c = openModal(`<h3>${esc(mixName(k))} → outputs</h3><p class="hint">Each output plays one source. Ticking an output that plays another mix replaces its routing.</p><div>${rows}</div><div class="modal-actions"><button class="btn" data-x="cancel">Cancel</button><button class="btn primary" data-x="ok">Apply</button></div>`);
  c.onclick = (e) => {
    const x = e.target.closest("[data-x]")?.dataset.x;
    if (x === "ok") { cmd({ op: "mix_destinations", mix: k, pairs: $$("input:checked", c).map((i) => +i.value) }); closeModal(); }
    if (x === "cancel") closeModal();
  };
}
function channelsEditor() {
  const cfg = S.cfg;
  let pairs = "";
  for (let b = 0; b < 18; b += 2) {
    pairs += `<label class="dest-row"><input type="checkbox" data-link="${b}" ${cfg.channels[b].link ? "checked" : ""}><span class="grow">Channels ${b + 1}-${b + 2}</span><small>${esc(srcName(cfg.routing.mix_in[b]))} / ${esc(srcName(cfg.routing.mix_in[b + 1]))}</small></label>`;
  }
  let vis = "";
  for (let ch = 0; ch < 18; ch++) vis += `<label class="dest-row"><input type="checkbox" data-show="${ch}" ${cfg.channels[ch].hidden ? "" : "checked"}><span class="grow">${ch + 1}. ${esc(chanLabel(ch))}</span></label>`;
  const c = openModal(`<h3>Mixer channels</h3><h2 class="sec">Stereo pairs</h2>${pairs}<h2 class="sec">Visible channels</h2>${vis}<p class="hint">Change what feeds each mixer channel in Routing → Mixer inputs.</p><div class="modal-actions"><button class="btn primary" data-x="ok">Done</button></div>`);
  c.onchange = (e) => {
    const t = e.target;
    if (t.dataset.link != null) cmd({ op: "channel", ch: +t.dataset.link, field: "link", value: t.checked });
    if (t.dataset.show != null) cmd({ op: "channel", ch: +t.dataset.show, field: "hidden", value: !t.checked });
  };
  c.onclick = (e) => { if (e.target.closest("[data-x]")) closeModal(); };
}
function mixMenu() {
  const k = S.mix, mix = S.cfg.mixes[k];
  const c = openModal(`<h3>${esc(mix.name)}</h3>
    <h2 class="sec" style="margin-top:0">Copy this mix to</h2>
    <div class="copyto">${S.cfg.mixes.map((m, j) => j === k ? "" : `<button class="btn" data-copyto="${j}"><i class="swatch" style="background:${esc(m.color)}"></i>${esc(m.name)}</button>`).join("")}</div>
    <h2 class="sec">Mix</h2>
    <div class="menu-list"><button data-x="rename">Rename</button><button data-x="copy">Copy mix settings</button>
    <button data-x="paste" ${S.clipboardMix == null || S.clipboardMix === k ? "disabled style='opacity:.4'" : ""}>Paste settings${S.clipboardMix != null ? ` from ${esc(mixName(S.clipboardMix))}` : ""}</button></div>
    <h2 class="sec">Colour</h2><div class="colors">${MIX_COLORS.map((col) => `<button data-color="${col}" class="${col === mix.color ? "on" : ""}" style="background:${col}"></button>`).join("")}</div>
    <div class="modal-actions"><button class="btn" data-x="close">Close</button></div>`);
  c.onclick = async (e) => {
    const to = e.target.closest("[data-copyto]")?.dataset.copyto;
    if (to != null) { closeModal(); copyMixTo(k, +to); return; }
    const col = e.target.closest("[data-color]")?.dataset.color;
    if (col) { cmd({ op: "mix", mix: k, field: "color", value: col }); closeModal(); return; }
    const x = e.target.closest("[data-x]")?.dataset.x;
    if (!x) return;
    closeModal();
    if (x === "rename") { const n = await askText("Mix name", mix.name); if (n) cmd({ op: "mix", mix: k, field: "name", value: n }); }
    if (x === "copy") { S.clipboardMix = k; toast(`Copied ${mix.name}`); }
    if (x === "paste" && S.clipboardMix != null) cmd({ op: "mix", mix: k, field: "paste", value: S.clipboardMix });
  };
}

async function copyMixTo(from, to) {
  if (!(await confirmBox(`Copy ${mixName(from)} to ${mixName(to)}?`, `All fader, pan, mute and solo settings of <b>${esc(mixName(to))}</b> will be replaced with those of <b>${esc(mixName(from))}</b>. Routing and the mix name stay as they are.`, "Copy"))) return;
  await cmdNow({ op: "mix", mix: to, field: "paste", value: from });
  toast(`${mixName(from)} copied to ${mixName(to)}`);
}
function copyToMenu() {
  const k = S.mix;
  const c = openModal(`<h3>Copy ${esc(mixName(k))} to</h3><div class="copyto">${S.cfg.mixes.map((m, j) => j === k ? "" : `<button class="btn" data-copyto="${j}"><i class="swatch" style="background:${esc(m.color)}"></i>${esc(m.name)}</button>`).join("")}</div><div class="modal-actions"><button class="btn" data-x="close">Cancel</button></div>`);
  c.onclick = (e) => {
    const to = e.target.closest("[data-copyto]")?.dataset.copyto;
    if (to != null) { closeModal(); copyMixTo(k, +to); return; }
    if (e.target.closest("[data-x]")) closeModal();
  };
}

/* ---- themes (saved with presets) ---- */
const THEMES = [
  { id: "graphite", name: "Graphite", sub: "Square, hairlines, mono readouts", bar: "#1d1f22", sw: ["#2a2c2f", "#45484d", "#e7b071"] },
  { id: "midnight", name: "Midnight", sub: "Machined parts, gold-lit faders", bar: "#0b0f18", sw: ["#141b29", "#26304a", "#e7b071"] },
  { id: "redline", name: "Redline", sub: "Darkroom under a red safelight", bar: "#140f0b", sw: ["#1a1410", "#332a24", "#e0503a"] },
  { id: "daylight", name: "Daylight", sub: "Warm paper, moulded keys", bar: "#f6f3ec", sw: ["#fbf9f4", "#dcefe4", "#1e8a5a"] },
];
function themeOf(id) { return THEMES.find((t) => t.id === id) || THEMES[0]; }
function applyTheme(id) {
  const t = themeOf(id), root = document.documentElement;
  if (root.dataset.skin !== t.id) root.dataset.skin = t.id;
  const m = document.querySelector('meta[name="theme-color"]');
  if (m && m.content !== t.bar) m.content = t.bar;
  if (localGet("skin") !== t.id) localSet("skin", t.id);
}
function swatch(id) {
  const t = themeOf(id);
  return `<i class="swatch" aria-hidden="true" style="--s1:${t.sw[0]};--s2:${t.sw[1]};--s3:${t.sw[2]}"></i>`;
}
function themeButtons() {
  return `<div class="themes">${THEMES.map((t) => `<button class="theme-opt ${t.id === themeOf(S.cfg.theme).id ? "on" : ""}" data-theme-pick="${t.id}">${swatch(t.id)}<span><b>${t.name}</b><small>${t.sub}</small></span></button>`).join("")}</div>`;
}
async function pickTheme(id) {
  applyTheme(id);
  $$("[data-theme-pick]").forEach((b) => b.classList.toggle("on", b.dataset.themePick === id));
  try { await cmdNow({ op: "theme", value: id }); } catch (err) { toast(err.message, true); }
}
function themeQuick() {
  const c = openModal(`<h3>Theme</h3>${themeButtons()}
    <p class="hint">The theme is stored with presets: saving a preset keeps it, loading a preset switches to it.</p>
    <div class="modal-actions"><button class="btn" data-x="close">Done</button></div>`);
  c.onclick = (e) => { if (e.target.closest("[data-x]")) closeModal(); };
}

/* ---- about ---- */
const REPO_URL = "https://github.com/aiac/scarlett-remix";
function footLine() {
  return `<p class="foot-line">Scarlett ReMix ${esc(S.app?.version || "")} by <a href="https://aiac.pl" target="_blank" rel="noopener">AIAC</a> · <a href="${REPO_URL}" target="_blank" rel="noopener">GitHub</a></p>`;
}
function viewAbout(v) {
  const rows = [
    ["Where you control it from", "The computer the interface is plugged into", "That computer and every phone, tablet or laptop with a browser on your network"],
    ["Phones and tablets", "—", "A touch layout; add it to the home screen and it opens like an app"],
    ["Presets", "Open and save dialogs", "One tap from any screen, saved with their theme"],
    ["Backup", "Preset files", "Every setting, preset and binding in one file"],
    ["Knob vs software level", "A switch", "A seamless hand-over, the knob shown live, automatic takeover"],
    ["On-screen volume", "—", "An overlay on this computer's screen when the level changes, at any edge"],
    ["Speaker switching", "Main / Alt", "Any number of speaker sets, any output pairs"],
    ["Keyboard", "—", "Learn any key or combination with Ctrl, Alt, Shift or Win"],
    ["MIDI", "—", "MIDI learn for every fader and button: absolute, relative and toggle"],
    ["Look", "One fixed look", "Four themes that change colours, type and shape"],
    ["Home Assistant", "—", "MQTT discovery or a native integration, both ways"],
    ["Smart plugs and LEDs", "—", "Audio watcher: speakers on when audio plays, off after silence; WLED and HTTP"],
    ["Access", "—", "An optional panel password"],
  ].map(([k, a, b]) => `<tr><th scope="row">${k}</th><td class="muted" data-l="MixControl">${a}</td><td data-l="Scarlett ReMix">${b}</td></tr>`).join("");
  v.innerHTML = `<div class="about">
    <div class="about-head">
      <a href="https://aiac.pl" target="_blank" rel="noopener" class="about-logo"><img src="aiac.png" alt="AIAC" width="56" height="56"></a>
      <div><h2 class="about-title">Scarlett <b>ReMix</b></h2><p class="muted">Version ${esc(S.app?.version || "–")} · made by <a href="https://aiac.pl" target="_blank" rel="noopener">AIAC</a></p></div>
    </div>
    <p class="about-lead">A modern control panel for the Focusrite Scarlett 1st Gen (18i20, 18i8, 18i6, 8i6 and 6i6): the mixer, routing and monitor section of Scarlett MixControl, from any browser on your network.</p>
    <h2 class="sec">Why it exists</h2>
    <div class="card about-card">
      <p>Focusrite has left the first-generation Scarlett behind: Focusrite Control and Focusrite Control 2 support only the newer generations, and the 1st Gen is left with MixControl, a desktop app that works only on the computer the interface is plugged into. The hardware is still excellent.</p>
      <p>Scarlett ReMix talks to the interface through Focusrite's own driver, exactly like MixControl, so there is no driver swap and audio and ASIO keep running. It puts the whole mixer on a phone or tablet, makes presets one tap away and connects the interface to Home Assistant.</p>
      <p>The audio watcher came from a simpler need: studio monitors without a standby mode, switched on smart plugs when something plays and off again after silence.</p>
    </div>
    <h2 class="sec">Compared with MixControl</h2>
    <div class="card tablewrap"><table class="cmp"><thead><tr><th></th><th>MixControl</th><th>Scarlett ReMix</th></tr></thead><tbody>${rows}</tbody></table></div>
    <h2 class="sec">Thanks</h2>
    <div class="card about-card">
      <p><b>Tobias Hoffmann</b> and <b>Robin Gareus</b> reverse-engineered the 1st-gen Scarlett protocol in 2013 for the Linux ALSA driver (<code>mixer_scarlett.c</code>), and <b>Chris J Arges</b> extended it to the whole range. Their work is the map this app follows.</p>
      <p>Design: <a href="https://github.com/Nutlope/hallmark" target="_blank" rel="noopener">Hallmark</a>. Fonts: Instrument Sans, Figtree, JetBrains Mono (SIL Open Font License).</p>
    </div>
    <h2 class="sec">Open source</h2>
    <div class="card about-card">
      <p>Source code, issues and releases: <a href="${REPO_URL}" target="_blank" rel="noopener">${REPO_URL.replace("https://", "")}</a></p>
      <p class="muted">Free for noncommercial use under the PolyForm Noncommercial License 1.0.0. Focusrite, Scarlett and MixControl are trademarks of Focusrite Audio Engineering Ltd; this project is not affiliated with Focusrite.</p>
    </div>
    ${footLine()}
  </div>`;
}

/* ---- login (when a panel password is set) ---- */
function showLogin() {
  return new Promise((resolve) => {
    const box = $("#login"), form = $("form", box), err = $("#login-err");
    box.hidden = false;
    form.password.focus();
    form.onsubmit = async (e) => {
      e.preventDefault();
      err.hidden = true;
      const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: form.password.value }) }).catch(() => null);
      if (r && r.ok) { box.hidden = true; form.reset(); resolve(); return; }
      err.textContent = r && r.status === 401 ? "Wrong password." : "No connection to the server.";
      err.hidden = false;
      form.password.select();
    };
  });
}
async function securityMenu() {
  const a = S.auth || {};
  const c = openModal(`<h3>${a.enabled ? "Change password" : "Set a password"}</h3>
    <p class="hint">Phones and other computers will have to log in once; they stay logged in. Changing the password logs every device out.</p>
    <input class="txt" type="password" id="pw1" autocomplete="new-password" placeholder="New password (at least 4 characters)">
    <input class="txt" type="password" id="pw2" autocomplete="new-password" placeholder="Repeat the password" style="margin-top:8px">
    <p class="errtxt" id="pwerr" hidden></p>
    <div class="modal-actions"><button class="btn" data-x="cancel">Cancel</button><button class="btn primary" data-x="ok">Save password</button></div>`);
  $("#pw1", c).focus();
  c.onclick = async (e) => {
    const x = e.target.closest("[data-x]")?.dataset.x;
    if (x === "cancel") { closeModal(); return; }
    if (x !== "ok") return;
    const p1 = $("#pw1", c).value, p2 = $("#pw2", c).value, er = $("#pwerr", c);
    if (p1.length < 4 || p1 !== p2) { er.textContent = p1.length < 4 ? "Use at least 4 characters." : "The passwords differ."; er.hidden = false; return; }
    try { await cmdNow({ op: "auth_password", password: p1 }); closeModal(); toast("Password saved"); await loadState(); render(); } catch (err) { er.textContent = err.message; er.hidden = false; }
  };
}

/* ---- presets: quick access from any view ---- */
function presetQuick() {
  const cfg = S.cfg, cur = cfg.preset, names = Object.keys(cfg.presets).sort((a, b) => cfg.presets[b].t - cfg.presets[a].t);
  const c = openModal(`<h3>Presets</h3>
    ${cur.name ? `<p class="hint">Current: <b>${esc(cur.name)}${cur.dirty ? " *" : ""}</b>${cur.dirty ? " — unsaved changes" : ""}</p>` : `<p class="hint">No preset loaded.</p>`}
    <div class="menu-list pq">${names.map((n) => `<button data-load="${esc(n)}" class="${n === cur.name ? "cur" : ""}"><span>${cfg.presets[n].data?.theme ? swatch(cfg.presets[n].data.theme) : ""}${esc(n)}</span><small>${new Date(cfg.presets[n].t * 1000).toLocaleDateString()}</small></button>`).join("") || `<p class="muted">No presets yet.</p>`}</div>
    <div class="modal-actions">
      <button class="btn" data-x="manage">Manage…</button>
      ${cur.name && cur.dirty ? `<button class="btn" data-x="over">Overwrite “${esc(cur.name)}”</button>` : ""}
      <button class="btn primary" data-x="new">Save as new…</button></div>`);
  c.onclick = async (e) => {
    const ld = e.target.closest("[data-load]")?.dataset.load;
    const x = e.target.closest("[data-x]")?.dataset.x;
    if (!ld && !x) return;
    closeModal();
    try {
      if (ld) {
        if (cur.dirty && ld !== cur.name && !(await confirmBox("Load preset?", "The current preset has unsaved changes. They will be lost.", "Load"))) return;
        await cmdNow({ op: "preset_load", name: ld }); toast(`Loaded ${ld}`);
      }
      if (x === "manage") { S.view = "presets"; localSet("view", S.view); render(); }
      if (x === "over") { await cmdNow({ op: "preset_save", name: cur.name, overwrite: true }); toast("Preset saved"); }
      if (x === "new") { const n = await askText("New preset name", "", "Save preset"); if (n) { await cmdNow({ op: "preset_save", name: n }); toast(`Saved preset ${n}`); } }
    } catch (err) { toast(err.message, true); }
  };
}

/* ---- routing ---- */
function stereoOptions(cur) {
  const r = R(), g = [];
  const opt = (v, n) => `<option value="${v}" ${v === cur ? "selected" : ""}>${esc(n)}</option>`;
  g.push(opt(S.model.off, "Off"));
  g.push(`<optgroup label="Mixes">${MIX_IDX().map((k) => opt(r.mix[0] + 2 * k, mixName(k))).join("")}</optgroup>`);
  g.push(`<optgroup label="Analogue inputs">${[0, 2, 4, 6].map((i) => opt(r.analog[0] + i, `Analogue ${i + 1}-${i + 2}`)).join("")}</optgroup>`);
  g.push(`<optgroup label="Digital inputs">${opt(r.spdif[0], "S/PDIF L-R")}${[0, 2, 4, 6].map((i) => opt(r.adat[0] + i, `ADAT ${i + 1}-${i + 2}`)).join("")}</optgroup>`);
  g.push(`<optgroup label="Playback from computer">${Array.from({ length: S.model.n_pcm / 2 }, (_, i) => opt(r.pcm[0] + 2 * i, `DAW ${2 * i + 1}-${2 * i + 2}`)).join("")}</optgroup>`);
  if (!isPairStart(cur)) g.unshift(`<option value="${cur}" selected>${esc(srcName(cur))} (custom)</option>`);
  return g.join("");
}
function stereoInputOptions(cur) {
  const r = R();
  const opt = (v, n) => `<option value="${v}" ${v === cur ? "selected" : ""}>${esc(n)}</option>`;
  let h = opt(S.model.off, "Off");
  if (!isPairStart(cur)) h = `<option value="${cur}" selected>${esc(srcName(cur))} (custom)</option>` + h;
  h += `<optgroup label="Analogue inputs">${[0, 2, 4, 6].map((i) => opt(r.analog[0] + i, `Analogue ${i + 1}-${i + 2}`)).join("")}</optgroup>`;
  h += `<optgroup label="Digital inputs">${opt(r.spdif[0], "S/PDIF L-R")}${[0, 2, 4, 6].map((i) => opt(r.adat[0] + i, `ADAT ${i + 1}-${i + 2}`)).join("")}</optgroup>`;
  h += `<optgroup label="Playback from computer">${Array.from({ length: S.model.n_pcm / 2 }, (_, i) => opt(r.pcm[0] + 2 * i, `DAW ${2 * i + 1}-${2 * i + 2}`)).join("")}</optgroup>`;
  return h;
}
function monoOptions(cur, withMixes = true) {
  const opt = (v) => `<option value="${v}" ${v === cur ? "selected" : ""}>${esc(srcName(v))}</option>`;
  let h = opt(S.model.off);
  for (const grp of withMixes ? S.model.sources : S.model.inputs) {
    const label = { Analogue: "Analogue inputs", "S/PDIF": "S/PDIF", ADAT: "ADAT", DAW: "Playback from computer", Mixes: "Mixes" }[grp.group] || grp.group;
    h += `<optgroup label="${label}">${grp.items.map((i) => opt(i.v)).join("")}</optgroup>`;
  }
  return h;
}
const splitIcon = (split) => split
  ? `<svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="12" cy="12" r="5"/></svg>`
  : `<svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="9" cy="12" r="5"/><circle cx="15" cy="12" r="5"/></svg>`;
function outRows(p) {
  const cfg = S.cfg, outs = cfg.routing.outputs, split = cfg.split[p];
  const meters = (bs) => `<div class="rmeter">${meterHTML(bs.map((b) => `out:${b}`))}</div>`;
  const splitBtn = `<button class="splitbtn" data-act="split" data-p="${p}" title="${split ? "Make stereo" : "Split into mono"}">${splitIcon(split)}</button>`;
  const sub = OUT_PAIR_SUB[p] ? `<small>${OUT_PAIR_SUB[p]}</small>` : "";
  const om = cfg.monitor.out_mute;
  const muteBtn = (bs) => p < 5   // hardware output mute exists for the analogue outputs only
    ? `<button class="omute ${bs.every((b) => om[b]) ? "on" : ""}" data-act="omute" data-b="${bs.join(",")}" title="Mute output (hardware)">M</button>` : "";
  if (!split) {
    return `<tr><td class="splitcell">${splitBtn}</td><td class="oname">${OUT_PAIR_NAMES[p]}${sub}</td>
      <td><div class="srccell"><select class="sel" data-route="outputs:${2 * p}:1">${stereoOptions(outs[2 * p])}</select>${muteBtn([2 * p, 2 * p + 1])}</div></td><td>${meters([2 * p, 2 * p + 1])}</td></tr>`;
  }
  return [0, 1].map((s) => `<tr><td class="splitcell">${s === 0 ? splitBtn : ""}</td><td class="oname">${esc(outName(2 * p + s))}${s === 0 ? sub : ""}</td>
    <td><div class="srccell"><select class="sel" data-route="outputs:${2 * p + s}:0">${monoOptions(outs[2 * p + s])}</select>${muteBtn([2 * p + s])}</div></td><td>${meters([2 * p + s])}</td></tr>`).join("");
}
function viewRouting(v) {
  const cfg = S.cfg, mon = cfg.monitor, ss = mon.speaker_switching;
  const head = `<tr><th></th><th>Output</th><th>Source</th><th></th></tr>`;
  const mainRows = outRows(0);
  const sets = mon.speaker_sets || [];
  const setRows = sets.map((st, i) => `<tr class="${ss && i === mon.speaker_set ? "" : "inactive"}"><td class="splitcell">${ss && i === mon.speaker_set ? "▶" : ""}</td>
      <td><input class="txt" data-setname="${i}" value="${esc(st.name)}" maxlength="20"></td>
      <td><div class="pairchk">${ANALOG_PAIRS().map((p) => `<label><input type="checkbox" data-setpair="${i}:${p}" ${st.pairs.includes(p) ? "checked" : ""}>${OUT_PAIR_NAMES[p].replace("Output ", "")}</label>`).join("")}</div></td>
      <td>${sets.length > 1 ? `<button class="btn icon ghost" data-act="set-del" data-i="${i}" title="Remove">✕</button>` : ""}</td></tr>`).join("");
  const mixIn = cfg.routing.mix_in.map((s, i) => `<label><span>Channel ${i + 1}</span><select class="sel" data-route="mix_in:${i}:0">${monoOptions(s, false)}</select></label>`).join("");
  const cap = cfg.routing.capture.map((s, i) => `<label><span>Input ${i + 1}</span><select class="sel" data-route="capture:${i}:0">${monoOptions(s, false)}</select></label>`).join("");
  v.innerHTML = `
    <h2 class="sec">Main outputs</h2>
    <div class="rwrap"><table class="rtable">${head}${mainRows}</table></div>
    <h2 class="sec">Analogue outputs</h2>
    <div class="rwrap"><table class="rtable">${head}${[1, 2, 3, 4].map((p) => outRows(p)).join("")}</table></div>
    <h2 class="sec">Speaker sets</h2>
    <div class="switch-row"><label class="toggle"><input type="checkbox" data-act="speaker-switching" ${ss ? "checked" : ""}><span></span></label><span>Speaker switching <span class="hint">— the active set's output pairs play, the other pairs used by any set are muted (hardware mute). Each pair keeps its own source from the table above.</span></span></div>
    <div class="rwrap"><table class="rtable sets"><tr><th></th><th>Set</th><th>Output pairs</th><th></th></tr>${setRows}</table></div>
    <p><button class="btn" data-act="set-add" ${sets.length >= 8 ? "disabled" : ""}>Add set</button> <span class="hint">Switch sets in the Outputs panel, from a key/MIDI (“Main / Alt” cycles them) or from Home Assistant.</span></p>
    <h2 class="sec">Digital outputs</h2>
    <div class="rwrap"><table class="rtable">${head}${[5, 6, 7, 8, 9].map((p) => outRows(p)).join("")}</table></div>
    <p class="hint">Output meters show the level of the routed source — the 1st Gen does not meter its outputs.</p>
    <details class="more" data-k="mixin"><summary>Mixer inputs (18 channels)</summary><p class="hint">What feeds each mixer channel. The 1st Gen mixer has 18 freely assignable inputs.</p><div class="grid-sel">${mixIn}</div></details>
    <details class="more" data-k="capture"><summary>Recording — inputs seen by the DAW (18)</summary><p class="hint">Which signals reach the computer as recording inputs 1–18.</p><div class="grid-sel">${cap}</div></details>`;
}

/* ---- inputs ---- */
function viewInputs(v) {
  const cfg = S.cfg, r = R();
  const cards = [];
  for (let i = 0; i < S.model.n_inputs; i++) {
    const src = r.analog[0] + i;
    const uses = [];
    cfg.routing.mix_in.forEach((s, ch) => s === src && uses.push(`mixer ${ch + 1}`));
    cfg.routing.capture.forEach((s, ch) => s === src && uses.push(`DAW in ${ch + 1}`));
    cards.push(`<div class="incard">${meterHTML([`in:${i}`])}<div><div class="t">${esc(srcName(src))}</div><div class="db" data-db="in:${i}">–</div><div class="uses">${uses.length ? "→ " + uses.join(", ") : "not used"}</div></div></div>`);
  }
  const rg = S.model.ranges, nA = rg.analog[1] - rg.analog[0], nS = rg.spdif[1] - rg.spdif[0];
  v.innerHTML = `<p class="hint" style="max-width:720px">On the ${esc(S.model.name)} 1st Gen, preamp gain, +48V phantom power and the INST/PAD switches are hardware only (front-panel knobs and buttons) and cannot be controlled from software. This page shows the level of all 18 inputs and where they are used.</p>
    <h2 class="sec">Analogue</h2><div class="inputs-grid">${cards.slice(0, nA).join("")}</div>
    <h2 class="sec">S/PDIF</h2><div class="inputs-grid">${cards.slice(nA, nA + nS).join("")}</div>
    ${cards.length > nA + nS ? `<h2 class="sec">ADAT</h2><div class="inputs-grid">${cards.slice(nA + nS).join("")}</div>` : ""}`;
}

/* ---- metering ---- */
function viewMeters(v) {
  const r = R();
  const cell = (k, lbl) => `<div class="mcell">${meterHTML([k])}<div class="lbl" title="${esc(lbl)}">${esc(lbl)}</div><div class="db" data-db="${k}">–</div></div>`;
  const ins = Array.from({ length: S.model.n_inputs }, (_, i) => cell(`in:${i}`, srcName(r.analog[0] + i).replace("Analogue", "An.")));
  const daw = Array.from({ length: S.model.n_pcm }, (_, i) => cell(`daw:${i}`, `DAW ${i + 1}`));
  const mixes = Array.from({ length: S.model.n_mixes }, (_, i) => cell(`mix:${i}`, `${mixName(i >> 1)} ${"LR"[i & 1]}`));
  const outs = Array.from({ length: S.model.outputs.length }, (_, b) => cell(`out:${b}`, outName(b).replace("Output", "Out")));
  v.innerHTML = `<div class="mgroup"><h2 class="sec">Inputs</h2><div class="card mrow">${ins.join("")}</div></div>
    <div class="mgroup"><h2 class="sec">Playback from computer (DAW / ASIO / Windows)</h2><div class="card mrow">${daw.join("")}</div></div>
    <div class="mgroup"><h2 class="sec">Mixes</h2><div class="card mrow">${mixes.join("")}</div></div>
    <div class="mgroup"><h2 class="sec">Outputs <span class="hint">(level of the routed source)</span></h2><div class="card mrow">${outs.join("")}</div></div>`;
}

/* ---- watcher (SoundWatcher port) ---- */
function wField(label, field, value, opts = {}) {
  const t = opts.type || "number";
  const id = `w_${field.replace(".", "_")}`;
  const input = t === "bool"
    ? `<label class="toggle"><input type="checkbox" id="${id}" data-w="${field}" data-wt="bool" ${value ? "checked" : ""}><span></span></label>`
    : t === "lines"
      ? `<textarea class="txt" rows="3" id="${id}" data-w="${field}" data-wt="lines" placeholder="${esc(opts.ph || "")}">${esc((value || []).join("\n"))}</textarea>`
      : t === "select"
        ? `<select class="sel" id="${id}" data-w="${field}" data-wt="num">${opts.options.map((o, i) => `<option value="${i}" ${i === value ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`
        : `<input class="txt" id="${id}" type="${t === "num" || t === "number" ? "number" : t}" data-w="${field}" data-wt="${t === "number" || t === "num" ? "num" : "str"}" value="${esc(value)}" ${opts.min != null ? `min="${opts.min}"` : ""} ${opts.max != null ? `max="${opts.max}"` : ""} ${opts.step ? `step="${opts.step}"` : ""} placeholder="${esc(opts.ph || "")}" style="${opts.w ? `width:${opts.w}` : ""}">`;
  return `<div class="set-row"><label class="k" for="${id}">${label}${opts.hint ? `<small>${opts.hint}</small>` : ""}</label><div class="v">${input}${opts.unit ? ` <span class="muted">${opts.unit}</span>` : ""}${opts.extra || ""}</div></div>`;
}
function viewWatcher(v) {
  const w = S.cfg.watcher, wl = w.wled, st = S.watch || {}, r = R();
  const srcKey = (s) => s.type === "wasapi" ? `w:${s.id}` : `s:${s.meter}:${s.index}`;
  const sel = new Set(w.sources.map(srcKey));
  const devs = (st.devices || []).map((d) => `<label class="dest-row"><input type="checkbox" data-wsrc='${esc(JSON.stringify({ type: "wasapi", id: d.id, name: d.name, flow: d.flow }))}' ${sel.has(`w:${d.id}`) ? "checked" : ""}><span class="grow">${esc(d.name)}</span><small>${d.flow === "render" ? "output (loopback)" : "input"}</small></label>`).join("");
  const missing = w.sources.filter((s) => s.type === "wasapi" && !(st.devices || []).some((d) => d.id === s.id))
    .map((s) => `<label class="dest-row"><input type="checkbox" data-wsrc='${esc(JSON.stringify(s))}' checked><span class="grow">${esc(s.name)}</span><small class="errtxt">not connected</small></label>`).join("");
  const chip = (meter, i, label) => `<label class="srcchip"><input type="checkbox" data-wsrc='${JSON.stringify({ type: "scarlett", meter, index: i })}' ${sel.has(`s:${meter}:${i}`) ? "checked" : ""}><span>${esc(label)}</span></label>`;
  const scIn = Array.from({ length: S.model.n_inputs }, (_, i) => chip("in", i, srcName(r.analog[0] + i).replace("Analogue", "An"))).join("");
  const scDaw = Array.from({ length: S.model.n_pcm }, (_, i) => chip("daw", i, `DAW ${i + 1}`)).join("");
  const scMix = Array.from({ length: S.model.n_mixes }, (_, i) => chip("mix", i, `${mixName(i >> 1)} ${"LR"[i & 1]}`)).join("");
  v.innerHTML = `
  <div class="intro"><p><b>Why this exists.</b> Studio monitors without a built-in standby burn power and hiss all day. The watcher started as a way to drive smart plugs: it listens to the interface, switches the speakers on the moment audio plays and off again after a stretch of silence — no manual switching, no forgotten amps.</p>
  <p class="hint">It grew from the standalone SoundWatcher tool: HTTP calls (e.g. Tasmota / Shelly plugs), Home Assistant, and audio-reactive LED strips (WLED). Sources can be any Windows audio device or the Scarlett's own meters.</p></div>
  <div class="card watch-status">
    <div class="ws-main"><span class="ws-dot" id="ws-dot"></span><div><div class="ws-state" id="ws-state">–</div><div class="hint" id="ws-sub"></div></div></div>
    <div class="ws-level"><div class="ws-bar"><div class="ws-fill" id="ws-fill"></div><div class="ws-th" style="left:${Math.min(100, w.threshold)}%"></div></div><span class="kv" id="ws-lvl">–</span></div>
    <div class="ws-btns"><button class="btn" data-act="watch-on">Turn all ON</button><button class="btn" data-act="watch-off">Turn all OFF</button>
      <button class="btn ${w.enabled ? "" : "primary"}" data-act="watch-pause">${w.enabled ? "Pause watcher" : "Resume watcher"}</button></div>
    <div class="ws-btns">${w.targets.map((t, i) => `<span class="tgt"><b>${esc(t.name)}</b><button class="btn" data-act="target-on" data-i="${i}" ${t.on_urls.length ? "" : "disabled"}>ON</button><button class="btn" data-act="target-off" data-i="${i}" ${t.off_urls.length ? "" : "disabled"}>OFF</button></span>`).join("")}</div>
    <div class="hint" id="ws-http"></div>
  </div>
  <h2 class="sec">Sources <span class="hint">(any selected source above the threshold counts as audio)</span></h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Windows audio devices (WASAPI)<small>Outputs are monitored in loopback, inputs through a silent capture stream. Works for any app; spectrum modes need one of these.</small></div><div class="v"><button class="btn icon ghost" data-act="watch-refresh" title="Refresh devices">⟳</button></div></div>
    <div>${devs || `<p class="muted">No devices found.</p>`}${missing}</div>
    <div class="set-row"><div class="k">Scarlett hardware meters<small>Measured in the interface — DAW channels include ASIO playback (e.g. Reason).</small></div></div>
    <div class="chipgrp"><b>Inputs</b>${scIn}</div><div class="chipgrp"><b>DAW playback</b>${scDaw}</div><div class="chipgrp"><b>Mixes</b>${scMix}</div>
  </div>
  <h2 class="sec">Detection</h2>
  <div class="card set-card">
    ${wField("Threshold", "threshold", w.threshold, { unit: "% of full scale", min: 0, max: 100, step: 0.5, w: "110px", hint: "Peak above this = audio (SoundWatcher default 2 %)." })}
    ${wField("Check interval", "check_ms", w.check_ms, { unit: "ms", min: 20, step: 50, w: "110px" })}
    ${wField("OFF delay", "off_delay_ms", w.off_delay_ms, { unit: "ms", min: 0, step: 1000, w: "120px", hint: "Silence needed before switching OFF." })}
  </div>
  <h2 class="sec">HTTP notifications</h2>
  <div class="card set-card">
    ${w.targets.map((t, i) => `<div class="tgt-block"><h3>URL pair ${i + 1}</h3>
      ${wField("Name", `target.${i}.name`, t.name, { type: "text", w: "200px", hint: "Shown in the tray menu and Home Assistant." })}
      ${wField("ON URLs", `target.${i}.on_urls`, t.on_urls, { type: "lines", ph: "http://192.168.1.10/cm?cmnd=Power%20ON", hint: "One per line.", extra: `<button class="btn" data-act="watch-test" data-k="on" data-i="${i}">Test</button>` })}
      ${wField("OFF URLs", `target.${i}.off_urls`, t.off_urls, { type: "lines", ph: "http://192.168.1.10/cm?cmnd=Power%20OFF", extra: `<button class="btn" data-act="watch-test" data-k="off" data-i="${i}">Test</button>` })}
      ${wField("Follow audio detection", `target.${i}.auto`, t.auto, { type: "bool", hint: "Off = only manual ON/OFF (panel, tray, Home Assistant)." })}</div>`).join("")}
    ${wField("Peak URL", "vol_url", w.vol_url, { type: "text", ph: "http://192.168.1.30/?m=1&d0={VOL}", hint: "{VOL} = averaged level 0–100, sent while audio plays.", extra: `<label class="check"><input type="checkbox" data-w="vol_enabled" data-wt="bool" ${w.vol_enabled ? "checked" : ""}> enabled</label><button class="btn" data-act="watch-test" data-k="vol">Test</button>` })}
    ${wField("Peak update interval", "vol_interval_ms", w.vol_interval_ms, { unit: "ms (0 = off)", min: 0, step: 10, w: "110px" })}
    ${wField("Send ON at startup", "startup_on", w.startup_on, { type: "bool", hint: "Then OFF after the delay if nothing plays." })}
    ${wField("Send OFF at exit", "exit_off", w.exit_off, { type: "bool" })}
  </div>
  <h2 class="sec">WLED <span class="hint">(realtime UDP, DRGB)</span></h2>
  <div class="card set-card">
    ${wField("Enabled", "wled.enabled", wl.enabled, { type: "bool" })}
    ${wField("Host", "wled.host", wl.host, { type: "text", ph: "192.168.1.50 or wled.local" })}
    ${wField("UDP port", "wled.port", wl.port, { min: 1, max: 65535, w: "110px" })}
    ${wField("LED count", "wled.led_count", wl.led_count, { min: 1, max: 490, w: "110px" })}
    ${wField("Update interval", "wled.interval_ms", wl.interval_ms, { unit: "ms (0 = off)", min: 0, step: 5, w: "110px", hint: "e.g. 20–50 ms" })}
    ${wField("Mode", "wled.mode", wl.mode, { type: "select", options: st.wled_modes || ["0", "1", "2", "3", "4", "5", "6"] })}
    ${wField("Colour", "wled.color", wl.color, { type: "color", hint: "Not used by the gradient mode." })}
    ${wField("VU decay", "wled.decay_ms", wl.decay_ms, { unit: "ms", min: 50, max: 500, step: 10, w: "110px" })}
    ${wField("Normalise from", "wled.norm_min", wl.norm_min, { unit: "%", min: 0, max: 100, w: "90px", hint: "Level mapped to LEDs off" })}
    ${wField("Normalise to", "wled.norm_max", wl.norm_max, { unit: "%", min: 0, max: 100, w: "90px", hint: "Level mapped to full LEDs" })}
    ${wField("LED fall-off", "wled.falloff_ms", wl.falloff_ms, { unit: "ms", min: 0, max: 500, step: 10, w: "110px" })}
    <p class="hint errtxt" id="ws-wled"></p>
  </div>`;
  updateWatchStatus();
}
function updateWatchStatus() {
  const st = S.watch || {};
  if (!$("#ws-state")) return;
  $("#ws-state").textContent = !st.enabled ? "Paused" : st.on ? "Audio ON" : "Idle";
  $("#ws-dot").className = "ws-dot " + (!st.enabled ? "" : st.playing ? "on" : st.on ? "hold" : "");
  $("#ws-sub").textContent = st.off_in != null ? `Silence — switching OFF in ${st.off_in.toFixed(0)} s` : st.playing ? "Audio detected" : st.enabled ? "Listening" : "Monitoring paused";
  $("#ws-fill").style.transform = `scaleX(${Math.min(100, st.level || 0) / 100})`;
  $("#ws-lvl").textContent = `${(st.level || 0).toFixed(0)} %`;
  $("#ws-http").textContent = st.last_http ? `Last request: ${st.last_http}` : "";
  const we = $("#ws-wled"); if (we) we.textContent = st.wled_error ? `WLED: ${st.wled_error}` : "";
}

/* ---- presets ---- */
function viewPresets(v, extra) {
  const cfg = S.cfg, names = Object.keys(cfg.presets).sort((a, b) => cfg.presets[b].t - cfg.presets[a].t);
  extra.innerHTML = `<button class="btn" data-act="import-mc" title="Create a preset from the last Scarlett MixControl state">From MixControl</button><button class="btn" data-act="preset-import">Import</button><button class="btn primary" data-act="preset-new">New preset</button><input type="file" id="preset-file" accept=".json,application/json" hidden multiple>`;
  const cur = cfg.preset;
  const items = names.map((n) => {
    const d = new Date(cfg.presets[n].t * 1000);
    return `<div class="pitem ${cur.name === n ? "cur" : ""}">${cfg.presets[n].data?.theme ? swatch(cfg.presets[n].data.theme) : ""}<div class="pn"><b>${esc(n)}${cur.name === n && cur.dirty ? " *" : ""}</b><small>${d.toLocaleString()}</small></div>
      <button class="btn" data-act="preset-load" data-n="${esc(n)}">Load</button>
      <button class="btn icon" data-act="preset-menu" data-n="${esc(n)}" title="Options"><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/></svg></button></div>`;
  }).join("");
  v.innerHTML = `<p class="hint" style="max-width:640px">A preset stores the routing, mixes (faders, pan, mute/solo, names, colours), channel links, speaker switching, talkback and the panel theme. Presets are kept on this computer. The device keeps its settings until power-off — use “Save to device” in Settings so they work without a computer.</p>
    <div class="plist">${items || `<div class="card" style="padding:18px"><b>No presets yet</b><p class="muted">Set up the mixer and routing, then save them as a preset to come back to them quickly.</p><button class="btn primary" data-act="preset-new">Save current settings</button></div>`}</div>`;
  $("#preset-file").onchange = async (e) => {
    for (const f of e.target.files) {
      try {
        const j = JSON.parse(await f.text());
        await cmdNow({ op: "preset_import", name: j.name || f.name.replace(/\.(scarlettpreset\.)?json$/, ""), data: j.data || j });
        toast(`Imported ${j.name || f.name}`);
      } catch (err) { toast(`Import failed: ${err.message}`, true); }
    }
    e.target.value = "";
  };
}
async function presetMenu(n) {
  const c = openModal(`<h3>${esc(n)}</h3><div class="menu-list"><button data-x="over">Overwrite with current settings</button><button data-x="rename">Rename</button><button data-x="export">Export to file</button><button data-x="delete" class="danger">Delete</button></div><div class="modal-actions"><button class="btn" data-x="close">Close</button></div>`);
  c.onclick = async (e) => {
    const x = e.target.closest("[data-x]")?.dataset.x;
    if (!x) return;
    closeModal();
    try {
      if (x === "over" && await confirmBox("Overwrite preset?", `The settings stored in <b>${esc(n)}</b> will be replaced with the current ones. This can't be undone.`, "Overwrite")) { await cmdNow({ op: "preset_save", name: n, overwrite: true }); toast("Preset overwritten"); }
      if (x === "rename") { const nn = await askText("New preset name", n, "Rename"); if (nn && nn !== n) await cmdNow({ op: "preset_rename", name: n, new: nn }); }
      if (x === "export") { location.href = `/api/preset?name=${encodeURIComponent(n)}`; }
      if (x === "delete" && await confirmBox("Delete preset?", `<b>${esc(n)}</b> will be deleted. The device settings won't change.`, "Delete")) await cmdNow({ op: "preset_delete", name: n });
    } catch (err) { toast(err.message, true); }
  };
}

/* ---- settings ---- */
function haField(label, field, value, type, ph = "") {
  const id = `ha_${field}`;
  const input = type === "bool"
    ? `<label class="toggle"><input type="checkbox" id="${id}" data-ha="${field}" data-wt="bool" ${value ? "checked" : ""}><span></span></label>`
    : `<input class="txt" id="${id}" type="${type}" data-ha="${field}" data-wt="${type === "number" ? "num" : "str"}" value="${esc(value)}" placeholder="${esc(ph)}" autocomplete="off">`;
  return `<div class="set-row"><label class="k" for="${id}">${label}</label><div class="v">${input}</div></div>`;
}
function viewSettings(v) {
  const cfg = S.cfg, i = S.info, tb = cfg.talkback, mon = cfg.monitor, ctl = cfg.controls;
  const chOpts = Array.from({ length: S.model.n_mix_in }, (_, ch) => `<option value="${ch}" ${ch === tb.channel ? "selected" : ""}>${ch + 1}. ${esc(chanLabel(ch))}</option>`).join("");
  const keyRows = KEY_TARGETS.map(([t, label]) => {
    const entry = Object.entries(ctl.keys).find(([, b]) => b.target === t);
    const waiting = S.ctl.learn === t;
    return `<div class="bind-row"><span class="bt">${label}</span><span class="bk ${entry ? "" : "muted"}">${waiting ? "Press the key or combination / turn the knob…" : entry ? esc(entry[1].name) : "not set"}</span>
      <button class="btn ${waiting ? "primary" : ""}" data-act="${waiting ? "learn-cancel" : "key-learn"}" data-t="${t}">${waiting ? "Cancel" : "Learn"}</button>
      ${entry ? `<button class="btn icon ghost" data-act="key-del" data-src="${entry[0]}" title="Remove">✕</button>` : `<span class="btn icon ghost" style="visibility:hidden">✕</span>`}</div>`;
  }).join("");
  const midiRows = Object.entries(ctl.midi.map).map(([src, b]) => `<div class="bind-row"><span class="bk">${esc(srcLabel(src))}</span><span class="bt">${esc(targetLabel(b.target))}</span>
      <select class="sel small" data-midimode="${esc(src)}">${[["abs", "Absolute"], ["rel", "Relative (encoder)"], ["toggle", "Button (toggle)"]].map(([m, n]) => `<option value="${m}" ${b.mode === m ? "selected" : ""}>${n}</option>`).join("")}</select>
      <button class="btn icon ghost" data-act="midi-del" data-src="${esc(src)}" title="Remove">✕</button></div>`).join("");
  const devs = S.ctl.midi_devices || [];
  const devOpts = [`<option value="">— none —</option>`, ...devs.map((d) => `<option ${d === ctl.midi.device ? "selected" : ""}>${esc(d)}</option>`)];
  if (ctl.midi.device && !devs.includes(ctl.midi.device)) devOpts.push(`<option selected>${esc(ctl.midi.device)} (not connected)</option>`);
  v.innerHTML = `
  <h2 class="sec">Appearance</h2>
  <div class="card set-card"><div class="set-row"><div class="k">Theme<small>Saved with presets.</small></div><div class="v">${themeButtons()}</div></div></div>
  <h2 class="sec">Sample rate &amp; clocking</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Sample rate<small>Set by the driver / your audio application</small></div><div class="v kv">${i.sample_rate ? i.sample_rate + " Hz" : "–"}</div></div>
    <div class="set-row"><div class="k">Clock source</div><div class="v kv">${esc(i.clock || "–")}</div></div>
    <div class="set-row"><div class="k">Sync</div><div class="v kv">${i.connected ? (i.sync ? "locked ✓" : "not locked") : "–"}</div></div>
  </div>
  <h2 class="sec">Monitor</h2>
  <div class="card set-card">
    ${S.model.verified ? "" : `<div class="set-row"><div class="k">${esc(S.model.name)} 1st Gen: not tested yet<small>Mixer, routing, levels and meters follow the Linux driver's map of this model. Please tell us what works and what does not: GitHub issues, link in About.</small></div></div>`}
    ${S.model.hw_monitor_verified ? "" : `<div class="set-row"><div class="k">Front-panel monitor control (experimental)<small>Use the 18i20's registers for the Monitor knob and the Dim/Mute LEDs. Unknown on the ${esc(S.model.name)}: if the panel stops responding, turn this off and power-cycle the interface. Off: Dim and Mute work in software.</small></div>
      <div class="v"><label class="toggle"><input type="checkbox" id="hwmonexp" ${cfg.prefs.hw_monitor_exp ? "checked" : ""}><span></span></label></div></div>`}
    ${hwMonitor() ? "" : `<div class="set-row"><div class="k">Monitor volume<small>Set in software (Outputs panel, Vol button on a phone, keys, MIDI).</small></div></div>`}
    <div class="set-row" ${hwMonitor() ? "" : "hidden"}><div class="k">Monitor volume control<small>Knob: the Monitor knob on the device sets the volume. Software: set it here (Outputs panel / Vol button on a phone). Same as “HW control” in MixControl.</small></div>
      <div class="v"><div class="seg"><button data-mon="hw" class="${mon.hw_control ? "on" : ""}">Knob</button><button data-mon="sw" class="${mon.hw_control ? "" : "on"}">Software</button></div></div></div>
    <div class="set-row"><div class="k">Outputs under monitor control<small>These analogue output pairs follow the Monitor knob or the software level. Other outputs play at full level.</small></div>
      <div class="v">${ANALOG_PAIRS().map((p) => `<label class="check"><input type="checkbox" data-ctlpair="${p}" ${mon.controlled[2 * p] ? "checked" : ""}>${OUT_PAIR_NAMES[p]}${OUT_PAIR_SUB[p] ? ` <span class="muted">(${OUT_PAIR_SUB[p]})</span>` : ""}</label>`).join("")}</div></div>
    <div class="set-row"><div class="k">On-screen volume<small>Shows the monitor level on this computer's screen whenever it changes (knob, software, Mute, Dim), like Windows does for its own volume.</small></div>
      <div class="v"><label class="toggle"><input type="checkbox" id="osd" ${cfg.prefs.osd !== false ? "checked" : ""}><span></span></label></div></div>
    <div class="set-row" ${cfg.prefs.osd !== false ? "" : "hidden"}><div class="k">On-screen volume position<small>A horizontal bar at the bottom or top of the screen, or a vertical one at the left or right edge. Changing it shows the bar there once.</small></div>
      <div class="v"><div class="seg">${[["bottom", "Bottom"], ["top", "Top"], ["left", "Left"], ["right", "Right"]].map(([v, t]) => `<button data-osdpos="${v}" class="${(cfg.prefs.osd_pos || "bottom") === v ? "on" : ""}">${t}</button>`).join("")}</div></div></div>
    <div class="set-row" ${hwMonitor() ? "" : "hidden"}><div class="k">Automatic takeover<small>When the knob has the volume, moving the panel's volume fader, a learned volume key or a MIDI control switches to software level, starting from the knob position. Off: those controls do nothing until you pick Software.</small></div>
      <div class="v"><label class="toggle"><input type="checkbox" id="autosw" ${cfg.prefs.auto_sw !== false ? "checked" : ""}><span></span></label></div></div>
    <div class="set-row" ${hwMonitor() ? "" : "hidden"}><div class="k">Monitor knob position<small>Read from the front panel. When you switch back from software control the level is first set to this value, so the knob takes over immediately.</small></div><div class="v kv">${i.knob_db != null ? `${i.knob_db.toFixed(2)} dB <span class="muted">(${i.knob.join(" / ")})</span>` : "–"}</div></div>
    <div class="set-row"><div class="k">Dim, Mute, L/R Mute<small>${hwMonitor() ? "Hardware — they act on the outputs under monitor control and light the LEDs on the device, like MixControl." : "Software — they lower or mute the outputs under monitor control."} Mono and Talkback are software and work when the main outputs play a mix.</small></div><div class="v"></div></div>
  </div>
  <h2 class="sec">Talkback</h2>
  <div class="card set-card">
    <div class="set-row"><label class="k" for="tbch">Talkback mic<small>The ${esc(S.model.name)} 1st Gen has no built-in talkback mic — pick the mixer channel with your mic.</small></label><div class="v"><select id="tbch" class="sel">${chOpts}</select></div></div>
    <div class="set-row"><div class="k">Talkback destinations<small>Mixes that receive the mic while Talk is on</small></div><div class="v">${MIX_IDX().map((k) => `<label class="check"><input type="checkbox" data-tbmix="${k}" ${tb.mixes.includes(k) ? "checked" : ""}>${esc(mixName(k))}</label>`).join("")}</div></div>
    <div class="set-row"><div class="k">Talk button<small>Toggle: click on, click off. Push to talk: on while held (button, key or MIDI note), off on release.</small></div><div class="v"><div class="seg"><button data-act="tb-mode" data-v="toggle" class="${tb.mode !== "momentary" ? "on" : ""}">Toggle</button><button data-act="tb-mode" data-v="momentary" class="${tb.mode === "momentary" ? "on" : ""}">Push to talk</button></div></div></div>
    <div class="set-row"><label class="k" for="tblvl">Mic level</label><div class="v"><input id="tblvl" class="txt" type="number" min="-60" max="6" step="1" value="${tb.level}" style="width:100px"> dB</div></div>
    <div class="set-row"><label class="k" for="tbdim">Dim the rest of the mix by</label><div class="v"><input id="tbdim" class="txt" type="number" min="-60" max="0" step="1" value="${tb.dim_others_db}" style="width:100px"> dB</div></div>
  </div>
  <h2 class="sec">Keyboard &amp; knobs</h2>
  <div class="card set-card">
    <p class="hint">Keys and knobs on any keyboard connected to this computer (e.g. volume knobs that send volume keys). Works while Scarlett ReMix is running — see the tray icon. Combinations with Ctrl, Alt, Shift or Win work too: hold them while pressing the key. Level keys take the volume over from the knob when automatic takeover is on (Monitor section).</p>
    ${keyRows}
    <div class="set-row"><div class="k">Volume steps<small>Like the faders: every click moves the same distance along the fader, so it covers many dB at low volume and fine steps near 0 dB, like the Windows volume. Fixed dB: every click changes the level by the same number of dB.</small></div>
      <div class="v"><div class="seg"><button data-curve="log" class="${ctl.curve !== "linear" ? "on" : ""}">Like the faders</button><button data-curve="linear" class="${ctl.curve === "linear" ? "on" : ""}">Fixed dB</button></div></div></div>
    <div class="set-row"><label class="k" for="keystep">Step per key / encoder click</label><div class="v">${ctl.curve === "linear"
      ? `<select id="keystep" class="sel" style="width:140px">${[0.5, 1, 2, 3].map((s) => `<option value="${s}" ${s === ctl.step ? "selected" : ""}>${s} dB</option>`).join("")}</select>`
      : `<select id="keystep" class="sel" style="width:170px">${[1, 2, 3, 5].map((s) => `<option value="${s}" ${s === (ctl.step_pct ?? 2) ? "selected" : ""}>${s} % of the fader</option>`).join("")}</select>`}</div></div>
    <label class="check"><input type="checkbox" id="keysup" ${ctl.suppress ? "checked" : ""}> Block assigned keys for Windows (e.g. don't change the system volume)</label>
  </div>
  <h2 class="sec">MIDI</h2>
  <div class="card set-card">
    <div class="set-row"><label class="k" for="mididev">MIDI input<small>${S.ctl.midi_error ? `<span class="errtxt">${esc(S.ctl.midi_error)}</span>` : S.ctl.midi_open ? `Open: ${esc(S.ctl.midi_open)}` : "No device open"}</small></label><div class="v"><select id="mididev" class="sel">${devOpts.join("")}</select><button class="btn icon ghost" data-act="midi-rescan" title="Rescan devices">⟳</button></div></div>
    <div class="set-row"><label class="k" for="midich">MIDI channel</label><div class="v"><select id="midich" class="sel" style="width:140px"><option value="0">All (omni)</option>${Array.from({ length: 16 }, (_, n) => `<option value="${n + 1}" ${ctl.midi.channel === n + 1 ? "selected" : ""}>${n + 1}</option>`).join("")}</select></div></div>
    <div class="set-row"><div class="k">MIDI learn<small>Turn it on, click any fader, pan, M/S/PFL or monitor button in the app, then move a control on your MIDI device.</small></div><div class="v"><button class="btn ${S.learnMode ? "primary" : ""}" data-act="learn-toggle">${S.learnMode ? "Stop learning" : "Start MIDI learn"}</button></div></div>
    ${midiRows ? `<h2 class="sec" style="font-size:14px">Assignments</h2>${midiRows}` : `<p class="hint">No MIDI assignments yet.</p>`}
  </div>
  <h2 class="sec">Home Assistant</h2>
  <div class="card set-card">
    <p class="hint">Two ways, both two-way (level, Knob/Software, Mute, Dim, L/R Mute, Mono, Talkback, Alt speakers, mixes, output mutes, presets, audio detection, Turn ON/OFF, Save to device):<br>
    <b>1. MQTT</b> with auto-discovery — needs an MQTT broker (e.g. the Mosquitto add-on).<br>
    <b>2. Native integration</b> — copy <code>homeassistant/custom_components/scarlett_remix</code> from this project into the HA <code>config/custom_components</code> folder, restart HA, then Settings → Devices &amp; services → Add integration → “Scarlett ReMix”, host <code>${esc((S.urls[0] || "").replace(/^http:\/\/|:\d+\/$/g, "") || "this computer")}</code>, port 8018. No broker needed (local push).</p>
    ${haField("MQTT enabled", "mqtt_enabled", cfg.ha.mqtt_enabled, "bool")}
    ${haField("Broker host", "host", cfg.ha.host, "text", "192.168.1.100")}
    ${haField("Port", "port", cfg.ha.port, "number")}
    ${haField("Username", "username", cfg.ha.username, "text")}
    ${haField("Password", "password", cfg.ha.password, "password")}
    ${haField("Device name", "device_name", cfg.ha.device_name, "text")}
    ${haField("Base topic", "base", cfg.ha.base, "text")}
    ${haField("Discovery prefix", "prefix", cfg.ha.prefix, "text")}
    ${haField("Expose mix masters / mutes", "expose_mixes", cfg.ha.expose_mixes, "bool")}
    ${haField("Expose output mutes", "expose_outputs", cfg.ha.expose_outputs, "bool")}
    ${haField("Expose audio level sensor", "expose_level", cfg.ha.expose_level, "bool")}
    <div class="set-row"><div class="k">Status</div><div class="v kv" id="ha-status">${cfg.ha.mqtt_enabled ? (S.ha.connected ? "connected ✓" : `not connected${S.ha.error ? ` — ${esc(S.ha.error)}` : ""}`) : "MQTT off"}</div></div>
  </div>
  <h2 class="sec">Application</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Mixer meters<small>Pre-fade: input level. Post-fade: after the fader (what you hear in the mix).</small></div><div class="v"><div class="seg"><button data-act="meter-mode" data-v="pre" class="${cfg.prefs.meter_mode === "pre" ? "on" : ""}">Pre-fade</button><button data-act="meter-mode" data-v="post" class="${cfg.prefs.meter_mode === "post" ? "on" : ""}">Post-fade</button></div></div></div>
    <div class="set-row"><div class="k">Meter fall-off<small>Fast rise, smooth fall.</small></div><div class="v"><div class="seg">${[[0, "Off"], [36, "Light"], [18, "Medium"], [9, "Slow"]].map(([r, n]) => `<button data-act="meter-release" data-v="${r}" class="${(cfg.prefs.meter_release ?? 36) === r ? "on" : ""}">${n}</button>`).join("")}</div></div></div>
    <div class="set-row"><label class="k" for="cliphold">Clip indicator hold</label><div class="v"><select id="cliphold" class="sel" style="width:140px">${[0, 1, 3, 5, 10, 30].map((s) => `<option value="${s}" ${s === cfg.prefs.clip_hold ? "selected" : ""}>${s ? s + " s" : "off"}</option>`).join("")}</select></div></div>
  </div>
  <h2 class="sec">Device</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Save to device<small>Stores the current routing and mixer in the Scarlett so it works after power-on without a computer (standalone).</small></div><div class="v"><button class="btn" data-act="save-hw">Save to device</button></div></div>
  </div>
  <h2 class="sec">Backup</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Export everything<small>One file with all settings and presets: mixer, routing, monitor, speaker sets, talkback, keyboard/MIDI assignments, watcher and Home Assistant (including the MQTT password).</small></div><div class="v"><a class="btn" href="/api/backup">Export</a></div></div>
    <div class="set-row"><div class="k">Import<small>Restores a backup file: settings and presets are replaced, the mixer and routing are sent to the device.</small></div><div class="v"><button class="btn" data-act="backup-import">Import…</button><input type="file" id="backup-file" accept=".json,application/json" hidden></div></div>
  </div>
  <h2 class="sec">Features</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Audio watcher<small>Switches speakers on smart plugs when audio plays, drives WLED strips and HTTP endpoints. Off: no audio is captured, no URLs are called and the Watcher tab is hidden.</small></div>
      <div class="v"><label class="toggle"><input type="checkbox" data-w="active" data-wt="bool" ${cfg.watcher.active !== false ? "checked" : ""}><span></span></label></div></div>
  </div>
  <h2 class="sec">Security</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Panel password<small>${S.auth?.enabled ? "Set. Other devices log in once and stay logged in." : "Not set: anyone on your network can open this panel."} The Home Assistant integration takes the same password.</small></div>
      <div class="v"><button class="btn" data-act="pw-set">${S.auth?.enabled ? "Change…" : "Set password…"}</button>${S.auth?.enabled ? `<button class="btn" data-act="pw-remove">Remove</button>` : ""}</div></div>
    <div class="set-row"><div class="k">No password on this computer<small>The tray icon and browsers on this computer open the panel without logging in.</small></div>
      <div class="v"><label class="toggle"><input type="checkbox" id="pw-local" ${S.auth?.local_free !== false ? "checked" : ""}><span></span></label></div></div>
    ${S.auth?.enabled && !S.auth?.local ? `<div class="set-row"><div class="k">This device<small>Logged in.</small></div><div class="v"><button class="btn" data-act="logout">Log out</button></div></div>` : ""}
  </div>
  <h2 class="sec">Remote access</h2>
  <div class="card set-card">
    <div class="set-row"><div class="k">Open on a phone or tablet on the same network<small>On the phone: browser menu → “Add to Home screen” to launch it like an app.</small></div>
    <div class="v urls">${S.urls.length ? S.urls.map((u) => `<a href="${esc(u)}">${esc(u)}</a>`).join("") : `<span class="muted">No network address found</span>`}</div></div>
  </div>
  <p class="set-about"><button class="btn" data-act="go-about">About Scarlett ReMix</button></p>
  ${footLine()}`;
  $("#pw-local").onchange = (e) => cmdNow({ op: "auth_local", value: e.target.checked }).then(loadState).then(render).catch((err) => toast(err.message, true));
  $("#tbch").onchange = (e) => cmd({ op: "talkback", field: "channel", value: +e.target.value });
  $("#tblvl").onchange = (e) => cmd({ op: "talkback", field: "level", value: +e.target.value });
  $("#tbdim").onchange = (e) => cmd({ op: "talkback", field: "dim_others_db", value: +e.target.value });
  $("#cliphold").onchange = (e) => cmd({ op: "prefs", field: "clip_hold", value: +e.target.value });
  $("#autosw").onchange = (e) => cmd({ op: "prefs", field: "auto_sw", value: e.target.checked });
  $("#osd").onchange = (e) => cmd({ op: "prefs", field: "osd", value: e.target.checked });
  document.querySelectorAll("[data-osdpos]").forEach((b) => b.onclick = () => cmd({ op: "prefs", field: "osd_pos", value: b.dataset.osdpos }));
  const hwx = $("#hwmonexp");
  if (hwx) hwx.onchange = (e) => cmd({ op: "prefs", field: "hw_monitor_exp", value: e.target.checked });
  $("#keystep").onchange = (e) => cmd({ op: "controls", field: ctl.curve === "linear" ? "step" : "step_pct", value: +e.target.value });
  document.querySelectorAll("[data-curve]").forEach((b) => b.onclick = () => cmd({ op: "controls", field: "curve", value: b.dataset.curve }));
  $("#backup-file").onchange = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    try {
      const j = JSON.parse(await f.text());
      if (!(await confirmBox("Import backup?", `All current settings and presets will be replaced with <b>${esc(f.name)}</b>.`, "Import"))) return;
      await cmdNow({ op: "backup_restore", data: j });
      toast("Backup imported");
      await loadState(); render();
    } catch (err) { toast(`Import failed: ${err.message}`, true); }
  };
  $("#keysup").onchange = (e) => cmd({ op: "controls", field: "suppress", value: e.target.checked });
  $("#mididev").onchange = (e) => cmd({ op: "controls", field: "midi_device", value: e.target.value.replace(/ \(not connected\)$/, "") });
  $("#midich").onchange = (e) => cmd({ op: "controls", field: "midi_channel", value: +e.target.value });
  $$("[data-midimode]", v).forEach((s) => (s.onchange = () => cmd({ op: "binding_mode", src: s.dataset.midimode, mode: s.value })));
  $$("[data-ctlpair]", v).forEach((cb) => (cb.onchange = () => cmd({ op: "monitor", field: "controlled", value: $$("[data-ctlpair]:checked", v).map((x) => +x.dataset.ctlpair) })));
  $$("[data-tbmix]", v).forEach((cb) => (cb.onchange = () => cmd({ op: "talkback", field: "mixes", value: $$("[data-tbmix]:checked", v).map((x) => +x.dataset.tbmix) })));
}

/* ------------------------------------------------------------------ events */
const MON_TARGET = { main: "mon:alt", alt: "mon:alt", hw: "mon:hw", sw: "mon:hw", vol: "lv", talk: "talk" };
async function onClick(e) {
  if (e.target.closest("#preset-badge")) { presetQuick(); return; }
  const tp = e.target.closest("[data-theme-pick]");
  if (tp) { pickTheme(tp.dataset.themePick); return; }
  const nav = e.target.closest("#nav button");
  if (nav) { S.view = nav.dataset.view; localSet("view", S.view); render(); $("#view").scrollTop = 0; return; }
  const sb = e.target.closest("[data-set]");
  if (sb) {
    if (S.learnMode) { learn("mon:alt", sb); return; }
    S.cfg.monitor.speaker_set = +sb.dataset.set;
    cmd({ op: "monitor", field: "speaker_set", value: +sb.dataset.set });
    renderOutputsPanel();
    return;
  }
  const m = e.target.closest("[data-mon]");
  if (m && m.dataset.mon === "talk" && S.cfg.talkback.mode === "momentary" && !S.learnMode) return;   // pointer events
  if (m && (!m.disabled || S.learnMode)) {
    const mon = S.cfg.monitor, k = m.dataset.mon;
    if (S.learnMode) { learn(MON_TARGET[k] || `mon:${k}`, m); return; }
    if (k === "main" || k === "alt") { if (mon.speaker_switching) cmd({ op: "monitor", field: "alt", value: k === "alt" }); }
    else if (k === "hw" || k === "sw") {
      if ((k === "sw") === !mon.hw_control) return;
      mon.hw_control = k === "hw";
      cmd({ op: "monitor", field: "hw_control", value: k === "hw" });
      renderOutputsPanel();
      if (!$("#modal").hidden) volModal();
    }
    else if (k === "vol") volModal();
    else if (k === "talk") cmd({ op: "talkback", field: "on", value: !S.cfg.talkback.on });
    else {
      mon[k] = !mon[k];                       // optimistic: LED-style buttons react instantly
      cmd({ op: "monitor", field: k, value: mon[k] });
      renderOutputsPanel();
    }
    return;
  }
  if (e.target.closest("select")) return;            // source pickers inside strip headers
  const lt = e.target.closest("[data-learn]");
  if (lt && S.learnMode) { learn(lt.dataset.learn, lt); return; }
  const a = e.target.closest("[data-act]");
  if (!a) return;
  const act = a.dataset.act, k = S.mix, cfg = S.cfg;
  if (S.learnMode && ["rename-ch", "mixmenu", "routed-edit", "link"].includes(act)) return;
  switch (act) {
    case "tab-mix": S.mix = +a.dataset.k; localSet("mix", S.mix); render(); break;
    case "mute": case "solo": {
      const ch = +a.dataset.ch, st = cfg.mixes[k].strips[ch];
      cmd({ op: "strip", mix: k, ch, field: act, value: !st[act] }); break;
    }
    case "pfl": {
      const ch = +a.dataset.ch, base = cfg.channels[ch & ~1].link ? ch & ~1 : ch;
      cmd({ op: "channel", ch, field: "pfl", value: !cfg.channels[base].pfl }); break;
    }
    case "clear-pfl": cfg.channels.forEach((c, ch) => c.pfl && cmd({ op: "channel", ch, field: "pfl", value: false })); break;
    case "link": e.stopPropagation(); cmd({ op: "channel", ch: +a.dataset.ch, field: "link", value: !cfg.channels[+a.dataset.ch].link }); break;
    case "mixmute": cmd({ op: "mix", mix: k, field: "mute", value: !cfg.mixes[k].mute }); break;
    case "clear-solo": cfg.mixes[k].strips.forEach((s, ch) => s.solo && cmd({ op: "strip", mix: k, ch, field: "solo", value: false })); break;
    case "routed-edit": routedEditor(); break;
    case "channels": channelsEditor(); break;
    case "layout": layoutEditor(); break;
    case "mixmenu": mixMenu(); break;
    case "rename-ch": {
      const ch0 = +a.dataset.ch, ch = cfg.channels[ch0 & ~1].link ? ch0 & ~1 : ch0;
      const n = await askText(`Name of channel ${ch + 1}${cfg.channels[ch & ~1].link ? "-" + ((ch & ~1) + 2) : ""}`, cfg.channels[ch].name);
      if (n !== null) cmd({ op: "channel", ch, field: "name", value: n });
      break;
    }
    case "split": cmd({ op: "split", pair: +a.dataset.p, value: !cfg.split[+a.dataset.p] }); break;
    case "omute": {
      const bs = a.dataset.b.split(",").map(Number), on = !bs.every((b) => cfg.monitor.out_mute[b]);
      for (const b of bs) { cfg.monitor.out_mute[b] = on; cmd({ op: "monitor", field: "out_mute", bus: b, value: on }); }
      a.classList.toggle("on", on);
      break;
    }
    case "preset-new": { const n = await askText("New preset name", "", "Save preset"); if (n) { try { await cmdNow({ op: "preset_save", name: n }); toast(`Saved preset ${n}`); } catch (err) { toast(err.message, true); } } break; }
    case "preset-load": {
      const n = a.dataset.n;
      if (cfg.preset.dirty && !(await confirmBox("Load preset?", "The current preset has unsaved changes. They will be lost.", "Load"))) break;
      try { await cmdNow({ op: "preset_load", name: n }); toast(`Loaded ${n}`); } catch (err) { toast(err.message, true); }
      break;
    }
    case "preset-menu": presetMenu(a.dataset.n); break;
    case "preset-import": $("#preset-file").click(); break;
    case "copyto-menu": copyToMenu(); break;
    case "preset-quick": presetQuick(); break;
    case "theme-quick": themeQuick(); break;
    case "go-about": S.view = "about"; localSet("view", S.view); render(); $("#view").scrollTop = 0; break;
    case "pw-set": securityMenu(); break;
    case "pw-remove":
      if (await confirmBox("Remove the password?", "Anyone on your network will be able to open the panel again.", "Remove")) {
        try { await cmdNow({ op: "auth_password", password: "" }); toast("Password removed"); await loadState(); render(); } catch (err) { toast(err.message, true); }
      }
      break;
    case "logout": await fetch("/api/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); location.reload(); break;
    case "backup-import": $("#backup-file").click(); break;
    case "import-mc":
      try { await cmdNow({ op: "import_mixcontrol" }); toast("Added preset “MixControl (last state)” — load it to restore"); } catch (err) { toast(err.message, true); }
      break;
    case "meter-mode": cmd({ op: "prefs", field: "meter_mode", value: a.dataset.v }); break;
    case "tb-mode": cmd({ op: "talkback", field: "mode", value: a.dataset.v }); break;
    case "set-add": { const sets = structuredClone(cfg.monitor.speaker_sets); sets.push({ name: `Set ${sets.length + 1}`, pairs: [] }); cmd({ op: "monitor", field: "speaker_sets", value: sets }); break; }
    case "set-del": { const sets = structuredClone(cfg.monitor.speaker_sets); sets.splice(+a.dataset.i, 1); cmd({ op: "monitor", field: "speaker_sets", value: sets }); break; }
    case "watch-pause": cmd({ op: "watcher", field: "enabled", value: !cfg.watcher.enabled }); break;
    case "target-on": cmd({ op: "watcher_on", target: +a.dataset.i }); break;
    case "target-off": cmd({ op: "watcher_off", target: +a.dataset.i }); break;
    case "meter-release": cmd({ op: "prefs", field: "meter_release", value: +a.dataset.v }); break;
    case "key-learn": S.ctl.learn = a.dataset.t; cmd({ op: "learn", target: a.dataset.t }); render(); break;
    case "learn-cancel": S.ctl.learn = null; cmd({ op: "learn_cancel" }); render(); break;
    case "key-del": cmd({ op: "binding_delete", kind: "key", src: a.dataset.src }); break;
    case "midi-del": cmd({ op: "binding_delete", kind: "midi", src: a.dataset.src }); break;
    case "midi-rescan": cmd({ op: "controls", field: "midi_device", value: cfg.controls.midi.device }); break;
    case "learn-toggle": setLearnMode(!S.learnMode); if (S.view === "settings") render(); break;
    case "learn-off": setLearnMode(false); if (S.view === "settings") render(); break;
    case "watch-on": cmd({ op: "watcher_on" }); break;
    case "watch-off": cmd({ op: "watcher_off" }); break;
    case "watch-test": cmd({ op: "watcher_test", kind: a.dataset.k, target: +(a.dataset.i || 0) }); toast("Test request sent"); break;
    case "watch-refresh": cmd({ op: "watcher_devices" }); setTimeout(async () => { await loadState(); render(); }, 800); break;
    case "save-hw":
      if (await confirmBox("Save to device?", "The current routing and mixer will be stored in the Scarlett and loaded at power-on.", "Save")) {
        try { await cmdNow({ op: "save_to_hardware" }); toast("Saved to device"); } catch (err) { toast(err.message, true); }
      }
      break;
  }
}
function fieldValue(t) {
  const k = t.dataset.wt;
  if (k === "bool") return t.checked;
  if (k === "num") return +t.value;
  if (k === "lines") return t.value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  return t.value;
}
function onChange(e) {
  const t = e.target;
  if (t.dataset.w) { cmd({ op: "watcher", field: t.dataset.w, value: fieldValue(t) }); return; }
  if (t.dataset.setname !== undefined || t.dataset.setpair !== undefined) {
    const sets = structuredClone(S.cfg.monitor.speaker_sets);
    $$("[data-setname]").forEach((x) => { sets[+x.dataset.setname].name = x.value; });
    sets.forEach((st) => (st.pairs = []));
    $$("[data-setpair]").forEach((x) => { const [i, p] = x.dataset.setpair.split(":").map(Number); if (x.checked) sets[i].pairs.push(p); });
    cmd({ op: "monitor", field: "speaker_sets", value: sets });
    return;
  }
  if (t.dataset.ha) { cmd({ op: "ha", field: t.dataset.ha, value: fieldValue(t) }); return; }
  if (t.dataset.wsrc !== undefined) {
    const sources = $$("[data-wsrc]").filter((x) => x.checked).map((x) => JSON.parse(x.dataset.wsrc));
    cmd({ op: "watcher_sources", sources });
    return;
  }
  if (t.dataset.route) {
    const [kind, idx, stereo] = t.dataset.route.split(":");
    cmd({ op: "route", kind, index: +idx, source: +t.value, stereo: stereo === "1" });
  }
  if (t.dataset.act === "speaker-switching") cmd({ op: "monitor", field: "speaker_switching", value: t.checked });
}

/* ------------------------------------------------------------------ boot */
function updateDbTexts() {
  for (const el of $$("[data-db]")) {
    const v = meterValue(el.dataset.db);
    el.textContent = v == null || v <= -119 ? "-∞" : v.toFixed(1);
  }
  setTimeout(updateDbTexts, 250);
}
async function boot() {
  document.addEventListener("click", onClick);
  document.addEventListener("change", onChange);
  document.addEventListener("pointerdown", onPointerDown);
  document.addEventListener("wheel", onWheel, { passive: false });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("#modal").hidden) closeModal(); else if (S.learnMode) setLearnMode(false);
  });
  $("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
  for (;;) {
    try { await loadState(); break; } catch { S.online = false; renderBanner(); await new Promise((r) => setTimeout(r, 2000)); }
  }
  S.online = true;
  const qv = new URLSearchParams(location.search).get("v");
  if (qv && VIEW_TITLES[qv]) S.view = qv;
  render();
  connectEvents();
  requestAnimationFrame(tickMeters);
  updateDbTexts();
}
boot();
