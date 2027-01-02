'use strict';
/* app-sleevefx.js：卡背页「特效亮度」：一代动态卡背的滑条 + 会动的预览（2026-12-22）。
   预览用 WebGL 按游戏卡背着色器的算法自己画：主图 → 扭曲 → 背层 1、2 → 中层 → 前层 1、2，每层乘遮罩的一个通道。
   参数由后台 sleeve1.fx_view 给，和写进游戏的是同一份；亮度怎么乘见 sfxShade（和 sleeve1.shade 一样）。 */
const SFX = { id: null, gl: null, prog: null, tex: {}, data: null, seq: 0, raf: 0, last: 0, timer: 0 };
const SFX_SLOTS = ['Back1', 'Back2', 'Middle1', 'Front1', 'Front2', 'Distortion1'];      // 画的顺序；扭曲放最后一格

const SFX_VS = `#version 300 es
in vec2 p; out vec2 uv;
void main() { uv = p * .5 + .5; gl_Position = vec4(p, 0., 1.); }`;
// 每层一组参数；贴图坐标：1 固定 2 滚动 3 绕中心旋转 4 极坐标（往里收、往外散）。透明混合 3、叠加 1、其余是减
const SFX_FS = `#version 300 es
precision highp float;
in vec2 uv; out vec4 o;
uniform float t;
uniform sampler2D mainT, maskT, t0, t1, t2, t3, t4, t5;
uniform vec4 st[6], col[6], scroll[6], turn[6], flash[6];
uniform ivec4 kind[6];                 // 开没开、怎么动、怎么混、跟不跟着扭曲
uniform vec2 power;
vec2 rot(vec2 v, float a) { float c = cos(a), s = sin(a); return vec2(dot(v, vec2(c, s)), dot(v, vec2(-s, c))); }
vec2 at(int i) {
  vec2 s = st[i].xy, v = uv * s + st[i].zw;
  if (kind[i].y == 2) return rot(v / s, -radians(scroll[i].z)) * s + fract(-t * scroll[i].xy);
  if (kind[i].y == 3) return rot(v - s * .5, -t * turn[i].x) + s * .5;
  if (kind[i].y == 4) {
    vec2 d = s * .5 - v; float r = length(d);
    return vec2(r, atan(d.x, d.y) - r * turn[i].z + 3.14159265) / 6.2831853 + fract(-t * scroll[i].yx);
  }
  return rot(v, turn[i].y);
}
float blinkOf(int i) {
  vec4 f = flash[i];
  if (f.x < .5 || f.w == 0.) return 1.;
  float d = f.z - f.y, g = sign(d), b = 1. - ceil(d), v = (.5 + .5 * sin(f.w * t)) * g + b;
  return clamp((1. - (1. - v) / (1. - ((1. - f.z) * g + b))) / ((1. - f.y) * g + b), 0., 1.);
}
void add(inout vec3 c, int i, sampler2D s, float m, vec2 off) {
  if (kind[i].x == 0) return;
  vec4 x = texture(s, at(i) + (kind[i].w == 1 ? off : vec2(0.)));
  vec3 e = x.rgb * col[i].rgb * 2.; float f = blinkOf(i);
  if (kind[i].z == 3) c = mix(c, e, m * col[i].a * x.a * f);
  else if (kind[i].z == 1) c += e * m * f;
  else c -= e * m * f;
}
void main() {
  vec4 m = texture(maskT, uv);
  vec2 off = kind[5].x == 0 ? vec2(0.) : (texture(t5, at(5)).xy - .5) * power * blinkOf(5) * m.b;
  vec4 b = texture(mainT, uv + off); vec3 c = b.rgb;
  add(c, 0, t0, m.g, off); add(c, 1, t1, m.g, off); add(c, 2, t2, m.a, off);
  add(c, 3, t3, m.r, off); add(c, 4, t4, m.r, off);
  float a = b.a > .6 ? 1. : b.a;
  o = vec4(clamp(c, 0., 1.) * a, a);
}`;

