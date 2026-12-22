'use strict';
/* app-pages.js：卡面互换、战场背景、登录界面、自定义卡面、第三方 Mod。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 卡面互换 */
function faceKey(list) { return JSON.stringify((list || []).map((p) => [p.target, p.source, p.voice !== false, !!p.foil, !!p.name]).sort()); }
function faceHasFoil(id) { const c = faceCard(id); return !!(c && c.hp); }
function faceCard(id) { return (S.faceById || {})[id]; }
function faceName(id) { const c = faceCard(id); return c ? c.name : String(id); }
function faceOk(a, b) {            // b 的卡面能不能给 a 用：随从（有进化卡面）只能换成同样有进化卡面的
  const ca = faceCard(a), cb = faceCard(b);
  return !(ca && cb && ca.evo && !cb.evo);
}
function renderFaceBar(st) {
  const sel = st.cardFaces || [], done = st.cardFacesApplied || [];
  const sum = $('#faceSum');
  if (!sel.length && !done.length) sum.textContent = '把任意一张卡显示成另一张卡的卡面';
  else if (faceKey(sel) === faceKey(done)) sum.innerHTML = `<span class="on">${sel.length} 张已生效</span>`;
  else if (!sel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已选 ${sel.length} 张</span> · 点「一键替换」生效`;
  $('#btnFace').disabled = !st.game.ok || !!st.task;
  $('#dotFace').hidden = faceKey(sel) === faceKey(done);
}

async function openFaces() {
  S.faceSel = ((S.state && S.state.cardFaces) || []).map((p) => ({ target: p.target, source: p.source, voice: p.voice !== false, foil: !!p.foil, name: !!p.name }));
  S.facePick = { a: 0, b: 0, slot: 'a' };
  if (!S.faces) {
    try {
      const r = await api('/api/card_faces');
      S.faces = r.cards;
      S.faceById = {};
      r.cards.forEach((c) => { S.faceById[c.id] = c; });
      $('#faceClass').innerHTML = '<option value="">全部职业</option>'
        + Object.entries(r.classes || {}).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
    } catch (e) { fail(e); return; }
  }
  renderFaceGrid();
}

function renderFaceGrid() {
  const q = $('#faceSearch').value.trim(), cls = $('#faceClass').value, tok = $('#faceToken').checked;
  const list = (S.faces || []).filter((c) => (tok || !c.token) && (!cls || String(c.cls) === cls)
    && (!q || c.name.includes(q) || String(c.id).includes(q) || c.also.some((n) => n.includes(q))));
  $('#faceGrid').innerHTML = list.length ? list.map((c) => `<button type="button" class="home-tile face-tile" data-id="${c.id}" title="${esc(c.name + (c.also.length ? '\n同一张卡面：' + c.also.join('、') : ''))}">
      <img src="/img/cardtex/${c.tex}" alt="" loading="lazy" onerror="this.style.visibility='hidden'"><i class="face-mark" hidden></i>${c.hp ? '<i class="face-hp" title="有动态异画">异画</i>' : ''}<span>${esc(c.name)}</span></button>`).join('')
    : '<div class="plan-empty">没有找到这张卡</div>';
  renderFacePick();
}

function renderFacePick() {
  const pk = S.facePick, st = S.state || {};
  for (const k of ['a', 'b']) {
    const el = $(k === 'a' ? '#faceSlotA' : '#faceSlotB');
    el.classList.toggle('active', pk.slot === k);
    el.classList.toggle('filled', !!pk[k]);
    el.querySelector('b').textContent = pk[k] ? faceName(pk[k]) : '点下面的卡';
  }
  const both = $('#faceBoth').checked;
  const canFoil = !!pk.b && faceHasFoil(pk.b);
  $('#faceFoil').disabled = !canFoil;
  $('#faceFoilLbl').classList.toggle('is-off', !canFoil);
  const ok = pk.a && pk.b && pk.a !== pk.b && faceOk(pk.a, pk.b) && (!both || faceOk(pk.b, pk.a));
  $('#faceAdd').disabled = !ok;
  $('#faceAdd').title = pk.a && pk.b && !ok ? '随从有进化后的卡面，只能换成同样有进化卡面的卡' : '';
  const over = (id) => (st.cardArt || []).includes(id) || String(id) in (st.cardStyle || {});
  $('#facePairs').innerHTML = S.faceSel.map((p, i) => `<span class="home-pair"${over(p.target) ? ' title="这张卡也选了卡面异画或卡牌风格，以那边为准"' : ''}>${esc(faceName(p.target))} → ${esc(faceName(p.source))}${over(p.target) ? '（以异画/风格为准）' : ''}${faceHasFoil(p.source) ? `<button type="button" class="face-vo${p.foil ? '' : ' off'}" data-foil="${i}" title="${p.foil ? '显示成来源卡的动态异画（带动画和入场立绘），点一下改成普通卡面' : '只用普通卡面，点一下改成动态异画（带动画和入场立绘）'}">异画</button>` : ''}<button type="button" class="face-vo${p.voice ? '' : ' off'}" data-vo="${i}" title="${p.voice ? '语音也换成来源卡的，点一下改成保留原版语音' : '只换卡面、保留原版语音，点一下改成语音也换'}">语音</button><button type="button" class="face-vo${p.name ? '' : ' off'}" data-nm="${i}" title="${p.name ? `卡名也显示成「${esc(faceName(p.source))}」，点一下改成保留原名` : '保留原来的卡名，点一下改成名字也换成来源卡的'}（「卡牌改名」里手动改过的以那边为准）">名字</button><button type="button" data-del="${i}" title="移除">×</button></span>`).join('');
  const tg = new Set(S.faceSel.map((p) => p.target)), src = new Set(S.faceSel.map((p) => p.source));
  document.querySelectorAll('#faceGrid .face-tile').forEach((t) => {
    const id = Number(t.dataset.id);
    t.classList.toggle('is-a', pk.a === id);
    t.classList.toggle('is-b', pk.b === id);
    t.disabled = pk.slot === 'b' && !!pk.a && id !== pk.a && !faceOk(pk.a, id);
    const m = t.querySelector('.face-mark');
    m.hidden = !tg.has(id) && !src.has(id);
    m.classList.toggle('is-src', !tg.has(id));
    m.textContent = tg.has(id) ? '已换' : '来源';
  });
  $('#faceCount').textContent = `已选 ${S.faceSel.length} 张 / 共 ${(S.faces || []).length} 张`;
}

async function saveFaces() {
  try {
    onState(await api('/api/card_faces', { pairs: S.faceSel }));
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 战场背景 */
const ST_ASPECT = 740 / 416;
function stKey(map) {
  return JSON.stringify(Object.keys(map || {}).sort().map((k) => { const v = map[k] || {}; return [k, v.sha1, v.zoom, v.x, v.y, v.white, v.mode || '', v.size, v.px, v.py, v.feather, v.opacity]; }));
}
// ---------- 登录界面（2026-12-15，后台 titlescreen.py + parkpatch 的登录界面补丁） ----------
function ttCfg() { return (S.state && S.state.titleScreen) || {}; }
function titleDirty(st) {
  const t = (st && st.titleScreen) || {};
  return !!(st && st.game && st.game.ok && t.ok && t.customOk && t.pending);
}
function renderTitleDot(st) {
  $('#dotTitle').hidden = !titleDirty(st);
  // 手机版改不了标题画面（在游戏安装包里），左侧不显示这一页
  const tb = document.querySelector('#tabs .tab[data-tab="title"]');
  if (tb) tb.hidden = !!(st && st.game && st.game.phone);
}
function renderTitle() {
  const t = ttCfg();
  const game = S.state && S.state.game && S.state.game.ok;
  const on = t.mode === 'custom';
  const note = !game ? '先选好游戏目录' : !t.ok ? (t.why || '这个游戏改不了登录界面') : !t.customOk ? (t.customWhy || '只有电脑版能用') : '';
  $('#ttNote').hidden = !note; $('#ttNote').textContent = note;
  $('#ttCustom').hidden = !!note;
  if (note) return;
  const img = $('#ttImg');
  const src = t.hasImage ? `/title/custom.png?v=${t.imgVer}` : '';
  if (img.dataset.src !== src) { img.dataset.src = src; if (src) img.src = src; }
  img.hidden = !t.hasImage; $('#ttImgHint').hidden = !!t.hasImage;
  $('#ttPick').textContent = t.hasImage ? '换一张图片…' : '选择图片…';
  $('#ttReset').hidden = !on && !t.hasImage;
  $('#ttOpts').hidden = !on;
  if (document.activeElement !== $('#ttLogo')) $('#ttLogo').checked = t.logo !== false;
  if (document.activeElement !== $('#ttFx')) $('#ttFx').checked = !!t.fx;
  const sel = $('#ttSound');
  const opts = (t.sounds || []).map((id) => `<option value="${id}">${id}${id === t.defaultId ? '（默认）' : ''}</option>`).join('');
  if (sel.dataset.k !== opts) { sel.innerHTML = opts; sel.dataset.k = opts; }
  if (document.activeElement !== sel) sel.value = String(t.sound);
}
async function ttSave(body) {
  try { onState(await api('/api/title', body)); renderTitle(); } catch (err) { fail(err); renderTitle(); }
}
function bindTitle() {
  $('#ttSound').addEventListener('change', (e) => ttSave({ sound: Number(e.target.value) }));
  $('#ttLogo').addEventListener('change', (e) => ttSave({ logo: e.target.checked }));
  $('#ttFx').addEventListener('change', (e) => ttSave({ fx: e.target.checked }));
  $('#ttPick').addEventListener('click', () => $('#ttFile').click());
  $('#ttFile').addEventListener('change', async (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    if (!f) return;
    if (f.size > 30 * 1024 * 1024) { toast('warn', '图片太大了', '请换一张 30 MB 以内的图片。'); return; }
    const data = await new Promise((ok, bad) => {
      const r = new FileReader();
      r.onload = () => ok(r.result);
      r.onerror = () => bad(new Error('读取图片失败'));
      r.readAsDataURL(f);
    }).catch((err) => { fail(err); return null; });
    if (!data) return;
    try {
      onState(await api('/api/title/image', { data }));
      renderTitle();
      toast('ok', '已选好登录界面图片', '点「一键替换」写进游戏。');
    } catch (err) { fail(err); }
  });
  $('#ttReset').addEventListener('click', async () => {
    try {
      onState(await api('/api/title/image', { clear: true }));
      renderTitle();
      toast('ok', '登录界面改回原版', '点「一键替换」写进游戏。');
    } catch (err) { fail(err); }
  });
}
function renderStageBar(st) {
  const gk = (st.game && st.game.dir) || '';
  if (S.stGame !== gk) { S.stGame = gk; S.stageList = null; S.stSwapList = null; S.stSid = null; if (S.tab === 'stage' && st.game && st.game.ok) openStages(); }
  $('#dotStage').hidden = stKey(st.stages) === stKey(st.stagesApplied) && ssKey(st.stageSwaps) === ssKey(st.stageSwapsApplied);
  if (S.tab === 'stage' && S.stageList) { renderStageGrid(); renderStageEditor(); }
  renderTitleDot(st);
  if (S.tab === 'title') renderTitle();
}
function ssKey(map) {
  return JSON.stringify(Object.keys(map || {}).sort().map((k) => { const v = map[k] || {}; return [k, v.scene, v.bgm || '']; }));
}
async function openStages() {
  if (!S.stageList) {
    try { S.stageList = (await api('/api/stage_list')).stages || []; } catch (e) { fail(e); return; }
  }
  if (!S.stSwapList) {
    // 读不到（演示模式、旧主数据）就当没有可换的，只隐藏这一块，不影响导入图片
    try { S.stSwapList = await api('/api/stage_swap_list'); } catch (e) { S.stSwapList = { fields: [], scenes: [] }; }
  }
  if (!S.stSid && S.stageList.length) S.stSid = S.stageList[0].id;
  renderStageGrid();
  renderStageEditor();
}
function renderStageGrid() {
  const cur = (S.state && S.state.stages) || {};
  $('#stGrid').innerHTML = (S.stageList || []).map((s) => {
    const has = String(s.id) in cur;
    const sw = ((S.state && S.state.stageSwaps) || {})[String(s.id)];
    const badge = sw ? `<i class="cc-badge">换成 ${sw.scene}</i>` : has ? '<i class="cc-badge">已改</i>' : '';
    const nm = stSceneName(s.id);
    return `<button type="button" class="home-tile${has || sw ? ' is-cc' : ''}${S.stSid === s.id ? ' is-a' : ''}" data-st="${s.id}" ${s.downloaded ? '' : 'title="游戏里还没下载这个场地"'}>
      <img src="/img/stage/${s.id}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${badge}<span>${s.id} 号场地${nm ? `（${esc(nm)}）` : ''}${s.downloaded ? '' : '（未下载）'}</span></button>`;
  }).join('') || '<div class="plan-empty">没有找到场地（游戏还没下载对战资源？）</div>';
}
// 2026-12-13 显示方式：sky 铺满背景 / panel 中间一块（后台 stage.norm_recipe）。切回铺满要明确传 mode: 'sky'，
// 后台是把新参数合并进旧参数的，不传会留着旧的 panel
function stRecipe() {
  const r = { zoom: +$('#stZoom').value, x: +$('#stX').value, y: +$('#stY').value, white: +$('#stWhite').value, mode: 'sky' };
  if ($('#stMode').value === 'panel') {
    Object.assign(r, { mode: 'panel', size: +$('#stSize').value, px: +$('#stPx').value, py: +$('#stPy').value,
      feather: +$('#stFeather').value, opacity: +$('#stOpacity').value });
  }
  return r;
}
function stOutputs() {
  const r = stRecipe();
  $('#stZoomV').textContent = r.zoom.toFixed(2) + '×';
  $('#stXV').textContent = Math.round(r.x * 100) + '%';
  $('#stYV').textContent = Math.round(r.y * 100) + '%';
  $('#stWhiteV').textContent = String(r.white);
  $('#stSizeV').textContent = $('#stSize').value + '%';
  $('#stPxV').textContent = String($('#stPx').value);
  $('#stPyV').textContent = String($('#stPy').value);
  $('#stFeatherV').textContent = String($('#stFeather').value);
  $('#stOpacityV').textContent = $('#stOpacity').value + '%';
}
S.stImgs = {};
// 2026-12-11 取景框的换算和后台 stage.crop 一字不差：w = min(iw, ih·宽高比)/放大，h = w/宽高比，
// 左上角 ((iw-w)·x, (ih-h)·y)。预览和真正写进游戏的画面必须是同一块，所以前后端只能用这一套算法。
// 中间一块时裁的是和原图同比例的一块（stage.panel_source）
function stFrame(iw, ih, r) {
  const asp = r.mode === 'panel' ? iw / ih : ST_ASPECT;
  const w = Math.min(iw, ih * asp) / r.zoom, h = w / asp;
  return { w, h, left: (iw - w) * r.x, top: (ih - h) * r.y, freeX: iw - w >= 1, freeY: ih - h >= 1 };
}
// 画布分辨率按盒子实际大小 × 设备像素比设，手机高分屏上也清楚（盒子不可见时宽度为 0，返回 null 先不画）
function stFit(cv, box) {
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const cw = Math.round(box.clientWidth * dpr), ch = Math.round(box.clientHeight * dpr);
  if (cw < 2 || ch < 2) return null;
  if (cv.width !== cw) cv.width = cw;
  if (cv.height !== ch) cv.height = ch;
  return { cw, ch, dpr };
}
// 整张图用的缩小版（最长边 2048）：导入的图最大 8192，手机上每拖一下都缩放整张原图会卡
function stThumb(im) {
  if (im._stThumb) return im._stThumb;
  const iw = im.naturalWidth, ih = im.naturalHeight, k = Math.min(1, 2048 / Math.max(iw, ih));
  if (k >= 1) { im._stThumb = im; return im; }
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(iw * k)); c.height = Math.max(1, Math.round(ih * k));
  const g = c.getContext('2d');
  g.imageSmoothingQuality = 'high';
  g.drawImage(im, 0, 0, c.width, c.height);
  im._stThumb = c;
  return c;
}
function stImg() {
  const item = ((S.state && S.state.stages) || {})[String(S.stSid)];
  if (!item) return null;
  let im = S.stImgs[item.url];
  if (!im) {
    im = new Image();
    im.onload = () => stDraw();
    im.src = item.url;
    S.stImgs[item.url] = im;
  }
  return im.complete && im.naturalWidth ? im : null;
}
// 某个方向没有余量（图片在这个方向已经铺满）时拖滑块画面不会动，像坏了：把那根滑块变灰并说明原因
// 复核 2026-12-11：两个方向都没余量（最常见：导入 16:9 的图、放大 1×）时，原来拼成「「左右」「上下」：图片在这个方向……」读不通，
// 金框也照样标「可以拖」、显示抓手，拖不动像坏了。这时整句换成说比例一样，整张图去掉抓手、标签改回「整张图」，手机上也能在上面滑动页面
function stIdle(f) {
  const tip = '图片在这个方向已经铺满，放大后才能移动';
  const names = [];
  for (const [id, on, name] of [['#stXRow', f && !f.freeX, '左右'], ['#stYRow', f && !f.freeY, '上下']]) {
    $(id).classList.toggle('is-idle', !!on);
    $(id).title = on ? tip : '';
    if (on) names.push(name);
  }
  const fixed = !!f && !f.freeX && !f.freeY;
  $('#stFull').classList.toggle('is-fixed', fixed);
  $('#stFullTag').textContent = f && !fixed ? '整张图 · 可以拖金框' : '整张图';
  $('#stIdleNote').hidden = !names.length;
  $('#stIdleNote').textContent = fixed ? ($('#stMode').value === 'panel' ? '现在用的是整张图；放大后可以拖金框，只用图片的一部分。'
    : '图片和对战画面比例一样，放大后才能拖金框或调左右、上下。')
    : names.length ? `「${names[0]}」：${tip}。` : '';
}
function stDraw() {
  const item = ((S.state && S.state.stages) || {})[String(S.stSid)];
  const cv = $('#stCanvas'), fv = $('#stFull');
  cv.hidden = fv.hidden = !item;
  $('#stHint').hidden = $('#stFullHint').hidden = !!item;
  S.stView = null;
  const im = item ? stImg() : null;
  if (!im) { stIdle(null); return; }
  const r = stRecipe();
  const iw = im.naturalWidth, ih = im.naturalHeight, f = stFrame(iw, ih, r);
  stIdle(f);
  // 对战时的画面：框里那块铺满 + 白化，和后台 stage.preview 出图一致
  const a = stFit(cv, $('#stNewBox'));
  if (a && r.mode === 'panel') stDrawPanel(cv.getContext('2d'), a, im, f, r);
  else if (a) {
    const ctx = cv.getContext('2d');
    ctx.imageSmoothingQuality = 'high';
    ctx.globalAlpha = 1;
    ctx.drawImage(im, f.left, f.top, f.w, f.h, 0, 0, a.cw, a.ch);
    if (r.white) { ctx.globalAlpha = r.white / 100; ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, a.cw, a.ch); ctx.globalAlpha = 1; }
  }
  // 整张图：按盒子等比缩放居中，框外压暗，金框描边
  const b = stFit(fv, $('#stFullBox'));
  if (!b) return;
  const g = fv.getContext('2d');
  const s = Math.min(b.cw / iw, b.ch / ih), dw = iw * s, dh = ih * s, ox = (b.cw - dw) / 2, oy = (b.ch - dh) / 2;
  g.clearRect(0, 0, b.cw, b.ch);
  g.imageSmoothingQuality = 'high';
  g.drawImage(stThumb(im), ox, oy, dw, dh);
  const fx = ox + f.left * s, fy = oy + f.top * s, fw = f.w * s, fh = f.h * s;
  g.fillStyle = 'rgba(0, 0, 0, .55)';
  g.beginPath(); g.rect(ox, oy, dw, dh); g.rect(fx, fy, fw, fh); g.fill('evenodd');
  const lw = Math.max(1.5, 2 * b.dpr);
  g.lineWidth = lw;
  g.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--gold').trim() || '#e9b949';
  // 描边画在框的内侧：框铺满整张图时也不会被画布边缘切掉
  g.strokeRect(fx + lw / 2, fy + lw / 2, Math.max(0, fw - lw), Math.max(0, fh - lw));
  // 拖动换算用（CSS 像素）
  S.stView = { ox: ox / b.dpr, oy: oy / b.dpr, s: s / b.dpr, iw, ih };
}
// 中间一块的预览：原背景垫底，按 stage.panel_rect 的位置叠上裁出来的图（边缘渐隐、白化、不透明度）
function stPanelRect(vw, vh, asp, r) {
  let h = vh * r.size / 100, w = h * asp;
  if (w > vw) { w = vw; h = vw / asp; }
  const cx = vw / 2 + vw * r.px / 100, cy = vh / 2 - vh * r.py / 100;
  return { left: cx - w / 2, top: cy - h / 2, w, h };
}
function stDrawPanel(ctx, a, im, f, r) {
  ctx.globalAlpha = 1;
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, a.cw, a.ch);
  const bg = $('#stOrig');
  if (bg.complete && bg.naturalWidth) ctx.drawImage(bg, 0, 0, a.cw, a.ch);
  const p = stPanelRect(a.cw, a.ch, f.w / f.h, r);
  const pw = Math.max(1, Math.round(p.w)), ph = Math.max(1, Math.round(p.h));
  const c = document.createElement('canvas');
  c.width = pw; c.height = ph;
  const g = c.getContext('2d');
  g.imageSmoothingQuality = 'high';
  g.drawImage(im, f.left, f.top, f.w, f.h, 0, 0, pw, ph);
  if (r.white) { g.globalAlpha = r.white / 100; g.fillStyle = '#fff'; g.fillRect(0, 0, pw, ph); g.globalAlpha = 1; }
  const fe = Math.min(pw, ph) * r.feather / 100;
  if (fe >= 1) {
    g.globalCompositeOperation = 'destination-in';
    for (const [x1, y1, len] of [[pw, 0, pw], [0, ph, ph]]) {
      const gr = g.createLinearGradient(0, 0, x1, y1), k = Math.min(0.5, fe / len);
      gr.addColorStop(0, 'rgba(0,0,0,0)'); gr.addColorStop(k, '#000'); gr.addColorStop(1 - k, '#000'); gr.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = gr; g.fillRect(0, 0, pw, ph);
    }
    g.globalCompositeOperation = 'source-over';
  }
  ctx.globalAlpha = r.opacity / 100;
  ctx.drawImage(c, Math.round(p.left), Math.round(p.top));
  ctx.globalAlpha = 1;
}
async function stSave() {
  if (!S.stSid) return;
  try { onState(await api('/api/stages', { action: 'update', sid: S.stSid, recipe: stRecipe() })); renderStageEditor(); } catch (err) { fail(err); }
}
// 拖金框：指针位置换算成原图坐标，再反推 x/y（0～1）。鼠标点在框外时框先跳到指针处（以指针为中心）再跟着拖。
// 鼠标和触摸都走 pointer 事件；松手时位置真的变了才保存（和滑块一样）。
// 复核 2026-12-11：手机上整张图占满一行，手指从图上开始滑多半是想滚动页面。触摸只在金框里按下才拖，
// 框外不跳框、不拦滚动（画布是 touch-action: pan-y，框里按下时由 stTouchStart 拦住滚动）
function stPointer(e) {
  const v = S.stView, rc = $('#stFull').getBoundingClientRect();
  return { px: (e.clientX - rc.left - v.ox) / v.s, py: (e.clientY - rc.top - v.oy) / v.s };
}
function stDragTo(left, top) {
  const v = S.stView, r = stRecipe(), f = stFrame(v.iw, v.ih, r);
  const cl = (n) => Math.min(1, Math.max(0, n));
  // 某个方向没有余量时保持原值，不要因为除以 0 把它改乱
  if (f.freeX) $('#stX').value = cl(left / (v.iw - f.w));
  if (f.freeY) $('#stY').value = cl(top / (v.ih - f.h));
  stOutputs(); stDraw();
}
function stInFrame(e) {
  const v = S.stView;
  if (!v || !S.stSid) return null;
  const f = stFrame(v.iw, v.ih, stRecipe()), p = stPointer(e);
  if (!f.freeX && !f.freeY) return null;            // 两个方向都没余量：拖了也不会动，不当成拖动
  return { f, p, inside: p.px >= f.left && p.px <= f.left + f.w && p.py >= f.top && p.py <= f.top + f.h };
}
function stTouchStart(e) {
  const t = e.touches && e.touches[0];
  const h = t && e.touches.length === 1 && stInFrame(t);
  if (h && h.inside) e.preventDefault();             // 只有按在金框里才不让页面滚动
}
function stDragStart(e) {
  if (!S.stView || !S.stSid || e.button > 0 || S.stDrag) return;
  const h = stInFrame(e);
  if (!h) return;
  const { f, p, inside } = h;
  if (!inside && e.pointerType === 'touch') return;  // 触摸在框外：留给页面滚动，不跳框
  let left = f.left, top = f.top;
  if (!inside) { left = p.px - f.w / 2; top = p.py - f.h / 2; }
  // x0/y0：按下时的位置，松手时和它比，没变（比如点在图片外的黑边上）就不保存
  S.stDrag = { id: e.pointerId, gx: p.px - left, gy: p.py - top, x0: $('#stX').value, y0: $('#stY').value };
  e.preventDefault();
  // preventDefault 会让焦点留在之前点过的滑块上，保存后滑块就不跟着刷新成已保存的值；先让它失焦
  const ae = document.activeElement;
  if (ae && ae.closest && ae.closest('#stSliders')) ae.blur();
  try { e.currentTarget.setPointerCapture(e.pointerId); } catch (err) { /* 个别旧内核不支持，忽略 */ }
  e.currentTarget.classList.add('is-drag');
  if (!inside) stDragTo(left, top);
}
function stDragMove(e) {
  const d = S.stDrag;
  if (!d || d.id !== e.pointerId || !S.stView) return;
  const p = stPointer(e);
  stDragTo(p.px - d.gx, p.py - d.gy);
}
function stDragEnd(e) {
  const d = S.stDrag;
  if (!d || d.id !== e.pointerId) return;
  S.stDrag = null;
  e.currentTarget.classList.remove('is-drag');
  if ($('#stX').value !== d.x0 || $('#stY').value !== d.y0) stSave();
}
function renderStageEditor() {
  const s = (S.stageList || []).find((x) => x.id === S.stSid);
  $('#stEmpty').hidden = !!s;
  $('#stPanel').hidden = !s;
  if (!s) return;
  const st = S.state || {};
  const item = (st.stages || {})[String(s.id)];
  const done = (st.stagesApplied || {})[String(s.id)];
  $('#stName').textContent = `${s.id} 号场地`;
  $('#stMeta').textContent = !s.downloaded ? '游戏里还没下载这个场地，先进一局这个场地的对战再来'
    : item ? (done && stKey({ a: item }) === stKey({ a: done }) ? (st.failed || {})[`stage:${s.id}`] ? `没换成：${st.failed[`stage:${s.id}`]}` : '已生效' : '已设置 · 点「一键替换」生效')
      : done ? '已取消 · 点「一键替换」恢复原样' : '';
  $('#stRemove').hidden = !item;
  renderStageSwap(s, item);
  const src = `/img/field/${s.id}`;
  if ($('#stOrig').getAttribute('src') !== src) $('#stOrig').setAttribute('src', src);
  $('#stPick').textContent = item ? '换一张图片…' : '导入图片…';
  $('#stSliders').classList.toggle('is-off', !item);
  $('#stPanelSliders').classList.toggle('is-off', !item);
  $('#stMode').disabled = !item;
  // 正在拖金框时不拿已保存的值覆盖滑块（拖动途中可能有别的状态推送进来）
  const ae = document.activeElement;
  if (item && !S.stDrag && ae && !ae.closest('#stSliders') && !ae.closest('#stPanelSliders') && ae.id !== 'stMode') {
    $('#stZoom').value = item.zoom; $('#stX').value = item.x; $('#stY').value = item.y; $('#stWhite').value = item.white;
    $('#stMode').value = item.mode === 'panel' ? 'panel' : 'sky';
    if (item.mode === 'panel') {
      $('#stSize').value = item.size; $('#stPx').value = item.px; $('#stPy').value = item.py;
      $('#stFeather').value = item.feather; $('#stOpacity').value = item.opacity;
    }
  }
  $('#stPanelSliders').hidden = $('#stMode').value !== 'panel';
  $('#stXRow').querySelector('span').textContent = $('#stMode').value === 'panel' ? '取景左右' : '左右';
  $('#stYRow').querySelector('span').textContent = $('#stMode').value === 'panel' ? '取景上下' : '上下';
  stOutputs();
  stDraw();
}
function stSceneName(id) {
  const sc = ((S.stSwapList && S.stSwapList.scenes) || []).find((x) => x.id === id);
  return (sc && sc.name) || '';
}
function stSceneText(id) {
  const nm = stSceneName(id);
  return `${id} 号场景${nm ? `（${nm}）` : ''}`;
}
// 场景互换（2026-12-12）：这个场地对战时用哪个场景、哪首 BGM。改主数据 BattleFieldMaster，后台 stage.apply_swaps
function renderStageSwap(s, item) {
  const L = S.stSwapList || { fields: [], scenes: [] };
  const box = $('#stSwap');
  const f = (L.fields || []).find((x) => x.id === s.id);
  box.hidden = !(L.fields || []).length;
  if (box.hidden) return;
  const st = S.state || {};
  const cur = (st.stageSwaps || {})[String(s.id)];
  const done = (st.stageSwapsApplied || {})[String(s.id)];
  const note = $('#stSwapNote');
  note.classList.remove('is-warn');
  if (!f) {
    $('#stScene').innerHTML = '<option>不能换</option>'; $('#stScene').disabled = true;
    $('#stBgm').innerHTML = ''; $('#stBgm').hidden = true; $('#stSwapOff').hidden = true;
    $('#stSwapCover').removeAttribute('src');
    note.textContent = '这个场地不在游戏的场地表里（对战时不会单独用到），不能换场景。';
    return;
  }
  const scene = cur ? cur.scene : f.scene;
  const scenes = L.scenes || [];
  const focus = document.activeElement;
  if (focus !== $('#stScene')) {
    $('#stScene').disabled = false;
    $('#stScene').innerHTML = scenes.map((sc) => `<option value="${sc.id}"${sc.downloaded ? '' : ' disabled'}>${sc.id === f.scene ? '原版：' : ''}${esc(stSceneText(sc.id))}${sc.downloaded ? '' : '（未下载）'}</option>`).join('');
    $('#stScene').value = String(scene);
  }
  const scn = scenes.find((x) => x.id === scene) || { bgms: [] };
  const bgm = cur ? cur.bgm : f.bgm;
  if (focus !== $('#stBgm')) {
    const opts = (scn.bgms || []).map((b) => `<option value="${esc(b.id)}">BGM：${esc(b.label)}</option>`);
    if (scene !== f.scene) opts.push(`<option value="">BGM：保持 ${s.id} 号场地原来的</option>`);
    $('#stBgm').innerHTML = opts.join('');
    $('#stBgm').hidden = !opts.length;
    $('#stBgm').value = bgm;
    if ($('#stBgm').value !== bgm) $('#stBgm').value = (scn.bgms && scn.bgms[0] && scn.bgms[0].id) || '';
  }
  const cov = `/img/stage/${scene}`;
  if ($('#stSwapCover').getAttribute('src') !== cov) $('#stSwapCover').setAttribute('src', cov);
  $('#stSwapOff').hidden = !cur;
  const same = cur && done && cur.scene === done.scene && (cur.bgm || '') === (done.bgm || '');
  const swapBad = same && (st.failed || {})[`stageswap:${s.id}`];
  let msg = swapBad ? `没换成：${swapBad}` : cur ? (same ? '已生效：对战时加载这个场景，开场演出、场景音效一起换。只改你电脑上的显示。'
    : '已设置 · 点「一键替换」生效。对战时加载这个场景，开场演出、场景音效一起换。只改你电脑上的显示。')
    : done ? '已换回原场景 · 点「一键替换」恢复原样' : '';
  if (cur && item) {
    msg += ` 下面给 ${s.id} 号场地导入的背景图改的是 ${s.id} 号场景本身，换了场景后对战时看不到它。`;
    note.classList.add('is-warn');
  }
  if (cur && ((st.stages || {})[String(cur.scene)])) msg += ` ${cur.scene} 号场地也导入了背景图，对战时显示的是那张图。`;
  note.textContent = msg;
}
async function stSwapSet(scene, bgm) {
  try {
    onState(await api('/api/stage_swap', { action: 'set', target: S.stSid, scene, bgm }));
    renderStageGrid(); renderStageEditor();
  } catch (err) { fail(err); }
}
async function stUpload(file) {
  if (!file || !S.stSid) return;
  if (file.size > 30 * 1024 * 1024) { toast('warn', '图片太大了', '请换一张 30 MB 以内的图片。'); return; }
  const data = await new Promise((ok, bad) => {
    const r = new FileReader();
    r.onload = () => ok(r.result);
    r.onerror = () => bad(new Error('读取图片失败'));
    r.readAsDataURL(file);
  }).catch((err) => { fail(err); return null; });
  if (!data) return;
  try {
    onState(await api('/api/stages', { action: 'set', sid: S.stSid, data, recipe: { zoom: 1, x: 0.5, y: 0.5, white: 0 } }));
    $('#stZoom').value = 1; $('#stX').value = 0.5; $('#stY').value = 0.5; $('#stWhite').value = 0;
    renderStageGrid(); renderStageEditor();
    toast('ok', '已导入战场背景', '拖金框或用滑块调好构图后，点「一键替换」写进游戏。');
  } catch (err) { fail(err); }
}
function bindStages() {
  $('#stGrid').addEventListener('click', (e) => {
    const b = e.target.closest('[data-st]');
    if (!b) return;
    S.stSid = Number(b.dataset.st);
    renderStageGrid(); renderStageEditor();
  });
  $('#stPick').addEventListener('click', () => $('#stFile').click());
  $('#stFile').addEventListener('change', async (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    await stUpload(f);
  });
  for (const id of ['#stZoom', '#stX', '#stY', '#stWhite', '#stSize', '#stPx', '#stPy', '#stFeather', '#stOpacity']) {
    $(id).addEventListener('input', () => { stOutputs(); stDraw(); });
    $(id).addEventListener('change', stSave);
  }
  $('#stMode').addEventListener('change', (e) => {
    e.target.blur();
    $('#stPanelSliders').hidden = e.target.value !== 'panel';
    stOutputs(); stDraw(); stSave();
  });
  $('#stOrig').addEventListener('load', () => { if ($('#stMode').value === 'panel') stDraw(); });
  const fv = $('#stFull');
  fv.addEventListener('touchstart', stTouchStart, { passive: false });
  fv.addEventListener('pointerdown', stDragStart);
  fv.addEventListener('pointermove', stDragMove);
  fv.addEventListener('pointerup', stDragEnd);
  fv.addEventListener('pointercancel', stDragEnd);
  // 预览盒子大小变了（窗口缩放、手机转屏、切到这一页）就按新尺寸重画，画布才不会糊
  if (window.ResizeObserver) {
    let raf = 0;
    const ro = new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (S.stageList) stDraw(); }); });
    ro.observe($('#stFullBox')); ro.observe($('#stNewBox'));
  }
  $('#stScene').addEventListener('change', (e) => {
    const sc = Number(e.target.value);
    const L = S.stSwapList || { scenes: [] };
    const scn = (L.scenes || []).find((x) => x.id === sc);
    // 换场景时 BGM 默认跟着来源场景走（芙莉莲场景配芙莉莲 BGM）；换回自己的场景就用自己的
    e.target.blur();
    stSwapSet(sc, (scn && scn.bgms && scn.bgms[0] && scn.bgms[0].id) || '');
  });
  $('#stBgm').addEventListener('change', (e) => { const v = e.target.value; e.target.blur(); stSwapSet(Number($('#stScene').value), v); });
  $('#stSwapOff').addEventListener('click', async () => {
    try { onState(await api('/api/stage_swap', { action: 'remove', target: S.stSid })); renderStageGrid(); renderStageEditor(); } catch (err) { fail(err); }
  });
  $('#stRemove').addEventListener('click', async () => {
    try { onState(await api('/api/stages', { action: 'remove', sid: S.stSid })); renderStageGrid(); renderStageEditor(); } catch (err) { fail(err); }
  });
  $('#stClearAll').addEventListener('click', async () => {
    const nSt = Object.keys(S.state.stages || {}).length + Object.keys(S.state.stageSwaps || {}).length;
    if (!nSt || !confirm(`清空 ${nSt} 个场地的背景？\n自己上传的图片没存进配置的话，之后找不回来。`)) return;
    try {
      onState(await api('/api/stages', { action: 'clear' }));
      onState(await api('/api/stage_swap', { action: 'clear' }));
      renderStageGrid(); renderStageEditor();
    } catch (err) { fail(err); }
  });
}

