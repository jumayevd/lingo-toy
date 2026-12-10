// Lingo web client.
//
// Activities (vocabulary units, song practice, review game, conversations) run as a hands-free
// voice call with Gemini Live: the browser streams the microphone with a short-lived token from
// /api/live-token and Gemini decides when the learner has finished talking. Lingo drives the
// screen through tools (cards, stars, the sing-along). Songs are played by music.js from their
// notes, with the lyrics lit up syllable by syllable.
//
// With the "pipeline" engine (/api/turn: speech-to-text -> LLM -> text-to-speech on the server)
// the learner holds Lingo to talk instead.

import { scheduleSong } from "./music.js";

const $ = (sel) => document.querySelector(sel);
const els = {
  app: $(".app"),
  name: $("#toy-name"),
  starsTotal: $("#stars-total"),
  streak: $("#streak"),
  home: $("#home"),
  heroHint: $("#hero-hint"),
  goalRing: $("#goal-ring"),
  goalValue: $("#goal-value"),
  goalTarget: $("#goal-target"),
  continueBtn: $("#continue-btn"),
  continueEmoji: $("#continue-emoji"),
  continueLabel: $("#continue-label"),
  continueTitle: $("#continue-title"),
  continueBar: $("#continue-bar"),
  units: $("#units"),
  songs: $("#songs"),
  reviews: $("#reviews"),
  chats: $("#chats"),
  lesson: $("#lesson"),
  lessonTitle: $("#lesson-title"),
  backBtn: $("#back-btn"),
  songBtn: $("#song-btn"),
  wordStars: $("#word-stars"),
  score: $("#score"),
  scoreValue: $("#score-value"),
  talk: $("#talk-btn"),
  caption: $("#caption"),
  youCaption: $("#you-caption"),
  card: $("#card"),
  cardEmoji: $("#card-emoji"),
  cardEn: $("#card-en"),
  cardUz: $("#card-uz"),
  micBtn: $("#mic-btn"),
  status: $("#status"),
  logBtn: $("#log-btn"),
  log: $("#log"),
  logClose: $("#log-close"),
  keyboardBtn: $("#keyboard-btn"),
  form: $("#text-form"),
  input: $("#text-input"),
  conversation: $("#conversation"),
  songDlg: $("#song"),
  songTitle: $("#song-title"),
  songStop: $("#song-stop"),
  songAgain: $("#song-again"),
  songBar: $("#song-bar"),
  kCount: $("#k-count"),
  kLine: $("#k-line"),
  kUz: $("#k-uz"),
  kNext: $("#k-next"),
  confetti: $("#confetti"),
  toast: $("#toast"),
  settings: $("#settings"),
  accessCode: $("#access-code"),
  soundFx: $("#sound-fx"),
  resetProgress: $("#reset-progress"),
  tpl: $("#bubble-tpl"),
};

const TARGET_RATE = 16000; // microphone audio sent to Gemini / the server
const LIVE_OUT_RATE = 24000; // Gemini's voice
const LIVE_CHUNK = TARGET_RATE / 10; // stream 100 ms per message
// While Lingo is talking, only a clearly louder voice counts as the learner interrupting;
// quieter sound (Lingo's own voice leaking from the speaker) is sent as silence.
const BARGE_IN_RMS = 0.045;
const SILENCE_RMS = 0.012;
const PLAYBACK_LEAD_S = 0.2;
const MIC_RELEASE_MS = 120000;
const DAILY_GOAL = 5;
const REVIEW_MIN_WORDS = 3;
const CODE_KEY = "lingo.accessCode";
const PROGRESS_KEY = "lingo.progress.v1";
const LIVE_SDK_URL = "https://cdn.jsdelivr.net/npm/@google/genai@2.28.0/+esm";
// The persona treats this exact message as "greet the learner and begin the activity".
const START_SIGNAL = "[start]";
// Placeholders the transcriber emits for non-speech; not shown as words.
const NON_SPEECH = /^(null|undefined|<[^>]*>|\[[^\]]*\]|\([^)]*\))$/i;

const LABELS = {
  connecting: "Ulanmoqda…",
  listening: "Sizning navbatingiz — gapiring",
  thinking: "O'ylayapman…",
  speaking: "Lingo gapiryapti",
  muted: "Mikrofon o'chiq",
  hold: "Gapirish uchun Lingoni bosib turing",
  holding: "Tinglayapman… qo'yib yuboring",
};

// Inside the Android app (Capacitor) the screens are bundled, so the API lives elsewhere.
const IS_APP = Boolean(window.Capacitor?.isNativePlatform?.());
const API_BASE = IS_APP ? "https://lingo-toy.vercel.app" : "";
const api = (path) => `${API_BASE}${path}`;
// Native extras (haptics, back button, status bar) from native.js, only in the app.
const native = window.LingoNative ?? null;

let engineMode = "pipeline";
let accessCodeRequired = false;

// ---------------------------------------------------------------------------------------
// Storage (may be unavailable in private windows)

function loadCode() {
  try { return localStorage.getItem(CODE_KEY) || ""; } catch { return ""; }
}
function saveCode(code) {
  try { localStorage.setItem(CODE_KEY, code); } catch { /* this session only */ }
}
let accessCode = loadCode();

function headers() {
  const h = { "Content-Type": "application/json" };
  if (accessCode) h["X-Access-Code"] = accessCode;
  return h;
}

async function errorText(res) {
  try {
    const data = await res.json();
    return typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
  } catch {
    return `${res.status} ${res.statusText}`;
  }
}

// ---------------------------------------------------------------------------------------
// Lingo, the character: inline copies of the #lingo symbol so CSS can animate its parts.

function drawLingo() {
  const symbol = $("#lingo");
  document.querySelectorAll(".avatar-svg, .k-lingo, .hello-lingo").forEach((svg) => {
    svg.setAttribute("viewBox", symbol.getAttribute("viewBox"));
    svg.innerHTML = symbol.innerHTML;
  });
}

// ---------------------------------------------------------------------------------------
// Captions and the conversation log

function quoteMarkup(el, text) {
  // Highlight the English words Lingo puts in quotes, e.g. "apple".
  el.replaceChildren(...text.split(/("[^"]+"|“[^”]+”)/).map((part) => {
    if (/^["“]/.test(part)) {
      const q = document.createElement("span");
      q.className = "q";
      q.textContent = part;
      return q;
    }
    return document.createTextNode(part);
  }));
}

function setCaption(text) {
  const t = text.trim();
  quoteMarkup(els.caption, t.length > 260 ? `…${t.slice(-260)}` : t);
}

function setYouCaption(text) {
  els.youCaption.textContent = text.trim();
}

function addMessage(role, text) {
  const node = els.tpl.content.firstElementChild.cloneNode(true);
  node.classList.add(role);
  setText(node, text);
  els.conversation.append(node);
  els.conversation.scrollTop = els.conversation.scrollHeight;
  return node;
}

function setText(msg, text) {
  const bubble = msg.querySelector(".bubble");
  if (text === null) {
    bubble.innerHTML = '<span class="typing" aria-label="…"><i></i><i></i><i></i></span>';
    msg.dataset.pending = "1";
  } else {
    bubble.textContent = text;
    delete msg.dataset.pending;
  }
  els.conversation.scrollTop = els.conversation.scrollHeight;
}

function setMeta(msg, text) {
  msg.querySelector(".meta").textContent = text;
}