/* 和 sleeve1.shade 同一个算法：叠加、减淡直接乘；透明混合的层调暗是变透明（乘颜色会变黑块）；眨眼不跟着调 */
function sfxShade(l, level) {
  const [r, g, b, a] = l.color;
  if (l.blink) return [r, g, b, a];
  let k = level / 100, al = a;
  if (l.render === 3) { al = a * Math.min(k, 1); k = Math.max(k, 1); }
  return [r * k, g * k, b * k, al];
}

function sfxInit() {
  if (SFX.gl) return SFX.gl;
  const gl = $('#sfxView').getContext('webgl2', { premultipliedAlpha: true, antialias: false });
  if (!gl) return null;
  const pr = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, SFX_VS], [gl.FRAGMENT_SHADER, SFX_FS]]) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(pr, s);
  }
  gl.linkProgram(pr);
  if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) return null;
  gl.useProgram(pr);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);      // 一个大三角形盖满
  const p = gl.getAttribLocation(pr, 'p');
  gl.enableVertexAttribArray(p); gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0);
  ['t0', 't1', 't2', 't3', 't4', 't5', 'mainT', 'maskT'].forEach((n, i) => gl.uniform1i(gl.getUniformLocation(pr, n), i));
  SFX.gl = gl; SFX.prog = pr;
  return gl;
}
async function sfxTexture(id, name, ver, wrap) {
  const gl = SFX.gl, key = `${ver}|${name === 'main' || name === 'mask' ? id : ''}|${name}`;
  if (SFX.tex[key]) return SFX.tex[key];
  const r = await fetch(`/api/sleeve_fx?id=${encodeURIComponent(id)}&tex=${encodeURIComponent(name)}&v=${encodeURIComponent(ver)}`);
  if (!r.ok) throw new Error('预览贴图读不到');
  const buf = await r.arrayBuffer(), [w, h] = new Uint32Array(buf, 0, 2), tex = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0 + 8);                  // 用不到的一格，免得动到正在画的
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(buf, 8));
  const mode = [gl.REPEAT, gl.CLAMP_TO_EDGE, gl.MIRRORED_REPEAT];
  for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
    [gl.TEXTURE_WRAP_S, mode[wrap[0]] || gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, mode[wrap[1]] || gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
  SFX.tex[key] = tex;
  return tex;
}
async function sfxLoad(id) {
  const seq = ++SFX.seq, note = $('#sfxNote');
  SFX.data = null;
  note.textContent = '正在读取预览…';
  try {
    if (!sfxInit()) { note.textContent = '这台电脑的显卡驱动画不了动态预览，亮度照样可以调。'; $('#sfxView').hidden = true; return; }
    const d = await api(`/api/sleeve_fx?id=${encodeURIComponent(id)}`);
    const names = [['main', [1, 1]], ['mask', [1, 1]]].concat(d.layers.map((l) => [l.tex, l.wrap]));
    const tex = await Promise.all(names.map(([n, w]) => sfxTexture(id, n, d.ver, w)));
    if (seq !== SFX.seq) return;                       // 读的时候又点了别的卡背
    SFX.data = { layers: Object.fromEntries(d.layers.map((l, i) => [l.slot, { ...l, tx: tex[i + 2] }])), main: tex[0], mask: tex[1] };
    note.textContent = '100% 是一代原来的亮度，0% 不显示特效。眨眼不受影响。预览按游戏的画法模拟，以游戏里为准。';
    sfxBind(); sfxRun();
  } catch (e) { if (seq === SFX.seq) note.textContent = `预览读不出来：${e.message || e}`; }
}
function sfxBind() {                    // 换了卡背：贴图和参数只设一次，之后每帧只改时间和颜色
  const { gl, prog, data } = SFX, u = (n) => gl.getUniformLocation(prog, n), put = (i, t) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, t); };
  SFX_SLOTS.forEach((s, i) => {
    const l = data.layers[s];
    gl.uniform4i(u(`kind[${i}]`), l ? 1 : 0, l ? l.move : 1, l ? l.render : 1, l && l.dist ? 1 : 0);
    put(i, l ? l.tx : data.main);
    if (!l) return;
    gl.uniform4f(u(`st[${i}]`), l.st[0] || 1e-4, l.st[1] || 1e-4, l.st[2], l.st[3]);
    gl.uniform4f(u(`scroll[${i}]`), ...l.scroll, 0);
    gl.uniform4f(u(`turn[${i}]`), ...l.turn, 0);
    gl.uniform4f(u(`flash[${i}]`), ...l.flash);
  });
  put(6, data.main); put(7, data.mask);
  const d = data.layers.Distortion1;
  gl.uniform2f(u('power'), ...(d ? d.power : [0, 0]));
}
function sfxDraw(sec) {
  const { gl, prog, data } = SFX, level = Number($('#sfxRange').value);
  gl.viewport(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight);
  gl.uniform1f(gl.getUniformLocation(prog, 't'), sec);
  SFX_SLOTS.forEach((s, i) => { const l = data.layers[s]; if (l) gl.uniform4f(gl.getUniformLocation(prog, `col[${i}]`), ...sfxShade(l, level)); });
  gl.drawArrays(gl.TRIANGLES, 0, 3);
}
function sfxRun() {                     // 一秒画 30 次；页面藏起来就停，回到这一页再接着
  cancelAnimationFrame(SFX.raf);
  const step = (ms) => {
    if (!SFX.data || !$('#sfxView').offsetParent) return;
    if (ms - SFX.last > 30) { SFX.last = ms; sfxDraw(ms / 1000); }
    SFX.raf = requestAnimationFrame(step);
  };
  SFX.raf = requestAnimationFrame(step);
}