/* ------------------------------------------------------------------ 自定义卡面 */
function ccKey(map) {
  return JSON.stringify(Object.keys(map || {}).sort().map((k) => {
    const v = map[k] || {};
    return [k, v.fit || 'cover', !!v.evoSame, v.normalSha1 || '', v.evoSha1 || ''];
  }));
}
function renderCustomCardBar(st) {
  const cur = st.customCards || {}, done = st.customCardsApplied || {};
  const n = Object.keys(cur).length, m = Object.keys(done).length;
  const sum = $('#customCardSum');
  if (!n && !m) sum.textContent = '用自己上传的图片替换指定卡牌的原图卡面';
  else if (ccKey(cur) === ccKey(done)) sum.innerHTML = doneText(st, 'customcard', n, '张');
  else if (!n) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已设置 ${n} 张</span> · 点「一键替换」生效`;
  $('#btnCustomCard').disabled = !st.game.ok || !!st.task;
  $('#dotCustomCard').hidden = ccKey(cur) === ccKey(done);
  if (S.tab === 'customcard' && S.faces) {
    renderCustomCardPairs();
    renderCustomCardEditor();
  }
}

async function openCustomCards() {
  $('#ccGrid')._tiles = null;
  if (!S.faces) {
    try {
      const r = await api('/api/card_faces');
      S.faces = r.cards;
      S.faceById = {};
      r.cards.forEach((c) => { S.faceById[c.id] = c; });
      const opts = '<option value="">全部职业</option>'
        + Object.entries(r.classes || {}).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
      $('#faceClass').innerHTML = opts;
      $('#ccClass').innerHTML = opts;
    } catch (e) { fail(e); return; }
  } else if (!$('#ccClass').options.length || $('#ccClass').options.length === 1) {
    $('#ccClass').innerHTML = $('#faceClass').innerHTML;
  }
  renderCustomCardPairs();
  renderCustomCardGrid();
  renderCustomCardEditor();
}

function renderCustomCardPairs() {
  const cc = (S.state && S.state.customCards) || {};
  const keys = Object.keys(cc).sort((a, b) => Number(a) - Number(b));
  $('#ccPairs').innerHTML = keys.map((k) => {
    const nm = (S.faceById && S.faceById[Number(k)]) ? S.faceById[Number(k)].name : k;
    return `<span class="home-pair${S.ccCid === Number(k) ? ' is-sel' : ''}" data-cc-pick="${k}">${esc(nm)}<button type="button" data-cc-del="${k}" title="移除">×</button></span>`;
  }).join('');
}

function renderCustomCardEditor() {
  const card = S.ccCid && S.faceById ? S.faceById[S.ccCid] : null;
  $('#ccEmpty').hidden = !!card;
  $('#ccPanel').hidden = !card;
  if (!card) return;
  const st = S.state || {};
  const cc = (st.customCards && st.customCards[String(card.id)]) || null;
  const over = (st.cardArt || []).includes(card.id) || String(card.id) in (st.cardStyle || {})
    || (st.cardFaces || []).some((p) => p.target === card.id);
  $('#ccCardName').textContent = card.name;
  const notes = [];
  if (card.also && card.also.length) notes.push(`同一卡面共用：${card.also.join('、')}`);
  if (over) notes.push('提示：该卡已选异画/风格/卡面互换，游戏中以那边为准');
  $('#ccCardMeta').textContent = notes.join(' · ') || `ID ${card.id}`;
  $('#ccRemoveCard').hidden = !cc;

  const fit = cc ? cc.fit : 'cover';
  const evoSame = cc ? cc.evoSame !== false : true;
  $('#ccFit').value = fit;
  $('#ccEvoSame').checked = evoSame;
  $('#ccBoxNorm').classList.toggle('is-contain', fit === 'contain');
  $('#ccBoxEvo').classList.toggle('is-contain', fit === 'contain');

  $('#ccOrigNorm').src = `/img/cardtex/${card.tex}`;
  if (cc && cc.normalUrl) {
    $('#ccNewNorm').src = cc.normalUrl;
    $('#ccNewNorm').hidden = false;
    $('#ccHintNorm').hidden = true;
  } else {
    $('#ccNewNorm').hidden = true;
    $('#ccHintNorm').hidden = false;
  }

  $('#ccEvoSlot').hidden = !card.evo;
  $('#ccEvoSameWrap').hidden = !card.evo;
  if (card.evo) {
    $('#ccOrigEvo').src = `/img/cardtex/${card.tex + 1}`;
    const hasEvo = !!(cc && cc.evoUrl);
    const evoPreviewUrl = hasEvo ? cc.evoUrl : (cc && cc.normalUrl && evoSame ? cc.normalUrl : '');
    $('#ccClearEvo').hidden = !hasEvo;
    if (evoPreviewUrl) {
      $('#ccNewEvo').src = evoPreviewUrl;
      $('#ccNewEvo').hidden = false;
      $('#ccHintEvo').hidden = true;
    } else {
      $('#ccNewEvo').hidden = true;
      $('#ccHintEvo').hidden = false;
      $('#ccHintEvo').textContent = evoSame ? '将复用主图' : '保留原进化图';
    }
  }
}

function renderCustomCardGrid() {
  const q = $('#ccSearch').value.trim(), cls = $('#ccClass').value;
  const tok = $('#ccToken').checked, onlySet = $('#ccOnlySet').checked;
  const cc = (S.state && S.state.customCards) || {};
  const list = (S.faces || []).filter((c) => (tok || !c.token) && (!cls || String(c.cls) === cls)
    && (!onlySet || String(c.id) in cc)
    && (!q || c.name.includes(q) || String(c.id).includes(q) || c.also.some((n) => n.includes(q))));
  setTiles($('#ccGrid'), S.faces, list.map((c) => {
    const has = String(c.id) in cc;
    const isCur = S.ccCid === c.id;
    return `<button type="button" class="home-tile face-tile${has ? ' is-cc' : ''}${isCur ? ' is-a' : ''}" data-id="${c.id}" title="${esc(c.name + (c.also.length ? '\n同一卡面：' + c.also.join('、') : ''))}">
      <img src="/img/cardtex/${c.tex}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${has ? '<i class="cc-badge">已改</i>' : ''}<span>${esc(c.name)}</span></button>`;
  }), '<div class="plan-empty">没有找到符合条件的卡牌</div>');
  $('#ccCount').textContent = `已自定义 ${Object.keys(cc).length} 张 / 共 ${(S.faces || []).length} 张`;
}