function showError(text) {
  addMessage("error", text);
  setCaption(text);
}

// ---------------------------------------------------------------------------------------
// The avatar's state and the microphone pill

function setState(name, label = LABELS[name] ?? name) {
  els.talk.dataset.state = name;
  els.status.textContent = label;
}

// Hands-free: derive what Lingo is doing from the audio and the session. When Lingo has
// finished its turn, the learner hears a soft cue and sees that it's their turn: the microphone
// is already listening, nothing to tap.
let lastState = "";
function refreshState() {
  if (engineMode !== "live" || els.lesson.hidden) return;
  const micOn = Boolean(live.micWanted && mic && !song.active);
  els.micBtn.dataset.on = micOn;
  let next;
  if (player.isPlaying() || live.turnOpen) next = "speaking";
  else if (!live.session) next = live.connecting ? "connecting" : "muted";
  else if (live.awaitingReply) next = "thinking";
  else if (micOn) next = "listening";
  else next = "muted";
  if (next === "listening" && lastState === "speaking" && !song.active) yourTurn();
  lastState = next;
  setState(next);
}

function yourTurn() {
  els.talk.classList.remove("your-turn");
  void els.talk.offsetWidth;
  els.talk.classList.add("your-turn");
  if (!els.soundFx.checked) return;
  const t = ctx().currentTime + 0.05;
  tone(784, t, 0.18, 0.05); // G5
  tone(1047, t + 0.12, 0.3, 0.05); // C6: a soft "your turn" ding
}

// ---------------------------------------------------------------------------------------
// Audio output (Lingo's voice), with a level meter that moves Lingo's mouth

let audioCtx = null;
function ctx() {
  if (!audioCtx) audioCtx = new AudioContext();
  if (audioCtx.state === "suspended") audioCtx.resume();
  return audioCtx;
}

const player = {
  head: 0,
  sources: new Set(),
  waiters: [],
  out: null,
  analyser: null,

  output() {
    if (!this.out) {
      const c = ctx();
      this.out = c.createGain();
      this.analyser = c.createAnalyser();
      this.analyser.fftSize = 512;
      this.out.connect(this.analyser);
      this.out.connect(c.destination);
    }
    return this.out;
  },

  isPlaying() {
    return this.sources.size > 0;
  },

  play(b64, rate) {
    const c = ctx();
    const bin = atob(b64);
    const n = bin.length >> 1;
    if (!n) return;
    const samples = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      let v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8);
      if (v >= 0x8000) v -= 0x10000;
      samples[i] = v / 32768;
    }
    const buf = c.createBuffer(1, n, rate);
    buf.copyToChannel(samples, 0);
    const src = c.createBufferSource();
    src.buffer = buf;
    src.connect(this.output());
    // Continue seamlessly after the previous chunk; after a gap leave some lead time for jitter.
    const at = this.head > c.currentTime ? this.head : c.currentTime + PLAYBACK_LEAD_S;
    src.start(at);
    this.head = at + buf.duration;
    const wasIdle = !this.sources.size;
    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      if (!this.sources.size) this.drained();
    };
    if (wasIdle) refreshState();
  },

  stop() {
    for (const src of this.sources) {
      try { src.stop(); } catch { /* already stopped */ }
    }
    this.sources.clear();
    this.head = 0;
    this.drained();
  },

  whenDrained(fn) {
    if (!this.sources.size) fn();
    else this.waiters.push(fn);
  },

  drained() {
    const waiters = this.waiters;
    this.waiters = [];
    waiters.forEach((fn) => fn());
    refreshState();
  },

  level() {
    if (!this.analyser || !this.sources.size) return 0;
    const data = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(data);
    let sum = 0;
    for (const v of data) sum += v * v;
    return Math.sqrt(sum / data.length);
  },
};

let mouth = 0;
let micLevel = 0;
function animateAvatar() {
  if (!els.lesson.hidden) {
    mouth = mouth * 0.55 + Math.min(1, player.level() * 7) * 0.45;
    els.talk.style.setProperty("--mouth", mouth.toFixed(3));
    els.talk.style.setProperty("--level", micLevel.toFixed(3));
  }
  requestAnimationFrame(animateAvatar);
}

function interrupt() {
  if (state.request) {
    state.request.abort();
    state.request = null;
  }
  player.stop();
}

// ---------------------------------------------------------------------------------------
// Microphone

const WORKLET_SRC = `
class Recorder extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}
registerProcessor("recorder", Recorder);
`;

let mic = null;
let workletReady = null;
let micReleaseTimer = 0;

async function openMic() {
  clearTimeout(micReleaseTimer);
  if (mic) return mic;
  const c = ctx();
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Bu brauzer bu yerda ovoz yozolmaydi. https:// yoki localhost orqali oching.");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  workletReady ??= c.audioWorklet.addModule(
    URL.createObjectURL(new Blob([WORKLET_SRC], { type: "application/javascript" })),
  );
  await workletReady;
  const source = c.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(c, "recorder");
  const sink = c.createGain();
  sink.gain.value = 0; // keeps the graph pulled without playing the mic back
  node.port.onmessage = (e) => onMicSamples(e.data);
  source.connect(node).connect(sink).connect(c.destination);
  mic = { stream, source, node, sink };
  return mic;
}

function releaseMicLater() {
  clearTimeout(micReleaseTimer);
  micReleaseTimer = setTimeout(() => {
    if (!mic || state.recording || (live.micWanted && !els.lesson.hidden)) return;
    mic.stream.getTracks().forEach((t) => t.stop());
    mic.source.disconnect();
    mic.node.disconnect();
    mic.sink.disconnect();
    mic = null;
    refreshState();
  }, MIC_RELEASE_MS);
}

function rmsOf(samples) {
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return Math.sqrt(sum / samples.length);
}

function onMicSamples(samples) {
  const rms = rmsOf(samples);
  micLevel = micLevel * 0.7 + Math.min(1, rms * 6) * 0.3;
  if (engineMode === "live") {
    live.stream(samples, rms);
  } else if (state.recording) {
    state.chunks.push(samples);
    state.peak = Math.max(state.peak, rms);
  }
}

// Downsample float audio to `n` PCM16 samples, averaging each window (a simple low-pass).
function downsample(input, ratio, n) {
  const out = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.max(start + 1, Math.min(input.length, Math.floor((i + 1) * ratio)));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = Math.max(-1, Math.min(1, sum / (end - start))) * 32767;
  }
  return { pcm: out, used: Math.floor(n * ratio) };
}

function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

// ---------------------------------------------------------------------------------------
// Hands-free voice session with Gemini Live

