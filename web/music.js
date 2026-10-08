// Sing-along engine: plays a song from its notes with a small synthesized band (melody guide,
// chords, bass, drums) and returns a precise timeline so the lyrics can light up syllable by
// syllable. Everything is scheduled on the Web Audio clock, so words and music never drift.

const NOTE = /^([A-G])(#|b)?(-?\d)$/;
const STEPS = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };

export function midiOf(name) {
  const m = NOTE.exec(name);
  if (!m) throw new Error(`bad note ${name}`);
  return 12 * (Number(m[3]) + 1) + STEPS[m[1]] + (m[2] === "#" ? 1 : m[2] === "b" ? -1 : 0);
}

const freq = (midi) => 440 * 2 ** ((midi - 69) / 12);

// Simple diatonic harmony in C major: pick the chord that best covers the bar's melody.
const CHORDS = [
  { name: "C", pcs: [0, 4, 7], root: 48, bonus: 0.3 },
  { name: "F", pcs: [5, 9, 0], root: 41, bonus: 0.1 },
  { name: "G", pcs: [7, 11, 2], root: 43, bonus: 0.15 },
  { name: "Am", pcs: [9, 0, 4], root: 45, bonus: 0 },
];

function pickChord(events) {
  let best = CHORDS[0];
  let bestScore = -1;
  for (const chord of CHORDS) {
    let score = chord.bonus;
    events.forEach((e, i) => {
      const weight = e.beats * (i === 0 ? 1.5 : 1); // the downbeat matters most
      if (chord.pcs.includes(e.midi % 12)) score += weight;
    });
    if (score > bestScore) {
      best = chord;
      bestScore = score;
    }
  }
  return best;
}

let noiseBuffer = null;
function noise(ctx) {
  if (!noiseBuffer) {
    noiseBuffer = ctx.createBuffer(1, ctx.sampleRate, ctx.sampleRate);
    const data = noiseBuffer.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
  }
  return noiseBuffer;
}

function envelope(ctx, t, attack, hold, release, peak) {
  const g = ctx.createGain();
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(peak, t + attack);
  g.gain.setValueAtTime(peak * 0.8, t + Math.max(attack, hold));
  g.gain.exponentialRampToValueAtTime(0.0001, t + Math.max(attack, hold) + release);
  return g;
}

/**
 * Schedule a song. Returns { countInAt, start, end, spb, timeline, vocalLevel(), stop() }.
 * timeline: [{ t, end, line, syllable }] in AudioContext time.
 *
 * vocal: an AudioBuffer of Lingo singing (scripts/make_vocals.py), aligned so its time 0 is the
 *        first note. While Lingo sings, the guide melody is kept quiet underneath.
 */
