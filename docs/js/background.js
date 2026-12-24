/* Background: particle galaxies that form, turn, burst and reform, over faint
   chart tiles drawn from the page's own data. window.Sky.setData() feeds the
   tiles and window.Sky.burst() sets off the nearest galaxy. */
(() => {
  const cv = document.getElementById('sky');
  if (!cv) return;
  const c = cv.getContext('2d');
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const COLORS = ['228,232,255', '125,146,255', '217,178,95'];
  const rnd = (a, b) => a + Math.random() * (b - a);
  let W = 0, H = 0, stars = [], galaxies = [], tiles = [], feed = [], last = 0, clock = 0, energy = 0, kick = 0;

  class Galaxy {
    constructor(n) {
      this.p = Array.from({ length: n }, () => {
        const r = Math.pow(Math.random(), 1.6);
        return { x: rnd(0, W), y: rnd(0, H), vx: 0, vy: 0, r, a: rnd(-0.35, 0.35) * (1 - r * 0.5), arm: 0, col: r < 0.18 ? 2 : Math.random() < 0.2 ? 0 : 1, s: rnd(1, 2.6), o: rnd(0.45, 1) };
      });
      this.reform();
    }
    reform() {
      this.cx = rnd(0.12, 0.88) * W; this.cy = rnd(0.15, 0.85) * H;
      this.R = Math.min(W, H) * rnd(0.22, 0.38);
      this.arms = 2 + Math.floor(Math.random() * 3); this.twist = rnd(2.2, 3.6);
      this.tilt = rnd(0, Math.PI); this.squash = rnd(0.35, 0.85); this.spin = Math.random() < 0.5 ? 1 : -1;
      this.rot = 0; this.phase = 'form'; this.t = 0; this.hold = rnd(9, 15); this.flash = 0;
      this.p.forEach(p => { p.arm = Math.floor(Math.random() * this.arms); });
    }
    burst() {
      if (this.phase === 'burst') return;
      this.phase = 'burst'; this.t = 0; this.flash = 1;
      this.p.forEach(p => {
        const dx = p.x - this.cx, dy = p.y - this.cy, d = Math.hypot(dx, dy) || 1, v = rnd(60, 380) * (1.2 - p.r * 0.5);
        p.vx = dx / d * v - dy / d * rnd(0, 60) * this.spin; p.vy = dy / d * v + dx / d * rnd(0, 60) * this.spin;
      });
    }
    step(dt) {
      this.t += dt;
      if (this.phase === 'burst') {
        const drag = Math.pow(0.6, dt);
        this.p.forEach(p => { p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= drag; p.vy *= drag; });
        this.flash = Math.max(0, 1 - this.t / 1.2);
        if (this.t > 4.5) this.reform();
        return;
      }
      this.rot += dt * 0.16 * this.spin;
      const k = 1 - Math.exp(-dt * (this.phase === 'form' ? 1.3 : 3.5)), ct = Math.cos(this.tilt), st = Math.sin(this.tilt);
      this.p.forEach(p => {
        const th = p.a + p.arm * 2 * Math.PI / this.arms + this.twist * Math.log(1 + p.r * 4) * this.spin + this.rot / (0.35 + p.r);
        const swell = this.R * (1 + energy * 0.12 + kick * 0.1 * (0.4 + p.r)), gx = p.r * swell * Math.cos(th), gy = p.r * swell * Math.sin(th) * this.squash;
        p.x += (this.cx + gx * ct - gy * st - p.x) * k; p.y += (this.cy + gx * st + gy * ct - p.y) * k;
      });
      if (this.phase === 'form' && this.t > 5) { this.phase = 'hold'; this.t = 0; }
      else if (this.phase === 'hold' && this.t > this.hold) this.burst();
    }
    draw() {
      const glow = this.phase === 'burst' ? this.flash : (this.phase === 'form' ? Math.min(1, this.t / 5) * 0.5 : 0.5) + energy * 0.6 + kick * 0.3;
      if (glow > 0.01) {
        const r = this.R * (this.phase === 'burst' ? 0.5 + (1 - this.flash) * 1.2 : 0.45), g = c.createRadialGradient(this.cx, this.cy, 0, this.cx, this.cy, r);
        g.addColorStop(0, `rgba(255,236,190,${0.75 * glow})`); g.addColorStop(0.25, `rgba(217,178,95,${0.26 * glow})`); g.addColorStop(1, 'rgba(125,146,255,0)');
        c.fillStyle = g; c.fillRect(this.cx - r, this.cy - r, r * 2, r * 2);
      }
      const fade = this.phase === 'burst' ? Math.max(0.25, 1 - this.t / 5) : 1;
      for (let col = 0; col < 3; col++) {
        c.fillStyle = `rgb(${COLORS[col]})`;
        for (const p of this.p) if (p.col === col) { c.globalAlpha = p.o * fade; c.fillRect(p.x, p.y, p.s, p.s); }
      }
      c.globalAlpha = 1;
    }
  }

  /* Faint tiles in the manner of a wall of monitors: each draws one real series, then swaps. */
  function layoutTiles() {
    const w = Math.max(190, Math.min(300, W * 0.2)), h = w * 0.62, spots = [];
    for (let y = 90; y < H - h * 0.5; y += h + 26) { spots.push([14, y]); spots.push([W - w - 14, y]); if (W > 1500) { spots.push([W * 0.5 - w * 1.1, y + h * 0.5]); } }
    tiles = spots.map(([x, y], i) => ({ x, y, w, h, i, t: rnd(0, 6), n: i }));
  }
  function drawTile(t) {
    const s = feed.length ? feed[t.n % feed.length] : null, life = 14, u = t.t % life, alpha = Math.min(1, u / 1.2, (life - u) / 1.2);
    c.globalAlpha = 0.55 * alpha; c.strokeStyle = 'rgba(160,175,255,0.22)'; c.lineWidth = 1; c.strokeRect(t.x + 0.5, t.y + 0.5, t.w, t.h);
    if (!s) { c.globalAlpha = 1; return; }
    c.font = '11px ui-monospace, Menlo, monospace'; c.fillStyle = 'rgba(217,178,95,0.9)'; c.fillText(String(t.n % feed.length + 1).padStart(2, '0'), t.x + 10, t.y + 18);
    c.fillStyle = 'rgba(150,159,196,0.9)'; c.fillText(s.label, t.x + 32, t.y + 18);
    const v = s.v, n = v.length, max = Math.max(...v) || 1, show = Math.max(2, Math.floor(n * Math.min(1, u / 7)));
    const px = i => t.x + 10 + (t.w - 20) * i / (n - 1), py = x => t.y + t.h - 10 - (t.h - 40) * x / max;
    if (s.kind === 'bars') {
      c.fillStyle = s.gold ? 'rgba(217,178,95,0.55)' : 'rgba(125,146,255,0.55)';
      const bw = Math.max(1, (t.w - 20) / n - 1);
      for (let i = 0; i < show; i++) c.fillRect(px(i) - bw / 2, py(v[i]), bw, t.y + t.h - 10 - py(v[i]));
    } else {
      c.strokeStyle = s.gold ? 'rgba(217,178,95,0.8)' : 'rgba(125,146,255,0.8)'; c.lineWidth = 1.3; c.beginPath();
      for (let i = 0; i < show; i++) i ? c.lineTo(px(i), py(v[i])) : c.moveTo(px(i), py(v[i]));
      c.stroke();
      c.fillStyle = '#f1d28c'; c.beginPath(); c.arc(px(show - 1), py(v[show - 1]), 2.2, 0, 7); c.fill();
    }
    c.globalAlpha = 1;
  }

  function size() {
    const d = Math.min(2, devicePixelRatio || 1);
    W = innerWidth; H = innerHeight; cv.width = W * d; cv.height = H * d; c.setTransform(d, 0, 0, d, 0, 0);
    stars = Array.from({ length: Math.min(140, W / 9 | 0) }, () => ({ x: rnd(0, W), y: rnd(0, H), s: rnd(0.5, 1.4), o: rnd(0.15, 0.6), f: rnd(0.3, 1.2) }));
    const small = W < 700;
    galaxies = Array.from({ length: small ? 1 : W > 1500 ? 3 : 2 }, () => new Galaxy(small ? 380 : 720));
    galaxies.forEach((g, i) => { g.t = i * 2.5; g.hold += i * 5; });
    layoutTiles();
    if (still) { for (let i = 0; i < 400; i++) galaxies.forEach(g => { if (g.phase !== 'burst') g.step(0.05); g.phase = 'hold'; g.t = 0; }); tiles.forEach(t => { t.t = 9; }); paint(); }
  }
  function paint() {
    c.clearRect(0, 0, W, H);
    c.fillStyle = '#e4e8ff';
    for (const s of stars) { c.globalAlpha = s.o * (0.7 + 0.3 * Math.sin(clock * s.f + s.x)); c.fillRect(s.x, s.y, s.s, s.s); }
    c.globalAlpha = 1;
    tiles.forEach(drawTile);
    c.globalCompositeOperation = 'lighter';
    galaxies.forEach(g => g.draw());
    c.globalCompositeOperation = 'source-over';
  }
  function frame(now) {
    requestAnimationFrame(frame);
    if (document.hidden || now - last < 33) return;
    const dt = Math.min(0.05, (now - last) / 1000 || 0.033); last = now; clock += dt;
    energy = window.soundLevel ? window.soundLevel(now) : 0; kick *= Math.pow(0.02, dt);
    galaxies.forEach(g => g.step(dt));
    tiles.forEach(t => { const b = Math.floor(t.t / 14); t.t += dt; if (Math.floor(t.t / 14) !== b) t.n += tiles.length; });
    paint();
  }
  let resizeTimer = 0;
  addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(size, 200); });
  size();
  if (!still) requestAnimationFrame(frame);

  window.Sky = {
    setData(list) { feed = list.filter(s => s.v && s.v.length > 2); if (still) paint(); },
    burst() { if (still) return; const g = galaxies.find(x => x.phase === 'hold') || galaxies.find(x => x.phase === 'form'); if (g) g.burst(); },
    kick() { kick = 1; },
  };
})();
