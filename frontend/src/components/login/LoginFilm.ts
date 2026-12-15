// @ts-nocheck
/**
 * 登录页右侧 Canvas 动效影片 —— 自设计稿交付物逐行移植：
 *   .kit/zabbix-login-design-kit/index.html 第 2853–4092 行（film IIFE 主体 + 预览运行时）。
 * 14s 单形变时间轴：登录 → 巡检台 → 扫描 → 拓扑 → 诊断 → 指令面板 → 报告，循环播放。
 *
 * 与原稿差异（仅接线层）：
 *  - canvas 由工厂参数传入（原为 document.getElementById('previewCanvas')）；
 *  - 字体族 'Plex'/'PlexMono' → 项目自托管的 'IBM Plex Sans'/'IBM Plex Mono'；
 *  - 原页面级接线（window resize / visibilitychange / loginView MutationObserver /
 *    window.__zabbixPreview / 自动启动）替换为底部工厂尾部，由 Vue 组件经
 *    destroy() 统一清理。绘制代码逐行未动，便于日后与设计稿对拍。
 */
export function createLoginFilm(canvas) {
  const ctx = canvas.getContext('2d');
const W = 1920, H = 1080, DURATION = 14, CX = 1332, CY = 540;
const TAU = Math.PI * 2;

const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const seg = (t, a, b) => clamp((t - a) / (b - a));
const lerp = (a, b, p) => a + (b - a) * p;
const smooth = p => { p = clamp(p); return p * p * (3 - 2 * p); };
const easeInOutCubic = p => p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2;
const easeOutCubic = p => 1 - Math.pow(1 - clamp(p), 3);
const easeOutQuint = p => 1 - Math.pow(1 - clamp(p), 5);

function spring(dt, w = 20, z = 0.84) {
  if (dt <= 0) return 0;
  z = Math.min(z, 0.995);
  const wd = w * Math.sqrt(1 - z * z);
  return 1 - Math.exp(-z * w * dt) * (Math.cos(wd * dt) + (z * w / wd) * Math.sin(wd * dt));
}
function track(t, keys, w = 20, z = 0.84) {
  let v = keys[0][1];
  for (let i = 1; i < keys.length; i++) v += (keys[i][1] - keys[i - 1][1]) * spring(t - keys[i][0], w, z);
  return v;
}
function pulse(t, t0, dur, amp) {
  if (t < t0 || t >= t0 + dur) return 0;
  return amp * Math.sin(Math.PI * seg(t, t0, t0 + dur));
}
function win(t, a, b, fin = 0.08, fout = 0.08) {
  if (t <= a || t >= b) return 0;
  return smooth(clamp((t - a) / fin)) * smooth(clamp((b - t) / fout));
}

const HX = hex => [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
const mix = (a, b, p) => [lerp(a[0], b[0], p), lerp(a[1], b[1], p), lerp(a[2], b[2], p)];
const css = (c, a = 1) => `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${a})`;

const P = {
  bg: HX('#ffffff'), surface: HX('#f4f4f4'), fg: HX('#161616'), fg2: HX('#525252'), muted: HX('#6f6f6f'), meta: HX('#8d8d8d'),
  border: HX('#c6c6c6'), borderSoft: HX('#e0e0e0'), accent: HX('#0f62fe'), accentOn: HX('#ffffff'),
  accentHover: HX('#0353e9'), accentActive: HX('#002d9c'), success: HX('#24a148'), warn: HX('#f1c21b'), danger: HX('#da1e28'), black: HX('#000000')
};
const COL = {
  blue10: mix(P.accent, P.bg, 0.88),
  blue20: mix(P.accent, P.bg, 0.74),
  successSoft: mix(P.success, P.bg, 0.86),
  successInk: mix(P.success, P.black, 0.36),
  warnSoft: mix(P.warn, P.bg, 0.72),
  warnInk: mix(P.warn, P.black, 0.58),
  dangerSoft: mix(P.danger, P.bg, 0.90),
  dangerInk: mix(P.danger, P.black, 0.22)
};

const SANS = '"IBM Plex Sans","PingFang SC","Hiragino Sans GB","Heiti SC","Microsoft YaHei",sans-serif';
const MONO = '"IBM Plex Mono","SFMono-Regular",Menlo,"PingFang SC",monospace';
function setFont(size, weight, fam = 'sans', tracking = 0) {
  ctx.font = `${weight} ${size}px ${fam === 'mono' ? MONO : SANS}`;
  ctx.letterSpacing = tracking ? `${tracking}px` : '0px';
}
function txt(s, x, y, size, weight, color, alpha = 1, align = 'left', fam = 'sans', tracking = 0) {
  if (alpha <= 0.002 || !s) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  setFont(size, weight, fam, tracking);
  ctx.fillStyle = css(color);
  ctx.textAlign = align;
  ctx.textBaseline = 'middle';
  ctx.fillText(s, x, y);
  ctx.restore();
}
function textW(s, size, weight, fam = 'sans', tracking = 0) {
  ctx.save();
  setFont(size, weight, fam, tracking);
  const w = ctx.measureText(s).width;
  ctx.restore();
  return w;
}

function rr(x, y, w, h, r) {
  const rad = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}
function fillRR(x, y, w, h, r, color, alpha = 1) {
  if (w <= 0 || h <= 0 || alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  rr(x, y, w, h, r);
  ctx.fillStyle = css(color);
  ctx.fill();
  ctx.restore();
}
function strokeRR(x, y, w, h, r, color, alpha = 1, lw = 1) {
  if (w <= 0 || h <= 0 || alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  rr(x, y, w, h, r);
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.stroke();
  ctx.restore();
}
function circle(x, y, r, color, alpha = 1) {
  if (r <= 0 || alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, TAU);
  ctx.fillStyle = css(color);
  ctx.fill();
  ctx.restore();
}
function ring(x, y, r, color, lw = 2, alpha = 1) {
  if (r <= 0 || alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, TAU);
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.stroke();
  ctx.restore();
}
function hline(x, y, w, color, alpha = 1) {
  fillRR(x, y, w, 1, 0, color, alpha);
}

function drawArrow(x1, x2, y, color, lw = 3, alpha = 1) {
  if (alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.beginPath();
  ctx.moveTo(x1, y);
  ctx.lineTo(x2, y);
  const h = Math.min(8.5, Math.max(4, (x2 - x1) * 0.34));
  ctx.moveTo(x2 - h, y - h);
  ctx.lineTo(x2, y);
  ctx.lineTo(x2 - h, y + h);
  ctx.stroke();
  ctx.restore();
}
function drawCheck(cx, cy, size, color, lw, progress = 1, alpha = 1) {
  const p = clamp(progress);
  if (p <= 0 || alpha <= 0.002) return;
  const A = [cx - 0.44 * size, cy + 0.02 * size];
  const B = [cx - 0.12 * size, cy + 0.34 * size];
  const C = [cx + 0.46 * size, cy - 0.36 * size];
  const L1 = Math.hypot(B[0] - A[0], B[1] - A[1]);
  const L2 = Math.hypot(C[0] - B[0], C[1] - B[1]);
  const d = p * (L1 + L2);
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.beginPath();
  ctx.moveTo(A[0], A[1]);
  if (d <= L1) {
    const u = d / L1;
    ctx.lineTo(lerp(A[0], B[0], u), lerp(A[1], B[1], u));
  } else {
    ctx.lineTo(B[0], B[1]);
    const u = clamp((d - L1) / L2);
    ctx.lineTo(lerp(B[0], C[0], u), lerp(B[1], C[1], u));
  }
  ctx.stroke();
  ctx.restore();
}
function drawHexMark(cx, cy, size, color, alpha = 1, scale = 1) {
  if (alpha <= 0.002) return;
  const rO = size * 0.36 * scale, rI = size * 0.098 * scale, lw = Math.max(1.5, size * 0.075 * scale);
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = css(color);
  ctx.fillStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineJoin = 'round';
  ctx.beginPath();
  for (let k = 0; k < 6; k++) {
    const a = -Math.PI / 2 + k * Math.PI / 3;
    const px = cx + Math.cos(a) * rO, py = cy + Math.sin(a) * rO;
    if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
  }
  ctx.closePath();
  ctx.stroke();
  ctx.beginPath();
  for (let k = 0; k < 6; k++) {
    const a = -Math.PI / 2 + k * Math.PI / 3;
    const px = cx + Math.cos(a) * rI, py = cy + Math.sin(a) * rI;
    if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
  }
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}
function drawSpinner(cx, cy, r, color, lw, phase, alpha = 1) {
  if (alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy, r, phase, phase + Math.PI * 1.35);
  ctx.stroke();
  ctx.restore();
}
function drawUser(cx, cy, size, color, lw) {
  ctx.save();
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy - size * 0.17, size * 0.17, 0, TAU);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(cx, cy + size * 0.42, size * 0.34, Math.PI * 1.13, Math.PI * 1.87);
  ctx.stroke();
  ctx.restore();
}
function drawLock(cx, cy, size, color, lw) {
  ctx.save();
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  rr(cx - size * 0.30, cy - size * 0.06, size * 0.60, size * 0.44, 2);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(cx, cy - size * 0.08, size * 0.20, Math.PI, 0);
  ctx.lineTo(cx + size * 0.20, cy - size * 0.02);
  ctx.moveTo(cx - size * 0.20, cy - size * 0.02);
  ctx.lineTo(cx - size * 0.20, cy - size * 0.08);
  ctx.stroke();
  ctx.restore();
}
function drawEyeOff(cx, cy, size, color, lw) {
  ctx.save();
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.ellipse(cx, cy, size * 0.38, size * 0.22, 0, 0, TAU);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(cx, cy, size * 0.10, 0, TAU);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(cx - size * 0.38, cy + size * 0.36);
  ctx.lineTo(cx + size * 0.38, cy - size * 0.36);
  ctx.stroke();
  ctx.restore();
}
function drawSearch(cx, cy, size, color, lw) {
  ctx.save();
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx - size * 0.08, cy - size * 0.08, size * 0.28, 0, TAU);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(cx + size * 0.13, cy + size * 0.13);
  ctx.lineTo(cx + size * 0.36, cy + size * 0.36);
  ctx.stroke();
  ctx.restore();
}
function drawRowIcon(kind, cx, cy, size, color, lw, alpha = 1) {
  if (alpha <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  if (kind === 'doc') {
    rr(cx - size * 0.28, cy - size * 0.36, size * 0.56, size * 0.72, 1.5);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(cx - size * 0.13, cy - size * 0.08);
    ctx.lineTo(cx + size * 0.13, cy - size * 0.08);
    ctx.moveTo(cx - size * 0.13, cy + size * 0.11);
    ctx.lineTo(cx + size * 0.08, cy + size * 0.11);
    ctx.stroke();
  } else if (kind === 'refresh') {
    ctx.beginPath();
    ctx.arc(cx, cy, size * 0.30, -Math.PI * 0.35, Math.PI * 1.12);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(cx + size * 0.04, cy - size * 0.36);
    ctx.lineTo(cx + size * 0.29, cy - size * 0.30);
    ctx.lineTo(cx + size * 0.22, cy - size * 0.05);
    ctx.stroke();
  } else {
    ctx.beginPath();
    ctx.moveTo(cx - size * 0.30, cy - size * 0.22);
    ctx.lineTo(cx + size * 0.30, cy - size * 0.22);
    ctx.moveTo(cx - size * 0.30, cy);
    ctx.lineTo(cx + size * 0.18, cy);
    ctx.moveTo(cx - size * 0.30, cy + size * 0.22);
    ctx.lineTo(cx + size * 0.06, cy + size * 0.22);
    ctx.stroke();
  }
  ctx.restore();
}

const ACCOUNT = 'ops@zabbix.cn';
const CMD = '生成巡检报告';
function typedAccount(t) {
  const n = ACCOUNT.length;
  if (t < 0.54) return '';
  if (t >= 12.56) {
    if (t >= 12.72) return '';
    return ACCOUNT.slice(0, Math.max(0, Math.round(lerp(n, 0, seg(t, 12.56, 12.72)))));
  }
  return ACCOUNT.slice(0, clamp(Math.floor((t - 0.54) / 0.026) + 1, 0, n));
}
function pwCount(t) {
  const n = 9;
  if (t < 1.04) return 0;
  if (t >= 12.56) {
    if (t >= 12.72) return 0;
    return Math.max(0, Math.round(lerp(n, 0, seg(t, 12.56, 12.72))));
  }
  return clamp(Math.floor((t - 1.04) / 0.026) + 1, 0, n);
}
function typedCmd(t) {
  if (t < 10.50) return '';
  return CMD.slice(0, clamp(Math.floor((t - 10.50) / 0.045) + 1, 0, CMD.length));
}

const BG = document.createElement('canvas');
BG.width = W;
BG.height = H;
(() => {
  const g = BG.getContext('2d');
  g.fillStyle = css(P.bg);
  g.fillRect(0, 0, W, H);
  g.fillStyle = css(P.surface);
  g.fillRect(744, 0, W - 744, H);
  g.fillStyle = css(P.borderSoft);
  g.fillRect(743, 0, 2, H);
  g.fillStyle = css(P.borderSoft);
  g.fillRect(808, CY, 1056, 1);
  g.fillRect(CX, 128, 1, 872);
  for (let gy = 128; gy <= 1000; gy += 32) {
    for (let gx = 808; gx <= 1864; gx += 32) {
      const strong = ((gx - 808) / 32) % 4 === 0 && ((gy - 128) / 32) % 4 === 0;
      g.beginPath();
      g.arc(gx, gy, strong ? 2.8 : 2.15, 0, TAU);
      g.fillStyle = css(P.fg2, strong ? 0.34 : 0.23);
      g.fill();
    }
  }
  g.strokeStyle = css(P.fg2, 0.42);
  g.lineWidth = 1.5;
  g.lineCap = 'square';
  const corners = [[808, 128, 1, 1], [1864, 128, -1, 1], [808, 1000, 1, -1], [1864, 1000, -1, -1]];
  corners.forEach(c => {
    g.beginPath();
    g.moveTo(c[0] + 12 * c[2], c[1]);
    g.lineTo(c[0], c[1]);
    g.lineTo(c[0], c[1] + 12 * c[3]);
    g.stroke();
  });
})();

function drawChrome() {
  fillRR(96, 63, 40, 40, 9, P.accent);
  drawHexMark(116, 83, 27, P.accentOn);
  txt('Zabbix 智能巡检系统', 154, 84, 23, 600, P.fg);
  txt('简体中文', 656, 84, 17, 400, P.muted, 1, 'right');
  fillRR(808, 76, 10, 10, 0, P.accent);
  txt('实时巡检预览', 832, 82, 19, 500, P.fg);
  txt('演示数据 / DEMO', 1864, 82, 14, 500, P.muted, 1, 'right', 'mono', 1.6);
  txt('SINGLE SHAPE  ·  7 BARS  ·  120 BPM', 808, 1012, 13, 500, P.meta, 1, 'left', 'mono', 1.6);
  txt('演示界面 · 数据为示意', 104, 1016, 16, 400, P.muted);
}

function drawInput(t, o) {
  const x = o.x, y = o.y, w = o.w, h = o.h, focus = o.focus, locked = o.locked;
  const labelCol = mix(P.fg2, P.accent, focus);
  txt(o.kind === 'account' ? '账号' : '密码', x, y - 18, 16, 600, labelCol, 1 - 0.25 * locked, 'left', 'sans', 0.4);
  fillRR(x, y, w, h, 0, mix(P.surface, P.bg, focus * (1 - locked * 0.8)));
  const err = o.kind === 'account' ? (o.error || 0) : 0;
  const borderCol = mix(mix(P.meta, P.accent, focus), P.danger, err);
  const bh = lerp(2, 3, Math.max(focus, err));
  fillRR(x, y + h - bh, w, bh, 0, borderCol);
  if (focus > 0.01) strokeRR(x + 0.5, y + 0.5, w - 1, h - 1, 0, mix(P.accent, P.danger, err), 0.85 * focus);
  const iconCol = mix(P.muted, P.accent, focus);
  if (o.kind === 'account') drawUser(x + 31, y + h / 2, 22, iconCol, 2.1);
  else drawLock(x + 31, y + h / 2, 20, iconCol, 2.1);
  const tx = x + 64, ty = y + h / 2 + 1;
  if (o.kind === 'account') {
    const val = o.value, empty = !val;
    txt(empty ? '请输入账号' : val, tx, ty, 24, 500, empty ? P.muted : mix(P.fg, P.fg2, locked), 1 - 0.08 * locked);
    if (focus > 0.4 && t < 0.92 && !empty && Math.floor(t * 6) % 2 === 0) fillRR(tx + textW(val, 24, 500) + 4, y + 22, 2, h - 44, 1, P.accent, focus);
    if (err > 0.002) txt('请输入用户名', x + 4, y + h + 21, 16, 500, P.danger, err);
  } else {
    const count = o.value;
    if (count === 0) {
      txt('请输入密码', tx, ty, 24, 500, P.muted);
      if (focus > 0.4 && t < 1.04 && Math.floor(t * 6) % 2 === 0) fillRR(tx + 4, y + 22, 2, h - 44, 1, P.accent, focus);
    } else {
      for (let i = 0; i < count; i++) circle(tx + 11 + i * 23, y + h / 2, 6.2, mix(P.fg, P.fg2, locked));
      if (focus > 0.4 && count < 9 && t < 1.42 && Math.floor(t * 6) % 2 === 0) fillRR(tx + count * 23 + 4, y + 24, 2, h - 48, 1, P.accent, focus);
    }
    drawEyeOff(x + w - 34, y + h / 2, 22, mix(P.muted, P.accent, focus * 0.8), 2.0);
  }
}

function drawLeft(t) {
  const accFocus = win(t, 0.42, 0.94, 0.07, 0.07);
  const pwFocus = win(t, 0.94, 2.0, 0.07, 0.12);
  const locked = smooth(seg(t, 2.02, 2.28)) * (1 - smooth(seg(t, 12.56, 12.74)));
  const err = win(t, 0.42, 0.86, 0.05, 0.16);

  fillRR(104, 201, 10, 10, 0, P.accent);
  txt('ACCOUNT LOGIN', 128, 207, 15, 500, P.fg2, 1, 'left', 'mono', 2.2);
  txt('账号登录', 302, 207, 16, 400, P.muted, 1, 'left', 'sans', 0.8);
  txt('登录 Zabbix', 100, 290, 64, 300, P.fg);
  txt('使用巡检系统账号登录', 104, 350, 22, 400, P.fg2);

  drawInput(t, { x: 104, y: 448, w: 552, h: 76, focus: accFocus, locked, kind: 'account', value: typedAccount(t), error: err });
  drawInput(t, { x: 104, y: 592, w: 552, h: 76, focus: pwFocus, locked, kind: 'password', value: pwCount(t) });

  const check = smooth(seg(t, 1.04, 1.18)) * (1 - smooth(seg(t, 12.5, 12.66)));
  fillRR(104, 697, 20, 20, 0, mix(P.bg, P.accent, check));
  strokeRR(104.75, 697.75, 18.5, 18.5, 0, mix(P.meta, P.accent, check), 1, 1.5);
  drawCheck(114, 707, 13, P.accentOn, 2.2, clamp(check * 1.2), check);
  txt('记住我', 136, 708, 18, 400, mix(P.fg2, P.muted, locked * 0.6), 1 - 0.15 * locked);
  txt('忘记密码？', 656, 708, 18, 500, mix(P.accent, P.meta, locked), 1, 'right');

  const bx = 104, by = 752, bw = 552, bh = 72, bcx = bx + bw / 2, bcy = by + bh / 2;
  const idleA = clamp((1 - smooth(seg(t, 1.96, 2.06))) + smooth(seg(t, 12.50, 12.62)), 0, 1);
  const verA = win(t, 2.0, 3.5, 0.05, 0.06);
  const okA = win(t, 3.5, 12.56, 0.06, 0.10);
  const hoverA = win(t, 1.32, 1.9, 0.10, 0.08);
  const pressAmt = pulse(t, 1.86, 0.18, 1);
  let btnFill = mix(P.accent, P.accentHover, hoverA);
  btnFill = mix(btnFill, P.accentActive, pressAmt);
  const sc = 1 - 0.012 * pressAmt;
  const prog = easeInOutCubic(seg(t, 2.04, 3.42));
  const progA = clamp(win(t, 2.0, 3.47, 0.05, 0.10));
  ctx.save();
  ctx.translate(bcx, bcy);
  ctx.scale(sc, sc);
  fillRR(-bw / 2, -bh / 2, bw, bh, 0, btnFill);
  if (idleA > 0.002) {
    txt('登 录', -22, 1, 25, 600, P.accentOn, idleA, 'center');
    drawArrow(18, 52, 0, P.accentOn, 3.2, idleA);
  }
  if (verA > 0.002) {
    drawSpinner(-96, 0, 10, P.accentOn, 3.2, t * 9, verA);
    txt('正在验证身份', -72, 1, 22, 500, P.accentOn, verA);
  }
  if (okA > 0.002) {
    drawCheck(-64, 0, 22, P.accentOn, 3.6, 1, okA);
    txt('登录成功', -42, 1, 24, 600, P.accentOn, okA);
  }
  if (progA > 0.002) {
    fillRR(-bw / 2, bh / 2 - 6, bw, 5, 0, P.accentOn, 0.22 * progA);
    fillRR(-bw / 2, bh / 2 - 6, bw * prog, 5, 0, P.accentOn, 0.9 * progA);
  }
  ctx.restore();

  const noteA = win(t, 4.0, 12.56, 0.16, 0.16);
  if (noteA > 0.002) {
    fillRR(104, 852, 552, 56, 0, COL.blue10, noteA);
    fillRR(124, 875, 10, 10, 0, P.accent, noteA);
    const d = smooth(seg(t, 9.5, 9.68));
    txt('已安全登录，正在进入智能巡检台', 148, 881, 18, 500, P.accent, noteA * (1 - d));
    txt('巡检完成，报告已生成', 148, 881, 18, 500, P.accent, noteA * d);
  }
}

function buttonContent(label, bx, by, bw, bh, arrow, size, alpha, color) {
  if (alpha <= 0.002) return;
  const tw = textW(label, size, 600);
  const total = tw + (arrow ? 12 + 26 : 0);
  const startX = bx + (bw - total) / 2;
  txt(label, startX, by + bh / 2 + 1, size, 600, color, alpha);
  if (arrow) drawArrow(startX + tw + 14, startX + tw + 40, by + bh / 2, color, 2.8, alpha);
}
function button(label, bx, by, bw, bh, press = 0, arrow = true, size = 20, alpha = 1, hover = 0) {
  if (alpha <= 0.002) return;
  const p = clamp(press);
  let bg = mix(P.accent, P.accentHover, clamp(hover));
  bg = mix(bg, P.accentActive, p);
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.translate(bx + bw / 2, by + bh / 2);
  ctx.scale(1 - 0.018 * p, 1 - 0.018 * p);
  fillRR(-bw / 2, -bh / 2, bw, bh, 0, bg);
  buttonContent(label, -bw / 2, -bh / 2, bw, bh, arrow, size, 1, P.accentOn);
  ctx.restore();
}

function withView(t, a, b, draw, rise = 0.12, fall = 0.12) {
  const pin = easeOutCubic(clamp((t - a - 0.04) / rise));
  const pout = smooth(clamp((b - t - 0.01) / fall));
  const al = pin * pout;
  if (al <= 0.002) return;
  ctx.save();
  ctx.globalAlpha *= al;
  ctx.translate(0, (1 - pin) * 12 - (1 - pout) * 6);
  draw();
  ctx.restore();
}

function drawLogo(t, x, y, w, h) {
  let a;
  if (t < 1) a = 1 - smooth(seg(t, 0.40, 0.50));
  else a = easeOutCubic(clamp((t - 13.58) / 0.12));
  if (a <= 0.002) return;
  const pop = t < 1 ? 1 : lerp(0.82, 1, easeOutCubic(clamp((t - 13.58) / 0.26)));
  drawHexMark(x + w / 2, y + h / 2, Math.min(w, h) * 0.62 * pop, P.accentOn, a);
}
function drawAccountBar(t, x, y, w, h) {
  const val = typedAccount(t), lx = x + 36;
  txt('账号', lx, y + 29, 18, 600, P.accent);
  txt('ACCOUNT', x + w - 36, y + 29, 13.5, 500, P.meta, 1, 'right', 'mono', 1.8);
  hline(lx, y + 45, w - 72, P.borderSoft);
  const empty = !val;
  txt(empty ? '请输入账号' : val, lx, y + 72, 27, 500, empty ? P.muted : P.fg);
  if (!empty && t < 0.9 && Math.floor(t * 6) % 2 === 0) fillRR(lx + textW(val, 27, 500) + 4, y + 58, 2, 28, 1, P.accent, 0.9);
}
function drawPasswordBar(t, x, y, w, h) {
  const count = pwCount(t), lx = x + 36;
  txt('密码', lx, y + 27, 18, 600, P.accent);
  txt('PASSWORD', x + w - 36, y + 27, 13.5, 500, P.meta, 1, 'right', 'mono', 1.8);
  hline(lx, y + 42, w - 72, P.borderSoft);
  if (count === 0) txt('请输入密码', lx, y + 67, 27, 500, P.muted);
  else {
    for (let i = 0; i < count; i++) circle(lx + 11 + i * 23, y + 67, 6.2, P.fg);
    if (count < 9 && Math.floor(t * 6) % 2 === 0) fillRR(lx + count * 23 + 3, y + 53, 2, 28, 1, P.accent, 0.9);
  }
}
function drawLoginContent(x, y, w, h) {
  const cy = y + h / 2;
  txt('登 录', x + w / 2 - 22, cy + 1, 28, 600, P.accentOn, 1, 'center');
  drawArrow(x + w / 2 + 16, x + w / 2 + 52, cy, P.accentOn, 3.2);
}
function drawLoader(t, x, y, w, h) {
  const cx = x + w / 2, cy = y + h / 2, r = Math.min(w, h) * 0.27;
  const ph = t * 8.2;
  ring(cx, cy, r, P.accentOn, 7, 0.22);
  ctx.save();
  ctx.strokeStyle = css(P.accentOn);
  ctx.lineWidth = 7;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy, r, -Math.PI / 2 + ph, -Math.PI / 2 + ph + Math.PI * 1.25);
  ctx.stroke();
  ctx.restore();
  const pct = Math.round(lerp(10, 92, easeInOutCubic(seg(t, 2.04, 2.86))));
  txt(pct + '%', cx, cy + 1, Math.min(w, h) > 100 ? 22 : 18, 600, P.accentOn, 1, 'center');
}
function drawProgressContent(t, x, y, w, h) {
  const p = easeInOutCubic(seg(t, 3.04, 3.38));
  txt('安全连接已建立', x + 32, y + 24, 21, 500, P.accentOn);
  txt(Math.round(p * 100) + '%', x + w - 32, y + 24, 16, 500, P.accentOn, 0.74, 'right', 'mono', 0.4);
  const tx = x + 32, tw = w - 64, ty = y + h - 17;
  fillRR(tx, ty, tw, 6, 3, P.accentOn, 0.22);
  fillRR(tx, ty, tw * p, 6, 3, P.accentOn);
}
function drawCheckTile(t, x, y, w, h) {
  drawCheck(x + w / 2 + 2, y + h / 2 - 2, 56, P.accentOn, 9, easeOutCubic(seg(t, 3.56, 3.82)));
}

function drawDashboard(t, x, y, w, h) {
  const pad = 48;
  txt('INSPECTION DESK / 巡检工作台', x + pad, y + 46, 13.5, 500, P.meta, 1, 'left', 'mono', 1.6);
  txt('智能巡检台', x + pad, y + 90, 36, 600, P.fg);
  const lw = textW('实时', 18, 500);
  circle(x + w - pad - lw - 16, y + 47, 5, P.success);
  txt('实时', x + w - pad, y + 46, 18, 500, COL.successInk, 1, 'right');
  const hover = win(t, 4.72, 4.96, 0.08, 0.06);
  const btnPress = clamp(pulse(t, 4.93, 0.16, 1) + 0.45 * hover);
  button('开始巡检', x + w - pad - 180, y + 62, 180, 56, btnPress, true, 20);
  hline(x + pad, y + 142, w - pad * 2, P.borderSoft);
  const names = ['核心机房', '边缘节点', '分支网关'];
  const subs = ['汇聚与核心设备', '接入与采集节点', '远程站点网关'];
  for (let i = 0; i < 3; i++) {
    const ap = clamp(spring(t - (4.5 + i * 0.045), 18, 0.9));
    if (ap <= 0.002) continue;
    ctx.save();
    ctx.globalAlpha *= ap;
    ctx.translate((1 - ap) * -22, 0);
    const ry = y + 164 + i * 112;
    fillRR(x + pad, ry + 24, 44, 44, 0, COL.blue10);
    txt('0' + (i + 1), x + pad + 22, ry + 47, 17, 500, P.accent, 1, 'center', 'mono', 0.6);
    txt(names[i], x + pad + 68, ry + 36, 26, 600, P.fg);
    txt(subs[i], x + pad + 68, ry + 72, 17.5, 400, P.muted);
    const sw = textW('在线', 18, 500);
    circle(x + w - pad - sw - 16, ry + 46, 5, P.success);
    txt('在线', x + w - pad, ry + 46, 18, 500, COL.successInk, 1, 'right');
    if (i < 2) hline(x + pad, ry + 110, w - pad * 2, P.borderSoft, 0.9);
    ctx.restore();
  }
  txt('3 个站点已就绪 · 点击「开始巡检」', x + pad, y + h - 46, 17, 400, P.muted, smooth(seg(t, 4.5, 4.72)));
}

function drawScan(t, x, y, w, h) {
  const pad = 48, p = easeInOutCubic(seg(t, 5.05, 5.96));
  txt('LIVE SCAN / 实时扫描', x + pad, y + 42, 13.5, 500, P.meta, 1, 'left', 'mono', 1.6);
  txt('正在巡检 3 个站点', x + pad, y + 84, 34, 600, P.fg);
  txt(Math.round(p * 100) + '%', x + w - pad, y + 84, 62, 300, P.fg, 1, 'right');
  hline(x + pad, y + 124, w - pad * 2, P.borderSoft);
  const xs = [x + 124, x + w / 2, x + w - 124];
  const names = ['核心机房', '边缘节点', '分支网关'];
  const codes = ['01', '02', '03'];
  const x0 = x + 92, x1 = x + w - 92, baseY = y + 250, beam = lerp(x0, x1, p);
  fillRR(x0, baseY - 1, x1 - x0, 2, 1, P.border);
  fillRR(x0, baseY - 2, Math.max(0, beam - x0), 4, 2, P.accent);
  ctx.fillStyle = css(P.accent, 0.07);
  ctx.fillRect(beam - 26, baseY - 98, 52, 140);
  fillRR(beam - 1.5, baseY - 82, 3, 122, 1.5, P.accent);
  fillRR(beam - 5, baseY - 88, 10, 3, 1.5, P.accent);
  fillRR(beam - 5, baseY + 36, 10, 3, 1.5, P.accent);
  for (let i = 0; i < 3; i++) {
    const passed = beam >= xs[i] - 2;
    const active = !passed && Math.abs(beam - xs[i]) <= 58;
    txt(codes[i] + '  ' + names[i], xs[i], y + 172, 20, 500, (passed || active) ? P.fg : P.muted, 1, 'center');
    if (passed) {
      circle(xs[i], baseY, 16, P.accent);
      circle(xs[i], baseY, 5.2, P.accentOn);
    } else if (active) {
      ring(xs[i], baseY, 22, P.accent, 2, 0.28 + 0.22 * Math.sin(t * 14));
      circle(xs[i], baseY, 16, P.bg);
      ring(xs[i], baseY, 16, P.accent, 3, 1);
      circle(xs[i], baseY, 5.2, P.accent);
    } else {
      circle(xs[i], baseY, 16, P.bg);
      ring(xs[i], baseY, 16, P.border, 2.2, 1);
      circle(xs[i], baseY, 5, P.meta);
    }
    const st = passed ? '已完成' : (active ? '扫描中' : '待巡检');
    txt(st, xs[i], baseY + 48, 17.5, 500, passed ? P.accent : (active ? P.fg : P.muted), 1, 'center');
  }
  const idx = p < 0.47 ? 0 : p < 0.91 ? 1 : 2;
  txt('当前：' + names[idx], x + pad, y + 350, 19, 500, P.fg);
  txt('SCAN 0' + (idx + 1) + ' / 03', x + w - pad, y + 350, 15, 500, P.muted, 1, 'right', 'mono', 1.2);
  fillRR(x + pad, y + 388, w - pad * 2, 6, 3, P.borderSoft);
  fillRR(x + pad, y + 388, (w - pad * 2) * p, 6, 3, P.accent);
  txt('指标采集中 · 演示数据', x + pad, y + 430, 15, 400, P.meta);
}

function quadControl(a, b, bend) {
  const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
  const dx = b.x - a.x, dy = b.y - a.y, L = Math.hypot(dx, dy) || 1;
  return { x: mx - dy / L * bend, y: my + dx / L * bend };
}
function strokeQuadPartial(a, c, b, p, color, lw = 2.6, alpha = 1) {
  if (p <= 0.002 || alpha <= 0.002) return;
  const q0 = { x: lerp(a.x, c.x, p), y: lerp(a.y, c.y, p) };
  const q1 = { x: lerp(c.x, b.x, p), y: lerp(c.y, b.y, p) };
  const r = { x: lerp(q0.x, q1.x, p), y: lerp(q0.y, q1.y, p) };
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = css(color);
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(a.x, a.y);
  ctx.quadraticCurveTo(q0.x, q0.y, r.x, r.y);
  ctx.stroke();
  ctx.restore();
}

const NODE_POS = [[0.10, 0.58], [0.29, 0.24], [0.50, 0.50], [0.72, 0.20], [0.86, 0.58], [0.67, 0.84], [0.31, 0.80]];
const NODE_LABELS = ['互联网', '分支网关', '核心机房', '边缘节点', '核心交换机', '采集节点', '接入层'];
const NODE_TIME = [6.04, 6.14, 6.28, 6.38, 6.46, 6.62, 6.74];
const EDGE_DEF = [[0, 1, -14], [1, 2, 18], [2, 3, -16], [3, 4, 16], [4, 5, 14], [5, 6, -12], [6, 0, 14], [2, 5, -10]];

function drawTopology(t, x, y, w, h) {
  const pad = 48;
  txt('TOPOLOGY / 拓扑巡检', x + pad, y + 44, 13.5, 500, P.meta, 1, 'left', 'mono', 1.6);
  txt('站点拓扑', x + pad, y + 86, 34, 600, P.fg);
  const aP = smooth(seg(t, 6.5, 6.64));
  const chipW = 204, chipH = 40, chipX = x + w - pad - chipW, chipY = y + 66;
  fillRR(chipX, chipY, chipW, chipH, 20, mix(COL.blue10, COL.dangerSoft, aP));
  circle(chipX + 20, chipY + 20, 5, mix(P.accent, P.danger, aP));
  txt('巡检中 75%', chipX + 36, chipY + 21, 18, 600, P.accent, 1 - aP);
  txt('发现 1 项异常', chipX + 36, chipY + 21, 18, 600, COL.dangerInk, aP);
  hline(x + pad, y + 128, w - pad * 2, P.borderSoft);

  const ax = x + 44, ay = y + 158, aw = w - 88, ah = 248;
  const pts = NODE_POS.map(p => ({ x: ax + p[0] * aw, y: ay + p[1] * ah }));
  ctx.save();
  ctx.strokeStyle = css(P.border, 0.9);
  ctx.lineWidth = 2;
  ctx.lineCap = 'round';
  for (let i = 0; i < EDGE_DEF.length; i++) {
    const a = pts[EDGE_DEF[i][0]], b = pts[EDGE_DEF[i][1]], c = quadControl(a, b, EDGE_DEF[i][2]);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(c.x, c.y, b.x, b.y);
    ctx.stroke();
  }
  ctx.restore();
  for (let i = 0; i < EDGE_DEF.length; i++) {
    const a = pts[EDGE_DEF[i][0]], b = pts[EDGE_DEF[i][1]], c = quadControl(a, b, EDGE_DEF[i][2]);
    const ep = smooth(seg(t, 6.06 + i * 0.055, 6.28 + i * 0.055));
    strokeQuadPartial(a, c, b, ep, P.accent, 2.8);
  }
  if (aP > 0.01) {
    for (let k = 0; k < 2; k++) {
      const u = ((t - 6.5) * 1.3 + k * 0.5) % 1;
      ring(pts[4].x, pts[4].y, 20 + 18 * u, P.danger, 2, aP * (1 - u) * 0.5);
    }
  }
  for (let i = 0; i < pts.length; i++) {
    const np = clamp(spring(t - (6.05 + i * 0.025), 22, 0.86));
    if (np <= 0.002) continue;
    const lit = smooth(seg(t, NODE_TIME[i], NODE_TIME[i] + 0.12));
    const isA = i === 4 ? aP : 0;
    const outer = mix(mix(P.bg, P.accent, lit), P.danger, isA);
    const stroke = mix(mix(P.border, P.accent, lit), P.danger, isA);
    const inner = mix(mix(P.accent, P.bg, lit), P.bg, isA);
    ctx.save();
    ctx.translate(pts[i].x, pts[i].y);
    ctx.scale(np, np);
    circle(0, 0, 14.5, outer);
    ring(0, 0, 14.5, stroke, 2, 1);
    circle(0, 0, 5, inner);
    ctx.restore();
    txt(NODE_LABELS[i], pts[i].x, pts[i].y + 28, 16, i === 4 ? 600 : 500, i === 4 ? mix(P.muted, COL.dangerInk, aP) : (lit ? P.fg2 : P.muted), 1, 'center');
  }
  if (aP > 0.01) {
    const tw = textW('1 项异常', 15, 600) + 24;
    fillRR(pts[4].x - tw / 2, pts[4].y - 50, tw, 28, 14, COL.dangerSoft, aP);
    txt('1 项异常', pts[4].x, pts[4].y - 35, 15, 600, COL.dangerInk, aP, 'center');
  }
  const helperA = smooth(seg(t, 6.4, 6.58)) * (1 - easeOutCubic(seg(t, 7.0, 7.16)));
  txt('扫描完成 · 点击异常节点查看详情', x + pad, y + h - 64, 18, 400, P.muted, helperA);
  const dp = easeOutCubic(seg(t, 7.02, 7.24));
  if (dp > 0.002) {
    const shX = x + 32, shY = y + h - 168, shW = w - 64, shH = 140;
    ctx.save();
    ctx.globalAlpha *= dp;
    ctx.translate(0, (1 - dp) * 28);
    fillRR(shX, shY, shW, shH, 0, P.surface);
    txt('异常节点 · 演示数据', shX + 28, shY + 34, 15, 600, COL.dangerInk, 1, 'left', 'sans', 0.5);
    txt('核心交换机 · 丢包率升高', shX + 28, shY + 70, 26, 600, P.fg);
    txt('上联端口 Gi1/0/24 出现间歇丢包', shX + 28, shY + 104, 18, 400, P.fg2);
    const abx = shX + shW - 28 - 188, aby = shY + 42, abw = 188, abh = 56;
    fillRR(abx, aby, abw, abh, 0, mix(P.accent, P.accentActive, pulse(t, 7.48, 0.16, 0.9)));
    const beforeA = 1 - smooth(seg(t, 7.48, 7.58));
    const afterA = smooth(seg(t, 7.48, 7.58));
    if (beforeA > 0.002) buttonContent('自动诊断', abx, aby, abw, abh, true, 20, beforeA, P.accentOn);
    if (afterA > 0.002) {
      const label = '诊断中', tw = textW(label, 20, 600), total = 20 + 12 + tw;
      const sx = abx + (abw - total) / 2;
      drawSpinner(sx + 10, aby + abh / 2, 9, P.accentOn, 3, t * 10, afterA);
      txt(label, sx + 32, aby + abh / 2 + 1, 20, 600, P.accentOn, afterA);
    }
    ctx.restore();
  }
}

function preMs(k) {
  return 34 + 6 * Math.sin(k * 23 + 0.5) + 3 * Math.sin(k * 47) + 145 * Math.exp(-Math.pow((k - 0.56) / 0.065, 2));
}
function postMs(k) {
  return 21.5 + 2.8 * Math.sin(k * 23 + 0.5) + 1.4 * Math.sin(k * 47);
}
const PEAK_K = (() => {
  let bestK = 0.56, bestV = -1;
  for (let i = 0; i <= 800; i++) {
    const k = i / 800, v = preMs(k);
    if (v > bestV) { bestV = v; bestK = k; }
  }
  return { k: bestK, v: Math.round(bestV) };
})();

function drawDiagnosis(t, x, y, w, h) {
  const pad = 48, cx0 = x + 92, cy0 = y + 176, cw = 612, ch = 196;
  const yv = v => cy0 + ch * (1 - clamp(v / 200, 0, 1));
  txt('DIAGNOSIS / 诊断结论 · 演示数据', x + pad, y + 44, 13.5, 500, P.meta, 1, 'left', 'mono', 1.6);
  txt('丢包集中在 14:32–14:36', x + pad, y + 86, 34, 600, P.fg);
  const rec = smooth(seg(t, 9.5, 9.64));
  const chipW = 148, chipH = 40, chipX = x + w - pad - chipW, chipY = y + 66;
  fillRR(chipX, chipY, chipW, chipH, 20, mix(COL.warnSoft, COL.successSoft, rec));
  circle(chipX + 20, chipY + 20, 5, mix(P.warn, P.success, rec));
  txt('待修复', chipX + 36, chipY + 21, 18, 600, COL.warnInk, 1 - rec);
  txt('已恢复', chipX + 36, chipY + 21, 18, 600, COL.successInk, rec);
  hline(x + pad, y + 128, w - pad * 2, P.borderSoft);

  const bandTop = yv(48);
  fillRR(cx0, bandTop, cw, cy0 + ch - bandTop, 0, COL.blue10, 0.62);
  txt('正常区间', cx0 + cw - 10, bandTop - 12, 14, 500, P.meta, 1, 'right');
  [0, 100, 200].forEach(v => {
    const yy = yv(v);
    hline(cx0, yy, cw, v === 0 ? P.border : P.borderSoft, v === 0 ? 0.8 : 0.9);
    txt(String(v), cx0 - 14, yy, 14, 400, P.meta, 1, 'right', 'mono');
  });
  txt('ms', cx0 - 14, cy0 - 14, 13.5, 500, P.meta, 1, 'right', 'mono');

  const fixP = easeInOutCubic(seg(t, 9.0, 9.32));
  const drawP = easeOutCubic(seg(t, 8.05, 8.42));
  const vAt = k => lerp(preMs(k), postMs(k), fixP);
  if (drawP > 0.002) {
    const N = 72, steps = Math.max(1, Math.ceil(N * drawP));
    ctx.save();
    ctx.strokeStyle = css(P.accent);
    ctx.lineWidth = 3.6;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.beginPath();
    for (let i = 0; i <= steps; i++) {
      const k = drawP * i / steps;
      const px = cx0 + k * cw, py = yv(vAt(k));
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.stroke();
    ctx.restore();
  }
  const kp = PEAK_K.k, vp = vAt(kp), px = cx0 + kp * cw, py = yv(vp);
  if (drawP > kp - 0.02) {
    ctx.save();
    ctx.setLineDash([4, 6]);
    ctx.strokeStyle = css(P.fg2, 0.28);
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(px, py + 10);
    ctx.lineTo(px, cy0 + ch);
    ctx.stroke();
    ctx.setLineDash([]);
    const dc = mix(P.danger, P.success, fixP);
    circle(px, py, 8.5, dc);
    ring(px, py, 8.5, P.bg, 3, 1);
    const ly = lerp(py + 28, py - 26, fixP);
    txt(Math.round(vp) + ' ms', px - 16, ly, 23, 600, mix(COL.dangerInk, COL.successInk, fixP), 1, 'right');
    ctx.restore();
  }
  const hov = win(t, 8.46, 8.72, 0.06, 0.10);
  if (hov > 0.002 && fixP < 0.05) {
    const tw = 292, th = 82;
    const tx = clamp(px + 24, x + 36, x + w - 24 - tw);
    const ty = py + 28;
    fillRR(tx, ty, tw, th, 0, P.fg, hov);
    txt('14:32–14:36 丢包集中', tx + 20, ty + 28, 20, 600, P.bg, hov);
    txt('演示数据 · 峰值 ' + PEAK_K.v + ' ms', tx + 20, ty + 56, 15, 400, P.bg, hov * 0.7, 'left', 'mono', 0.2);
  }

  const cur = Math.round(vp);
  txt('链路时延', x + pad, y + 426, 18, 400, P.muted);
  const numStr = String(cur);
  txt(numStr, x + pad, y + 476, 48, 300, mix(P.fg, COL.successInk, fixP));
  txt('ms', x + pad + textW(numStr, 48, 300) + 8, y + 484, 21, 500, P.fg2);

  const bx = x + w - pad - 236, by = y + 448, bw = 236, bh = 60;
  const bp = pulse(t, 8.96, 0.16, 1);
  fillRR(bx, by, bw, bh, 0, mix(P.accent, P.accentActive, bp));
  const readyA = 1 - smooth(seg(t, 8.96, 9.06));
  const applyA = smooth(seg(t, 8.96, 9.06)) * (1 - smooth(seg(t, 9.46, 9.56)));
  const doneA = smooth(seg(t, 9.46, 9.56));
  if (readyA > 0.002) buttonContent('应用修复建议', bx, by, bw, bh, true, 20, readyA, P.accentOn);
  if (applyA > 0.002) {
    const label = '正在应用修复', tw = textW(label, 20, 600), total = 20 + 12 + tw;
    const sx = bx + (bw - total) / 2;
    drawSpinner(sx + 10, by + bh / 2, 9.5, P.accentOn, 3.2, t * 10, applyA);
    txt(label, sx + 32, by + bh / 2 + 1, 20, 600, P.accentOn, applyA);
  }
  if (doneA > 0.002) {
    const label = '修复已应用', tw = textW(label, 20, 600), total = 20 + 12 + tw;
    const sx = bx + (bw - total) / 2;
    drawCheck(sx + 10, by + bh / 2, 20, P.accentOn, 3.4, 1, doneA);
    txt(label, sx + 32, by + bh / 2 + 1, 20, 600, P.accentOn, doneA);
  }
}

function drawCommand(t, x, y, w, h) {
  const pad = 40;
  fillRR(x + pad, y + 34, 10, 10, 0, P.accent);
  txt('智能指令', x + pad + 22, y + 40, 26, 600, P.fg);
  const kw = 54, kh = 30, kx = x + w - pad - kw, ky = y + 25;
  strokeRR(kx + 0.75, ky + 0.75, kw - 1.5, kh - 1.5, 0, P.border, 1, 1.5);
  txt('⌘K', kx + kw / 2, ky + kh / 2 + 1, 16, 500, P.fg2, 1, 'center', 'mono', 0.5);
  hline(x + pad, y + 76, w - pad * 2, P.borderSoft);
  const focus = win(t, 10.42, 11.50, 0.06, 0.08);
  const val = typedCmd(t), empty = !val;
  drawSearch(x + 54, y + 116, 25, P.fg2, 2.4);
  txt(empty ? '输入指令，例如：生成巡检报告' : val, x + 88, y + 117, 27, 500, empty ? P.muted : P.fg);
  if (focus > 0.02) {
    const cw0 = textW(val, 27, 500);
    const blink = t >= 10.50 && t < 11.44 ? 1 : (Math.floor(t * 4) % 2 === 0 ? 1 : 0);
    if (blink) fillRR(x + 88 + cw0 + 4, y + 100, 2, 32, 1, P.accent, 0.9 * focus);
  }
  const rk = 34, rkx = x + w - pad - rk, rky = y + 99;
  strokeRR(rkx + 0.75, rky + 0.75, rk - 1.5, rk - 1.5, 0, P.border, 1, 1.5);
  txt('↵', rkx + rk / 2, rky + rk / 2 + 1, 17, 500, P.fg2, 1, 'center', 'mono');
  hline(x + pad, y + 153, w - pad * 2, P.borderSoft);
  if (focus > 0.01) fillRR(x + pad, y + 152, w - pad * 2, 2, 0, P.accent, focus);

  const all = [
    ['生成巡检报告', '汇总本次巡检并生成摘要', 'REPORT', 'doc'],
    ['重新扫描全部站点', '再次执行全量巡检', 'RESCAN', 'refresh'],
    ['导出巡检日志', '导出本次演示日志', 'LOG', 'list']
  ];
  const filtered = [
    ['生成巡检报告', '汇总本次巡检并生成摘要', '↵', 'doc'],
    ['仅导出异常项', '只保留异常相关记录', 'LOG', 'list']
  ];
  const rowX = x + 24, rowW = w - 48, rowH = 72, rowGap = 12, rowY0 = y + 170;
  const swapA = 1 - smooth(seg(t, 10.48, 10.58));
  const swapB = smooth(seg(t, 10.58, 10.70));
  function drawRow(row, idx, alpha, filteredMode) {
    if (alpha <= 0.002) return;
    const ry = rowY0 + idx * (rowH + rowGap);
    let hov = 0, sel = 0;
    if (filteredMode && idx === 0) {
      hov = smooth(seg(t, 10.96, 11.08));
      sel = clamp(spring(t - 11.44, 26, 0.86));
    }
    const otherFade = filteredMode && idx > 0 ? 1 - smooth(seg(t, 11.46, 11.58)) : 1;
    const a = alpha * otherFade;
    if (a <= 0.002) return;
    ctx.save();
    ctx.globalAlpha *= a;
    if (filteredMode && idx === 0) fillRR(rowX, ry, rowW, rowH, 0, mix(COL.blue10, P.accent, sel), Math.max(hov, sel));
    const titleCol = mix(mix(P.fg, P.accent, hov), P.accentOn, sel);
    const subCol = mix(mix(P.muted, P.accent, hov * 0.65), P.accentOn, sel * 0.92);
    const keyCol = mix(mix(P.meta, P.accent, hov), P.accentOn, sel);
    const icoCol = mix(mix(P.meta, P.accent, hov), P.accentOn, sel);
    drawRowIcon(row[3], rowX + 38, ry + rowH / 2, 24, icoCol, 2.1, 1);
    txt(row[0], rowX + 68, ry + 27, 25, 500, titleCol);
    txt(row[1], rowX + 68, ry + 53, 16.5, 400, subCol);
    txt(row[2], rowX + rowW - 24, ry + 36, 16, 500, keyCol, 1, 'right', 'mono', 0.8);
    ctx.restore();
  }
  if (swapA > 0.002) all.forEach((r, i) => drawRow(r, i, swapA, false));
  if (swapB > 0.002) filtered.forEach((r, i) => drawRow(r, i, swapB, true));
  txt('↑↓ 选择  ·  ↵ 执行  ·  ESC 关闭', x + pad, y + h - 30, 15, 400, P.muted, 1, 'left', 'sans', 0.4);
  txt(typedCmd(t).length > 0 ? '2 条结果' : '3 条指令', x + w - pad, y + h - 30, 14, 500, P.meta, 1, 'right', 'mono', 0.4);
}

function drawReport(t, x, y, w, h) {
  const pad = 48;
  txt('REPORT / 巡检报告 · 演示数据', x + pad, y + 48, 13.5, 500, P.meta, 1, 'left', 'mono', 1.6);
  txt('巡检报告已生成', x + pad, y + 98, 40, 600, P.fg);
  const doneP = smooth(seg(t, 11.9, 12.1));
  const labelW = textW('已完成', 20, 600);
  const ccx = x + w - pad - labelW - 38, ccy = y + 94;
  const pu = clamp((t - 12.0) / 0.45);
  if (t >= 12.0 && pu < 1) ring(ccx, ccy, 17 + 18 * pu, P.success, 2.5, 0.35 * (1 - pu));
  const cpop = clamp(spring(t - 11.95, 22, 0.86), 0, 1.12);
  circle(ccx, ccy, 16 * Math.max(0.55, cpop), P.success);
  drawCheck(ccx, ccy, 15, P.accentOn, 3, clamp((t - 11.96) / 0.12), doneP);
  txt('已完成', x + w - pad, y + 96, 20, 600, COL.successInk, doneP, 'right');
  hline(x + pad, y + 140, w - pad * 2, P.borderSoft);

  const metrics = [['3', '个', '站点已巡检'], ['1', '项', '异常已恢复'], ['100', '%', '巡检完成度']];
  const colW = (w - pad * 2) / 3;
  metrics.forEach((m, i) => {
    const p = easeOutCubic(seg(t, 11.72 + i * 0.055, 11.92 + i * 0.055));
    if (p <= 0.002) return;
    const colX = x + pad + i * colW;
    ctx.save();
    ctx.globalAlpha *= p;
    ctx.translate(0, (1 - p) * 12);
    if (i > 0) fillRR(colX - 18, y + 172, 1, 130, 0, P.borderSoft);
    txt(m[0], colX + 2, y + 252, 64, 300, P.fg);
    txt(m[1], colX + 2 + textW(m[0], 64, 300) + 8, y + 262, 22, 500, P.fg2);
    txt(m[2], colX + 2, y + 294, 18, 400, P.fg2);
    ctx.restore();
  });

  const sp = easeOutCubic(seg(t, 11.82, 11.98));
  if (sp > 0.002) {
    ctx.save();
    ctx.globalAlpha *= sp;
    ctx.translate(0, (1 - sp) * 8);
    fillRR(x + pad, y + 326, w - pad * 2, 64, 0, P.surface);
    circle(x + pad + 24, y + 358, 5, P.danger);
    txt('核心交换机 · 丢包率升高', x + pad + 42, y + 359, 20, 500, P.fg2, 1, 'left', 'sans', 0.2);
    const doneTxt = '已恢复', dw = textW(doneTxt, 20, 600);
    txt(doneTxt, x + w - pad - 24, y + 359, 20, 600, COL.successInk, 1, 'right');
    circle(x + w - pad - 24 - dw - 18, y + 358, 5, P.success);
    ctx.restore();
  }

  txt('点击返回登录，开始下一轮', x + pad, y + h - 52, 17, 400, P.muted);
  const bbw = 204, bbh = 56, bbx = x + w - pad - bbw, bby = y + h - 80;
  button('返回登录', bbx, bby, bbw, bbh, pulse(t, 12.44, 0.16, 1), true, 20, 1, win(t, 12.24, 12.46, 0.08, 0.05));
}

function drawToast(x, y, w, h) {
  const text = '已生成巡检报告';
  const tw = textW(text, 28, 600), total = 36 + 16 + tw;
  const sx = x + (w - total) / 2, cy = y + h / 2;
  ring(sx + 18, cy, 18, P.accentOn, 3, 1);
  drawCheck(sx + 18, cy, 20, P.accentOn, 3.6, 1, 1);
  txt(text, sx + 52, cy + 1, 28, 600, P.accentOn);
}
function drawSmallCheck(t, x, y, w, h) {
  drawCheck(x + w / 2 + 1, y + h / 2 - 1, 40, P.accentOn, 8, easeOutCubic(seg(t, 13.04, 13.17)));
}

const SHAPE_KEYS = [
  [0.00, 168, 168, 36, P.accent],
  [0.50, 560, 104, 2, P.bg],
  [1.00, 520, 96, 2, P.bg],
  [1.50, 360, 96, 0, P.accent],
  [2.00, 128, 128, 64, P.accent],
  [2.50, 96, 96, 48, P.accent],
  [3.00, 520, 64, 4, P.fg],
  [3.50, 144, 144, 28, P.accent],
  [4.00, 760, 560, 0, P.bg],
  [4.50, 760, 600, 0, P.bg],
  [5.00, 760, 480, 0, P.bg],
  [6.00, 760, 600, 0, P.bg],
  [7.00, 760, 600, 0, P.bg],
  [7.50, 744, 576, 0, P.bg],
  [7.62, 760, 600, 0, P.bg],
  [8.00, 760, 600, 0, P.bg],
  [9.50, 760, 600, 0, P.bg],
  [10.00, 680, 520, 0, P.bg],
  [11.50, 664, 500, 0, P.bg],
  [11.62, 680, 520, 0, P.bg],
  [12.00, 680, 520, 0, P.bg],
  [12.50, 560, 96, 48, P.accent],
  [13.00, 112, 112, 24, P.accent],
  [13.50, 168, 168, 36, P.accent]
];
const GW = SHAPE_KEYS.map(k => [k[0], k[1]]);
const GH = SHAPE_KEYS.map(k => [k[0], k[2]]);
const GR = SHAPE_KEYS.map(k => [k[0], k[3]]);
const GF = SHAPE_KEYS.map(k => [k[0], k[4][0], k[4][1], k[4][2]]);
function trackColor(t, keys, w, z) {
  let c = [keys[0][1], keys[0][2], keys[0][3]];
  for (let i = 1; i < keys.length; i++) {
    const p = spring(t - keys[i][0], w, z);
    c = [c[0] + (keys[i][1] - keys[i - 1][1]) * p, c[1] + (keys[i][2] - keys[i - 1][2]) * p, c[2] + (keys[i][3] - keys[i - 1][3]) * p];
  }
  return c.map(v => clamp(v, 0, 255));
}

function drawShapeContent(t, x, y, w, h) {
  drawLogo(t, x, y, w, h);
  withView(t, 0.50, 1.02, () => drawAccountBar(t, x, y, w, h));
  withView(t, 1.00, 1.50, () => drawPasswordBar(t, x, y, w, h));
  withView(t, 1.50, 2.00, () => drawLoginContent(x, y, w, h));
  withView(t, 2.00, 3.00, () => drawLoader(t, x, y, w, h));
  withView(t, 3.00, 3.50, () => drawProgressContent(t, x, y, w, h));
  withView(t, 3.50, 4.00, () => drawCheckTile(t, x, y, w, h));
  withView(t, 4.00, 5.00, () => drawDashboard(t, x, y, w, h), 0.12, 0.10);
  withView(t, 5.00, 6.00, () => drawScan(t, x, y, w, h));
  withView(t, 6.00, 8.00, () => drawTopology(t, x, y, w, h));
  withView(t, 8.00, 10.00, () => drawDiagnosis(t, x, y, w, h));
  withView(t, 10.00, 11.62, () => drawCommand(t, x, y, w, h), 0.10, 0.10);
  withView(t, 11.66, 12.50, () => drawReport(t, x, y, w, h), 0.10, 0.10);
  withView(t, 12.50, 13.00, () => drawToast(x, y, w, h), 0.10, 0.10);
  withView(t, 13.00, 13.50, () => drawSmallCheck(t, x, y, w, h), 0.08, 0.08);
}

function drawShape(t) {
  let w = track(t, GW, 20, 0.84), h = track(t, GH, 20, 0.84), r = track(t, GR, 22, 0.88);
  let fill = trackColor(t, GF, 18, 0.92);
  const press = pulse(t, 1.86, 0.18, 0.026) + pulse(t, 4.93, 0.16, 0.022) + pulse(t, 7.0, 0.14, 0.02) + pulse(t, 7.48, 0.16, 0.024) + pulse(t, 8.96, 0.16, 0.022) + pulse(t, 11.44, 0.16, 0.024) + pulse(t, 12.44, 0.16, 0.022);
  w *= 1 - press;
  h *= 1 - press * 1.1;
  w = Math.max(40, w);
  h = Math.max(40, h);
  r = Math.max(0, r);
  const lift = -7 * win(t, 9.5, 10.0, 0.14, 0.14);
  const blend = smooth(seg(t, 13.86, 14.0));
  w = lerp(w, 168, blend);
  h = lerp(h, 168, blend);
  r = lerp(r, 36, blend);
  fill = mix(fill, P.accent, blend);
  const x = CX - w / 2, y = CY + press * 110 + lift - h / 2;

  ctx.save();
  ctx.shadowColor = 'rgba(22,22,22,0.10)';
  ctx.shadowBlur = 30;
  ctx.shadowOffsetY = 10;
  rr(x, y, w, h, r);
  ctx.fillStyle = css(fill);
  ctx.fill();
  ctx.restore();

  const whiteness = clamp((Math.min(fill[0], fill[1], fill[2]) - 220) / 35);
  if (whiteness > 0.02) strokeRR(x + 0.75, y + 0.75, w - 1.5, h - 1.5, Math.max(0, r - 0.75), P.fg2, 0.26 * whiteness, 1.5);

  ctx.save();
  rr(x, y, w, h, r);
  ctx.clip();
  drawShapeContent(t, x, y, w, h);
  ctx.restore();
}

const CUR = [
  [0.00, 1128, 946],
  [0.34, 470, 488],
  [0.48, 470, 488],
  [0.84, 470, 630],
  [0.98, 470, 630],
  [1.38, 520, 788],
  [1.94, 520, 788],
  [2.36, 860, 812],
  [2.86, 880, 830],
  [3.42, 1000, 790],
  [4.02, 1230, 740],
  [4.80, 1574, 332],
  [5.02, 1574, 332],
  [5.30, 1190, 770],
  [5.84, 1210, 790],
  [6.24, 1300, 700],
  [6.82, 1574, 542],
  [7.04, 1574, 542],
  [7.34, 1558, 742],
  [7.54, 1558, 742],
  [7.90, 1480, 760],
  [8.30, 1387, 436],
  [8.64, 1387, 436],
  [8.88, 1546, 722],
  [9.02, 1546, 722],
  [9.40, 1480, 720],
  [9.86, 1230, 560],
  [10.34, 1200, 398],
  [10.50, 1200, 398],
  [10.86, 1230, 500],
  [11.32, 1250, 481],
  [11.50, 1250, 481],
  [11.84, 1480, 640],
  [12.30, 1522, 748],
  [12.50, 1522, 748],
  [12.86, 1430, 800],
  [13.18, 1300, 890],
  [13.54, 1128, 946],
  [14.00, 1128, 946]
];
const CLICKS = [0.42, 0.94, 1.86, 4.93, 7.00, 7.48, 8.96, 10.42, 11.44, 12.44];
function cursorAt(t) {
  let i = 0;
  while (i < CUR.length - 2 && CUR[i + 1][0] <= t) i++;
  const a = CUR[i], b = CUR[i + 1];
  const p = easeInOutCubic(clamp((t - a[0]) / (b[0] - a[0])));
  const down = CLICKS.some(c => t >= c - 0.02 && t <= c + 0.085);
  return { x: lerp(a[1], b[1], p), y: lerp(a[2], b[2], p), down };
}
function drawCursor(t) {
  const c = cursorAt(t);
  ctx.save();
  ctx.translate(c.x, c.y);
  const s = (c.down ? 0.86 : 1) * 1.14;
  ctx.scale(s, s);
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(0, 31);
  ctx.lineTo(7.6, 24);
  ctx.lineTo(12.8, 35.5);
  ctx.lineTo(18, 33.4);
  ctx.lineTo(12.9, 22.2);
  ctx.lineTo(22, 22.2);
  ctx.closePath();
  ctx.shadowColor = 'rgba(0,0,0,0.22)';
  ctx.shadowBlur = 10;
  ctx.shadowOffsetY = 4;
  ctx.fillStyle = '#0b0b0b';
  ctx.fill();
  ctx.shadowColor = 'transparent';
  ctx.lineWidth = 2.2;
  ctx.strokeStyle = '#ffffff';
  ctx.lineJoin = 'round';
  ctx.stroke();
  ctx.restore();
}
/* ---- Interactive preview runtime (right panel) ---- */
const reduceMotion = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
const SRC_X = 744, SRC_W = W - SRC_X;
const state = { t: 0, playing: false, raf: 0, last: null };

function fitCanvas() {
  const rect = canvas.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cw = Math.max(1, Math.round(rect.width * dpr));
  const ch = Math.max(1, Math.round(rect.height * dpr));
  if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; return true; }
  return false;
}
function render(t) {
  t = clamp(t, 0, DURATION);
  const cw = canvas.width, ch = canvas.height;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = css(P.surface);
  ctx.fillRect(0, 0, cw, ch);
  const scale = Math.max(cw / SRC_W, ch / H);
  const ox = (cw - SRC_W * scale) / 2 - SRC_X * scale;
  const oy = (ch - H * scale) / 2;
  ctx.setTransform(scale, 0, 0, scale, ox, oy);
  ctx.drawImage(BG, 0, 0);
  drawShape(t);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
}
function visible() {
  return !!(canvas.offsetParent && canvas.clientWidth > 0 && canvas.clientHeight > 0) && !document.hidden;
}
function redraw() {
  if (!visible()) return;
  fitCanvas();
  render(state.t);
}
function frame(now) {
  state.raf = 0;
  if (!state.playing) return;
  state.raf = requestAnimationFrame(frame);
  if (!visible()) { state.last = now; return; }
  fitCanvas();
  if (state.last == null) state.last = now;
  const dt = Math.min(0.05, Math.max(0, (now - state.last) / 1000));
  state.last = now;
  state.t = (state.t + dt) % DURATION;
  render(state.t);
}
function start() {
  if (reduceMotion || state.raf) return;
  state.playing = true;
  state.last = null;
  state.raf = requestAnimationFrame(frame);
}
function stop() {
  state.playing = false;
  if (state.raf) cancelAnimationFrame(state.raf);
  state.raf = 0;
  state.last = null;
}


  /* ---- Vue 接线（替代原稿页面级监听与自动启动） ---- */
  const onResize = () => redraw();
  const onVisibility = () => { state.last = null; };
  window.addEventListener('resize', onResize);
  document.addEventListener('visibilitychange', onVisibility);
  let ro = null;
  if (window.ResizeObserver) {
    ro = new ResizeObserver(() => redraw());
    ro.observe(canvas);
  }
  Promise.all([
    '400 64px "IBM Plex Sans"', '400 24px "IBM Plex Sans"', '500 24px "IBM Plex Sans"',
    '600 24px "IBM Plex Sans"', '400 16px "IBM Plex Mono"'
  ].map((f) => document.fonts.load(f))).then(redraw, redraw);
  redraw();
  start();

  return {
    start,
    stop,
    redraw,
    seek(t) { stop(); state.t = clamp(Number(t) || 0, 0, DURATION); redraw(); return state.t; },
    duration: DURATION,
    time() { return state.t; },
    destroy() {
      stop();
      if (ro) ro.disconnect();
      window.removeEventListener('resize', onResize);
      document.removeEventListener('visibilitychange', onVisibility);
    }
  };
}
