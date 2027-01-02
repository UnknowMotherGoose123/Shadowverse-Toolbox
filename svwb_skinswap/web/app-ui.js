'use strict';
/* app-ui.js：选项卡、外观、国服 / 国际服、配置方案、主页插画、卡背、手机版诊断。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 选项卡 */
const TAB_PANES = { stage: '#stageOverlay', title: '#titleOverlay', pet: '#petOverlay', record: '#recordOverlay', art: '#cardOverlay', style: '#styleOverlay', name: '#nameOverlay', face: '#faceOverlay', customcard: '#customCardOverlay', card1: '#card1Overlay', home: '#homeOverlay', sleeve: '#sleeveOverlay', mods: '#modsOverlay', classic: '#classicOverlay', avatar: '#avatarOverlay', morph: '#morphOverlay' };
function mountPanes() {
  // 卡面异画 / 卡牌风格 / 主页插画原来是弹窗：把内容搬进主区域左栏，作为选项卡页面
  for (const [k, sel] of Object.entries(TAB_PANES)) {
    const ov = $(sel);
    if (!ov) continue;
    const pane = document.createElement('section');
    pane.className = 'pane';
    pane.id = `pane-${k}`;
    pane.hidden = true;
    pane.appendChild(ov.querySelector('.dialog'));
    $('.main').insertBefore(pane, $('.stage'));
    ov.remove();
  }
}
/* 各功能页开头的说明（2026-12-11）：以前每页开头都是三四行的长说明，1366×768 的笔记本上卡牌列表只露 4 行。
   现在默认收成一行，显示 data-short 里写的最关键的一句（怎么操作），旁边「展开说明 / 收起」；
   展开/收起按页记在 localStorage（svwb.intro = { 页: 1 } 只记展开的），一代主战者页原来的「说明」按钮也记在这里 */
const INTRO_STORE = 'svwb.intro';
function introOpenMap() {
  try { return JSON.parse(localStorage.getItem(INTRO_STORE) || '{}') || {}; } catch (e) { return {}; }
}
function introSave(key, open) {
  const m = introOpenMap();
  if (open) m[key] = 1; else delete m[key];
  try { localStorage.setItem(INTRO_STORE, JSON.stringify(m)); } catch (e) { /* 忽略 */ }
}
/* 2026-12-14：新用户第一次进某一页时说明是展开的（收成一行时新人不知道这页是干什么的），
   进过一次就记下（svwb.introSeen），下次打开工具起按原来的规则收起。老用户（已经用过工具）直接当全都看过，不突然全展开 */
const INTRO_SEEN = 'svwb.introSeen';
function introSeenMap() {
  try {
    const raw = localStorage.getItem(INTRO_SEEN);
    if (raw) return JSON.parse(raw) || {};
    if (localStorage.getItem('svwb.tab') || localStorage.getItem(INTRO_STORE)) return { all: 1 };
  } catch (e) { /* 忽略 */ }
  return {};
}
function introMarkSeen(paneEl) {
  if (!paneEl) return;
  const m = introSeenMap();
  if (m.all) return;
  let changed = false;
  paneEl.querySelectorAll('[data-intro]').forEach((el) => { if (!m[el.dataset.intro]) { m[el.dataset.intro] = 1; changed = true; } });
  if (changed) { try { localStorage.setItem(INTRO_SEEN, JSON.stringify(m)); } catch (e) { /* 忽略 */ } }
}
function setIntroOpen(el, open) {
  el.classList.toggle('open', open);
  const btn = el.querySelector('.intro-tog');
  btn.textContent = open ? '收起' : '展开说明';
  btn.setAttribute('aria-expanded', String(open));
}
function initIntros() {
  const m = introOpenMap();
  const seen = introSeenMap();
  // 新老用户只在这里判断一次就记下来（之后 svwb.tab 有了也不会把新用户误当老用户）
  try { if (!localStorage.getItem(INTRO_SEEN)) localStorage.setItem(INTRO_SEEN, JSON.stringify(seen)); } catch (e) { /* 忽略 */ }
  document.querySelectorAll('[data-intro]').forEach((el) => {
    // 原来的整段说明原样搬进 .intro-full（里面的 <b> 等都保留），另加一行 .intro-short 和切换按钮
    const full = document.createElement('span');
    full.className = 'intro-full';
    while (el.firstChild) full.appendChild(el.firstChild);
    const short = document.createElement('span');
    short.className = 'intro-short';
    short.textContent = el.dataset.short || full.textContent;
    short.title = '点一下看完整说明';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'intro-tog';
    el.append(short, full, btn);
    el.classList.add('intro');
    setIntroOpen(el, !!m[el.dataset.intro] || !(seen.all || seen[el.dataset.intro]));
    const toggle = (open) => { setIntroOpen(el, open); introSave(el.dataset.intro, open); };
    btn.addEventListener('click', () => toggle(!el.classList.contains('open')));
    short.addEventListener('click', () => toggle(true));
  });
  // 一代主战者页：本来就是一行简介 +「说明」按钮展开长说明，只补上记住状态
  const cl = $('#classicLong');
  if (cl) {
    cl.hidden = !m.classic;
    $('#classicHelpBtn').classList.toggle('on', !cl.hidden);
  }
}

/* 手机版 App（安卓 WebView 注入了 SvApp 接口）：菜单和电脑版一样，窄屏时左侧菜单自动变成顶部横排 */
const IN_APP = !!window.SvApp;
function phoneLayout() {
  if (IN_APP) document.documentElement.classList.add('in-app');
}

