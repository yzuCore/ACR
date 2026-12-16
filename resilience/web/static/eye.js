"use strict";
/* The machine eye, drawn in letters on a canvas: a steel housing, turning rings, an iris of blades and the star. */

const GLYPHS = " .,:;-=+*ox%#&@";
const SHADES = 40;
const TONES = {
  steel: [196, 190, 214], iris: [169, 120, 255], star: [244, 238, 255], warn: [232, 165, 71], bad: [244, 100, 125], ok: [150, 120, 255],
};

class MachineEye {
  constructor(canvas, { calm = false, cell = 9, still = false } = {}) {
    Object.assign(this, { canvas, calm, cell, still, state: "ok", look: [0, 0], aim: [0, 0], born: performance.now(), open: calm ? 1 : 0, dive: 0 });
    this.pen = canvas.getContext("2d");
    this.sheets = {};
    this.resize = this.resize.bind(this);
    this.tick = this.tick.bind(this);
    addEventListener("resize", this.resize);
    this.follow = (e) => {
      const box = canvas.getBoundingClientRect();
      this.aim = [Math.max(-1, Math.min(1, (e.clientX - box.x - box.width / 2) / (box.width / 2))),
                  Math.max(-1, Math.min(1, (e.clientY - box.y - box.height / 2) / (box.height / 2)))];
    };
    if (!calm) addEventListener("pointermove", this.follow);
    this.resize();
    this.tick();
  }

  stop() {
    this.stopped = true;
    removeEventListener("resize", this.resize);
    removeEventListener("pointermove", this.follow);
  }

  resize() {
    const ratio = Math.min(devicePixelRatio || 1, 2), box = this.canvas.getBoundingClientRect();
    this.canvas.width = Math.max(1, box.width * ratio);
    this.canvas.height = Math.max(1, box.height * ratio);
    // Bigger letters on a bigger canvas, so the number drawn stays about the same.
    this.w = Math.max(this.cell * ratio * 0.62, this.canvas.width / 230);
    this.h = this.w * 1.75;
    this.cols = Math.ceil(this.canvas.width / this.w);
    this.rows = Math.ceil(this.canvas.height / this.h);
    this.sheets = {};
    if (this.calm) this.draw(1.2);
  }

  sheet(tone) {
    /* Every letter in every shade of one colour, drawn once and copied from then on. */
    if (this.sheets[tone]) return this.sheets[tone];
    const sheet = document.createElement("canvas"), w = Math.ceil(this.w), h = Math.ceil(this.h);
    sheet.width = w * GLYPHS.length;
    sheet.height = h * SHADES;
    const pen = sheet.getContext("2d");
    pen.font = `700 ${this.h * 0.86}px "Cascadia Mono", Consolas, monospace`;
    pen.textBaseline = "middle";
    pen.textAlign = "center";
    for (let s = 0; s < SHADES; s++) {
      const light = (s + 1) / SHADES;
      const ink = (k) => `rgb(${TONES[tone].map((c) => Math.round(c * k)).join(",")})`;
      // A little of the colour behind each letter, so metal looks solid and not like dots.
      pen.fillStyle = ink(light * light * 0.46);
      pen.fillRect(0, h * s, sheet.width, h);
      pen.fillStyle = ink(Math.min(1, light * 1.1));
      for (let g = 1; g < GLYPHS.length; g++) pen.fillText(GLYPHS[g], w * (g + 0.5), h * (s + 0.5));
    }
    return (this.sheets[tone] = sheet);
  }

  tick() {
    if (this.stopped) return;
    const now = performance.now();
    if (!this.calm && !document.hidden && now - (this.drawn || 0) > 42) {
      this.drawn = now;
      this.draw((now - this.born) / 1000);
    }
    if (!this.calm) requestAnimationFrame(this.tick);
  }

  setState(state) {
    this.state = state;
    if (this.calm) this.draw(1.2);
  }

