"use strict";

const TOKEN_KEY = "pcr-token";
const PING_MS = 2000;
const RECONNECT_MAX_MS = 1500;
const STALE_MS = 5000;
const WAKE_CHECK_MS = 700;
const TAP_MS = 220;
const TAP_SLOP_PX = 9;
const HOLD_MS = 420;
const SCROLL_STEP_PX = 22;
const SWIPE_PX = 50;
const AXIS_LOCK_PX = 14;
const SWIPE_KEYS = { 2: { left: "forward", right: "back" }, 3: { left: "ws-next", right: "ws-prev" } };
const BASE_GAIN = 1.5;
const ACCEL_GAIN = 2.6;
const ACCEL_FROM = 0.12;
const ACCEL_SPAN = 1.4;

const $ = (sel) => document.querySelector(sel);

function storedToken() {
  const fromUrl = new URLSearchParams(location.search).get("t");
  try {
    if (fromUrl) localStorage.setItem(TOKEN_KEY, fromUrl);
    return fromUrl || localStorage.getItem(TOKEN_KEY);
  } catch (error) {
    if (error instanceof DOMException) return fromUrl;
    throw error;
  }
}

/* Haptic tick: toggling an iOS 18 switch input gives a light tap. Elsewhere, vibrate. */
function haptic() {
  if (navigator.vibrate) navigator.vibrate(8);
  else $(".haptic").click();
}

/* Connection */