/* 手机底部导航：常用的几页直接点；其余在「全部功能」面板（就是电脑上的左侧菜单）里，
   当前页不在底栏上时，「全部功能」按钮显示成当前页的名字并点亮 */
const MNAV_DIRECT = ['skin', 'classic', 'art', 'settings'];
function renderMNav() {
  const nav = $('#mnav');
  if (!nav) return;
  const t = S.tab === 'morph' ? 'avatar' : S.tab === 'checkup' ? 'settings' : S.tab;
  const direct = MNAV_DIRECT.includes(t) || t === 'plan';
  nav.querySelectorAll('button').forEach((b) => {
    const g = b.dataset.go;
    b.classList.toggle('on', g === 'all' ? !direct : g === t);
  });
  const cur = document.querySelector(`#tabs .tab[data-tab="${t}"] .tab-label`);
  $('#mnavAllText').textContent = !direct && cur ? cur.textContent : '全部功能';
  // 提示点：底栏上的直接照抄；其余功能有提示的话点在「全部功能」上
  const dot = (k) => { const d = document.querySelector(`#tabs .tab[data-tab="${k}"] .tab-dot`); return !!d && !d.hidden; };
  let other = false;
  document.querySelectorAll('#tabs .tab').forEach((b) => { if (!MNAV_DIRECT.includes(b.dataset.tab) && dot(b.dataset.tab)) other = true; });
  nav.querySelectorAll('button').forEach((b) => {
    const d = b.querySelector('.tab-dot');
    if (d) d.hidden = b.dataset.go === 'all' ? !other : !dot(b.dataset.go);
  });
}
function setMSheet(open) { $('#app').classList.toggle('msheet-open', !!open); if (open) setMMenu(false); }
function setMMenu(open) { $('#app').classList.toggle('mmenu-open', !!open); if (open) setMSheet(false); }

/* 手机返回键（安卓 App 调用）：先关面板 / 菜单 / 弹窗 / 日志，再退回上一步、上一页；都没有了返回 false，App 退到后台 */
window.svBack = function () {
  const app = $('#app');
  if (app.classList.contains('mmenu-open')) { setMMenu(false); return true; }
  if (app.classList.contains('msheet-open')) { setMSheet(false); return true; }
  const ovs = [...document.querySelectorAll('.overlay')].filter((o) => !o.hidden);
  if (ovs.length) {
    const ov = ovs[ovs.length - 1];
    const btn = [...ov.querySelectorAll('.dialog-actions button, button')].find((b) => !b.disabled && /^(取消|关闭|返回|知道了|稍后再说|以后再说|完成)$/.test(b.textContent.trim()));
    if (btn) { btn.click(); return true; }
    return true;            // 没有可关的按钮（比如正在处理）：吞掉返回键，不退出
  }
  if (!$('#logDrawer').hidden) { toggleLog(false); return true; }
  if (S.tab === 'skin' && app.dataset.mstep === 'review') { setMStep('pick'); scrollToEl($('.browser')); return true; }
  if (S.tab === 'plan') { setTab(S.prevTab || 'skin'); return true; }
  if (S.tab === 'checkup') { setTab(S.prevTab || 'settings'); return true; }
  if (S.tab === 'morph') { setTab('avatar'); return true; }
  if (S.tab && S.tab !== 'skin') { setTab('skin'); window.scrollTo(0, 0); return true; }
  return false;
};

async function openTracker() {
  if (IN_APP) { openTrackerPhone(); return; }
  try { await api('/api/tracker/open', {}); } catch (e) { fail(e); }
}

/* 手机：记牌器是盖在游戏上的悬浮窗，由安装包打开。旧安装包没有这个接口；第一次用要在系统设置里允许「显示在其他应用上层」 */
function openTrackerPhone() {
  if (S.state && S.state.game && S.state.game.intl) { toast('info', '手机国际服暂时用不了记牌器', '', 6000); return; }
  if (!window.SvApp.tracker) {
    toast('warn', '记牌器要新版安装包', '请到 GitHub 的发布页下载 v2.6.9 或更新的 APK，直接覆盖安装，设置都会保留。', 9000);
    return;
  }
  let r = '';
  try { r = String(window.SvApp.tracker() || ''); } catch (e) { r = '打不开小窗'; }
  if (r === 'perm') $('#trkPermOverlay').hidden = false;
  else if (r) toast('err', '记牌器打不开', r, 8000);
  else toast('ok', '记牌器小窗开了', '按住小窗顶部可以拖动，点「–」收成圆点。现在可以打开游戏。', 6000);
}