const sfxLevelOf = (id) => { const v = ((S.state && S.state.sleeveFx) || {})[id]; return v === undefined ? 100 : v; };
const sfxCan = (id) => { const x = (S.sleeves || []).find((v) => v.id === id); return !!(x && x.classic && x.anim); };
function sfxText() { $('#sfxValue').textContent = `${$('#sfxRange').value}%`; $('#sfxReset').disabled = $('#sfxRange').value === '100'; }
/* 看哪一张：刚点的一代动态卡背；没点过就是方案里的第一张；都没有就不显示这一栏 */
function renderSleeveFx() {
  const id = sfxCan(S.sfxId) ? S.sfxId : (S.sleeveSel.find((p) => sfxCan(p.source)) || {}).source;
  if (SFX.timer && SFX.id !== id) SFX.flush();        // 刚调完就换了一张：先把上一张的存掉
  $('#sleeveFx').hidden = !id;
  if (!id) { SFX.id = null; SFX.data = null; return; }
  $('#sfxName').textContent = sleeveName(id);
  if (SFX.id !== id || !SFX.timer) { $('#sfxRange').value = sfxLevelOf(id); sfxText(); }
  if (SFX.id !== id) { SFX.id = id; sfxLoad(id); } else if (SFX.data) sfxRun();
}
async function sfxSave(id = SFX.id, level = Number($('#sfxRange').value)) {
  clearTimeout(SFX.timer); SFX.timer = 0;
  try { onState(await api('/api/sleeve_fx', { id, level })); renderSleeves(); } catch (e) { fail(e); }
}
/* 停手半秒再存：存的是拖动时那一张，不是存的时候正看着的那一张 */
function sfxLater() {
  const id = SFX.id, level = Number($('#sfxRange').value);
  clearTimeout(SFX.timer);
  SFX.flush = () => sfxSave(id, level);
  SFX.timer = setTimeout(SFX.flush, 500);
}
function bindSleeveFx() {
  $('#sfxRange').addEventListener('input', () => { sfxText(); sfxLater(); });
  $('#sfxRange').addEventListener('change', () => sfxSave());
  $('#sfxReset').addEventListener('click', () => { $('#sfxRange').value = 100; sfxText(); sfxSave(); });
  $('#sfxView').addEventListener('webglcontextlost', (e) => { e.preventDefault(); SFX.data = null; });
  $('#sfxView').addEventListener('webglcontextrestored', () => { SFX.gl = null; SFX.tex = {}; if (SFX.id) sfxLoad(SFX.id); });
}