const live = {
  sdk: null,
  session: null,
  connecting: null,
  ops: [], // messages waiting for the session to connect
  micWanted: true,
  streaming: false, // audio has been sent since the last audioStreamEnd
  input: new Float32Array(0),
  awaitingReply: false,
  userText: "",
  userClosed: true, // the learner's last utterance has been answered; the next words start a new one
  botText: "",
  turnOpen: false,
  toolTurn: false,
  heardAt: 0,
  firstAudioAt: 0,
  lastBotMsg: null,

  ensure() {
    if (this.session) return Promise.resolve(this.session);
    this.connecting ??= this.connect().finally(() => {
      this.connecting = null;
      refreshState();
    });
    refreshState();
    return this.connecting;
  },

  async connect() {
    this.sdk ??= await import(LIVE_SDK_URL);
    const { token, model, api_version: apiVersion } = await takeToken(currentActivity());
    let setupDone;
    const setup = new Promise((resolve) => { setupDone = resolve; });
    const ai = new this.sdk.GoogleGenAI({ apiKey: token, httpOptions: { apiVersion } });
    const session = await ai.live.connect({
      model,
      config: { responseModalities: [this.sdk.Modality.AUDIO] }, // the rest is locked into the token
      callbacks: {
        onmessage: (msg) => {
          if (msg.setupComplete) setupDone();
          this.onMessage(msg);
        },
        onerror: (e) => console.warn("Gemini Live error", e),
        onclose: (e) => {
          if (this.session !== session) return;
          this.session = null;
          this.streaming = false;
          if (!els.lesson.hidden && e?.code !== 1000) {
            setCaption("Aloqa uzildi. Davom etish uchun mikrofonni bosing.");
          }
          refreshState();
        },
      },
    });
    await Promise.race([setup, new Promise((_, reject) => setTimeout(() => reject(new Error("ulanish vaqti tugadi")), 10000))]);
    this.session = session;
    for (const op of this.ops.splice(0)) this.sendNow(op);
    return session;
  },

  close() {
    this.ops = [];
    this.streaming = false;
    this.awaitingReply = false;
    try { this.session?.close(); } catch { /* already closed */ }
    this.session = null;
  },

  send(op) {
    if (this.session) this.sendNow(op);
    else this.ops.push(op);
  },

  sendNow(op) {
    try {
      if (op.text) this.session.sendClientContent({ turns: [{ role: "user", parts: [{ text: op.text }] }], turnComplete: true });
      else this.session.sendRealtimeInput(op);
    } catch { /* session closing */ }
  },

  // --- microphone -> Gemini ----------------------------------------------------------

  stream(samples, rms) {
    const active = this.micWanted && this.session && !song.active && !els.lesson.hidden;
    if (!active) {
      if (this.streaming) {
        this.sendNow({ audioStreamEnd: true });
        this.streaming = false;
      }
      this.input = new Float32Array(0);
      return;
    }
    const merged = new Float32Array(this.input.length + samples.length);
    merged.set(this.input);
    merged.set(samples, this.input.length);
    this.input = merged;
    const ratio = ctx().sampleRate / TARGET_RATE;
    if (this.input.length < LIVE_CHUNK * ratio) return;
    const n = Math.floor(this.input.length / ratio);
    const { pcm, used } = downsample(this.input, ratio, n);
    const chunkRms = rmsOf(this.input.subarray(0, used));
    this.input = this.input.slice(used);
    // Echo guard: while Lingo talks, quiet sound is probably its own voice from the speaker.
    if (player.isPlaying() && chunkRms < BARGE_IN_RMS) pcm.fill(0);
    this.streaming = true;
    this.sendNow({ audio: { data: toBase64(pcm.buffer), mimeType: `audio/pcm;rate=${TARGET_RATE}` } });
  },

  sendText(text, hidden = false) {
    if (!hidden) {
      this.closeUserTurn();
      addMessage("user", text);
      setYouCaption(text);
    }
    this.heardAt = performance.now();
    this.awaitingReply = true;
    this.ensure().catch((err) => this.fail(err));
    this.send({ text });
    refreshState();
  },

  fail(err) {
    this.ops = [];
    setCaption(`Ovozli suhbatni boshlab bo'lmadi: ${err.message}`);
    refreshState();
  },

  closeUserTurn() {
    const said = this.userText.trim();
    if (said && !NON_SPEECH.test(said)) addMessage("user", said);
    this.userText = "";
    this.userClosed = true;
  },

  // --- Gemini -> screen --------------------------------------------------------------

  onMessage(msg) {
    for (const call of msg.toolCall?.functionCalls ?? []) {
      this.toolTurn = true;
      this.handleTool(call);
    }
    if (msg.toolCallCancellation) song.stop();

    const sc = msg.serverContent;
    if (!sc) return;

    if (sc.inputTranscription?.text) {
      if (this.userClosed) {
        this.userText = "";
        this.userClosed = false;
      }
      this.userText += sc.inputTranscription.text;
      const said = this.userText.trim();
      if (!NON_SPEECH.test(said)) setYouCaption(said);
      this.awaitingReply = true;
      this.heardAt = performance.now();
      refreshState();
    }

    if (sc.modelTurn?.parts) {
      for (const part of sc.modelTurn.parts) {
        if (!part.inlineData?.data) continue;
        if (!this.turnOpen) this.openTurn();
        player.play(part.inlineData.data, LIVE_OUT_RATE);
      }
    }

    if (sc.outputTranscription?.text) {
      if (!this.turnOpen) this.openTurn();
      this.botText += sc.outputTranscription.text;
      setCaption(this.botText);
      noticeTranscript(this.botText);
    }

    if (sc.interrupted) {
      player.stop(); // the learner started talking: stop at once, like a person would
      this.closeTurn();
    }
    if (sc.turnComplete) {
      // A turn that only called a tool completes silently; the reply follows once the tool answers.
      if (this.toolTurn && !this.turnOpen) {
        this.toolTurn = false;
        return;
      }
      this.toolTurn = false;
      this.closeTurn();
    }
  },

  openTurn() {
    if (!this.userClosed) this.closeUserTurn();
    this.turnOpen = true;
    this.botText = "";
    this.awaitingReply = false;
    this.firstAudioAt = performance.now();
    this.lastBotMsg = addMessage("assistant", "");
    refreshState();
  },

  closeTurn() {
    if (!this.turnOpen) return;
    this.turnOpen = false;
    this.awaitingReply = false;
    if (this.lastBotMsg) {
      setText(this.lastBotMsg, this.botText.trim() || "…");
      if (this.heardAt && this.firstAudioAt > this.heardAt) {
        setMeta(this.lastBotMsg, `javob: ${((this.firstAudioAt - this.heardAt) / 1000).toFixed(1)} s`);
      }
    }
    this.heardAt = 0;
    refreshState();
  },

  handleTool(call) {
    Promise.resolve()
      .then(() => runTool(call.name, call.args ?? {}))
      .catch((err) => ({ ok: false, error: String(err?.message ?? err) }))
      .then((response) => {
        try {
          this.session?.sendToolResponse({ functionResponses: [{ id: call.id, name: call.name, response }] });
        } catch { /* session closed meanwhile */ }
      });
  },
};

function setMic(on) {
  live.micWanted = on;
  if (on) {
    openMic()
      .then(() => live.ensure())
      .catch((err) => {
        live.micWanted = false;
        els.form.hidden = false;
        toast(err.name === "NotAllowedError" ? "🎙 Mikrofonga ruxsat bering yoki yozing" : `🎙 ${err.message}`);
        refreshState();
      });
  }
  refreshState();
}

// ---------------------------------------------------------------------------------------
// Push-to-talk turns over HTTP (the "pipeline" engine)

const state = {
  history: [],
  request: null,
  recording: false,
  wantRecording: false,
  stopping: false,
  peak: 0,
  chunks: [],
  recordStart: 0,
};

async function startRecording() {
  if (state.recording || state.wantRecording) return;
  interrupt();
  state.wantRecording = true;
  try {
    await openMic();
  } catch (err) {
    state.wantRecording = false;
    setState("idle", LABELS.hold);
    toast(err.name === "NotAllowedError" ? "🎙 Mikrofonga ruxsat bering" : `🎙 ${err.message}`);
    return;
  }
  if (!state.wantRecording) return;
  state.chunks = [];
  state.peak = 0;
  state.recording = true;
  state.recordStart = performance.now();
  setState("listening", LABELS.holding);
}