function setTab(t) {
  if (!['skin', 'art', 'style', 'name', 'avatar', 'morph', 'face', 'customcard', 'card1', 'home', 'sleeve', 'mods', 'classic', 'stage', 'title', 'pet', 'record', 'settings', 'plan', 'checkup'].includes(t)) t = 'skin';
  if ((t === 'plan' || t === 'checkup') && S.tab && S.tab !== t && S.tab !== 'plan' && S.tab !== 'checkup') S.prevTab = S.tab;      // 「返回」回到点开前的那一页
  const enterCk = t === 'checkup' && S.tab !== 'checkup';
  S.tab = t;
  $('#app').dataset.tab = t;
  const lit = t === 'morph' ? 'avatar' : t === 'checkup' ? 'settings' : t;      // 子页面仍点亮「乐园小人」/「设置」
  document.querySelectorAll('#tabs .tab').forEach((b) => b.classList.toggle('on', b.dataset.tab === lit));
  $('.browser').hidden = t !== 'skin';
  for (const k of Object.keys(TAB_PANES)) { const p = $(`#pane-${k}`); if (p) p.hidden = t !== k; }
  $('#pane-settings').hidden = t !== 'settings';
  $('#pane-plan').hidden = t !== 'plan';
  $('#pane-checkup').hidden = t !== 'checkup';
  $('#planSummary').classList.toggle('on', t === 'plan');
  $('#btnSettings').classList.toggle('on', t === 'settings' || t === 'checkup');
  if (enterCk) { ckMarkSeen(); runCheckup(); }
  renderMNav();
  if (S.state) renderXPackBanner(S.state);    // 进出卡牌风格页时顶部联动风格提示要跟着藏/显（复核 2026-12-11）
  if (t === 'settings') { renderSwatches(); loadProfiles(); loadCacheSize(); }
  S.paneInit = !!(S.state && S.state.game.ok);
  if (S.paneInit) {
    if (t === 'art') openCards();
    else if (t === 'style') openStyles();
    else if (t === 'name') openNames();
    else if (t === 'home') openHomes();
    else if (t === 'sleeve') openSleeves();
    else if (t === 'face') openFaces();
    else if (t === 'customcard') openCustomCards();
    else if (t === 'card1') openCard1();
    else if (t === 'stage') openStages();
    else if (t === 'title') renderTitle();
    else if (t === 'pet') openPets();
    else if (t === 'record') openRecord();
    else if (t === 'mods') openMods();
    else if (t === 'classic') openClassic();
  }
  introMarkSeen(document.getElementById(`pane-${t}`));
  if (t !== 'plan' && t !== 'checkup') { try { localStorage.setItem('svwb.tab', t === 'morph' ? 'avatar' : t); } catch (e) { /* 忽略 */ } }
  if (S.state) renderRightPanel(S.state);
}