async function uploadCustomCardImage(file, slot) {
  if (!file || !S.ccCid) return;
  if (file.size > 30 * 1024 * 1024) { toast('warn', '图片太大了', '请换一张 30 MB 以内的图片。'); return; }
  const data = await new Promise((ok, bad) => {
    const r = new FileReader();
    r.onload = () => ok(r.result);
    r.onerror = () => bad(new Error('读取图片失败'));
    r.readAsDataURL(file);
  }).catch((err) => { fail(err); return null; });
  if (!data) return;
  try {
    const st = await api('/api/custom_cards', {
      action: 'set', cid: S.ccCid, slot, data,
      fit: $('#ccFit').value, evoSame: $('#ccEvoSame').checked,
    });
    onState(st);
    renderCustomCardGrid();
    renderCustomCardEditor();
    toast('ok', '已保存自定义卡面', '点右下角「一键替换」写进游戏即可生效。');
  } catch (err) { fail(err); }
}

/* ------------------------------------------------------------------ 第三方 Mod 自定义主战者 */
const MOD_CAT_ZH = {
  model: '模型', vs: '立绘', evolve: '进化', evo_point: '进化点',
  battle_ui: '战斗UI', portrait: '头像', voice: '语音', sfx: '音效', home: '主页', other: '其他',
};
function modKey(arr) {
  return JSON.stringify((arr || []).map((x) => [x.target, x.modId, x.parts || null]).sort());
}
function renderModsBar(st) {
  const sel = st.modPlan || [], done = st.modApplied || [];
  const sum = $('#modsSum');
  if (!sel.length && !done.length) sum.textContent = '导入外部主战者 Mod 自动扫描并指定目标主战者';
  else if (modKey(sel) === modKey(done)) sum.innerHTML = doneText(st, 'mods', sel.length, '组');
  else if (!sel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已选 ${sel.length} 组</span> · 点「一键替换」生效`;
  $('#btnMods').disabled = !st.game.ok || !!st.task;
  $('#dotMods').hidden = modKey(sel) === modKey(done);
  if (S.tab === 'mods') renderModsPane();
}

function openMods() {
  if (!S.modPick) S.modPick = { a: '', b: '', slot: 'a' };
  const st = S.state || {};
  if (!S.modPick.b && st.mods && st.mods.length === 1) S.modPick.b = st.mods[0].id;
  renderModsPane();
}

function renderModsPane() {
  const st = S.state || {};
  const mods = st.mods || [];
  const modById = Object.fromEntries(mods.map((m) => [m.id, m]));
  const pk = S.modPick || { a: '', b: '', slot: 'a' };
  S.modPick = pk;
  const plan = st.modPlan || [];

  const skA = pk.a ? S.byId.get(pk.a) : null;
  const mB = pk.b ? modById[pk.b] : null;
  $('#modSlotA').classList.toggle('active', pk.slot === 'a');
  $('#modSlotA').classList.toggle('filled', !!pk.a);
  $('#modSlotA').querySelector('b').textContent = skA ? `${skA.name}(${skA.id})` : (pk.a || '点下面选目标');
  $('#modSlotB').classList.toggle('active', pk.slot === 'b');
  $('#modSlotB').classList.toggle('filled', !!mB);
  $('#modSlotB').querySelector('b').textContent = mB ? mB.name : '点下面选 Mod';
  $('#modAdd').disabled = !(pk.a && mB);

  $('#modPairs').innerHTML = plan.map((p, i) => {
    const md = modById[p.modId];
    return `<span class="home-pair">${esc(wbName(p.target))} ← ${esc(md ? md.name : p.modId)}<button type="button" data-md-del="${i}" title="移除">×</button></span>`;
  }).join('');

  // 还没导入主战者 Mod（卡背 Mod 不算）时只留导入区：以前下面先列出一百多个主战者，空的 Mod 列表反而不显眼（2026-12-14）
  const noLeaderMod = !mods.some((m) => m.kind !== 'sleeve') && !plan.length;
  const dlg = $('#modsTitle') && $('#modsTitle').closest('.dialog');
  if (dlg) dlg.classList.toggle('mods-none', noLeaderMod);
  $('#modLibCount').textContent = `${mods.length} 个`;
  $('#modLib').innerHTML = mods.length ? mods.map((m) => {
    const tags = Object.entries(m.cats || {}).map(([k, v]) => `<span class="mod-tag">${esc(MOD_CAT_ZH[k] || (k === 'sleeve' ? '卡背' : k))} ${v}</span>`).join('');
    const srcTxt = m.kind === 'sleeve' ? '卡背 Mod（到「卡背」页里用）' : m.origId ? `来自 ${esc(m.origName || m.origId)}` : '自动识别';
    const warnTxt = m.unmatchedCount ? ` · ${m.unmatchedCount} 个未识别` : '';
    return `<div class="mod-card${pk.b === m.id ? ' is-b' : ''}" data-mod-id="${esc(m.id)}">
      <div class="mod-thumb">${m.thumbUrl ? `<img src="${m.thumbUrl}" alt="" loading="lazy">` : 'Mod'}</div>
      <div class="mod-info">
        <div class="mod-name" title="${esc(m.name)}">${esc(m.name)}${m.author ? `<small class="mod-author"> · ${esc(m.author)}</small>` : ''}</div>
        <div class="mod-sub" title="${esc((m.unmatched || []).join(', '))}">${srcTxt} · ${m.assetCount} 项资源${warnTxt}</div>
        <div class="mod-tags">${tags}</div>
      </div>
      <div class="mod-acts">
        <button type="button" class="btn btn-sm btn-ghost" data-mod-ren="${esc(m.id)}">改名</button>
        <button type="button" class="btn btn-sm btn-danger-ghost" data-mod-rm="${esc(m.id)}">删除</button>
      </div>
    </div>`;
  }).join('') : '<div class="pick-empty">还没有导入第三方 Mod。点上方「扫描 Mod 文件夹…」或「扫描压缩包…」添加，导入后会出现选主战者的列表。</div>';

  const q = $('#modTargetSearch').value.trim().toLowerCase();
  const usedTargets = new Set(plan.map((p) => p.target));
  const skins = (S.skins || []).filter((s) => s.downloaded && (!q || s.name.toLowerCase().includes(q) || s.id.includes(q)));
  $('#modTargetGrid').innerHTML = skins.length ? skins.map((s) => `<button type="button" class="home-tile face-tile${pk.a === s.id ? ' is-a' : ''}${usedTargets.has(s.id) ? ' is-cc' : ''}" data-id="${s.id}" title="${esc(s.name)} (${s.id})">
      <img src="${thumbSrc(s.id)}" alt="" loading="lazy">${usedTargets.has(s.id) ? '<i class="cc-badge">已配</i>' : ''}${skinDup(s.id) ? `<span class="dup-l">${dupNameHtml(s.name, s.id)}</span>` : `<span>${esc(s.name)}</span>`}</button>`).join('')
    : '<div class="plan-empty">没有找到已下载的目标主战者</div>';
}

/* 手机版：压缩包直接当请求体发，后台边收边存（2026-12-20；以前先整个转成 base64 文本，大的 Mod 会把内存占满） */
async function uploadThirdMod(f) {
  let res;
  try {
    res = await fetch('/api/mods/upload', {
      method: 'POST', body: f,
      headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent(f.name), 'X-SVWB': '1' },
    });
  } catch (e) { throw new Error('文件没有传完（与工具后台的连接中断），请重试'); }
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON */ }
  if (!res.ok || !data) throw new Error((data && data.error) || `请求失败（${res.status}）`);
  return data;
}
async function importThirdMod(body) {
  const b1 = $('#modImportDir'), b2 = $('#modImportFile');
  b1.disabled = true; b2.disabled = true;
  try {
    const r = body.file ? await uploadThirdMod(body.file) : await api('/api/mods/import', body);
    if (r.state) onState(r.state);
    if (!r.cancelled && r.imported) {
      if (!S.modPick) S.modPick = { a: '', b: '', slot: 'a' };
      if (r.kind === 'sleeve') {
        S.sleeves = null;
        renderModsPane();
        toast('ok', '卡背 Mod 已导入', '到「卡背」页，把它选在「换成」就能用');
        return;
      }
      S.modPick.b = r.imported;
      if (r.origId && S.byId.has(String(r.origId)) && !S.modPick.a) S.modPick.a = String(r.origId);
      renderModsPane();
      toast('ok', '扫描导入完成', `识别到 ${r.assetCount} 项主战者资源${r.unmatchedCount ? `（${r.unmatchedCount} 个文件未识别）` : ''}`);
    }
  } catch (e) { fail(e); } finally { b1.disabled = false; b2.disabled = false; }
}