const link = (() => {
  const token = storedToken();
  const status = $("#status");
  const statusText = $("#status-text");
  let socket = null;
  let retryMs = 150;
  let retryTimer = 0;
  let pingTimer = 0;
  let lastSeen = 0;
  const hooks = { onOpen() {}, onFrame() {} };

  function setState(state, text) {
    status.dataset.state = state;
    statusText.textContent = text;
  }

  function drop() {
    clearInterval(pingTimer);
    clearTimeout(retryTimer);
    if (!socket) return;
    socket.onopen = socket.onmessage = socket.onclose = socket.onerror = null;
    try { socket.close(); } catch {}
    socket = null;
  }

  function connect() {
    drop();
    setState("connecting", "Connecting");
    const s = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(token || "")}`);
    s.binaryType = "arraybuffer";
    socket = s;
    s.onopen = () => {
      retryMs = 150;
      lastSeen = performance.now();
      setState("live", "Live");
      ping();
      pingTimer = setInterval(ping, PING_MS);
      hooks.onOpen();
    };
    s.onmessage = (event) => {
      if (typeof event.data === "string") receive(JSON.parse(event.data));
      else {
        lastSeen = performance.now();
        hooks.onFrame(event.data);
      }
    };
    s.onclose = () => {
      drop();
      setState("offline", "Offline");
      retryTimer = setTimeout(connect, retryMs);
      retryMs = Math.min(retryMs * 2, RECONNECT_MAX_MS);
    };
  }

  function isOpen() {
    return socket !== null && socket.readyState === WebSocket.OPEN;
  }

  function receive(msg) {
    lastSeen = performance.now();
    if (msg.k === "pong") setState("live", `${Math.max(1, Math.round(performance.now() - msg.id))} ms`);
    if (msg.k === "err") toast(msg.m);
  }

  function ping() {
    if (isOpen() && performance.now() - lastSeen > STALE_MS) {
      connect();
      return;
    }
    send({ k: "ping", id: Math.round(performance.now()) });
  }

  function send(msg) {
    if (isOpen()) socket.send(JSON.stringify(msg));
    else if (!socket || socket.readyState !== WebSocket.CONNECTING) wake();
  }

  function wake() {
    if (!isOpen()) {
      retryMs = 150;
      connect();
      return;
    }
    const asked = performance.now();
    ping();
    setTimeout(() => { if (lastSeen < asked) connect(); }, WAKE_CHECK_MS);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") wake();
  });
  addEventListener("pageshow", wake);
  addEventListener("focus", wake);
  addEventListener("online", wake);

  connect();
  return { send, hooks, token };
})();

let toastTimer = 0;
function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.classList.add("is-shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("is-shown"), 1400);
}

/* Trackpad */

function centroid(touches) {
  let x = 0;
  let y = 0;
  for (const t of touches) { x += t.clientX; y += t.clientY; }
  return { x: x / touches.length, y: y / touches.length };
}

function gain(pxPerMs) {
  const t = Math.min(Math.max((pxPerMs - ACCEL_FROM) / ACCEL_SPAN, 0), 1);
  return BASE_GAIN + ACCEL_GAIN * t * t;
}

const pad = (() => {
  const el = $("#pad");
  const dot = $("#touch-dot");
  const g = { fingers: 0, start: 0, moved: 0, last: null, lastT: 0, holdTimer: 0, dragging: false, x: 0, y: 0, axis: null, swiped: false };
  const out = { dx: 0, dy: 0, fx: 0, fy: 0, sx: 0, sy: 0, frame: 0 };

  function flush() {
    out.frame = 0;
    const dx = Math.trunc(out.fx);
    const dy = Math.trunc(out.fy);
    if (dx || dy) {
      out.fx -= dx;
      out.fy -= dy;
      link.send({ k: "m", x: dx, y: dy });
    }
  }

  function queueMove(dx, dy) {
    out.fx += dx;
    out.fy += dy;
    if (!out.frame) out.frame = requestAnimationFrame(flush);
  }

  function scroll(dx, dy) {
    out.sx += dx;
    out.sy += dy;
    const steps = { x: Math.trunc(out.sx / SCROLL_STEP_PX), y: Math.trunc(out.sy / SCROLL_STEP_PX) };
    if (!steps.x && !steps.y) return;
    out.sx -= steps.x * SCROLL_STEP_PX;
    out.sy -= steps.y * SCROLL_STEP_PX;
    link.send({ k: "s", x: -steps.x, y: steps.y });
  }

  function multi(dx, dy) {
    g.x += dx;
    g.y += dy;
    if (!g.axis) {
      if (Math.hypot(g.x, g.y) < AXIS_LOCK_PX) return;
      g.axis = Math.abs(g.x) > Math.abs(g.y) ? "x" : "y";
    }
    if (g.axis === "y") {
      if (g.fingers === 2) scroll(0, dy);
      return;
    }
    if (g.swiped || Math.abs(g.x) < SWIPE_PX) return;
    g.swiped = true;
    link.send({ k: "key", n: SWIPE_KEYS[Math.min(g.fingers, 3)][g.x < 0 ? "left" : "right"] });
    haptic();
  }

  function showDot(touch) {
    const r = el.getBoundingClientRect();
    dot.style.transform = `translate(${touch.clientX - r.left}px, ${touch.clientY - r.top}px) scale(1)`;
  }

  function startHold() {
    g.dragging = true;
    el.classList.add("is-dragging");
    link.send({ k: "d", b: "l", on: true });
    haptic();
  }

  function endHold() {
    if (!g.dragging) return;
    g.dragging = false;
    el.classList.remove("is-dragging");
    link.send({ k: "d", b: "l", on: false });
  }

  el.addEventListener("touchstart", (e) => {
    e.preventDefault();
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    const now = performance.now();
    if (g.fingers === 0) { g.start = now; g.moved = 0; g.x = 0; g.y = 0; g.axis = null; g.swiped = false; }
    g.fingers = Math.max(g.fingers, e.touches.length);
    g.last = centroid(e.touches);
    g.lastT = now;
    clearTimeout(g.holdTimer);
    if (e.touches.length === 1 && !g.dragging) g.holdTimer = setTimeout(startHold, HOLD_MS);
    el.classList.add("is-touching", "is-used");
    showDot(e.touches[0]);
  }, { passive: false });

  el.addEventListener("touchmove", (e) => {
    e.preventDefault();
    const now = performance.now();
    const c = centroid(e.touches);
    const dx = c.x - g.last.x;
    const dy = c.y - g.last.y;
    const dist = Math.hypot(dx, dy);
    g.moved += dist;
    if (g.moved > TAP_SLOP_PX) clearTimeout(g.holdTimer);
    if (g.fingers >= 2) {
      if (e.touches.length >= Math.min(g.fingers, 3)) multi(dx, dy);
    } else {
      const k = gain(dist / Math.max(now - g.lastT, 1));
      queueMove(dx * k, dy * k);
    }
    g.last = c;
    g.lastT = now;
    showDot(e.touches[0]);
  }, { passive: false });

  function touchEnd(e) {
    e.preventDefault();
    if (e.touches.length > 0) { g.last = centroid(e.touches); return; }
    clearTimeout(g.holdTimer);
    const quick = performance.now() - g.start < TAP_MS + (g.fingers > 1 ? 80 : 0);
    const isTap = quick && g.fingers < 3 && g.moved < TAP_SLOP_PX * g.fingers && !g.dragging;
    if (isTap) {
      link.send({ k: "c", b: g.fingers > 1 ? "r" : "l" });
      haptic();
    }
    endHold();
    g.fingers = 0;
    out.sx = 0;
    out.sy = 0;
    el.classList.remove("is-touching");
  }

  el.addEventListener("touchend", touchEnd, { passive: false });
  el.addEventListener("touchcancel", touchEnd, { passive: false });
  return { endHold };
})();

/* Keyboard */

(() => {
  const input = $("#type-input");
  const live = $("#live");
  let sent = [];

  const isLive = () => live.getAttribute("aria-pressed") === "true";

  function typeDiff() {
    const next = Array.from(input.value);
    let common = 0;
    while (common < sent.length && common < next.length && sent[common] === next[common]) common++;
    const bs = sent.length - common;
    const s = next.slice(common).join("");
    if (bs || s) link.send({ k: "type", bs, s });
    sent = next;
  }

  function reset() {
    input.value = "";
    sent = [];
  }

  input.addEventListener("input", () => { if (isLive()) typeDiff(); });

  input.addEventListener("keydown", (e) => {
    if (isLive() && e.key === "Backspace" && input.value === "") link.send({ k: "key", n: "backspace" });
  });

  $("#type-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (isLive()) link.send({ k: "key", n: "enter" });
    else if (input.value) link.send({ k: "type", bs: 0, s: input.value });
    reset();
  });

  live.addEventListener("click", () => {
    live.setAttribute("aria-pressed", String(!isLive()));
    reset();
    toast(isLive() ? "Types as you go" : "Types on send");
  });
})();

/* Sound on the phone */

/* Each 10 ms piece of the PC's sound is scheduled for the exact moment it should play. It starts START_S
   ahead, adds GROW_S of cushion after every dropout, and drops pieces if it ever runs SLACK_S ahead. */
const phoneSound = (() => {
  const SOURCE_RATE = 48000;
  const START_S = 0.04;
  const GROW_S = 0.01;
  const CEILING_S = 0.12;
  const SLACK_S = 0.06;
  const button = $("#phone-sound");
  const state = $("#phone-sound-state");
  const output = $("#phone-audio");
  let context = null;
  let destination = null;
  let nextAt = 0;
  let lead = START_S;
  let wanted = false;
  let meter = 0;

  function show(text) {
    button.setAttribute("aria-pressed", String(wanted));
    state.textContent = text;
  }

  function audioContext() {
    try {
      return new AudioContext({ latencyHint: "interactive", sampleRate: SOURCE_RATE });
    } catch (error) {
      if (error instanceof DOMException) return new AudioContext({ latencyHint: "interactive" });
      throw error;
    }
  }

  function play(data) {
    const pcm = new Int16Array(data);
    const frames = pcm.length >> 1;
    const now = context.currentTime;
    if (nextAt === 0) {
      nextAt = now + lead;
    } else if (nextAt < now) {
      lead = Math.min(lead + GROW_S, CEILING_S);
      nextAt = now + lead;
    } else if (nextAt - now > lead + SLACK_S) {
      return;
    }
    const buffer = context.createBuffer(2, frames, SOURCE_RATE);
    const left = buffer.getChannelData(0);
    const right = buffer.getChannelData(1);
    for (let i = 0; i < frames; i++) {
      left[i] = pcm[2 * i] / 32768;
      right[i] = pcm[2 * i + 1] / 32768;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(destination);
    source.start(nextAt);
    nextAt += frames / SOURCE_RATE;
  }

  async function start() {
    context = audioContext();
    destination = context.createMediaStreamDestination();
    output.srcObject = destination.stream;
    await output.play();
    nextAt = 0;
    lead = START_S;
    wanted = true;
    link.hooks.onFrame = play;
    meter = setInterval(() => show(`${Math.max(0, Math.round((nextAt - context.currentTime) * 1000))} ms`), 300);
    show("starting");
    link.send({ k: "audio", on: true });
  }

  function stop() {
    wanted = false;
    clearInterval(meter);
    link.hooks.onFrame = () => {};
    link.send({ k: "audio", on: false });
    output.srcObject = null;
    if (context) context.close();
    context = null;
    show("off");
  }

  button.addEventListener("click", async () => {
    if (wanted) return stop();
    try {
      await start();
    } catch (error) {
      if (!(error instanceof DOMException)) throw error;
      stop();
      toast("Sound is not available here");
    }
  });

  link.hooks.onOpen = () => {
    if (!wanted) return;
    context.resume();
    nextAt = 0;
    link.send({ k: "audio", on: true });
  };
})();

/* Buttons, tabs */

document.addEventListener("click", (e) => {
  const key = e.target.closest("[data-key]");
  const app = e.target.closest("[data-app]");
  if (key) link.send({ k: "key", n: key.dataset.key });
  if (app) {
    link.send({ k: "app", n: app.dataset.app });
    toast(app.dataset.app === "spotify" ? "Spotify" : `Opening ${app.querySelector(".app-name").textContent}`);
  }
});

/* iOS 26.5 only plays a haptic when the finger itself lands on a switch, so every button carries an invisible one. */
document.querySelectorAll("button").forEach((button) => {
  if (button.type === "submit" && button.form) {
    button.type = "button";
    button.addEventListener("click", () => button.form.requestSubmit());
  }
  const label = document.createElement("label");
  label.className = "tap";
  label.setAttribute("aria-hidden", "true");
  const input = document.createElement("input");
  input.type = "checkbox";
  input.tabIndex = -1;
  input.setAttribute("switch", "");
  input.addEventListener("click", (e) => e.stopPropagation());
  label.append(input);
  label.addEventListener("click", () => { if (navigator.vibrate) navigator.vibrate(8); });
  button.append(label);
});

(() => {
  const tabs = Array.from(document.querySelectorAll(".tab"));
  const thumb = $("#tab-thumb");
  tabs.forEach((tab, index) => tab.addEventListener("click", () => {
    tabs.forEach((t) => t.setAttribute("aria-selected", String(t === tab)));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("is-active", p.dataset.panel === tab.dataset.tab));
    thumb.style.transform = `translateX(${index * 100}%)`;
    if (document.activeElement instanceof HTMLInputElement) document.activeElement.blur();
  }));
})();

window.addEventListener("blur", () => pad.endHold());