export function scheduleSong(ctx, song, { volume = 0.72, guide = 1, vocal = null } = {}) {
  const spb = 60 / (song.bpm || 100);
  const barBeats = song.beats_per_bar || 4;
  const master = ctx.createGain();
  master.gain.value = volume;
  const comp = ctx.createDynamicsCompressor();
  comp.threshold.value = -14;
  comp.ratio.value = 3;
  master.connect(comp).connect(ctx.destination);
  const nodes = [];
  const keep = (n) => { nodes.push(n); return n; };
  const guideBus = ctx.createGain();
  guideBus.gain.value = guide;
  guideBus.connect(master);

  const countInAt = ctx.currentTime + 0.25;
  const start = countInAt + barBeats * spb;

  // --- timeline ---------------------------------------------------------------------
  const timeline = [];
  let beat = 0;
  song.lines.forEach((line, li) => {
    line.notes.forEach(([, note, beats], si) => {
      timeline.push({ t: start + beat * spb, end: start + (beat + beats) * spb, line: li, syllable: si, midi: midiOf(note), beats, beat });
      beat += beats;
    });
  });
  const totalBeats = Math.ceil(beat / barBeats) * barBeats;
  const end = start + totalBeats * spb + 1.2;

  // --- instruments ------------------------------------------------------------------
  const lead = (t, midi, dur) => {
    const g = envelope(ctx, t, 0.02, dur * 0.7, Math.min(0.35, dur * 0.6), 0.2);
    const filter = ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.value = 3200;
    const o1 = keep(ctx.createOscillator());
    o1.type = "triangle";
    o1.frequency.value = freq(midi);
    const o2 = keep(ctx.createOscillator()); // a soft bell an octave up
    o2.type = "sine";
    o2.frequency.value = freq(midi + 12);
    const o2g = ctx.createGain();
    o2g.gain.value = 0.25;
    if (dur > 0.45) { // gentle vibrato on held notes
      const lfo = keep(ctx.createOscillator());
      lfo.frequency.value = 5.5;
      const depth = ctx.createGain();
      depth.gain.setValueAtTime(0, t);
      depth.gain.linearRampToValueAtTime(freq(midi) * 0.006, t + dur);
      lfo.connect(depth).connect(o1.frequency);
      lfo.start(t);
      lfo.stop(t + dur + 0.4);
    }
    o1.connect(filter);
    o2.connect(o2g).connect(filter);
    filter.connect(g).connect(guideBus);
    [o1, o2].forEach((o) => { o.start(t); o.stop(t + dur + 0.45); });
  };

  const pad = (t, chord, dur) => {
    chord.pcs.forEach((pc) => {
      const midi = 60 + ((pc - 0 + 12) % 12) - (pc > 7 ? 12 : 0); // keep voices around middle C
      const o = keep(ctx.createOscillator());
      o.type = "sine";
      o.frequency.value = freq(midi);
      const g = envelope(ctx, t, 0.12, dur - 0.1, 0.25, 0.045);
      o.connect(g).connect(master);
      o.start(t);
      o.stop(t + dur + 0.3);
    });
  };

  const bass = (t, midi, dur) => {
    const o = keep(ctx.createOscillator());
    o.type = "triangle";
    o.frequency.value = freq(midi);
    const g = envelope(ctx, t, 0.01, dur * 0.5, dur * 0.5, 0.32);
    o.connect(g).connect(master);
    o.start(t);
    o.stop(t + dur + 0.1);
  };

  const kick = (t) => {
    const o = keep(ctx.createOscillator());
    o.frequency.setValueAtTime(140, t);
    o.frequency.exponentialRampToValueAtTime(48, t + 0.12);
    const g = envelope(ctx, t, 0.002, 0.02, 0.2, 0.55);
    o.connect(g).connect(master);
    o.start(t);
    o.stop(t + 0.3);
  };

  const hit = (t, type, frequency, decay, peak) => {
    const src = keep(ctx.createBufferSource());
    src.buffer = noise(ctx);
    const f = ctx.createBiquadFilter();
    f.type = type;
    f.frequency.value = frequency;
    const g = envelope(ctx, t, 0.002, 0.005, decay, peak);
    src.connect(f).connect(g).connect(master);
    src.start(t, Math.random() * 0.5);
    src.stop(t + decay + 0.05);
  };
  const clap = (t) => hit(t, "bandpass", 1600, 0.13, 0.32);
  const hat = (t, peak = 0.07) => hit(t, "highpass", 7500, 0.035, peak);

  const click = (t, accent) => {
    const o = keep(ctx.createOscillator());
    o.type = "sine";
    o.frequency.value = accent ? 1568 : 1175;
    const g = envelope(ctx, t, 0.002, 0.01, 0.06, accent ? 0.3 : 0.2);
    o.connect(g).connect(master);
    o.start(t);
    o.stop(t + 0.1);
  };

  // --- arrangement ------------------------------------------------------------------
  for (let i = 0; i < barBeats; i++) click(countInAt + i * spb, i === 0);

  if (guide > 0) timeline.forEach((e) => lead(e.t, e.midi, e.end - e.t));

  // Lingo's voice, on the beat grid, with a meter so the character's mouth can follow it.
  let vocalMeter = null;
  if (vocal) {
    const src = keep(ctx.createBufferSource());
    src.buffer = vocal;
    const g = ctx.createGain();
    g.gain.value = 1.15;
    vocalMeter = ctx.createAnalyser();
    vocalMeter.fftSize = 512;
    src.connect(g);
    g.connect(master);
    g.connect(vocalMeter);
    src.start(start);
  }

  for (let b = 0; b < totalBeats; b += barBeats) {
    const barEvents = timeline.filter((e) => e.beat >= b && e.beat < b + barBeats);
    const chord = pickChord(barEvents.length ? barEvents : [{ midi: 60, beats: 1 }]);
    const t = start + b * spb;
    pad(t, chord, barBeats * spb);
    bass(t, chord.root, spb * (barBeats === 3 ? 1.5 : 1.8));
    if (barBeats === 4) bass(t + 2 * spb, chord.root + 7, spb * 1.6);
    else bass(t + 2 * spb, chord.root + 7, spb * 0.9);
  }

  for (let i = 0; i < totalBeats; i++) {
    const t = start + i * spb;
    const pos = i % barBeats;
    if (pos === 0 || (barBeats === 4 && pos === 2)) kick(t);
    if ((barBeats === 4 && (pos === 1 || pos === 3)) || (barBeats === 3 && pos === 2)) clap(t);
    hat(t, 0.08);
    hat(t + spb / 2, 0.045);
  }
  // A last chord to finish
  const finalT = start + totalBeats * spb;
  kick(finalT);
  pad(finalT, CHORDS[0], 1.1);
  bass(finalT, 36, 1);

  return {
    countInAt,
    start,
    end,
    spb,
    barBeats,
    timeline,
    vocalLevel() {
      if (!vocalMeter) return 0;
      const data = new Float32Array(vocalMeter.fftSize);
      vocalMeter.getFloatTimeDomainData(data);
      let sum = 0;
      for (const v of data) sum += v * v;
      return Math.sqrt(sum / data.length);
    },
    stop() {
      const now = ctx.currentTime;
      master.gain.cancelScheduledValues(now);
      master.gain.setValueAtTime(master.gain.value, now);
      master.gain.linearRampToValueAtTime(0, now + 0.15);
      setTimeout(() => {
        nodes.forEach((n) => { try { n.stop(); } catch { /* not started or already stopped */ } });
        master.disconnect();
      }, 250);
    },
  };
}