/* ------------------------------------------------------------------ 外观：主题、主题色 */
// 2026-12-05 界面改成 A 版（暗金工坊）：默认主题色从紫色换成暗金色，紫色留作可选
const ACCENTS = [
  ['#e9b949', '暗金（默认）'], ['#8e7dff', '紫'], ['#5b8cff', '蓝'], ['#2fb3c8', '青'], ['#3dbb78', '绿'],
  ['#e86aa8', '粉'], ['#ef5a5a', '红'], ['#f08c3a', '橙'], ['#9aa0b4', '灰'],
];
const DEFAULT_ACCENT = '#e9b949';
// 旧版默认色 #8f7dff 会随设置一起存进配置（没主动选过也有）：当作「没选过」，显示新的默认暗金；
// 想要紫色的在设置里点「紫」，存的是 #8e7dff（肉眼看不出区别），不受影响
const OLD_DEFAULT_ACCENT = '#8f7dff';
function lumi(h) { const [r, g, b] = hexRgb(h); return (0.299 * r + 0.587 * g + 0.114 * b) / 255; }
function hexRgb(h) { const n = parseInt(h.slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
function mixHex(h, to, k) {
  const a = hexRgb(h), b = hexRgb(to);
  return '#' + a.map((v, i) => Math.round(v + (b[i] - v) * k).toString(16).padStart(2, '0')).join('');
}
// 有背景图片时，界面三块各自的透明度（0 = 不透明，最大 90）：左侧菜单和顶栏 / 选择卡 / 右栏替换方案；没设置过的按 GLASS_DEFAULT
const GLASS_PARTS = ['side', 'pick', 'rp'];
const GLASS_DEFAULT = 40;
function glassVals(ui) {
  const g = (ui && ui.glassA) || {};
  const out = {};
  for (const k of GLASS_PARTS) out[k] = Number.isFinite(+g[k]) ? Math.max(0, Math.min(90, Math.round(+g[k]))) : GLASS_DEFAULT;
  return out;
}
function applyUI(ui) {
  const theme = ui.theme === 'light' ? 'light' : 'dark';
  let acc = /^#[0-9a-f]{6}$/i.test(ui.accent || '') ? ui.accent.toLowerCase() : DEFAULT_ACCENT;
  if (acc === OLD_DEFAULT_ACCENT) acc = DEFAULT_ACCENT;
  const root = document.documentElement;
  root.dataset.theme = theme;
  const st = root.style;
  ['--violet', '--violet-hi', '--violet-lo', '--acc-rgb', '--acc-text', '--on-acc'].forEach((k) => st.removeProperty(k));
  if (acc !== DEFAULT_ACCENT) {
    st.setProperty('--violet', acc);
    st.setProperty('--violet-hi', mixHex(acc, '#ffffff', 0.45));
    st.setProperty('--violet-lo', mixHex(acc, '#000000', 0.22));
    st.setProperty('--acc-rgb', hexRgb(acc).join(', '));
    st.setProperty('--acc-text', theme === 'light' ? mixHex(acc, '#000000', 0.32) : mixHex(acc, '#ffffff', 0.35));
    st.setProperty('--on-acc', lumi(acc) > 0.6 ? '#2a1a00' : '#ffffff');      // 主题色当底色时上面文字的颜色
  }
  const alpha = Number.isFinite(+ui.bgAlpha) ? Math.max(0, Math.min(95, +ui.bgAlpha)) : 60;
  const layer = $('#bgLayer');
  if (ui.bg) {
    const url = `/bg?v=${ui.bg}`;
    if (layer.dataset.url !== url) { layer.dataset.url = url; layer.style.backgroundImage = `url("${url}")`; }
    layer.style.opacity = String(1 - alpha / 100);
    layer.hidden = false;
  } else {
    layer.hidden = true;
    layer.dataset.url = '';
    layer.style.backgroundImage = '';
  }
  const glassA = glassVals(ui);
  for (const k of GLASS_PARTS) {
    root.classList.toggle(`glass-${k}`, !!ui.bg && glassA[k] > 0);
    st.setProperty(`--ga-${k}`, String(1 - glassA[k] / 100));
  }
  S.ui = { theme, accent: acc, bg: ui.bg || 0, bgAlpha: alpha, glassA };
  try { localStorage.setItem('svwb.ui', JSON.stringify(S.ui)); } catch (e) { /* 忽略 */ }
  if (!$('#pane-settings').hidden) renderSwatches();
  renderLookSum();
}
/* 设置页「外观」默认收成一行摘要（2026-12-11）：主题、颜色、背景图一般设一次就不动了，
   以前它排在设置页最前面、展开占大半屏，120 帧、配置方案这些常用的反而要往下翻。
   收起时显示「夜间 · 暗金 · 无背景图」这样的摘要；展开状态记在 localStorage，下次打开照旧 */
const LOOK_STORE = 'svwb.lookOpen';
function renderLookSum() {
  const el = $('#lookSum');
  if (!el) return;
  const ui = S.ui || { theme: 'dark', accent: DEFAULT_ACCENT };
  const known = ACCENTS.find(([hex]) => hex === ui.accent);
  const color = known ? known[1].replace(/（.*?）/g, '') : '自定义颜色';
  el.textContent = [ui.theme === 'light' ? '日间' : '夜间', color, ui.bg ? '有背景图' : '无背景图'].join(' · ');
}
function setLookOpen(open, save) {
  const body = $('#lookBody');
  if (!body) return;
  body.hidden = !open;
  $('#setLook').classList.toggle('open', open);
  $('#lookFold').setAttribute('aria-expanded', String(open));
  $('#lookFoldAct').textContent = open ? '收起' : '展开';
  if (save) { try { localStorage.setItem(LOOK_STORE, open ? '1' : '0'); } catch (e) { /* 忽略 */ } }
}
function initLookFold() {
  let open = false;
  try { open = localStorage.getItem(LOOK_STORE) === '1'; } catch (e) { /* 忽略 */ }
  setLookOpen(open, false);
  renderLookSum();
  $('#lookFold').addEventListener('click', () => setLookOpen($('#lookBody').hidden, true));
}
function renderSwatches() {
  const ui = S.ui || { theme: 'dark', accent: DEFAULT_ACCENT };
  document.querySelectorAll('#themeSeg button').forEach((b) => b.classList.toggle('on', b.dataset.theme === ui.theme));
  const box = $('#accentSwatches');
  box.querySelectorAll('.swatch:not(.swatch-custom)').forEach((x) => x.remove());
  const custom = box.querySelector('.swatch-custom');
  let known = false;
  for (const [hex, name] of ACCENTS) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'swatch' + (hex === ui.accent ? ' on' : '');
    b.style.setProperty('--sw', hex);
    b.title = name;
    b.dataset.accent = hex;
    if (hex === ui.accent) known = true;
    box.insertBefore(b, custom);
  }
  custom.classList.toggle('on', !known);
  $('#accentCustom').value = ui.accent;
  const hasBg = !!ui.bg;
  $('#bgClear').hidden = !hasBg;
  $('#bgPick').textContent = hasBg ? '换一张…' : '选择图片…';
  $('#bgAlphaRow').classList.toggle('is-off', !hasBg);
  if (document.activeElement !== $('#bgAlpha')) $('#bgAlpha').value = ui.bgAlpha;
  $('#bgAlphaVal').textContent = `${ui.bgAlpha}%`;
  const ga = glassVals(ui);
  document.querySelectorAll('input[data-glass]').forEach((x) => {
    const k = x.dataset.glass;
    x.closest('.set-row').classList.toggle('is-off', !hasBg);
    if (document.activeElement !== x) x.value = ga[k];
    x.parentElement.querySelector('span').textContent = `${ga[k]}%`;
  });
}
async function saveUI(patch) {
  const ui = Object.assign({}, S.ui || {}, patch);
  S.uiBusy = true;
  applyUI(ui);
  try { const st = await api('/api/options', { ui }); S.uiSig = JSON.stringify(st.ui || {}); onState(st); } catch (e) { fail(e); }
  S.uiBusy = false;
}
(function earlyUI() {          // 启动时先用上次的主题，免得白/黑闪一下
  try { const ui = JSON.parse(localStorage.getItem('svwb.ui') || 'null'); if (ui) applyUI(ui); } catch (e) { /* 忽略 */ }
})();

async function onBgFile(e) {
  const f = e.target.files && e.target.files[0];
  e.target.value = '';
  if (!f) return;
  if (f.size > 30 * 1024 * 1024) { toast('warn', '图片太大了', '请换一张 30 MB 以内的图片。'); return; }
  const data = await new Promise((ok, bad) => {
    const r = new FileReader();
    r.onload = () => ok(r.result);
    r.onerror = () => bad(new Error('读不了这张图片'));
    r.readAsDataURL(f);
  }).catch((err) => { fail(err); return null; });
  if (!data) return;
  try {
    const st = await api('/api/bg', { data });
    S.uiSig = ''; onState(st);
    toast('ok', '已设置背景图片', '可以在下面调背景透明度。');
  } catch (err) { fail(err); }
}
async function onBgClear() {
  try { const st = await api('/api/bg', { clear: true }); S.uiSig = ''; onState(st); } catch (err) { fail(err); }
}

/* ------------------------------------------------------------------ 国服 / 国际服 */
function renderServer(st) {
  const sv = st.server || {};
  // 切服或目录尚未识别时，不能沿用上一个区服的下载入口。
  $('#btnResources').hidden = !!S.serverBusy || !st.game.resourceDownloader || !!st.game.phone
    || !!st.game.intl || !!st.intl?.encrypted || (sv.kind !== 'cn' && !(st.app?.demo && !sv.show && !sv.kind));
  const seg = $('#serverSeg');
  seg.hidden = !sv.show;
  if (!sv.show) return;
  const busy = !!st.task || !!st.skins.loading || S.serverBusy;
  seg.querySelectorAll('button').forEach((b) => {
    const k = b.dataset.kind;
    b.classList.toggle('on', sv.kind === k);
    b.disabled = busy;
    const dir = sv.dirs && sv.dirs[k];
    const nm = k === 'cn' ? '国服（网易 MuMu模拟器x影之诗高清版）' : '国际服（Steam / Epic）';
    b.title = sv.kind === k ? `现在用的是${nm}\n${dir || ''}`
      : dir ? `切换到${nm}\n${dir}` : `切换到${nm}\n还没找到它的安装目录，点了会提示怎么选择`;
  });
}
async function switchServer(kind) {
  const st = S.state;
  if (!st || (st.server && st.server.kind === kind)) return;
  if (st.task) { toast('warn', '正在忙', `正在${st.task.label}，完成后再切换。`, 4000); return; }
  S.serverBusy = true;
  renderServer(st);
  try {
    onState(await api('/api/server', { kind }));
    toast('ok', `已切换到${kind === 'cn' ? '国服' : '国际服'}`, '替换方案保持不变；点「一键替换」写进这个游戏。', 5000);
  } catch (e) { fail(e); }
  S.serverBusy = false;
  if (S.state) renderServer(S.state);
}

/* ------------------------------------------------------------------ 配置方案 */
async function loadProfiles() {
  try { renderProfiles((await api('/api/profiles')).profiles); } catch (e) { fail(e); }
}
function renderProfiles(list) {
  S.profiles = list || [];
  const box = $('#profList');
  if (!S.profiles.length) {
    box.innerHTML = '<div class="prof-empty">还没有保存过配置。在上面填个名字，点「保存当前配置」。</div>';
    return;
  }
  box.innerHTML = S.profiles.map((p) => `
    <div class="prof-item${p.current ? ' cur' : ''}" data-name="${esc(p.name)}">
      <div class="prof-main">
        <div class="prof-name">${esc(p.name)}${p.current ? '<span class="badge">当前</span>' : ''}</div>
        <div class="prof-sum" title="${esc(p.summary)}">${esc(p.time)} · ${esc(p.summary)}</div>
      </div>
      <div class="prof-acts">
        <button class="btn btn-sm btn-violet" type="button" data-act="load"${p.current ? ' disabled' : ''}>载入</button>
        <button class="btn btn-sm btn-ghost" type="button" data-act="save" title="用现在的方案和设置覆盖这份配置">覆盖保存</button>
        <button class="btn btn-sm btn-ghost" type="button" data-act="export" title="存成文件，可以发给别人或换电脑时导入">导出</button>
        <button class="btn btn-sm btn-danger-ghost" type="button" data-act="delete">删除</button>
      </div>
    </div>`).join('');
}
async function profileAct(action, name, extra) {
  const r = await api('/api/profiles', Object.assign({ action, name }, extra || {}));
  if (r.state) onState(r.state);
  if (r.profiles) renderProfiles(r.profiles);
  return r;
}
async function onProfileClick(e) {
  const b = e.target.closest('button[data-act]');
  if (!b) return;
  const name = b.closest('.prof-item').dataset.name;
  const act = b.dataset.act;
  try {
    if (act === 'load') {
      await profileAct('load', name);
      toast('ok', `已载入配置「${name}」`, '方案和设置已经换好，点「一键替换」写进游戏。', 6000);
      S.homes = null;
      avatarInit();          // 乐园小人只在打开工具时读一次，换了配置要重新读
    } else if (act === 'save') {
      await profileAct('save', name);
      toast('ok', `已覆盖保存「${name}」`);
    } else if (act === 'delete') {
      if (!confirm(`删除配置「${name}」？\n只删这份保存的配置，不影响游戏和现在的方案。`)) return;
      await profileAct('delete', name);
    } else if (act === 'export') {
      const r = await api('/api/profiles', { action: 'export', name });
      if (window.SvApp && (window.SvApp.share || window.SvApp.copy)) {
        if (r.path) {
          toast('ok', '已导出配置', `已存到手机「下载」文件夹：${r.name}（可直接发给别人或传到电脑导入）`, 9000);
        } else if (r.text && window.SvApp.share) {
          window.SvApp.share(r.text);
          toast('warn', '没能存到「下载」文件夹', '已改为调起分享配置内容（可保存成 .json 后导入）', 7000);
        } else if (r.text && window.SvApp.copy && window.SvApp.copy(r.text)) {
          toast('warn', '没能存到「下载」文件夹', '已改为复制配置内容到剪贴板', 7000);
        } else {
          toast('err', '导出配置失败', '没能存到手机「下载」文件夹');
        }
        return;
      }
      const blob = new Blob([JSON.stringify(r.file, null, 1)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `影之诗工具箱配置-${name}.json`;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    }
  } catch (err) { fail(err); }
}
async function onProfileSave() {
  const inp = $('#profName');
  const name = inp.value.trim();
  if (!name) { inp.focus(); toast('warn', '先给这份配置起个名字'); return; }
  if ((S.profiles || []).some((p) => p.name === name) && !confirm(`已经有叫「${name}」的配置了，要覆盖它吗？`)) return;
  try {
    await profileAct('save', name);
    inp.value = '';
    toast('ok', `已保存配置「${name}」`);
  } catch (e) { fail(e); }
}
async function onProfileFile(e) {
  const f = e.target.files && e.target.files[0];
  e.target.value = '';
  if (!f) return;
  try {
    const file = JSON.parse(await f.text());
    await profileAct('import', '', { file });
    toast('ok', '已导入配置', '在列表里点「载入」使用它。');
  } catch (err) { fail(err instanceof SyntaxError ? new Error('文件内容不是配置文件') : err); }
}

/* ------------------------------------------------------------------ 主页插画 */
function pairKey(list) { return JSON.stringify((list || []).map((p) => [p.target, p.source, p.fx]).sort()); }      // fx 只有卡背有（特效亮度）
// 主页插画名字：有同名插画时后面带「 #编号」（2026-12-11，同 wbName，见 dupNames）
function homeName(id) {
  const h = (S.homes || []).find((x) => x.id === String(id));
  return !h ? String(id) : dupNames(S.homes).has(h.name) ? `${h.name} #${h.id}` : h.name;
}
function renderHomeBar(st) {
  const sel = st.homeSwaps || [], done = st.homeApplied || [];
  const sum = $('#homeSum');
  if (!sel.length && !done.length) sum.textContent = '把你装备的主页插画显示成其它任意一张';
  else if (pairKey(sel) === pairKey(done)) sum.innerHTML = doneText(st, 'home', sel.length, '组');
  else if (!sel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已选 ${sel.length} 组</span> · 点「一键替换」生效`;
  $('#btnHome').disabled = !st.game.ok || !!st.task;
  $('#dotHome').hidden = pairKey(sel) === pairKey(done);
}

async function openHomes() {
  S.homeSel = ((S.state && S.state.homeSwaps) || []).map((p) => ({ target: p.target, source: p.source }));
  S.homePick = { a: [], b: '', slot: 'a' };
  $('#homeSearch').value = '';
  if (!S.homes) {
    try { S.homes = (await listApi('/api/homes')).homes; } catch (e) { fail(e); return; }
  }
  renderHomes();
  softFocus($('#homeSearch'));
}

function homeVoice(id) { const h = (S.homes || []).find((x) => x.id === String(id)); return !!(h && h.voice); }
function renderHomes() {
  const pk = S.homePick;
  const slotA = $('#homeSlotA'), slotB = $('#homeSlotB');
  slotA.classList.toggle('active', pk.slot === 'a');
  slotA.classList.toggle('filled', pk.a.length > 0);
  slotA.querySelector('b').textContent = !pk.a.length ? '点下面的插画（可多选）'
    : pk.a.length === 1 ? homeName(pk.a[0]) : `已选 ${pk.a.length} 张`;
  slotB.classList.toggle('active', pk.slot === 'b');
  slotB.classList.toggle('filled', !!pk.b);
  slotB.querySelector('b').textContent = pk.b ? homeName(pk.b) : '点下面的插画';
  const ok = pk.a.filter((x) => x !== pk.b);
  $('#homeAdd').disabled = !ok.length || !pk.b;
  // 复核 2026-12-11：各页加入按钮统一叫「加入方案」，和主战者换皮、一代主战者页一样
  $('#homeAdd').textContent = ok.length > 1 && pk.b ? `加入方案（${ok.length} 组）` : '加入方案';
  $('#homePairs').innerHTML = S.homeSel.map((p, i) => {
    const borrow = !homeVoice(p.target) && homeVoice(p.source);
    return `<span class="home-pair">${esc(homeName(p.target))} → ${esc(homeName(p.source))}${borrow ? '<em class="home-borrow" title="原插画没有语音，替换后直接播放来源插画的语音和台词">借用语音</em>' : ''}<button type="button" data-del="${i}" title="移除">×</button></span>`;
  }).join('');
  const q = $('#homeSearch').value.trim();
  const all = S.homes || [];
  const list = all.filter((h) => !q || h.name.includes(q) || h.id.includes(q));
  const appliedMap = new Map(((S.state && S.state.homeApplied) || []).map((p) => [p.target, p.source]));
  const selMap = new Map(S.homeSel.map((p) => [p.target, p.source]));
  const dup = dupNames(all);                           // 按全部插画算，不按搜索结果
  $('#homeGrid').innerHTML = list.length ? list.map((h) => {
    const src = selMap.get(h.id);
    const badge = !src ? '' : appliedMap.get(h.id) === src ? '<i class="face-mark">已生效</i>'
      : '<i class="face-mark" title="已在方案中，点右边「一键替换」后写入游戏">待应用</i>';
    return `<button type="button" class="home-tile${pk.a.includes(h.id) ? ' is-a' : ''}${pk.b === h.id ? ' is-b' : ''}" data-id="${h.id}"${h.downloaded ? '' : ' disabled title="这张主页插画还没下载"'}>
      <img src="/img/home/${h.id}" alt="" loading="lazy" data-err="hide">${badge}${h.voice ? '<i class="home-vo">语音</i>' : ''}${dup.has(h.name) ? `<span class="dup-l">${dupNameHtml(h.name, h.id)}</span>` : `<span>${esc(h.name)}</span>`}</button>`;
  }).join('')
    : '<div class="plan-empty">没有找到这张插画</div>';
  $('#homeCount').textContent = `已选 ${S.homeSel.length} 组 / 共 ${all.length} 张`;
}

async function saveHomes() {
  try {
    onState(await api('/api/home_swaps', { pairs: S.homeSel }));
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 卡背 */
// 有的卡背名字一样（两张「影之诗：超凡世界」图案也几乎一样；一代的静态和动态版同名）：动态的标「动态」，还分不出的标编号
let sleeveNameSrc = null, sleeveNameMap = new Map();
function sleeveNamesOf(list) {
  const cnt = new Map(), hit = (k) => cnt.set(k, (cnt.get(k) || 0) + 1);
  const key = (x) => JSON.stringify([x.name, !!x.anim]);
  for (const x of list) { hit(x.name); hit(key(x)); }
  return new Map(list.map((x) => [x.id, cnt.get(x.name) < 2 ? x.name
    : x.name + (x.anim && !x.name.includes('动态') ? '（动态）' : '') + (cnt.get(key(x)) > 1 ? `（${x.id.replace(/^c1_/, '')}）` : '')]));
}
function sleeveName(id) {
  if (S.sleeves !== sleeveNameSrc) { sleeveNameSrc = S.sleeves; sleeveNameMap = sleeveNamesOf(S.sleeves || []); }
  return sleeveNameMap.get(String(id)) || String(id);
}
function renderSleeveBar(st) {
  const sel = st.sleeves || [], done = st.sleevesApplied || [];
  const sum = $('#sleeveSum');
  if (!sel.length && !done.length) sum.textContent = '把你装备的卡背显示成其它任意一个';
  else if (pairKey(sel) === pairKey(done)) sum.innerHTML = doneText(st, 'sleeve', sel.length, '组');
  else if (!sel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已选 ${sel.length} 组</span> · 点「一键替换」生效`;
  $('#btnSleeve').disabled = !st.game.ok || !!st.task;
  $('#dotSleeve').hidden = pairKey(sel) === pairKey(done);
  renderSleeve1(st);
  const sleevePane = $('#pane-sleeve');
  if (!S.sleeves && sleevePane && !sleevePane.hidden && !S.sleevesLoading) {
    // 刚导入/换了一代卡背数据包：重新读卡背列表
    S.sleevesLoading = true;
    listApi('/api/sleeve_list').then((r) => { S.sleeves = r.sleeves; renderSleeves(); })
      .catch(fail).finally(() => { S.sleevesLoading = false; });
  }
}

function renderSleeve1(st) {
  const pk = st && st.sleeve1;
  $('#sleeve1Text').textContent = pk
    ? `已导入一代卡背数据包：${pk.count} 个一代卡背（${Math.round(pk.size / 1048576)} MB），可以选在「换成」`
    : '还没有导入一代卡背数据包（.svsleeve 文件）：导入后一代（怀旧服）的卡背也能选在「换成」';
  $('#sleeve1Import').textContent = pk ? '换一个数据包…' : '导入一代卡背…';
  const c1 = $('#sleeveGen').querySelector('option[value="c1"]');
  c1.textContent = pk ? `只看一代卡背（${pk.count}）` : '只看一代卡背（需先导入数据包）';
  const key = JSON.stringify(pk || null);
  if (S.sleeve1Seen !== undefined && S.sleeve1Seen !== key) S.sleeves = null;   // 换了数据包：重新读卡背列表
  S.sleeve1Seen = key;
}

// 一格一个按钮的大列表（卡背两千多个）：点选一下只换有变化的几格，不整页重建（整页重建每点一下要卡 0.15 秒）。
// src 是列表的来源数据，换了新的一份（重新读取、导入）就整页重建；筛选后数目变了、变化太多也整页重建
function setTiles(el, src, tiles, empty) {
  const old = el._tiles;
  if (old && tiles.length && el._tilesSrc === src && old.length === tiles.length && el.children.length === tiles.length) {
    const diff = [];
    for (let i = 0; i < tiles.length && diff.length <= 60; i++) if (old[i] !== tiles[i]) diff.push(i);
    if (diff.length <= 60) {
      for (const i of diff) el.children[i].outerHTML = tiles[i];
      el._tiles = tiles;
      return;
    }
  }
  el.innerHTML = tiles.length ? tiles.join('') : empty;
  el._tiles = tiles; el._tilesSrc = src;
}
async function openSleeves() {
  $('#sleeveGrid')._tiles = null;
  S.sleeveSel = ((S.state && S.state.sleeves) || []).map((p) => ({ target: p.target, source: p.source }));
  S.sleevePick = { a: [], b: '', slot: 'a' };
  $('#sleeveSearch').value = '';
  renderSleeve1(S.state);
  if (!S.sleeves) {
    try { S.sleeves = (await listApi('/api/sleeve_list')).sleeves; } catch (e) { fail(e); return; }
  }
  renderSleeves();
  softFocus($('#sleeveSearch'));
}

function renderSleeves() {
  const pk = S.sleevePick;
  const slotA = $('#sleeveSlotA'), slotB = $('#sleeveSlotB');
  slotA.classList.toggle('active', pk.slot === 'a');
  slotA.classList.toggle('filled', pk.a.length > 0);
  slotA.querySelector('b').textContent = !pk.a.length ? '点下面的卡背（可多选）'
    : pk.a.length === 1 ? sleeveName(pk.a[0]) : `已选 ${pk.a.length} 个`;
  slotB.classList.toggle('active', pk.slot === 'b');
  slotB.classList.toggle('filled', !!pk.b);
  slotB.querySelector('b').textContent = pk.b ? sleeveName(pk.b) : '点下面的卡背';
  const ok = pk.a.filter((x) => x !== pk.b);
  $('#sleeveAdd').disabled = !ok.length || !pk.b;
  $('#sleeveAdd').textContent = ok.length > 1 && pk.b ? `加入方案（${ok.length} 组）` : '加入方案';   // 统一叫「加入方案」（复核 2026-12-11）
  $('#sleevePairs').innerHTML = S.sleeveSel.map((p, i) => `<span class="home-pair"${sfxCan(p.source) ? ` data-fx="${esc(p.source)}" title="点一下看预览、调特效亮度"` : ''}>${esc(sleeveName(p.target))} → ${esc(sleeveName(p.source))}${sfxCan(p.source) && sfxLevelOf(p.source) !== 100 ? `（特效 ${sfxLevelOf(p.source)}%）` : ''}<button type="button" data-del="${i}" title="移除">×</button></span>`).join('');
  const q = $('#sleeveSearch').value.trim();
  const animOnly = $('#sleeveAnimOnly').checked;
  const gen = $('#sleeveGen').value;          // '' 全部 / 'wb' 二代 / 'c1' 一代
  const all = S.sleeves || [];
  const list = all.filter((x) => (!q || x.name.includes(q) || (x.nameJp || '').includes(q) || x.id.includes(q) || (x.cat || '').includes(q))
    && (!animOnly || x.anim) && (!gen || (gen === 'mod' ? !!x.mod : (gen === 'c1') === !!x.classic && !x.mod)));
  const used = new Set(S.sleeveSel.map((p) => p.target));
  setTiles($('#sleeveGrid'), S.sleeves, list.map((x) => `<button type="button" class="home-tile sleeve-tile${pk.a.includes(x.id) ? ' is-a' : ''}${pk.b === x.id ? ' is-b' : ''}" data-id="${x.id}"${x.downloaded ? '' : ' disabled title="这个卡背还没下载"'} title="${esc(x.name)}${x.nameJp ? '（日文名：' + esc(x.nameJp) + '）' : ''}（${x.id}${x.cat ? ' · ' + esc(x.cat) : ''}）">
      <img src="${x.mod ? esc(x.thumbUrl || '') : '/img/sleeve/' + x.id}" alt="" loading="lazy" data-err="hide">${used.has(x.id) ? '<i class="face-mark">已换</i>' : ''}${x.anim || x.classic || x.mod ? `<i class="home-vo${x.classic || x.mod ? ' gen-c1' : ''}">${[x.classic && '一代', x.mod && 'Mod', x.anim && '动态'].filter(Boolean).join(' · ')}</i>` : ''}<span>${esc(sleeveName(x.id))}</span></button>`),
    `<div class="plan-empty">${gen === 'c1' && !all.some((x) => x.classic) ? '还没有导入一代卡背数据包：点上面的「导入一代卡背…」'
      : gen === 'mod' && !all.some((x) => x.mod) ? '还没有导入卡背 Mod：点上面的「导入卡背 Mod…」' : '没有找到这个卡背'}</div>`);
  const nC1 = all.filter((x) => x.classic || x.mod).length;
  $('#sleeveGen').querySelector('option[value="wb"]').textContent = `只看二代卡背（${all.length - nC1}）`;
  $('#sleeveCount').textContent = `已选 ${S.sleeveSel.length} 组 · 显示 ${list.length} / ${all.length}`;
  renderSleeveFx();
}

async function saveSleeves() {
  try {
    onState(await api('/api/sleeves', { pairs: S.sleeveSel }));
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 手机版诊断 */
async function openDiag() {
  $('#diagOverlay').hidden = false;
  $('#diagText').textContent = '正在生成诊断报告，大约要十几秒…';
  $('#diagSub').textContent = '只读取信息，不会改动任何文件。';
  $('#diagShare').hidden = !(window.SvApp && window.SvApp.share);
  $('#diagCopy').disabled = $('#diagShare').disabled = true;
  try {
    const r = await api('/api/diag', {});
    $('#diagText').textContent = r.text;
    $('#diagSub').textContent = `已生成，另存了一份：${r.path}。点「复制」或「分享」发给帮你排查的人。`;
  } catch (e) {
    $('#diagText').textContent = '生成失败：' + (e.message || e);
  }
  $('#diagCopy').disabled = $('#diagShare').disabled = false;
}