  draw(t) {
    const { pen, cols, rows, w, h } = this, sw = Math.ceil(w), sh = Math.ceil(h);
    const tone = { down: "bad", degraded: "warn", unknown: "steel" }[this.state] || "iris";
    const sheets = { steel: this.sheet("steel"), iris: this.sheet(tone), star: this.sheet("star") };
    pen.fillStyle = "#08070c";
    pen.fillRect(0, 0, this.canvas.width, this.canvas.height);
    const size = Math.min(cols * w, rows * h * 1.15) * 0.47 * (1 + this.dive * this.dive * 9);
    const opening = Math.min(1, this.open + t / 1.6), wide = 0.27 + 0.035 * Math.sin(t * 0.9) + (1 - opening) * -0.2 + this.dive * 0.5;
    this.look = this.look.map((v, i) => v + ((this.aim[i] || 0) * 0.16 - v) * 0.12);
    const flicker = this.state === "down" && !this.calm ? 0.86 + 0.14 * Math.sin(t * 5) : 1, fade = 1 - Math.max(0, this.dive - 0.45) * 1.8;
    const cx = cols / 2, cy = rows / 2;
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) {
        const px = ((x - cx) * w) / size, py = ((y - cy) * h) / size, r = Math.hypot(px, py);
        let light = 0, part = "steel", a = Math.atan2(py, px);
        if (r > 1.02) {
          /* The hall behind: girders that fade into the dark. */
          const beam = Math.abs(((a * 6) / Math.PI + 60.5) % 1 - 0.5);
          light = (beam < 0.06 ? 0.2 : 0.035) * Math.max(0, 1.9 - r) + (Math.abs(r - 1.34) < 0.012 ? 0.16 : 0);
        } else if (r > 0.82) {
          /* Housing: lit from the top left, with twelve bolts. */
          const bolt = Math.hypot(((a + Math.PI) * 6 / Math.PI) % 1 - 0.5, (r - 0.92) * 9), edge = Math.abs(r - 0.92) / 0.1;
          light = 0.3 + 0.4 * Math.max(0, Math.cos(a + 2.3)) * (1 - edge * 0.6) + 0.12 * Math.sin(a * 90);
          if (bolt < 0.17) light = bolt < 0.08 ? 0.95 : 0.12;
          if (r > 0.995 || r < 0.835) light = 0.75;
        } else if (r > 0.64) {
          /* Two geared rings that turn against each other. */
          const inner = r < 0.725, turn = inner ? t * 0.35 : -t * 0.2, teeth = ((a + turn) * (inner ? 24 : 36) / Math.PI + 400) % 2;
          light = teeth < 1 ? 0.42 + 0.3 * Math.max(0, Math.cos(a + 2.3)) : 0.13;
          if (Math.abs(r - 0.725) < 0.012) light = 0.04;
          const sweep = ((a + t * 0.8) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2);
          if (sweep < 0.5 && inner) { part = "iris"; light = 0.4 + sweep; }
        } else {
          /* The iris: blades behind curved glass, then the pupil with the star in it. */
          const ix = px - this.look[0], iy = py - this.look[1], ir = Math.hypot(ix, iy), ia = Math.atan2(iy, ix);
          if (ir < wide) {
            part = "star";
            const glow = Math.exp(-ir * 13), ray = Math.exp(-Math.abs(ix) * 38) * Math.exp(-Math.abs(iy) * 5.5) + Math.exp(-Math.abs(iy) * 38) * Math.exp(-Math.abs(ix) * 5.5);
            light = Math.min(1, glow * 0.9 + ray * (0.95 + 0.15 * Math.sin(t * 2.1))) * opening;
            if (ir > wide - 0.018) { part = "iris"; light = 1; }
          } else {
            part = "iris";
            const depth = (ir - wide) / Math.max(0.05, 0.64 - wide), blade = ((ia + depth * 1.1 + t * 0.06) * 9 / Math.PI + 90) % 2;
            light = (0.95 - depth * 0.62) * (blade < 0.12 ? 0.2 : 0.55 + 0.45 * (blade / 2)) + 0.1 * Math.sin(ia * 64 + depth * 7);
            light *= 0.75 + 0.35 * Math.cos(a + 2.3);
          }
          const shine = Math.hypot(px + 0.2, (py + 0.27) * 1.6);
          if (shine < 0.085) { part = "star"; light = Math.max(light, 1 - shine * 6); }
        }
        light *= flicker * fade;
        if (light < 0.045) continue;
        light = Math.min(1, light) ** 0.72;
        const g = Math.max(1, Math.min(GLYPHS.length - 1, Math.round(light * (GLYPHS.length - 1)))), s = Math.min(SHADES - 1, Math.floor((0.2 + light * 0.8) * SHADES));
        pen.drawImage(sheets[part], g * sw, s * sh, sw, sh, Math.round(x * w), Math.round(y * h), sw, sh);
      }
    }
  }
}