function stopRecording() {
  state.wantRecording = false;
  if (!state.recording || state.stopping) return;
  state.stopping = true;
  setTimeout(finishRecording, 300); // keep the end of the last word
}

function finishRecording() {
  state.stopping = false;
  state.recording = false;
  releaseMicLater();
  const seconds = (performance.now() - state.recordStart) / 1000;
  if (seconds < 0.35 || state.peak < SILENCE_RMS) {
    setState("idle", seconds < 0.35 ? LABELS.hold : "Hech narsa eshitmadim");
    return;
  }
  const total = state.chunks.reduce((n, c) => n + c.length, 0);
  const input = new Float32Array(total);
  let offset = 0;
  for (const c of state.chunks) {
    input.set(c, offset);
    offset += c.length;
  }
  state.chunks = [];
  const ratio = ctx().sampleRate / TARGET_RATE;
  const { pcm } = downsample(input, ratio, Math.floor(total / ratio));
  sendTurn({ audio: toBase64(pcm.buffer), sample_rate: TARGET_RATE });
}

async function* readEvents(body) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (line) yield JSON.parse(line);
    }
  }
  if (buf.trim()) yield JSON.parse(buf);
}

// `hidden` sends a control message (START_SIGNAL) without showing it.
async function sendTurn({ hidden = false, ...payload }) {
  ctx();
  if (engineMode === "live") {
    if (payload.text) live.sendText(payload.text, hidden);
    return;
  }
  interrupt();
  const controller = new AbortController();
  state.request = controller;
  setState("thinking");
  const userMsg = hidden ? null : addMessage("user", payload.text ?? null);
  let botMsg = null;
  let botText = "";
  try {
    const res = await fetch(api("/api/turn"), {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ ...payload, history: state.history }),
      signal: controller.signal,
    });
    if (res.status === 401) {
      userMsg?.remove();
      openSettings();
      return;
    }
    if (!res.ok) throw new Error(await errorText(res));
    for await (const ev of readEvents(res.body)) {
      if (ev.type === "transcript" && ev.role === "user") {
        if (userMsg) setText(userMsg, ev.text);
        setYouCaption(ev.text);
      } else if (ev.type === "transcript") {
        botMsg ??= addMessage("assistant", "");
        botText = botText ? `${botText} ${ev.text}` : ev.text;
        setText(botMsg, botText);
        setCaption(botText);
      } else if (ev.type === "audio") {
        setState("speaking");
        player.play(ev.data, ev.rate);
      } else if (ev.type === "error") {
        showError(ev.message);
      } else if (ev.type === "done") {
        state.history = ev.history;
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") showError(`Aloqa yo'q: ${err.message}`);
  } finally {
    if (userMsg?.dataset.pending) userMsg.remove();
    if (state.request === controller) {
      state.request = null;
      player.whenDrained(() => {
        if (!state.request && !state.recording) setState("idle", LABELS.hold);
      });
    }
  }
}

// ---------------------------------------------------------------------------------------
// Session tokens. Creating one takes a few seconds, so the home screen fetches the token for the
// likely next activity ahead of time. Each token opens one session and must be used within minutes.

const TOKEN_MAX_AGE_MS = 4 * 60 * 1000;
const tokens = new Map(); // "kind:id" -> { promise, at }
const tokenKey = (activity) => `${activity.kind}:${activity.id ?? ""}`;

function fetchToken(activity) {
  const body = JSON.stringify({ kind: activity.kind, id: activity.id ?? null, known: progress.knownWords() });
  return fetch(api("/api/live-token"), { method: "POST", headers: headers(), body }).then(async (res) => {
    if (res.status === 401) {
      openSettings();
      throw new Error("kirish kodini kiriting");
    }
    if (!res.ok) throw new Error(await errorText(res));
    return res.json();
  });
}

function prefetchToken(activity) {
  if (engineMode !== "live" || (accessCodeRequired && !accessCode)) return;
  const key = tokenKey(activity);
  const cached = tokens.get(key);
  if (cached && Date.now() - cached.at < TOKEN_MAX_AGE_MS) return;
  const promise = fetchToken(activity);
  promise.catch(() => tokens.delete(key));
  tokens.set(key, { promise, at: Date.now() });
}

function takeToken(activity) {
  const key = tokenKey(activity);
  const cached = tokens.get(key);
  tokens.delete(key); // single use
  if (cached && Date.now() - cached.at < TOKEN_MAX_AGE_MS) return cached.promise.catch(() => fetchToken(activity));
  return fetchToken(activity);
}

// ---------------------------------------------------------------------------------------
// Progress, kept in this browser

function dayKey(date) {
  return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`;
}

function emptyProgress(fx = true) {
  return { stars: {}, done: {}, songs: {}, reviews: 0, streak: { last: "", count: 0 }, today: { day: "", stars: 0 }, fx };
}

const progress = {
  data: emptyProgress(),

  load() {
    try {
      Object.assign(this.data, JSON.parse(localStorage.getItem(PROGRESS_KEY)) || {});
    } catch { /* start fresh */ }
    this.data.today ??= { day: "", stars: 0 };
    this.data.songs ??= {};
  },
  save() {
    try { localStorage.setItem(PROGRESS_KEY, JSON.stringify(this.data)); } catch { /* this session only */ }
  },
  hasStar(word) { return Boolean(this.data.stars[word]); },
  knownWords() { return Object.keys(this.data.stars); },
  total() { return Object.keys(this.data.stars).length; },
  unitStars(unit) { return unit.words.filter((w) => this.hasStar(w.en)).length; },
  isDone(unitId) { return Boolean(this.data.done[unitId]); },
  songPractised(unitId) { return Boolean(this.data.songs[unitId]); },
  todayStars() { return this.data.today.day === dayKey(new Date()) ? this.data.today.stars : 0; },

  addStar(word) {
    if (this.hasStar(word)) return false;
    this.data.stars[word] = Date.now();
    const today = dayKey(new Date());
    this.data.today = { day: today, stars: this.todayStars() + 1 };
    this.touchStreak();
    this.save();
    return true;
  },
  completeUnit(unitId) { this.data.done[unitId] = Date.now(); this.touchStreak(); this.save(); },
  practisedSong(unitId) { this.data.songs[unitId] = Date.now(); this.touchStreak(); this.save(); },
  addReview() { this.data.reviews += 1; this.touchStreak(); this.save(); },
  touchStreak() {
    const s = this.data.streak;
    const today = dayKey(new Date());
    if (s.last === today) return;
    s.count = s.last === dayKey(new Date(Date.now() - 864e5)) ? s.count + 1 : 1;
    s.last = today;
  },
  streak() {
    const s = this.data.streak;
    const alive = s.last === dayKey(new Date()) || s.last === dayKey(new Date(Date.now() - 864e5));
    return alive ? s.count : 0;
  },
  reset() {
    this.data = emptyProgress(this.data.fx);
    this.save();
  },
};

// ---------------------------------------------------------------------------------------
// Curriculum and the home screen

let curriculum = { units: [], conversations: [] };
let songsAvailable = new Set();
const lesson = { kind: null, id: null, unit: null, conv: null, score: 0, cardWord: null, shown: new Set() };

const unitById = (id) => curriculum.units.find((u) => u.id === id) ?? null;
const convById = (id) => curriculum.conversations?.find((c) => c.id === id) ?? null;
const currentActivity = () => ({ kind: lesson.kind ?? "chat", id: lesson.id });

let wordIndex = null;
function allWords() {
  wordIndex ??= new Map(curriculum.units.flatMap((u) => u.words.map((w) => [w.en.toLowerCase(), w])));
  return wordIndex;
}

function bump(el) {
  el.classList.remove("bump");
  void el.offsetWidth;
  el.classList.add("bump");
}

function renderStats(animate = false) {
  els.starsTotal.textContent = progress.total();
  els.streak.textContent = progress.streak();
  const today = progress.todayStars();
  els.goalValue.textContent = today;
  els.goalTarget.textContent = DAILY_GOAL;
  els.goalRing.style.strokeDashoffset = String(113.1 * (1 - Math.min(1, today / DAILY_GOAL)));
  if (animate) bump(els.starsTotal.parentElement);
}

function nextUnit() {
  return curriculum.units.find((u) => !progress.isDone(u.id)) ?? curriculum.units[0];
}

function tile({ emoji, title, meta, bar, badge, done = false, next = false, locked = false, onOpen, onHover, link }) {
  const li = document.createElement("li");
  const el = document.createElement("div");
  el.className = "tile";
  el.tabIndex = 0;
  el.setAttribute("role", "button");
  el.dataset.done = done;
  el.dataset.next = next;
  el.dataset.locked = locked;
  el.innerHTML = '<span class="tile-emoji"></span><span class="tile-title"></span><span class="tile-meta"></span>';
  el.querySelector(".tile-emoji").textContent = emoji;
  el.querySelector(".tile-title").textContent = title;
  el.querySelector(".tile-meta").textContent = meta;
  el.setAttribute("aria-label", `${title}. ${meta}`);
  if (badge) {
    const b = document.createElement("span");
    b.className = "tile-badge";
    b.textContent = badge;
    el.append(b);
  }
  if (bar !== undefined) {
    const track = document.createElement("span");
    track.className = "bar";
    track.innerHTML = "<i></i>";
    track.firstChild.style.width = `${Math.round(bar * 100)}%`;
    el.append(track);
  }
  if (link) {
    const a = document.createElement("button");
    a.type = "button";
    a.className = "tile-link";
    a.textContent = link.label;
    a.addEventListener("click", (e) => {
      e.stopPropagation();
      link.onClick();
    });
    if (link.onHover) a.addEventListener("pointerenter", link.onHover);
    el.append(a);
  }
  el.addEventListener("click", onOpen);
  el.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onOpen();
    }
  });
  if (onHover) el.addEventListener("pointerenter", onHover);
  li.append(el);
  return li;
}

function renderHome() {
  const next = nextUnit();
  const total = progress.total();
  els.heroHint.textContent = total ? `${total} ta so'z o'rgandingiz — barakalla!` : "Bugun nimani o'rganamiz?";
  if (next) {
    const stars = progress.unitStars(next);
    els.continueEmoji.textContent = next.emoji;
    els.continueLabel.textContent = total ? "Davom etish" : "Birinchi dars";
    els.continueTitle.textContent = next.title;
    els.continueBar.style.width = `${(100 * stars) / next.words.length}%`;
  }

  els.units.replaceChildren(...curriculum.units.map((unit) => {
    const stars = progress.unitStars(unit);
    const activity = { kind: "unit", id: unit.id };
    return tile({
      emoji: unit.emoji,
      title: unit.title,
      meta: `⭐ ${stars}/${unit.words.length}`,
      bar: stars / unit.words.length,
      badge: progress.isDone(unit.id) ? "✓" : unit === next ? "Keyingi" : null,
      done: progress.isDone(unit.id),
      next: unit === next,
      onOpen: () => openActivity(activity),
      onHover: () => prefetchToken(activity),
    });
  }));

  els.songs.replaceChildren(...curriculum.units.filter((u) => songsAvailable.has(u.id)).map((unit) => {
    const practice = { kind: "song", id: unit.id };
    return tile({
      emoji: unit.emoji,
      title: unit.song.title,
      meta: unit.title,
      badge: progress.songPractised(unit.id) ? "✓" : null,
      done: progress.songPractised(unit.id),
      onOpen: () => singAlong(unit), // one tap: the music starts
      link: { label: "🎤 Lingo bilan o'rganish", onClick: () => openActivity(practice), onHover: () => prefetchToken(practice) },
    });
  }));

  const known = progress.knownWords().length;
  const reviewReady = known >= REVIEW_MIN_WORDS;
  const review = { kind: "review", id: null };
  els.reviews.replaceChildren(tile({
    emoji: "🎯",
    title: "So'z o'yini",
    meta: reviewReady ? `${known} ta so'z · ${progress.data.reviews} marta` : `${known}/${REVIEW_MIN_WORDS} so'z kerak`,
    badge: reviewReady ? null : "🔒",
    locked: !reviewReady,
    onOpen: () => (reviewReady ? openActivity(review) : toast(`🔒 Avval ${REVIEW_MIN_WORDS} ta so'z o'rganing`)),
    onHover: () => reviewReady && prefetchToken(review),
  }));

  els.chats.replaceChildren(...(curriculum.conversations ?? []).map((conv) => {
    const activity = { kind: "chat", id: conv.id };
    return tile({
      emoji: conv.emoji,
      title: conv.title,
      meta: conv.description ?? "",
      onOpen: () => openActivity(activity),
      onHover: () => prefetchToken(activity),
    });
  }));

  renderStats();
  if (next) prefetchToken({ kind: "unit", id: next.id }); // most likely the next tap
}

function showView(name) {
  els.app.dataset.view = name;
  els.home.hidden = name !== "home";
  els.lesson.hidden = name !== "lesson";
}

// ---------------------------------------------------------------------------------------
// An activity with Lingo

function openActivity({ kind, id = null }) {
  ctx(); // unlock audio inside the tap
  interrupt();
  live.close(); // each activity has its own session (plan and tools are locked into the token)
  Object.assign(lesson, {
    kind,
    id,
    unit: kind === "unit" || kind === "song" ? unitById(id) : null,
    conv: kind === "chat" ? convById(id) : null,
    score: 0,
    cardWord: null,
    shown: new Set(),
  });
  Object.assign(live, { userText: "", userClosed: true, botText: "", turnOpen: false, awaitingReply: false, toolTurn: false });
  state.history = [];
  els.conversation.replaceChildren();
  els.log.hidden = true;
  els.form.hidden = engineMode === "live";

  const u = lesson.unit;
  els.lessonTitle.textContent = {
    unit: () => `${u.emoji} ${u.title}`,
    song: () => `🎵 ${u.song.title}`,
    review: () => "🎯 So'z o'yini",
    chat: () => `${lesson.conv?.emoji ?? "💬"} ${lesson.conv?.title ?? "Suhbat"}`,
  }[kind]();
  els.songBtn.hidden = !(u && songsAvailable.has(u.id));
  els.score.hidden = kind !== "review";
  els.scoreValue.textContent = "0";
  els.card.dataset.kind = kind;
  els.card.dataset.empty = "true";
  setCaption("");
  setYouCaption("");
  renderWordStars();
  showView("lesson");
  keepAwake(true);

  if (engineMode === "live") {
    setMic(true); // hands-free: the microphone opens with the lesson
    live.sendText(START_SIGNAL, true);
  } else {
    setState("idle", LABELS.hold);
    sendTurn({ text: START_SIGNAL, hidden: true });
  }
}

function closeLesson() {
  keepAwake(false);
  interrupt();
  song.stop();
  live.close();
  live.micWanted = false;
  lesson.kind = null;
  lesson.unit = null;
  showView("home");
  renderHome();
  releaseMicLater();
}

function renderWordStars() {
  const words = lesson.kind === "unit" ? lesson.unit.words : [];
  els.wordStars.hidden = !words.length;
  els.wordStars.replaceChildren(...words.map((w) => {
    const star = document.createElement("span");
    star.className = "word-star";
    star.dataset.word = w.en;
    star.dataset.on = progress.hasStar(w.en);
    star.title = `${w.en} = ${w.uz}`;
    star.textContent = "⭐";
    return star;
  }));
}

function findWord(word) {
  const w = String(word ?? "").trim().toLowerCase();
  if (lesson.kind === "review") return allWords().get(w) ?? null;
  return lesson.unit?.words.find((x) => x.en.toLowerCase() === w) ?? null;
}

function flipCard() {
  els.card.dataset.empty = "false";
  els.card.classList.remove("flip");
  void els.card.offsetWidth;
  els.card.classList.add("flip");
}

function showCard(entry) {
  lesson.cardWord = entry.en;
  lesson.shown.add(entry.en);
  els.card.dataset.starred = progress.hasStar(entry.en);
  els.cardEmoji.textContent = entry.emoji;
  els.cardEn.textContent = entry.en;
  els.cardUz.textContent = entry.uz;
  flipCard();
}

function showLine(number) {
  const line = lesson.unit?.song.lines[number - 1];
  if (!line) return false;
  els.card.dataset.starred = "false";
  els.cardEmoji.textContent = `${number} / ${lesson.unit.song.lines.length}`;
  els.cardEn.textContent = line.en;
  els.cardUz.textContent = line.uz;
  flipCard();
  return true;
}

function awardStar(entry) {
  const isNew = progress.addStar(entry.en);
  if (isNew) tokens.clear(); // prefetched tokens list the known words; they're out of date now
  const star = els.wordStars.querySelector(`[data-word="${CSS.escape(entry.en)}"]`);
  if (star) {
    star.dataset.on = "true";
    star.classList.remove("pop");
    void star.offsetWidth;
    star.classList.add("pop");
  }
  if (lesson.cardWord === entry.en) els.card.dataset.starred = "true";
  renderStats(isNew);
  if (isNew) {
    native?.haptic("medium");
    toast(`⭐ ${entry.en} = ${entry.uz}`);
    chime();
    confetti(40);
  }
  return isNew;
}

function markCorrect(entry) {
  lesson.score += 1;
  native?.haptic("light");
  els.scoreValue.textContent = lesson.score;
  bump(els.score);
  toast(`✅ ${entry.en} = ${entry.uz}`);
  chime();
  confetti(25);
}

function finishUnit() {
  if (!lesson.unit) return;
  progress.completeUnit(lesson.unit.id);
  native?.haptic("success");
  renderStats(true);
  toast(`🏆 ${lesson.unit.title} — tugallandi!`);
  fanfare();
  confetti(180);
}

function finishPractice() {
  if (lesson.kind === "song" && lesson.unit) {
    progress.practisedSong(lesson.unit.id);
    toast(`🎤 Ajoyib kuyladingiz!`);
  } else if (lesson.kind === "review") {
    progress.addReview();
    toast(`🎯 ${lesson.score} ta to'g'ri javob!`);
  } else {
    return;
  }
  renderStats(true);
  fanfare();
  confetti(120);
}

// After "ha" to "shall we continue?", Lingo calls start_next_unit: open it once Lingo has
// finished saying goodbye to this one.
function goToNextUnit() {
  const next = nextUnit();
  if (!next || next.id === lesson.id) return { ok: false, error: "no next unit" };
  const started = Date.now();
  const from = lesson.id;
  const tick = () => {
    if (lesson.id !== from || els.lesson.hidden) return; // the learner left meanwhile
    if (!player.isPlaying() && !live.turnOpen) openActivity({ kind: "unit", id: next.id });
    else if (Date.now() - started < 12000) setTimeout(tick, 400);
    else openActivity({ kind: "unit", id: next.id });
  };
  setTimeout(tick, 800);
  prefetchToken({ kind: "unit", id: next.id });
  return { ok: true, next_unit: next.title };
}

// Backup for when Lingo starts teaching a word without calling show_card: its transcript
// quotes the word it teaches ("apple"), so show that word's card.
function noticeTranscript(text) {
  if (lesson.kind !== "unit") return;
  for (const w of lesson.unit.words) {
    if (lesson.shown.has(w.en)) continue;
    const quoted = new RegExp(`["“«]${w.en.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}[»"”]`, "i");
    if (quoted.test(text)) {
      showCard(w);
      return;
    }
  }
}

async function runTool(name, args) {
  switch (name) {
    case "show_card":
    case "award_star":
    case "mark_correct": {
      const entry = findWord(args.word);
      if (!entry) return { ok: false, error: "that word is not part of this activity" };
      if (name === "show_card") {
        showCard(entry);
        return { ok: true };
      }
      if (name === "mark_correct") {
        markCorrect(entry);
        return { ok: true, score: lesson.score };
      }
      if (lesson.kind !== "unit") return { ok: false, error: "stars are given in vocabulary lessons" };
      const isNew = awardStar(entry);
      return { ok: true, new_star: isNew, unit_stars: progress.unitStars(lesson.unit), unit_words: lesson.unit.words.length };
    }
    case "show_line":
      return showLine(Number(args.line)) ? { ok: true } : { ok: false, error: "no such line" };
    case "play_song":
      if (!lesson.unit || !songsAvailable.has(lesson.unit.id)) return { ok: false, error: "no song here" };
      // Let Lingo finish "Keling, birga kuylaymiz!" before the music starts.
      await new Promise((resolve) => player.whenDrained(resolve));
      return { ok: true, ...(await singAlong(lesson.unit, { auto: true })) };
    case "unit_complete":
      finishUnit();
      return { ok: true };
    case "practice_complete":
      finishPractice();
      return { ok: true };
    case "start_next_unit":
      return goToNextUnit();
    default:
      return { ok: false, error: `unknown tool ${name}` };
  }
}

// ---------------------------------------------------------------------------------------
// Sing-along in two parts, one tap: Lingo sings the song first (its voice from
// scripts/make_vocals.py, on the beat with the band), then it's the learner's turn with the
// music only. The lyrics light up syllable by syllable both times.

const PHASES = {
  lingo: { banner: "🎤 Lingo kuylaydi — tinglang!", label: "Lingo kuylayapti", guide: 0.3 },
  you: { banner: "👉 Endi sizning navbatingiz!", label: "Siz kuylaysiz 🎤", guide: 1 },
};
const BANNER_MS = 1600;

const vocals = new Map(); // unit id -> Promise<AudioBuffer | null>
let vocalsAvailable = new Set();

function loadVocal(unitId) {
  if (!vocalsAvailable.has(unitId)) return Promise.resolve(null);
  if (!vocals.has(unitId)) {
    vocals.set(unitId, fetch(`songs/${unitId}-vocal.mp3`)
      .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(r.statusText))))
      .then((data) => ctx().decodeAudioData(data))
      .catch(() => null));
  }
  return vocals.get(unitId);
}

const song = {
  active: false,
  unit: null,
  run: null,
  phase: null,
  resolve: null, // resolves the whole sing-along
  phaseDone: null, // resolves the current phase
  auto: false,
  timer: 0,
  line: -1,
  stopped: false,

  stop(result = { finished: false, stopped_by_learner: true }) {
    if (!this.active) return;
    this.stopped = true;
    this.endPhase();
    this.finish(result);
  },

  endPhase() {
    clearInterval(this.timer);
    this.run?.stop();
    this.run = null;
    const done = this.phaseDone;
    this.phaseDone = null;
    done?.();
  },

  finish(result) {
    this.active = false;
    els.songDlg.dataset.phase = "";
    const resolve = this.resolve;
    this.resolve = null;
    if (result.finished && !this.auto) {
      els.songAgain.hidden = false; // stay on the screen: sing again or close
    } else if (els.songDlg.open) {
      els.songDlg.close();
    }
    if (result.finished) confetti(90);
    refreshState();
    resolve?.(result);
  },
};

async function singAlong(unit, { auto = false } = {}) {
  song.stop();
  ctx();
  interrupt(); // Lingo stops talking; the music takes over
  Object.assign(song, { unit, auto, active: true, stopped: false, line: -1 });
  els.songTitle.textContent = `🎵 ${unit.song.title}`;
  els.songAgain.hidden = true;
  els.kLine.replaceChildren();
  els.kUz.textContent = "";
  els.kNext.textContent = "";
  els.songBar.style.width = "0";
  if (!els.songDlg.open) els.songDlg.showModal();
  refreshState();
  const result = new Promise((resolve) => { song.resolve = resolve; });

  const vocal = await loadVocal(unit.id);
  const phases = vocal ? ["lingo", "you"] : ["you"];
  for (const phase of phases) {
    if (song.stopped) break;
    await playPhase(unit, phase, phase === "lingo" ? vocal : null);
  }
  if (!song.stopped) {
    if (lesson.unit?.id === unit.id) progress.practisedSong(unit.id);
    song.finish({ finished: true, lingo_sang_first: Boolean(vocal) });
  }
  return result;
}

async function playPhase(unit, phase, vocal) {
  const p = PHASES[phase];
  song.phase = phase;
  song.line = -1;
  els.songDlg.dataset.phase = phase;
  // The banner tells the child whose turn it is, before the music starts.
  els.kCount.textContent = p.banner;
  els.kCount.dataset.kind = "banner";
  els.kCount.hidden = false;
  els.kLine.replaceChildren();
  els.kUz.textContent = p.label;
  els.kNext.textContent = unit.song.lines[0]?.en ?? "";
  await new Promise((r) => setTimeout(r, BANNER_MS));
  if (song.stopped) return;
  els.kCount.dataset.kind = "count";
  await new Promise((resolve) => {
    song.phaseDone = resolve;
    song.run = scheduleSong(ctx(), unit.song, { guide: p.guide, vocal });
    els.songDlg.style.setProperty("--spb", `${song.run.spb}s`);
    // A timer rather than animation frames: lyrics keep pace even if frames are throttled.
    song.timer = setInterval(drawKaraoke, 40);
  });
}

function renderKaraokeLine(index) {
  const line = song.unit.song.lines[index];
  els.kLine.replaceChildren(...line.notes.map(([text], i) => {
    const s = document.createElement("span");
    s.className = "syl";
    s.dataset.i = i;
    s.textContent = text;
    return s;
  }));
  els.kUz.textContent = line.uz;
  els.kNext.textContent = song.unit.song.lines[index + 1]?.en ?? "";
}

function drawKaraoke() {
  const run = song.run;
  if (!run || !song.active) return;
  const now = ctx().currentTime;

  // Count-in: 4, 3, 2, 1 (or 3, 2, 1)
  if (now < run.start) {
    const left = String(Math.max(1, Math.ceil((run.start - now) / run.spb)));
    if (els.kCount.textContent !== left) {
      els.kCount.textContent = left;
      els.kCount.hidden = false;
      els.kCount.style.animation = "none";
      void els.kCount.offsetWidth;
      els.kCount.style.animation = "";
    }
  } else {
    els.kCount.hidden = true;
  }

  // Lingo's mouth follows its singing voice.
  const level = run.vocalLevel();
  els.songDlg.style.setProperty("--mouth", Math.min(1, level * 6).toFixed(3));

  const events = run.timeline;
  let current = -1;
  for (let i = 0; i < events.length && events[i].t <= now; i++) current = i;
  const ev = events[Math.max(0, current)];
  if (ev && ev.line !== song.line) {
    song.line = ev.line;
    renderKaraokeLine(ev.line);
  }
  if (current >= 0 && ev) {
    for (const s of els.kLine.children) {
      const i = Number(s.dataset.i);
      s.classList.toggle("done", i < ev.syllable || (i === ev.syllable && now >= ev.end));
      const isNow = i === ev.syllable && now < ev.end;
      if (isNow && !s.classList.contains("now")) s.style.setProperty("--note", `${Math.min(0.5, ev.end - ev.t)}s`);
      s.classList.toggle("now", isNow);
    }
  }
  const total = run.end - run.start;
  els.songBar.style.width = `${Math.max(0, Math.min(1, (now - run.start) / total)) * 100}%`;
  if (now >= run.end) song.endPhase();
}

els.songStop.addEventListener("click", () => {
  if (song.active) song.stop();
  else els.songDlg.close();
});
els.songDlg.addEventListener("cancel", (e) => {
  e.preventDefault();
  song.stop();
  els.songDlg.close();
});
els.songAgain.addEventListener("click", () => song.unit && singAlong(song.unit));
// ---------------------------------------------------------------------------------------
// Celebrations

function tone(freq, at, duration, gain = 0.12) {
  const c = ctx();
  const osc = c.createOscillator();
  const env = c.createGain();
  osc.type = "triangle";
  osc.frequency.value = freq;
  env.gain.setValueAtTime(0, at);
  env.gain.linearRampToValueAtTime(gain, at + 0.02);
  env.gain.exponentialRampToValueAtTime(0.001, at + duration);
  osc.connect(env).connect(c.destination);
  osc.start(at);
  osc.stop(at + duration + 0.05);
}

function chime() {
  if (!els.soundFx.checked) return;
  const t = ctx().currentTime + 0.02;
  [880, 1108.7, 1318.5].forEach((f, i) => tone(f, t + i * 0.09, 0.35, 0.09));
}

function fanfare() {
  if (!els.soundFx.checked) return;
  const t = ctx().currentTime + 0.02;
  [523.25, 659.25, 783.99].forEach((f, i) => tone(f, t + i * 0.13, 0.3, 0.12));
  tone(1046.5, t + 0.42, 0.9, 0.14);
}

const CONFETTI_COLORS = ["#2563d6", "#6ff0ff", "#1fa5b5", "#ffc93c", "#e8607e", "#d9363e"];
let particles = [];
let confettiFrame = 0;

function confetti(count) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const cv = els.confetti;
  const dpr = devicePixelRatio || 1;
  cv.width = innerWidth * dpr;
  cv.height = innerHeight * dpr;
  for (let i = 0; i < count; i++) {
    particles.push({
      x: innerWidth / 2 + (Math.random() - 0.5) * innerWidth * 0.5,
      y: innerHeight * 0.35,
      vx: (Math.random() - 0.5) * 9,
      vy: -Math.random() * 9 - 3,
      size: 5 + Math.random() * 6,
      spin: Math.random() * 6,
      color: CONFETTI_COLORS[i % CONFETTI_COLORS.length],
      life: 0,
    });
  }
  if (!confettiFrame) confettiFrame = requestAnimationFrame(drawConfetti);
}

function drawConfetti() {
  const g = els.confetti.getContext("2d");
  const dpr = devicePixelRatio || 1;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, innerWidth, innerHeight);
  particles = particles.filter((p) => p.life < 140 && p.y < innerHeight + 20);
  for (const p of particles) {
    p.life++;
    p.vy += 0.22;
    p.vx *= 0.99;
    p.x += p.vx;
    p.y += p.vy;
    g.save();
    g.translate(p.x, p.y);
    g.rotate(p.life * 0.1 * p.spin);
    g.globalAlpha = Math.max(0, 1 - p.life / 140);
    g.fillStyle = p.color;
    g.fillRect(-p.size / 2, -p.size / 4, p.size, p.size / 2);
    g.restore();
  }
  confettiFrame = particles.length ? requestAnimationFrame(drawConfetti) : 0;
  if (!particles.length) g.clearRect(0, 0, innerWidth, innerHeight);
}

let toastTimer = 0;
function toast(text) {
  els.toast.textContent = text;
  els.toast.dataset.on = "true";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.toast.dataset.on = "false"; }, 2400);
}

// ---------------------------------------------------------------------------------------
// Input

// Lingo himself: tap to mute/unmute (hands-free), or hold to talk (pipeline engine).
let pressedAt = 0;
let holding = false;
els.talk.addEventListener("pointerdown", (e) => {
  if (engineMode === "live") return;
  e.preventDefault();
  els.talk.setPointerCapture(e.pointerId);
  if (state.recording || state.wantRecording) {
    holding = false;
    stopRecording();
    return;
  }
  holding = true;
  pressedAt = performance.now();
  startRecording();
});
function onRelease() {
  if (engineMode === "live" || !holding) return;
  holding = false;
  if (performance.now() - pressedAt >= 300) stopRecording();
}
els.talk.addEventListener("pointerup", onRelease);
els.talk.addEventListener("pointercancel", onRelease);
els.talk.addEventListener("contextmenu", (e) => e.preventDefault());
els.talk.addEventListener("click", () => {
  if (engineMode !== "live") return;
  if (player.isPlaying()) player.stop(); // tap to make Lingo stop talking
  else setMic(!live.micWanted);
});
els.micBtn.addEventListener("click", () => {
  if (engineMode === "live") setMic(!live.micWanted);
});

const typing = () => document.activeElement === els.input || els.settings.open;
document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || e.repeat || typing() || els.lesson.hidden || els.songDlg.open) return;
  e.preventDefault();
  if (engineMode === "live") setMic(!live.micWanted);
  else startRecording();
});
document.addEventListener("keyup", (e) => {
  if (e.code !== "Space" || typing() || engineMode === "live") return;
  e.preventDefault();
  stopRecording();
});

els.form.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = els.input.value.trim();
  if (!text) return;
  els.input.value = "";
  sendTurn({ text });
});
els.keyboardBtn.addEventListener("click", () => {
  els.form.hidden = !els.form.hidden;
  if (!els.form.hidden) els.input.focus();
});
els.logBtn.addEventListener("click", () => { els.log.hidden = !els.log.hidden; });
els.logClose.addEventListener("click", () => { els.log.hidden = true; });

els.continueBtn.addEventListener("click", () => {
  const next = nextUnit();
  if (next) openActivity({ kind: "unit", id: next.id });
});
els.continueBtn.addEventListener("pointerenter", () => {
  const next = nextUnit();
  if (next) prefetchToken({ kind: "unit", id: next.id });
});
els.backBtn.addEventListener("click", closeLesson);
els.songBtn.addEventListener("click", () => { if (lesson.unit) singAlong(lesson.unit); });

// ---------------------------------------------------------------------------------------
// Settings

function openSettings() {
  els.accessCode.value = accessCode;
  if (!els.settings.open) els.settings.showModal();
}
$("#settings-btn").addEventListener("click", openSettings);
els.settings.addEventListener("close", () => {
  if (els.settings.returnValue === "save") {
    accessCode = els.accessCode.value.trim();
    saveCode(accessCode);
    tokens.clear();
    progress.data.fx = els.soundFx.checked;
    progress.save();
    if (els.lesson.hidden) renderHome();
  } else {
    els.soundFx.checked = progress.data.fx;
  }
});
els.resetProgress.addEventListener("click", () => {
  if (!confirm("Barcha yulduzlar va natijalar o'chirilsinmi?")) return;
  progress.reset();
  renderHome();
  renderWordStars();
});

// ---------------------------------------------------------------------------------------
// App integration: keep the screen on in lessons, the Android back button, the launch screen

let wakeLock = null;
async function keepAwake(on) {
  try {
    if (on && !wakeLock && "wakeLock" in navigator) {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => { wakeLock = null; });
    } else if (!on && wakeLock) {
      await wakeLock.release();
      wakeLock = null;
    }
  } catch { /* not allowed right now (e.g. page hidden); harmless */ }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !els.lesson.hidden) keepAwake(true);
});

// Back: close what's on top first (dialogs, the sing-along, the lesson), then leave the app.
function goBack() {
  if (els.settings.open) {
    els.settings.close();
    return true;
  }
  if (els.songDlg.open) {
    song.stop();
    if (els.songDlg.open) els.songDlg.close();
    return true;
  }
  if (!els.log.hidden) {
    els.log.hidden = true;
    return true;
  }
  if (!els.lesson.hidden) {
    closeLesson();
    return true;
  }
  return false;
}
native?.onBack(goBack);

// ---------------------------------------------------------------------------------------
// Startup

async function init() {
  drawLingo();
  progress.load();
  els.soundFx.checked = progress.data.fx;
  renderStats();
  showView("home");
  requestAnimationFrame(animateAvatar);
  try {
    const [res, cur] = await Promise.all([fetch(api("/api/config")), fetch("curriculum.json")]);
    const cfg = await res.json();
    curriculum = await cur.json();
    songsAvailable = new Set(cfg.songs ?? []);
    vocalsAvailable = new Set(cfg.vocals ?? []);
    els.name.textContent = cfg.toy_name;
    document.title = cfg.toy_name;
    engineMode = cfg.engine === "live" ? "live" : "pipeline";
    accessCodeRequired = Boolean(cfg.access_code_required);
    if (engineMode === "live") {
      // Fetch the Gemini SDK (~400 KB) now, so opening an activity only waits for the connection.
      import(LIVE_SDK_URL).then((sdk) => { live.sdk ??= sdk; }).catch(() => {});
    }
    native?.ready();
    renderHome();
    if (accessCodeRequired && !accessCode) openSettings();
  } catch {
    els.heroHint.textContent = "Server bilan aloqa yo'q. Internetni tekshiring.";
  }
}

if (new URLSearchParams(location.search).has("debug")) {
  window.lingo = { live, state, player, progress, lesson, runTool, song, singAlong };
}

init();
