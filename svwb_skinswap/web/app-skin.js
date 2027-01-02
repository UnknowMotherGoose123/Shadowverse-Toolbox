'use strict';
/* app-skin.js：主战者换皮：皮肤列表、两侧选择、预览、替换方案、操作区。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 皮肤列表 */
async function loadSkins(ver) {
  S.skinsVer = ver;
  const seq = S.skinsSeq = (S.skinsSeq || 0) + 1;
  try {
    const d = await api('/api/skins');
    if (seq !== S.skinsSeq) return;               // 等的时候又读了一次（换了目录）：这份是旧的
    S.skinsVer = d.ver;
    S.thumbVer = d.thumbVer || 0;
    S.skins = d.skins || [];
    S.byId = new Map(S.skins.map((s) => [s.id, s]));
    if (S.a && !S.byId.has(S.a)) S.a = null;
    if (S.b && !S.byId.has(S.b)) S.b = null;
    applyUrlParams();
    renderClassBar();
    renderGrid();
    renderSlots();
    renderPlan();
    loadPreview();
    // 一代主战者页在皮肤列表加载完之前打开过（比如工具启动时停在这一页），当时拿到的可放皮肤是空的：重新取一次
    if (S.tab === 'classic' && S.state && S.state.classic && S.state.classic.pack) openClassic();
  } catch (e) {
    if (seq !== S.skinsSeq) return;
    S.skinsVer = -1;
    fail(e);
  }
}

/* 主战者图片地址（2026-12-11 复核）：带上后端的缩略图版本号。导入别处的替换记录、一键还原原版后同一张图的内容变了，
   /img/<kind>/<id> 有 24 小时浏览器缓存，地址不变就会接着显示替换后的旧图。Mod / 别处替换的另加参数，和原版那份分开缓存。
   复核 2026-12-11 第二轮：不只缩略图，头像（icon）、立绘（art）、进化图（evo/evosuper）也走这里，
   免得网格换成了原版、右侧槽位和方案列表里同一个主战者还是旧图 */
function imgSrc(kind, id) {
  const s = S.byId && S.byId.get(String(id));
  const q = [];
  if (S.thumbVer) q.push(`v=${S.thumbVer}`);
  if (s && s.mod) q.push('mod=1');
  else if (s && s.elsewhere) q.push('ew=1');
  return `/img/${kind}/${id}${q.length ? `?${q.join('&')}` : ''}`;
}
function thumbSrc(id) { return imgSrc('thumb', id); }

/* 地址栏参数（?a=1202&b=1203&cls=3）：方便直接打开某一组，只在首次加载时生效 */
let urlParamsUsed = false;
function applyUrlParams() {
  if (urlParamsUsed) return;
  urlParamsUsed = true;
  const q = new URLSearchParams(location.search);
  const a = q.get('a'), b = q.get('b'), cls = q.get('cls');
  if (a && S.byId.has(a)) S.a = a;
  if (b && S.byId.has(b) && b !== S.a) S.b = b;
  if (cls) S.cls = cls === 'all' ? 'all' : Number(cls);
  if (S.a) setActive('b');
}

function matchText(s, q) {
  if (!q) return true;
  return [s.name, s.nameJp, s.id, s.cv, s.cvEn, s.clsName].some((v) => v && String(v).toLowerCase().includes(q));
}
function matchQuick(s) {
  if (S.quick.has('deluxe') && !s.deluxe) return false;
  if (S.quick.has('voice') && !s.hasVoice) return false;
  if (S.quick.has('evolve') && !s.hasEvolve) return false;
  if (S.quick.has('evopoint') && !s.hasEvoPoint) return false;
  return true;
}
function filtered() {
  const q = S.q.trim().toLowerCase();
  const all = S.skins.filter((s) => matchQuick(s) && matchText(s, q));
  const list = S.cls === 'all' ? all : all.filter((s) => s.cls === S.cls);
  // 选完「我装备的」会自动切到同职业：这时搜别的职业的皮肤，以前只显示「没有符合条件的皮肤」，像是没有这个皮肤
  S.clsWiden = !!q && !list.length && all.length > 0;
  return S.clsWiden ? all : list;
}

function renderClassBar() {
  const q = S.q.trim().toLowerCase();
  const pool = S.skins.filter((s) => matchQuick(s) && matchText(s, q));
  const present = new Set(S.skins.map((s) => s.cls));
  const bar = $('#classBar');
  bar.innerHTML = '';
  CLASSES.forEach((c, i) => {
    if (c.cls !== 'all' && !present.has(c.cls)) return;
    const n = c.cls === 'all' ? pool.length : pool.filter((s) => s.cls === c.cls).length;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'cchip' + (S.cls === c.cls ? ' on' : '');
    b.dataset.cls = c.cls;
    if (c.color) b.style.setProperty('--cc', c.color);
    b.title = i < 9 ? `快捷键 ${i}` : '';
    b.setAttribute('aria-pressed', S.cls === c.cls);
    b.innerHTML = `<svg class="ico"><use href="#${c.icon}"/></svg>${esc(c.name)}<span class="n">${n}</span>`;
    bar.appendChild(b);
  });
}

function renderSkeleton() {
  const g = $('#grid');
  if (g.dataset.skeleton) return;
  g.dataset.skeleton = '1';
  g.innerHTML = Array.from({ length: 18 }, () => '<div class="skeleton"></div>').join('');
  $('#empty').hidden = true;
}

function planTargets() { return new Set((S.state ? S.state.plan : []).map((p) => p.target)); }

/* 重名区分（2026-12-11）：游戏原版就有重名的皮肤（伽蓝 1004/1334、埃斯佩兰莎 1006/1316），
   用了第三方 Mod 或换皮后名字也可能撞（名字来自游戏主数据），界面上写成「芙莉莲 → 芙莉莲」分不出是哪两个。
   只在「整份列表里（不是筛选结果）」有同名时才带编号，不重名的地方保持原样，免得到处是编号。
   按列表对象缓存：列表重新拉取（换了新数组）时自动重算。 */
const _dupMemo = new WeakMap();
function dupNames(list) {
  if (!list) return new Set();
  let d = _dupMemo.get(list);
  if (!d) {
    const n = new Map();
    for (const x of list) n.set(x.name, (n.get(x.name) || 0) + 1);
    d = new Set([...n].filter(([, c]) => c > 1).map(([k]) => k));
    _dupMemo.set(list, d);
  }
  return d;
}
function skinDup(id) { const s = S.byId && S.byId.get(String(id)); return !!s && dupNames(S.skins).has(s.name); }
/* 名字 + 灰色小编号的 HTML；外层元素要加 dup-l 类（名字太长时只省略名字，编号始终露出来） */
function dupNameHtml(name, id) { return `<em class="nm-t">${esc(name)}</em><small class="dup-id">#${esc(String(id))}</small>`; }

function renderGrid() {
  if (!S.skins.length) return;
  const g = $('#grid');
  delete g.dataset.skeleton;
  const list = filtered();
  const inPlan = planTargets();
  const frag = document.createDocumentFragment();
  const dup = dupNames(S.skins);                       // 按全部皮肤算，不按筛选结果
  for (const s of list) {
    const b = document.createElement('button');
    b.type = 'button';
    const pickingB = S.active === 'b';
    const disabled = pickingB && !s.downloaded;
    b.className = 'skin' + (S.a === s.id ? ' sel-a' : '') + (S.b === s.id ? ' sel-b' : '') + (!s.downloaded ? ' nodl' : '') + (disabled ? ' disabled' : '') + (inPlan.has(s.id) ? ' in-plan' : '');
    b.dataset.id = s.id;
    b.style.setProperty('--cc', CLS_COLOR[s.cls] || 'var(--c0)');
    b.setAttribute('role', 'option');
    b.setAttribute('aria-selected', S.a === s.id || S.b === s.id);
    b.title = `${s.name}（${s.nameJp}）\n${s.clsName} · ID ${s.id}${s.cv ? '\n声优：' + s.cv : ''}${!s.downloaded ? '\n未下载到本地' : ''}`;
    const feats = [];
    if (s.deluxe) feats.push('<span class="gold" title="豪华版（有豪华进化演出）"><svg class="ico"><use href="#i-crown"/></svg></span>');
    if (s.hasVoice) feats.push('<span title="有语音"><svg class="ico"><use href="#i-voice"/></svg></span>');
    if (s.hasEvolve) feats.push('<span title="有进化演出"><svg class="ico"><use href="#i-evo"/></svg></span>');
    if (s.hasEvoPoint) feats.push('<span title="有进化点插图"><svg class="ico"><use href="#i-orb"/></svg></span>');
    let tag = '';
    if (S.a === s.id) tag = '<span class="tag tag-a">我装备的</span>';
    else if (S.b === s.id) tag = '<span class="tag tag-b">换成</span>';
    else if (!s.downloaded) tag = '<span class="tag tag-dl">未下载</span>';
    else if (inPlan.has(s.id)) tag = '<span class="tag tag-plan">方案中</span>';
    b.innerHTML = `<img class="thumb" loading="lazy" decoding="async" alt="" src="${thumbSrc(s.id)}">` +
      `<span class="shade"></span><span class="feats">${feats.join('')}</span>${tag}` +
      // 重名皮肤：立绘左下角贴一个小编号（电脑版卡片底栏只放得下名字；手机版名字下面本来就有编号，样式里隐藏这个）
      (dup.has(s.name) ? `<span class="dup-badge" title="有同名皮肤，用编号区分">#${s.id}</span>` : '') +
      `<span class="info"><span class="nm">${esc(s.name)}</span>${s.mod ? '<span class="mod-tag" title="这个皮肤的文件被改过、工具里没有替换记录（可能是别的 Mod），显示的是改过的样子">Mod</span>' : s.elsewhere ? '<span class="mod-tag mod-tag-ew" title="本工具之前替换过这个皮肤，记录在另一个文件夹里，显示的是替换后的样子；点顶部「导入之前的替换记录」后显示原版">别处替换</span>' : ''}<span class="sub"><span class="cl">${esc(s.clsName)}</span><span class="id">#${s.id}</span></span></span>`;
    const img = b.firstChild;
    img.addEventListener('error', () => {
      const ph = document.createElement('span');
      ph.className = 'ph';
      ph.textContent = (s.name || '?').slice(0, 1);
      img.replaceWith(ph);
    }, { once: true });
    frag.appendChild(b);
  }
  g.innerHTML = '';
  g.appendChild(frag);
  $('#empty').hidden = list.length > 0;
  $('#resultCount').textContent = `${list.length} / ${S.skins.length} 个皮肤`;
  renderSameClassHint();
}

function renderSameClassHint() {
  let el = $('#sameClass');
  const show = S.clsWiden || (S.autoClass && S.active === 'b' && S.cls !== 'all');
  if (!show) { if (el) el.remove(); return; }
  if (!el) {
    el = document.createElement('span');
    el.id = 'sameClass';
    el.className = 'same-class';
    $('.quickbar').insertBefore(el, $('#resultCount'));
  }
  const c = CLASSES.find((x) => x.cls === S.cls);
  if (innerWidth > 720) {                   // 电脑：短短一句放在职业那一行末尾（旁边就有「全部」可点），不挤搜索框
    el.textContent = S.clsWiden ? '已改搜全部职业' : '已自动选同职业';
    el.title = S.clsWiden ? `「${c ? c.name : ''}」里没有符合的，列出的是全部职业里的` : `换成同职业的皮肤最常见，所以先只列「${c ? c.name : ''}」；想看别的点「全部」`;
    $('#classBar').appendChild(el);
    return;
  }
  el.innerHTML = `${S.clsWiden ? '已改搜全部职业' : `已切到同职业：${esc(c ? c.name : '')}`}<button type="button" id="showAll">显示全部</button>`;
  $('#showAll').onclick = () => setClass('all');
}

function setClass(cls) {
  S.cls = cls;
  S.autoClass = false;
  savePrefs();
  renderClassBar();
  renderGrid();
  $('#gridWrap').scrollTop = 0;
}

/* ------------------------------------------------------------------ 选择两侧 */
function setActive(slot) {
  S.active = slot;
  $('#slotA').classList.toggle('is-active', slot === 'a');
  $('#slotB').classList.toggle('is-active', slot === 'b');
  const p = $('#pickingHint');
  p.classList.toggle('b', slot === 'b');
  const a = S.a && S.byId.get(S.a);
  $('#grid').dataset.pick = slot;
  $('#pickingText').textContent = slot === 'a'
    ? '第 1 步：点选「我装备的」皮肤（游戏里正在用的那个）'
    : `第 2 步：点选「换成」的皮肤${a ? ` · 「${wbName(a.id)}」将显示为它` : ''}`;
  renderGrid();
  renderPicker();
}

function pick(id) {
  const s = S.byId.get(id);
  if (!s) return;
  if (S.active === 'a') {
    if (S.b === id) S.b = null;
    S.a = id;
    if (!S.b) {
      if (S.q) { S.q = ''; $('#search').value = ''; renderClassBar(); }      // 第 ① 步搜的字留着，第 ② 步的列表里就只剩它自己
      if (S.cls === 'all' || S.cls !== s.cls) { S.cls = s.cls; S.autoClass = true; renderClassBar(); }
      setActive('b');
      $('#gridWrap').scrollTop = 0;
      scrollToEl($('.browser'));                 // 手机：回到列表顶部，开始第 2 步
    } else {
      setActive('a');
      setMStep('review');                        // 手机：两边都有了，去确认页
    }
  } else {
    if (!s.downloaded) { toast('warn', '这个皮肤还没下载到本地', '先在游戏里查看一次该皮肤让它下载，再回来选择。'); return; }
    if (S.a === id) { toast('warn', '两侧不能是同一个皮肤', '请选一个不同的皮肤来显示。'); return; }
    S.b = id;
    renderGrid();
    setMStep('review');                          // 手机：第 2 步选完，去确认页
  }
  renderSlots();
  loadPreview();
}

function renderSlots() {
  for (const k of ['a', 'b']) {
    const id = S[k];
    const s = id && S.byId.get(id);
    const slot = $(k === 'a' ? '#slotA' : '#slotB');
    const img = $(k === 'a' ? '#artA' : '#artB');
    slot.style.setProperty('--cc', s ? (CLS_COLOR[s.cls] || 'var(--c0)') : 'transparent');
    $(k === 'a' ? '#emptyA' : '#emptyB').hidden = !!s;
    if (s) {
      const url = imgSrc('art', id);
      if (img.dataset.id !== id || img.getAttribute('src') !== url) {   // 换了人或图片版本号变了都重新载
        img.hidden = false;
        img.dataset.id = id;
        img.onerror = () => { img.hidden = true; };
        img.src = url;
        img.style.animation = 'none';
        void img.offsetWidth;
        img.style.animation = '';
      }
      $(k === 'a' ? '#nameA' : '#nameB').textContent = s.name;
      $(k === 'a' ? '#metaA' : '#metaB').innerHTML = `<b>${esc(s.clsName)}</b> · #${s.id}${s.cv ? ' · ' + esc(s.cv) : ''}`;
    } else {
      img.hidden = true;
      img.removeAttribute('src');
      delete img.dataset.id;
      $(k === 'a' ? '#nameA' : '#nameB').textContent = '未选择';
      $(k === 'a' ? '#metaA' : '#metaB').textContent = k === 'a' ? '会被替换的那个' : '模型、语音、字幕的来源';
    }
  }
  renderPicker();
  if (S.state) renderRightPanel(S.state);
}

/* ------------------------------------------------------------------ 电脑版选择卡（A 版界面） */
const PART_SHORT = { model: '模型', vs: '对战立绘', evolve: '进化演出', evo_point: '进化点插图', battle_ui: '战斗界面',
  portrait: '头像与卡组', voice: '语音', sfx: '音效', other: '其他', subtitle: '字幕与名字', home: '主页插画' };
function renderPicker() {
  if (!$('#pickCard')) return;
  for (const k of ['a', 'b']) {
    const K = k.toUpperCase();
    const id = S[k];
    const s = id && S.byId.get(id);
    const slot = $('#pslot' + K);
    slot.classList.toggle('is-active', S.active === k);
    slot.classList.toggle('filled', !!s);
    slot.style.setProperty('--cc', s ? (CLS_COLOR[s.cls] || 'var(--c0)') : 'transparent');
    const img = $('#pav' + K);
    if (s) {
      const url = imgSrc('icon', id);
      if (img.getAttribute('src') !== url) { img.dataset.id = id; img.hidden = false; img.onerror = () => { img.hidden = true; }; img.src = url; }
    } else { img.hidden = true; img.removeAttribute('src'); delete img.dataset.id; }
    $('#ptag' + K).textContent = (k === 'a' ? '① 我装备的' : '② 换成') + (S.active === k ? ' · 点下面的皮肤' : '');
    $('#pname' + K).textContent = s ? s.name : (k === 'a' ? '点下面的皮肤' : '未选择');
    $('#pmeta' + K).textContent = s
      ? [s.clsName, s.deluxe ? '豪华版' : '', s.hasVoice ? '有语音' : '', '#' + s.id].filter(Boolean).join(' · ')
      : (k === 'a' ? '游戏里正在用的那个' : '模型、语音、字幕的来源');
  }
  const p = S.preview && S.previewKey === `${S.a}>${S.b}` ? S.preview : null;
  const chips = $('#ppChips'), add = $('#pAdd'), note = $('#ppNote');
  const edit = $('#ppEdit');
  if (!p) {
    const loading = S.a && S.b;
    $('#ppLbl').textContent = '③ 替换部位';
    chips.innerHTML = `<span class="pp-hint">${loading ? '<span class="spinner sm"></span>正在分析会替换哪些资源…' : '选好两边的皮肤后，这里列出会替换哪些部位'}</span>`;
    $('#ppAll').hidden = true;
    edit.hidden = true;
    $('#pParts').classList.add('pp-collapsed');     // 还没选好时那句提示也只占一行
    note.hidden = true;
    add.disabled = true;
    add.dataset.again = '';
    $('#pAddText').textContent = '加入方案';
    return;
  }
  const on = p.categories.filter((c) => !S.off.has(c.key));
  const pn = S.previewNotes || { notes: [], hi: 0 };
  // 2026-12-11：1366×768 笔记本上，一排部位开关 + 两三行说明把皮肤网格挤得只剩一行半。
  // 默认只显示一行摘要（大多数人不改部位），点「修改」才展开开关和说明；换一组皮肤时重新收起（见 loadPreview）
  // 复核 2026-12-11：有要紧说明（金色那几条，比如「战斗边框会一起勾选」「主页插画会保持原样」）时默认展开——
  // 电脑版右侧不显示 #keepNote，收起时这些说明完全看不到；只有普通说明时才收成「· N 条说明」
  const open = !!S.ppOpen && p.categories.length > 0;       // 默认收成一行；要紧的说明（金色）收起时也直接显示在下面
  $('#pParts').classList.toggle('pp-collapsed', !open);
  edit.hidden = !p.categories.length;
  edit.textContent = open ? '收起' : '修改';
  edit.setAttribute('aria-expanded', String(open));
  if (!open) {
    $('#ppLbl').textContent = '③ 替换部位';
    const n = p.categories.length;
    const nm = (c) => esc(PART_SHORT[c.key] || c.label);
    let sum;
    if (!n) sum = '没有能替换的部位';
    else if (on.length === n) sum = `全部 ${n} 项`;
    else if (!on.length) sum = '一项都没选';
    else if (on.length <= 2) sum = `${on.map(nm).join('、')}（${on.length}/${n} 项）`;
    else sum = `${on.slice(0, 2).map(nm).join('、')} 等 ${on.length} 项（共 ${n} 项）`;
    // 收起时说明文字也藏起来；有要紧的说明（金色那几条）时在摘要后面提一句，免得没人点开
    const rest = pn.notes.length - pn.hi;
    const tip = rest > 0 ? `<em class="pp-sum-tip">· ${rest} 条说明</em>` : '';
    chips.innerHTML = `<span class="pp-sum">${sum}</span>${tip}`;
    $('#ppAll').hidden = true;
    note.hidden = !pn.hi;
    note.innerHTML = pn.notes.slice(0, pn.hi).map((t) => `<div class="hi">${esc(t)}</div>`).join('');
  } else {
    $('#ppLbl').textContent = `③ 替换部位 ${on.length}/${p.categories.length}`;
    chips.innerHTML = p.categories.map((c) => {
      const off = S.off.has(c.key);
      return `<button type="button" class="pp-chip${off ? '' : ' on'}" data-key="${c.key}" aria-pressed="${!off}" title="${esc(c.label)}：${c.count} 项${c.missing ? `（另有 ${c.missing} 项无对应位置）` : ''}\n${off ? '点一下：替换这部分' : '点一下：不替换这部分'}">`
        + `${off ? '' : '<svg class="ico"><use href="#i-check"/></svg>'}${esc(PART_SHORT[c.key] || c.label)}</button>`;
    }).join('');
    const allOn = on.length === p.categories.length;
    $('#ppAll').hidden = false;
    $('#ppAll').textContent = allOn ? '全不选' : '全选';
    $('#ppAll').dataset.all = allOn ? '0' : '1';
    note.hidden = !pn.notes.length;
    note.innerHTML = pn.notes.map((t, i) => `<div${i < pn.hi ? ' class="hi"' : ''}>${esc(t)}</div>`).join('');
  }
  const exists = planEntry(p.target);
  const parts = selectedParts(p);
  const same = !!(exists && exists.source === p.source && sameParts(exists.parts, parts));
  const none = p.categories.length > 0 && !on.length;
  add.disabled = none;
  add.dataset.again = same ? '1' : '';
  $('#pAddText').textContent = none ? '至少选一个部位' : same ? '再换一组' : exists ? '更新这一组' : '加入方案';
  add.querySelector('use').setAttribute('href', same ? '#i-plus' : exists ? '#i-swap' : '#i-plus');
}

/* ------------------------------------------------------------------ 电脑版右栏：替换方案（A 版界面） */
/* 上次替换时没换成的项（后台 state.failed：{组名: 原因}）。界面各处都从这里查，别再各写各的「已生效」 */
const FAIL_PRE = { customcard: ['customcard:'], card1: ['customcard:'], stage: ['stage:', 'stageswap:'], home: ['home:'], sleeve: ['sleeve:'], style: ['cards'], art: ['cards'], face: ['cards'], skin: ['skin:'], classic: ['skin:'], mods: ['skin:'] };
function failedOf(st, tab) {
  const own = { skin: st.plan, classic: classicPlan(st), mods: st.modPlan }[tab];      // 这三种的组名一样，按目标分开
  const ids = own && new Set((own || []).map((x) => `skin:${x.target}`));
  if (tab === 'customcard' || tab === 'card1') {            // 两页的组名一样，按图是不是来自一代数据包分开
    const mine = ccPart(st.customCards, tab === 'card1');
    return Object.entries(st.failed || {}).filter(([k]) => k.startsWith('customcard:') && k.slice(11) in mine).map(([, why]) => why);
  }
  return Object.entries(st.failed || {}).filter(([k]) => (ids ? ids.has(k) : (FAIL_PRE[tab] || []).some((p) => k.startsWith(p)))).map(([, why]) => why);
}
/* 各页顶上那句「N 张已生效」：有没换成的就分开说 */
function doneText(st, tab, n, unit) {
  const bad = failedOf(st, tab);
  if (!bad.length) return `<span class="on">${n} ${unit}已生效</span>`;
  const okN = Math.max(0, n - bad.length);
  return `${okN ? `<span class="on">${okN} ${unit}已生效</span> · ` : ''}${bad.length} ${unit}没换成：${esc(bad[0])}`;
}
function rpStatus(ok, st, why) {
  if (ok && why) return `<em class="rs redo" title="${esc(why)}">没换成</em>`;
  // 需要重做一次的原因只在上面的状态卡里说一遍（#rpStat）：以前只要有一处要重做，每一条都标「需重新替换」，像是全坏了
  if (!ok) return '<em class="rs wait">未应用</em>';
  return '<em class="rs ok" title="已生效"><svg class="ico"><use href="#i-check"/></svg></em>';
}
function rpFeatures(st) {
  const n = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
  const dot = (id) => { const d = $(id); return !!d && !d.hidden; };
  const card = [], other = [];
  const push = (arr, tab, icon, title, cnt, dotId) => {
    const wait = dot(dotId);
    if (!cnt && !wait) return;
    arr.push({ tab, icon, title: cnt ? title : title.replace(/\s*\d+.*$/, '') + ' · 已全部取消', ok: !wait, cnt });
  };
  const sl = st.sleeves || [];
  push(card, 'art', 'i-cardplus', `卡面异画 ${n(st.cardArt)} 张${n(st.foilScenes) ? ` · 普卡闪卡（${foilFmt(st.foilScenes)}）` : ''}${n(st.cardSetfx) ? ` · 入场特效 ${n(st.cardSetfx)} 张` : ''}`,
    n(st.cardArt) + n(st.foilScenes) + n(st.cardSetfx), '#dotArt');
  push(card, 'face', 'i-swap', `卡面互换 ${n(st.cardFaces)} 张`, n(st.cardFaces), '#dotFace');
  const nC1 = n(ccPart(st.customCards, true)), nCc = n(st.customCards) - nC1;
  push(card, 'card1', 'i-history', `一代卡面 ${nC1} 张`, nC1, '#dotCard1');
  push(card, 'customcard', 'i-image', `自定义卡面 ${nCc} 张`, nCc, '#dotCustomCard');
  const nSty = n(st.cardStyle), nGold = n(st.frameGoldCards);
  push(card, 'style', 'i-frame', nSty || !nGold ? `卡牌风格 ${nSty} 张${nGold ? ` · 暗金框 ${nGold} 张` : ''}` : `卡牌风格 · 暗金框 ${nGold} 张`,
    nSty + nGold, '#dotStyle');
  // 2026-12-11：选了联动风格却没下载数据包，替换后这几张保持原版，以前这里照样显示「已生效」。改成标出要处理，点这行去卡牌风格页
  const xm = xMissing(st), sf = card.find((f) => f.tab === 'style');
  if (sf && xm.ids.length) {
    // 复核 2026-12-11：标题的张数只算能换上的，缺包的单独在右边警告里说，两边加起来才是选了的总数
    const okN = nSty - xm.ids.length;
    sf.title = okN > 0 ? `卡牌风格 ${okN} 张${nGold ? ` · 暗金框 ${nGold} 张` : ''}` : `卡牌风格${nGold ? ` · 暗金框 ${nGold} 张` : ''}`;
    sf.warn = `${xm.ids.length} ${xm.short}`;
    sf.warnTip = `${xm.names.join('、')} 选的是联动风格，${xm.have ? '现有的联动风格数据包里没有这些风格' : '还没有下载联动风格数据包'}，替换时会保持原版。`
      + `点这里到卡牌风格页${xm.have ? '重新' : ''}下载`;
  }
  push(card, 'name', 'i-pen', `卡牌改名 ${n(st.names)} 张`, n(st.names), '#dotName');
  push(card, 'sleeve', 'i-layers', sl.length === 1 && S.sleeves ? `卡背 ${sleeveName(sl[0].target)} → ${sleeveName(sl[0].source)}` : `卡背 ${sl.length} 个`, sl.length, '#dotSleeve');
  push(other, 'home', 'i-home', `主页插画 ${n(st.homeSwaps)} 张`, n(st.homeSwaps), '#dotHome');
  push(other, 'mods', 'i-puzzle', `第三方 Mod ${n(st.modPlan)} 组`, n(st.modPlan), '#dotMods');
  {
    const a = n(st.stages), b = n(st.stageSwaps);
    const t = [a ? `战场背景 ${a} 个场地` : '', b ? `场景互换 ${b} 个场地` : ''].filter(Boolean).join(' · ') || '战场背景';
    push(other, 'stage', 'i-image', t, a + b, '#dotStage');
  }
  {
    // 2026-12-15 登录界面：用了自己的图，或者还原成原版但游戏里还是改过的，都列一行
    const t = st.titleScreen || {};
    const mode = t.mode || 'off', wait = titleDirty(st);
    if (t.ok && t.customOk && (mode !== 'off' || wait)) {
      const title = mode === 'off' ? '登录界面 · 还原成原版' : '登录界面 · 自己的图';
      const f = { tab: 'title', icon: 'i-image', title, ok: !wait, cnt: mode !== 'off' ? 1 : 0 };
      if (mode === 'custom' && !t.hasImage) { f.warn = '还没选图片'; f.warnTip = '点这里到登录界面页选一张图片'; }
      other.push(f);
    }
  }
  {
    const p = petCfg(st);
    if (p.ok && (p.id || p.pending)) other.push({ tab: 'pet', icon: 'i-orb', title: p.id ? `伙伴显示${petName(p.id) ? ` · ${petName(p.id)}` : ''}` : '伙伴显示 · 已关闭', ok: !p.pending, cnt: p.id ? 1 : 0 });
  }
  const av = st.avatar || [], avd = st.avatarApplied || [];
  const avWait = JSON.stringify(av) !== JSON.stringify(avd);
  if (av.length || avWait) other.push({ tab: 'avatar', icon: 'i-user', title: av.length ? `乐园小人 ${av.length} 个` : '乐园小人 · 已全部取消', ok: !avWait, cnt: av.length });
  for (const f of card.concat(other)) {
    const bad = f.ok && !f.warn ? failedOf(st, f.tab) : [];
    if (bad.length) { f.warn = `${bad.length} 项没换成`; f.warnTip = [...new Set(bad)].join('；'); }
  }
  return { card, other };
}
/* 每组换皮、一代主战者和游戏里的是不是一样（部位、边框、进化动画都算）。右栏和新界面的队列都用它，两处才不会各说各的 */
function planDone(st) {
  const sig = (x) => `${x.target}>${x.source}>${JSON.stringify(x.parts || null)}`;
  const evoOk = !!(st.classic && st.classic.evoSupported !== false);
  const cSig = (p) => `${p.target}>${p.source}>${p.frame !== false}>${evoOk ? p.evo1 === true : ''}`;
  const applied = new Set(st.applied.map(sig)), cApplied = new Set(classicApplied(st).map(cSig));
  // 二代换皮每一组也能选「一代进化动画」（进化卡牌放左上角）：开关状态和已替换进游戏的名单不一致时算未应用
  const evOn = new Set(st.swapEvo1 || []), evDone = new Set(st.evoApplied || []);
  return {
    skin: (x) => applied.has(sig(x)) && (!evoOk || evOn.has(x.target) === evDone.has(x.target)),
    classic: (p) => cApplied.has(cSig(p)),
  };
}
function renderRightPanel(st) {
  const body = $('#rpBody');
  if (!body || !st) return;
  const tab = S.tab || 'skin';
  const cpl = classicPlan(st), cap = classicApplied(st);
  const evoOk = !!(st.classic && st.classic.evoSupported !== false);
  const done = planDone(st);
  const { card, other } = rpFeatures(st);
  const evOn = new Set(st.swapEvo1 || []);
  // 「N 项未应用」：换皮每组算一项（不管在哪一页、列出来还是收成一行，数字都一样）；
  // 2026-12-11 修：以前换皮页以外的页面，逐组列表和收起的那一行各算了一次（1 组显示「2 项未应用」）
  let wait = 0;
  const waitNames = [];
  const sec = (title, n, inner) => `<div class="rp-sec"><div class="rp-sec-h"><span>${title}</span><b>${n}</b></div>${inner}</div>`;
  const line = (f) => {
    if (!f.ok && !f.noCount) { wait++; waitNames.push(f.title.replace(/\s*\d+.*$/, '').replace(/ · .*/, '')); }
    // 有问题（联动风格缺数据包）时状态位显示问题本身：不管应用没应用，不下载数据包这几张都换不上；没应用的照样算进「N 项未应用」
    const status = f.warn ? `<em class="rs redo">${esc(f.warn)}</em>` : rpStatus(f.ok, st);
    return `<button type="button" class="rp-line${f.warn ? ' warn' : ''}" data-go="${f.tab}"${f.warnTip ? ` title="${esc(f.warnTip)}"` : ''}><svg class="ico"><use href="#${f.icon}"/></svg><span class="rp-line-t">${esc(f.title)}</span>${status}<svg class="ico rp-go"><use href="#i-arrow"/></svg></button>`;
  };
  const out = [];
  // 方案行的「名字 → 名字」（2026-12-11）：每边名字后面跟小号灰色编号，名字太长只省略名字，编号和箭头不被挤掉。
  // 换皮这组不管重不重名都带编号（这里最容易混，比如「芙莉莲 → 芙莉莲」）；一代那组只在二代皮肤重名时带
  const rpSide = (name, id) => `<span class="rp-nm"><span>${esc(name)}</span>${id != null ? `<small class="rp-id">#${esc(String(id))}</small>` : ''}</span>`;
  // 放不下一行时箭头和右边的名字一起换到第二行（2026-12-14：以前挤在一行，1400 宽窗口里四个字的名字都只剩「拉…」）
  const rpPair = (l, r) => `<b class="rp-pair">${l}<span class="rp-r"><i>→</i>${r}</span></b>`;
  // 主战者换皮：在换皮页完整列出，其它页收成一行
  const skinRows = st.plan.map((x) => {
    const A = S.byId.get(x.target), B = S.byId.get(x.source);
    const ok = done.skin(x);
    if (!ok) { wait++; waitNames.push(A ? A.name : x.target); }   // 每组算一次；收起的那一行（skinLine）不再另算
    const ps = partsSummary(x.parts) || '全部部位';
    const evBit = evoOk ? `<label class="mini-switch" title="打开：用一代的进化动画，随从进化时放大的卡牌放到左上角（不挡主战者的脸）；关掉：用二代的进化动画，卡牌照原样放在中间。改完点「一键替换」生效"><input type="checkbox" data-ev-s="${x.target}"${evOn.has(x.target) ? ' checked' : ''}><span class="switch-track"><span class="switch-thumb"></span></span>进化卡牌放左上角</label>` : '';
    const cur = tab === 'skin' && S.a === x.target && S.b === x.source;
    return `<div class="rp-item${cur ? ' cur' : ''}" data-skin="${x.target}" data-s="${x.source}" tabindex="0" title="点一下：在上面打开这一组">
      <span class="rp-avs"><img src="${imgSrc('icon', x.target)}" alt="" data-err="hide"><img src="${imgSrc('icon', x.source)}" alt="" data-err="hide"></span>
      <span class="rp-txt">${rpPair(rpSide(A ? A.name : x.target, A ? x.target : null), rpSide(B ? B.name : x.source, B ? x.source : null))}<small><span title="${esc(ps)}">${esc(ps)}</span>${evBit}</small></span>
      ${rpStatus(ok, st, (st.failed || {})[`skin:${x.target}`])}
      <button type="button" class="rp-x" data-del-skin="${x.target}" title="从方案中移除" aria-label="移除"><svg class="ico"><use href="#i-close"/></svg></button></div>`;
  });
  const removed = st.applied.filter((x) => !st.plan.some((p) => p.target === x.target && p.source === x.source));
  if (!st.plan.length && removed.length) { wait++; skinRows.push(`<div class="rp-note">方案已清空，游戏里仍有 ${removed.length} 组换皮生效中，点「一键替换」撤销。</div>`); }
  const skinLine = (st.plan.length || removed.length)
    ? { tab: 'skin', icon: 'i-crown', title: st.plan.length ? `主战者换皮 ${st.plan.length} 组` : '主战者换皮 · 已全部取消', ok: st.plan.every(done.skin) && !removed.length, noCount: true } : null;
  if (tab === 'skin' && skinRows.length) out.push(sec('主战者换皮', st.plan.length, skinRows.join('')));
  // 一代主战者
  let classicLine = null;
  if (cpl.length || cap.length) {
    const fr = S.classicFrame || new Set();
    const rows = cpl.map((p, i) => {
      const ok = done.classic(p);
      if (!ok) { wait++; waitNames.push(wbName(p.target, true)); }
      const frame = p.frame !== false;
      const frBit = tab === 'classic' && fr.has(p.target)
        ? `<label class="mini-switch" title="带一代边框（战斗边框、进化点框）。改完点「一键替换」生效"><input type="checkbox" data-fr-c="${i}"${frame ? ' checked' : ''}><span class="switch-track"><span class="switch-thumb"></span></span>带边框</label>`
        : `<span>${fr.has(p.target) ? (frame ? '带边框' : '不带边框') : '只换人物'}</span>`;
      const evo1 = p.evo1 === true;
      const evBit = !evoOk ? '' : tab === 'classic'
        ? `<label class="mini-switch" title="打开：用一代的进化动画，随从进化时放大的卡牌放到左上角（不挡主战者的脸）；关掉：用二代的进化动画，卡牌照原样放在中间。改完点「一键替换」生效"><input type="checkbox" data-ev-c="${i}"${evo1 ? ' checked' : ''}><span class="switch-track"><span class="switch-thumb"></span></span>一代进化动画</label>`
        : ` · <span>${evo1 ? '一代进化动画' : '二代进化动画'}</span>`;
      return `<div class="rp-item" data-classic="${i}">
        <span class="rp-avs"><img src="${imgSrc('icon', p.target)}" alt="" data-err="hide"><img class="c1" src="/classic/head/${p.source}.webp" alt="" data-err="hide"></span>
        <span class="rp-txt">${rpPair(rpSide(wbName(p.target, true), skinDup(p.target) ? p.target : null), rpSide('一代 ' + classicName(p.source), null))}<small>${frBit}${evBit}</small></span>
        ${rpStatus(ok, st, (st.failed || {})[`skin:${p.target}`])}
        <button type="button" class="rp-x" data-del-c="${i}" title="从方案中移除" aria-label="移除"><svg class="ico"><use href="#i-close"/></svg></button></div>`;
    });
    if (!cpl.length) { wait++; rows.push('<div class="rp-note">一代主战者已全部取消，点「一键替换」恢复原样。</div>'); }
    if (tab === 'classic') out.push(sec('一代主战者', cpl.length, rows.join('')));
    else classicLine = { tab: 'classic', icon: 'i-history', title: cpl.length ? `一代主战者 ${cpl.length} 位` : '一代主战者 · 已全部取消', ok: cpl.length > 0 && cpl.every((p) => done.classic(p)) && cap.length === cpl.length, noCount: true };
    if (cpl.some((p) => !(S.classicById || {})[p.source]) && !S.classicLoading && st.classic && st.classic.pack) loadClassicMeta();
  }
  const heads = [tab !== 'skin' ? skinLine : null, classicLine].filter(Boolean);
  const mainBad = [...failedOf(st, 'skin'), ...failedOf(st, 'classic')].length;
  for (const f of heads) {
    const bad = f.ok ? failedOf(st, f.tab) : [];
    if (bad.length) { f.warn = `${bad.length} 组没换成`; f.warnTip = [...new Set(bad)].join('；'); }
  }
  const here = card.concat(other).filter((f) => f.tab === tab);       // 当前这一页的方案放最前面，不用往下翻
  if (here.length) out.unshift(sec('这一页', here.reduce((a, f) => a + (f.cnt || 0), 0), here.map(line).join('')));
  if (heads.length) out.push(sec('主战者', st.plan.length * (tab !== 'skin') + cpl.length * (tab !== 'classic'), heads.map(line).join('')));
  const c2 = card.filter((f) => f.tab !== tab), o2 = other.filter((f) => f.tab !== tab);
  if (c2.length) out.push(sec('卡牌', c2.reduce((a, f) => a + (f.cnt || 0), 0), c2.map(line).join('')));
  if (o2.length) out.push(sec('其他', o2.length, o2.map(line).join('')));
  if (!out.length) out.push('<div class="rp-empty"><svg class="ico"><use href="#i-list"/></svg><b>还没有替换方案</b><span>在左边选好「我装备的」和「换成」，点「加入方案」。卡牌、主页插画等在各自的页面里设置。</span></div>');
  const html = out.join('');
  if (html !== S.rpHtml) { S.rpHtml = html; body.innerHTML = html; }
  const badge = $('#rpBadge');
  const any = st.plan.length || cpl.length || card.length || other.length || removed.length || cap.length;
  const redo = !!(st.health && st.health.need && !st.dirty);
  const warnN = card.concat(other).filter((f) => f.warn).length + mainBad;   // 2026-12-11：联动风格缺数据包时别再显示「全部已生效」
  badge.hidden = true;
  const stat = $('#rpStat');
  stat.hidden = !any;
  const mode = wait || redo ? 'todo' : warnN ? 'warn' : 'ok';
  const ip = st.incPlan;
  const est = ip && (ip.mode === 'inc' ? ip.est : ip.estFull);
  const why = waitNames.length ? `${[...new Set(waitNames)].slice(0, 3).join('、')}${new Set(waitNames).size > 3 ? ' 等' : ''}` : (st.health && st.health.reason) || '';
  const statHtml = mode === 'ok' ? '<b>全部已生效</b><small>启动游戏就能看到效果</small>'
    : mode === 'warn' ? `<b>${warnN} 项需要处理</b><small>点下面标黄的那一行</small>`
      : `<b>${wait ? `${wait} 项改动还没写进游戏` : '需要重新替换一次'}</b><small title="${esc(why)}">${esc(why)}${est ? ` · 约 ${fmtSecs(est)}` : ''}</small>`;
  if (stat.dataset.k !== mode + statHtml) {
    stat.dataset.k = mode + statHtml;
    stat.className = `rp-stat ${mode}`;
    stat.innerHTML = `<span class="rp-stat-i"><svg class="ico"><use href="#${mode === 'ok' ? 'i-check' : mode === 'warn' ? 'i-warn' : 'i-bolt'}"/></svg></span><span class="rp-stat-t">${statHtml}</span>`;
  }
  badge.className = 'rp-badge' + (wait ? ' wait' : redo || warnN ? ' redo' : ' ok');
  badge.innerHTML = `<i></i>${wait ? `${wait} 项未应用` : redo ? '需要重新替换' : warnN ? `${warnN} 项需要处理` : '全部已生效'}`;
}
async function setSwapEvo(target, on) {
  try { onState(await api('/api/swap_evo', { target, on })); } catch (e) { fail(e); }
}
async function loadClassicMeta() {
  S.classicLoading = true;
  try {
    const d = await listApi('/api/classic');
    S.classic = d.leaders;
    S.classicById = Object.fromEntries(d.leaders.map((L) => [L.id, L]));
    S.classicTargets = new Set(d.targets);
    S.classicSpecial = new Set(d.special || []);
    S.classicFrame = new Set([...(d.frameTargets || []), ...(d.addTargets || [])]);
    S.classicAdd = new Set(d.addTargets || []);
    S.rpHtml = '';
    if (S.state) renderRightPanel(S.state);
  } catch (e) { /* 右栏只是显示名字，取不到就显示编号 */ } finally { S.classicLoading = false; }
}
/* fn 改一份一代方案的副本。返回存没存成 */
function rpClassicEdit(fn) {
  return queued(async () => {
    const old = classicPlan(S.state).map((p) => ({ target: p.target, source: p.source, frame: p.frame !== false, evo1: p.evo1 === true }));
    const pairs = old.map((p) => ({ ...p }));
    fn(pairs);
    const show = (x) => { S.classicSel = x; if (S.tab === 'classic' && S.classicPick && $('#classicGrid')) renderClassic(); };
    show(pairs);
    try { onState(await api('/api/classic/plan', { pairs })); return true; } catch (e) { show(old); fail(e); return false; }
  });
}
/* 撤销删除：放回原来的位置 */
function putBack(list, item, at) {
  const out = list.filter((x) => x.target !== item.target);
  out.splice(Math.min(at, out.length), 0, item);
  return out;
}

/* 左侧菜单的数量角标：有方案就显示数量，有没应用的改动时变成主题色 */
function renderSideCounts(st) {
  const n = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
  const cnt = { skin: st.plan.length, classic: classicPlan(st).length, avatar: n(st.avatar), art: n(st.cardArt), face: n(st.cardFaces),
    customcard: n(ccPart(st.customCards, false)), card1: n(ccPart(st.customCards, true)), style: n(st.cardStyle), name: n(st.names), sleeve: n(st.sleeves), home: n(st.homeSwaps), mods: n(st.modPlan), stage: n(st.stages) + n(st.stageSwaps) };
  const sig = (x) => `${x.target}>${x.source}>${JSON.stringify(x.parts || null)}`;
  const skinWait = !!st.dirty && JSON.stringify(st.plan.map(sig).sort()) !== JSON.stringify(st.applied.map(sig).sort());
  const dotOf = { classic: '#dotClassic', art: '#dotArt', face: '#dotFace', customcard: '#dotCustomCard', card1: '#dotCard1', style: '#dotStyle', name: '#dotName', sleeve: '#dotSleeve', home: '#dotHome', mods: '#dotMods', stage: '#dotStage' };
  $$('#tabs .tab-n').forEach((b) => {
    const k = b.dataset.n, v = cnt[k] || 0;
    const d = dotOf[k] && $(dotOf[k]);
    const w = k === 'skin' ? skinWait : k === 'avatar' ? JSON.stringify(st.avatar || []) !== JSON.stringify(st.avatarApplied || []) : !!(d && !d.hidden);
    b.hidden = !v;
    b.textContent = v > 99 ? '99+' : String(v);
    b.classList.toggle('wait', w);
  });
}

/* ------------------------------------------------------------------ 预览 */
async function loadPreview() {
  const { a, b } = S;
  if (!a || !b) {
    $('#preview').hidden = true;
    $('#previewLoading').hidden = true;
    S.preview = null;
    S.previewKey = '';
    renderPicker();
    return;
  }
  const key = `${a}>${b}`;
  if (key === S.previewKey && S.preview) { renderPreview(); return; }
  if (key !== S.previewKey) S.ppOpen = null;      // 换了一组：「替换部位」回到默认（一行摘要，有要紧说明时展开）（2026-12-11）
  S.previewKey = key;
  const seq = ++S.previewSeq;
  $('#preview').hidden = true;
  $('#previewLoading').hidden = false;
  S.preview = null;
  renderPicker();
  try {
    const p = await api(`/api/preview?target=${encodeURIComponent(a)}&source=${encodeURIComponent(b)}`);
    if (seq !== S.previewSeq) return;
    S.preview = p;
    S.openCat = null;
    S.off = initialOff(p);
    renderPreview();
  } catch (e) {
    if (seq === S.previewSeq) { $('#previewLoading').hidden = true; S.previewKey = ''; renderPicker(); fail(e); }
  }
}

/* 选择替换哪些部分：S.off = 取消勾选的类别 key（默认全选） */
function allParts() { return (S.state && S.state.parts) || []; }
function planEntry(target) { return S.state ? S.state.plan.find((x) => x.target === target) : null; }
function offFromParts(parts) {
  if (!parts) return new Set();
  return new Set(allParts().filter((k) => !parts.includes(k)));
}
function initialOff(p) {
  const e = planEntry(p.target);
  return e && e.source === p.source ? offFromParts(e.parts) : new Set();
}
function selectedParts(p) {
  // 只把预览里出现的类别算作“取消勾选”；全选时返回 null（= 全部替换）
  const off = [...S.off].filter((k) => p.categories.some((c) => c.key === k));
  if (!off.length) return null;
  return allParts().filter((k) => !off.includes(k));
}
/* 有些部分游戏是按同一个编号加载的，勾选时要联动：
   frameLink：原皮肤没有专属边框 → 战斗界面、进化点插图一起换；evolveFrames：换进化演出会连带换这两项 */
const FRAME_KEYS = ['battle_ui', 'evo_point'];
function togglePart(k, on) {
  const set = (x, v) => { if (v) S.off.delete(x); else S.off.add(x); };
  set(k, on);
  const ev = (S.preview && S.preview.evolve) || {};
  if (ev.frameLink && FRAME_KEYS.includes(k)) FRAME_KEYS.forEach((x) => set(x, on));
  if (ev.evolveFrames) {
    if (k === 'evolve' && on) FRAME_KEYS.forEach((x) => set(x, true));
    if (FRAME_KEYS.includes(k) && !on) set('evolve', false);
  }
}
function sameParts(x, y) {
  const norm = (v) => (v ? [...v].sort() : null);
  return JSON.stringify(norm(x)) === JSON.stringify(norm(y));
}
function partsSummary(parts) {
  if (!parts) return '';
  const names = { model: '模型', vs: '对战立绘', evolve: '进化演出', evo_point: '进化点插图', battle_ui: '战斗界面',
    portrait: '头像与卡组', voice: '语音', sfx: '音效', other: '其他', subtitle: '字幕与名字' };
  const off = allParts().filter((k) => !parts.includes(k));
  if (!parts.length) return '一项都不换';
  return parts.length <= off.length ? '只换' + parts.map((k) => names[k] || k).join('、')
    : '不换' + off.map((k) => names[k] || k).join('、');
}

function renderPreview() {
  const p = S.preview;
  if (!p) return;
  const A = S.byId.get(p.target), B = S.byId.get(p.source);
  $('#previewLoading').hidden = true;
  $('#preview').hidden = false;
  const chosen = p.categories.filter((c) => !S.off.has(c.key)).reduce((n, c) => n + c.count, 0);
  const offN = p.categories.filter((c) => S.off.has(c.key)).length;
  $('#previewTotal').innerHTML = `共 <b>${chosen}</b> 项会被替换${offN ? `<span style="color:var(--text3)"> · ${offN} 部分不换</span>` : ''}${p.missing ? `<span style="color:var(--text3)"> · ${p.missing} 项无对应位置</span>` : ''}`;

  // 进化点插图对比
  const evo = $('#evoCompare');
  const hasEvo = B && B.hasEvoPoint;
  evo.hidden = !hasEvo;
  if (hasEvo) {
    const setImg = (el, url) => { el.hidden = false; el.onerror = () => { el.hidden = true; }; el.src = url; };
    setImg($('#evoA'), imgSrc('evo', p.target));
    setImg($('#evoSA'), imgSrc('evosuper', p.target));
    setImg($('#evoB'), imgSrc('evo', p.source));
    setImg($('#evoSB'), imgSrc('evosuper', p.source));
  }

  const cats = $('#cats');
  const allOn = p.categories.every((c) => !S.off.has(c.key));
  cats.innerHTML = `<div class="cats-head"><span>要替换的部分</span><button type="button" class="cats-all" data-all="${allOn ? 0 : 1}">${allOn ? '全不选' : '全选'}</button></div>`
    + p.categories.map((c) => {
      const off = S.off.has(c.key);
      return `<span class="cat${S.openCat === c.key ? ' on' : ''}${off ? ' off' : ''}" data-key="${c.key}">`
        + `<button type="button" class="cat-chk" data-key="${c.key}" role="checkbox" aria-checked="${!off}" title="${off ? '点一下：替换这部分' : '点一下：不替换这部分'}"><svg class="ico"><use href="#i-check"/></svg></button>`
        + `<button type="button" class="cat-lbl" data-key="${c.key}" title="查看包含哪些资源">${esc(c.label)} <b>${c.count}</b>${c.missing ? `<span class="miss">+${c.missing}</span>` : ''}</button></span>`;
    }).join('');
  renderCatDetail();

  const keep = $('#keepNote');
  const notes = [];
  const ev = p.evolve || {};
  let hi = 0;
  if (ev.frameLink && A && B) {
    notes.push(`「${wbName(A.id)}」本身没有专属战斗边框：战斗边框和进化点插图会直接用「${wbName(B.id)}」的原生资源，`
      + `游戏按同一个编号加载它们，所以这两项会一起勾选${ev.deluxe ? '；勾选进化演出也会连带换上它们' : ''}。`);
    hi = 1;
  } else if (ev.deluxe && B) {
    notes.push(`豪华进化演出、进化点插图、进化音效与战斗边框：直接使用「${wbName(B.id)}」的原生资源。`);
    hi = 1;
  }
  if (ev.evolveFrames && !ev.frameLink) {
    notes.push('进化演出和战斗边框、进化点插图由游戏按同一个编号加载：换进化演出会连带换掉这两项。');
  }
  if (p.categories.some((c) => c.key === 'model' && c.items.some((it) => it.status === 'merge'))) {
    notes.push('进化时人物的动作和随动作出现的特效由模型自己播放，归在“主战者模型”里，跟模型一起替换。');
  }
  if (p.homeUnavail && A && B) {
    notes.push(`「${wbName(B.id)}」没有对应的默认主页插画，「${wbName(A.id)}」的主页插画会保持原样；想换主页插画请到左侧「主页插画」选项卡单独选一张。`);
  }
  if (p.keep && p.keep.length && A && B) {
    notes.push(`另有 ${p.keep.length} 项是「${wbName(A.id)}」独有、「${wbName(B.id)}」没有对应的资源，会保持原样。`);
  }
  notes.push('模型或图片比原文件大时，会自动适当降低纹理分辨率以放进原文件。');
  keep.hidden = !notes.length;
  keep.innerHTML = notes.map((t, i) => `<div${i < hi ? ' style="color:var(--gold-hi)"' : ''}>${esc(t)}</div>`).join('');
  S.previewNotes = { notes: notes.slice(0, -1), hi };      // 电脑版选择卡下面只显示要紧的几条（去掉最后那条通用说明）

  const exists = planEntry(p.target);
  const parts = selectedParts(p);
  const same = !!(exists && exists.source === p.source && sameParts(exists.parts, parts));
  const none = p.categories.length > 0 && p.categories.every((c) => S.off.has(c.key));
  const btn = $('#btnAdd');
  btn.innerHTML = none ? '<svg class="ico"><use href="#i-close"/></svg>至少选一个要替换的部分'
    : same ? '<svg class="ico"><use href="#i-check"/></svg>已在方案中'
      : exists ? '<svg class="ico"><use href="#i-swap"/></svg>更新方案中的这一组'
        : '<svg class="ico"><use href="#i-plus"/></svg>加入方案';
  btn.disabled = same || none;
  renderPicker();
}

function renderCatDetail() {
  const d = $('#catDetail');
  const p = S.preview;
  const c = p && p.categories.find((x) => x.key === S.openCat);
  if (!c) { d.hidden = true; d.innerHTML = ''; return; }
  d.hidden = false;
  const st = {
    replace: '',
    native: '<span class="st add">直接用来源原生资源</span>',
    merge: '<span class="st add">并入模型一起替换</span>',
    skip: '<span class="st">原皮肤无此项，保持原样</span>',
    missing: '<span class="st missing">来源未下载</span>',
    target_missing: '<span class="st missing">原皮肤这项未下载</span>',
  };
  d.innerHTML = c.items.map((it) => c.key === 'subtitle'
    ? `<div class="row"><span class="k">${esc(it.name.replace(/_\d+$/, '').replace(/^ET_/, '').replace(/^LSPT_N/, '名字').replace(/^LSPT_C/, '声优').replace(/^LSPT_I/, '介绍'))}</span><span class="v" title="${esc(it.text)}">${esc(it.text)}</span></div>`
    : `<div class="row"><span class="v" title="${esc(it.name)}">${esc(base(it.name))}</span>${st[it.status] || ''}</div>`).join('');
}

/* ------------------------------------------------------------------ 方案 */
function newPair() {
  S.a = null; S.b = null;
  S.q = ''; $('#search').value = '';
  if (S.autoClass) { S.cls = 'all'; S.autoClass = false; }
  renderClassBar();
  renderSlots();
  loadPreview();
  setActive('a');
  $('#gridWrap').scrollTop = 0;
  setMStep('pick');
  scrollToEl($('.browser'));
}

/* 删掉、清空以后给一次反悔的机会：提示条上带「撤销」，9 秒内点了就恢复原来的选择 */
function undoToast(title, text, undo) {
  delete S.toastSeen[`ok|${title}|${text || ''}`];
  const el = toast('ok', title, text, 9000);
  if (!el) return;
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'toast-undo';
  b.textContent = '撤销';
  b.addEventListener('click', (e) => { e.stopPropagation(); el.click(); undo(); });
  el.appendChild(b);
}

/* edit(现在的方案) 返回新方案。返回存没存成 */
function savePlan(edit, okMsg) {
  return queued(async () => {
    try {
      onState(await api('/api/plan', { plan: edit(S.state.plan) }));
      if (okMsg) toast('ok', okMsg[0], okMsg[1]);
      return true;
    } catch (e) { fail(e); return false; }
  });
}

function addToPlan() {
  const p = S.preview;
  if (!p || !S.state) return;
  const parts = selectedParts(p);
  const item = { target: p.target, source: p.source };
  if (parts) item.parts = [...parts].sort();
  const note = parts ? `（${partsSummary(parts)}）` : '';
  savePlan((plan) => plan.filter((x) => x.target !== p.target).concat([item]), ['已加入方案', `「${wbName(p.target)}」将显示为「${wbName(p.source)}」${note}。`
    + (isPhone() ? '点底部的「一键替换」生效。' : '点「一键替换」生效。')]).then((saved) => {
    if (!saved) return;
    renderPreview();
    if (isPhone()) {
      // 手机：留在确认页看方案；两侧清空，点「再选一组」回第 1 页
      S.a = null; S.b = null;
      renderSlots();
      loadPreview();
      setActive('a');
      scrollToEl($('.stage'));
    }
  });
}

function renderPlan() {
  const st = S.state;
  if (!st) return;
  const list = $('#planList');
  const sig = (x) => `${x.target}>${x.source}>${JSON.stringify(x.parts || null)}`;
  const applied = new Set(st.applied.map(sig));
  $('#planEmpty').hidden = st.plan.length > 0;
  $('#dirtyTag').hidden = !st.dirty;
  const evoOk = !!(st.classic && st.classic.evoSupported !== false);
  const evOn = new Set(st.swapEvo1 || []), evDone = new Set(st.evoApplied || []);
  list.innerHTML = st.plan.map((x) => {
    const A = S.byId.get(x.target), B = S.byId.get(x.source);
    const ok = applied.has(sig(x)) && (!evoOk || evOn.has(x.target) === evDone.has(x.target));
    const ps = partsSummary(x.parts);
    const evBit = evoOk ? `<div class="plan-evo"><label class="mini-switch" title="打开：用一代的进化动画，随从进化时放大的卡牌放到左上角（不挡主战者的脸）；关掉：用二代的进化动画，卡牌照原样放在中间。改完点「一键替换」生效"><input type="checkbox" data-ev-s="${x.target}"${evOn.has(x.target) ? ' checked' : ''}><span class="switch-track"><span class="switch-thumb"></span></span>进化卡牌放左上角</label></div>` : '';
    return `<div class="plan-row" data-t="${x.target}" data-s="${x.source}" tabindex="0" title="点击在右边查看这一组">
      <img class="av a" src="${imgSrc('icon', x.target)}" alt="" data-err="hide">
      <span class="nm">${esc(A ? A.name : x.target)}<small>#${x.target}</small></span>
      <svg class="ico to"><use href="#i-arrow"/></svg>
      <img class="av b" src="${imgSrc('icon', x.source)}" alt="" data-err="hide">
      <span class="nm">${esc(B ? B.name : x.source)}<small>#${x.source}${ps ? ` · <span class="parts" title="${esc(ps)}">${esc(ps)}</span>` : ''}</small></span>
      ${ok && (st.failed || {})[`skin:${x.target}`] ? `<span class="pill pill-wait" title="${esc(st.failed[`skin:${x.target}`])}">没换成</span>` : ok ? '<span class="pill pill-ok"><svg class="ico"><use href="#i-check"/></svg>已生效</span>' : '<span class="pill pill-wait">待应用</span>'}
      <button class="rm" type="button" title="从方案中移除" aria-label="移除"><svg class="ico"><use href="#i-close"/></svg></button>${evBit}
    </div>`;
  }).join('');
  // 还有已生效但已从方案移除的
  const removed = st.applied.filter((x) => !st.plan.some((p) => p.target === x.target && p.source === x.source));
  if (removed.length && st.plan.length === 0) {
    list.innerHTML = `<div class="plan-empty" style="color:var(--warn)">方案已清空，但游戏里仍有 ${removed.length} 组替换生效中。点右下角的按钮即可撤销。</div>`;
    $('#planEmpty').hidden = true;
  }
  renderPlanSummary(st);
}

const FOIL_SC_NAMES = { battle: '战斗中', deck: '牌组', collection: '收藏详情' };
function foilFmt(sc) { return (sc || []).map((k) => FOIL_SC_NAMES[k] || k).join('/'); }

/* 右边折叠成一项的「替换方案」：一行概要，点开在左边看详情 */
function planSumParts(st) {
  const n = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
  const parts = [];
  if (st.plan.length) parts.push(`换皮 ${st.plan.length} 组`);
  if (n(st.cardArt)) parts.push(`异画 ${n(st.cardArt)} 张`);
  if (n(st.foilScenes)) parts.push(`普卡闪卡（${foilFmt(st.foilScenes)}）`);
  if (n(st.cardStyle)) parts.push(`风格 ${n(st.cardStyle)} 张`);
  if (n(st.cardFaces)) parts.push(`卡面互换 ${n(st.cardFaces)} 张`);
  const nC1 = n(ccPart(st.customCards, true)), nCc = n(st.customCards) - nC1;
  if (nC1) parts.push(`一代卡面 ${nC1} 张`);
  if (nCc) parts.push(`自定义卡面 ${nCc} 张`);
  if (n(st.homeSwaps)) parts.push(`主页插画 ${n(st.homeSwaps)} 张`);
  if (n(st.sleeves)) parts.push(`卡背 ${n(st.sleeves)} 个`);
  if (n(st.modPlan)) parts.push(`第三方 Mod ${n(st.modPlan)} 组`);
  if (n(st.names)) parts.push(`改名 ${n(st.names)} 张`);
  if (classicPlan(st).length) parts.push(`一代 ${classicPlan(st).length} 组`);
  return parts;
}
function renderPlanSummary(st) {
  const parts = planSumParts(st);
  $('#planSumText').textContent = parts.length ? parts.join(' · ') : '还没有替换方案';
  $('#planSumDirty').hidden = !st.dirty;
  $('#planCount').textContent = st.plan.length ? `${st.plan.length} 组` : '';
}

/* ------------------------------------------------------------------ 操作区 */
/* 方案里有几项、游戏里生效的有几项（复核 2026-12-11）：renderActions（按钮叫什么、灰不灰）和 doApply（点了弹不弹「全部还原」确认框）
   共用这一份。原来两处各算一遍，都漏了战场背景、乐园小人，doApply 还漏了卡背：只导入了战场背景时「一键替换」是灰的；
   方案清空后再导入一张战场背景，按钮叫「全部还原」，点了会把刚导入的背景清掉。改名、暗金框后台也当方案处理，一起算上 */
function planCounts(st) {
  const n = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
  const plan = st.plan.length + n(st.cardArt) + n(st.cardStyle) + n(st.homeSwaps) + n(st.sleeves) + (n(st.foilScenes) ? 1 : 0)
    + n(st.cardFaces) + n(st.customCards) + n(st.modPlan) + classicPlan(st).length
    + n(st.stages) + n(st.stageSwaps) + n(st.avatar) + n(st.names) + n(st.frameGoldCards) + n(st.cardSetfx)
    + (st.titleScreen && st.titleScreen.ok && st.titleScreen.mode === 'custom' ? 1 : 0)
    + (petCfg(st).ok && petCfg(st).id ? 1 : 0);
  const applied = st.applied.length + n(st.cardArtApplied) + n(st.cardStyleApplied) + n(st.homeApplied) + n(st.sleevesApplied)
    + (n(st.foilScenesApplied) ? 1 : 0) + n(st.cardFacesApplied) + n(st.customCardsApplied) + n(st.modApplied) + classicApplied(st).length
    + n(st.stagesApplied) + n(st.stageSwapsApplied) + n(st.avatarApplied) + n(st.namesApplied) + n(st.frameGoldApplied) + n(st.cardSetfxApplied)
    + (st.titleScreen && (st.titleScreen.applied || st.titleScreen.appliedCustom) ? 1 : 0)
    + (petCfg(st).applied ? 1 : 0);
  return { plan, applied };
}

function renderActions(st) {
  const busy = !!st.task;
  // 2026-12-11 电脑版游戏开着时按钮不再灰掉：点了弹窗选「游戏关闭后自动替换」/「现在关闭游戏并替换」
  const runBlock = !!st.game.running && !st.game.canWait;
  const blocked = !st.game.ok || runBlock || busy || !!(st.meta && st.meta.broken);
  const btn = $('#btnApply');
  const txt = $('#applyText');
  const { plan: planN, applied: appliedN } = planCounts(st);
  let label = '一键替换', disabled = blocked;
  if (!planN && !appliedN) { disabled = true; btn.title = '先在上方选好两侧皮肤并加入方案'; }
  // 2026-12-11 统一用词：主操作只叫「一键替换」。方案清空后点它是把游戏里生效的替换撤掉——复核 2026-12-11：
  // 原来写「一键替换（撤销全部替换）」，同一个按钮上又替换又撤销，旁边还有「全部还原」，分不清。直接写它实际做的事
  // 复核 2026-12-11 第二轮：「撤销游戏里的替换」不在统一用词里，旁边又有做同一件事的「全部还原」。
  // 方案清空、游戏里还有替换时，主按钮就叫「全部还原」，点了走同一个确认框（doApply 里打开 openConfirm）
  else if (!planN && appliedN) {
    label = '全部还原';
    btn.title = '方案已经清空，点这里把游戏里还生效的替换撤掉、恢复原样';
  }
  else if (st.dirty) { label = '一键替换'; btn.title = ''; }
  else if (st.health && st.health.need) { label = '重新替换'; btn.title = st.health.reason; }
  else if (Object.keys(st.failed || {}).length) {
    label = `重新替换 · 有 ${Object.keys(st.failed).length} 项没换成`;
    btn.title = [...new Set(Object.values(st.failed))].join('\n');
  }
  else { label = '已生效 · 重新替换'; btn.title = '替换已生效；游戏更新后也可以点这里重新替换'; }
  // 2026-12-14 增量替换：只重做有变化的项，按钮上写这次要改几项；要整套重做时在提示里说为什么
  const ip = st.incPlan;
  if (ip && planN && (st.dirty || (st.health && st.health.need))) {
    if (ip.mode === 'inc' && ip.n > 0) {
      label += ` · 这次要改 ${ip.n} 项`;
      btn.title = `只重做有变化的 ${ip.n} 项${ip.est ? `（预计约 ${fmtSecs(ip.est)}）` : ''}：\n` + ip.items.join('\n')
        + (btn.title ? `\n\n${btn.title}` : '');
    } else if (ip.mode === 'full') {
      btn.title = `这次要整套重做：${ip.why}${ip.estFull ? `（预计约 ${fmtSecs(ip.estFull)}）` : ''}` + (btn.title ? `\n${btn.title}` : '');
    }
  }
  if (!S.applyDone) txt.textContent = label;
  btn.disabled = disabled;
  $('#btnFull').disabled = blocked || !planN;
  $('#btnRevert').disabled = blocked || (!appliedN && !planN && !st.game.unreverted);
  $('#btnPick').disabled = blocked || (!appliedN && !planN);
  $('#btnCheck').disabled = !st.game.ok || busy;
  // 启动游戏：国服支持跳过启动器直启主程序，国际服支持 Steam / Epic / 直启；游戏运行或正在替换时不能点
  const lb = $('#btnLaunch');
  lb.hidden = !st.game.launcher;
  lb.disabled = !!st.game.running || !!st.task || !!S.launching;
  if (st.game.launchTip) lb.title = st.game.launchTip;
  $('#btnResources').disabled = !!st.task || !!S.openingResources;
}

/* 替换完成：按钮先变成「完成 ✓」一小会儿，再回到平时的文字 */
function applyDone() {
  const b = $('#btnApply');
  S.applyDone = true;
  b.classList.add('done');
  b.querySelector('use').setAttribute('href', '#i-check');
  $('#applyText').textContent = '完成';
  setTimeout(() => {
    S.applyDone = false;
    b.classList.remove('done');
    b.querySelector('use').setAttribute('href', '#i-bolt');
    if (S.state) onState(S.state);
  }, 1800);
}

async function doLaunch() {
  const b = $('#btnLaunch');
  S.launching = true;
  b.disabled = true;
  try {
    const res = await api('/api/launch', {});
    onState(res);
    const info = res.launched || {};
    toast('ok', info.title || '正在启动游戏', info.text || '正在启动影之诗。', 5000);
    setTimeout(() => { S.launching = false; if (S.state) renderActions(S.state); }, 2500);
  } catch (e) {
    S.launching = false;
    fail(e);
    if (S.state) renderActions(S.state); else b.disabled = false;
  }
}

/* 手机竖屏：顶部固定的方案栏（电脑上 CSS 不显示它） */
function isPhone() { return window.matchMedia('(max-width: 720px)').matches; }

/* 秒数 → 「40 秒」「3 分钟」 */
function fmtSecs(s) {
  s = Math.max(0, Math.round(s || 0));
  return s < 90 ? `${s} 秒` : `${Math.round(s / 60)} 分钟`;
}

function renderMbar(st) {
  const names = st.plan.map((x) => `${wbName(x.target)}→${wbName(x.source)}`);   // 重名时带编号
  const extra = [
    [(st.cardArt || []).length, '张卡面异画'], [Object.keys(st.cardStyle || {}).length, '张卡牌风格'],
    [(st.cardFaces || []).length, '张卡面互换'], [Object.keys(ccPart(st.customCards, true)).length, '张一代卡面'], [Object.keys(ccPart(st.customCards, false)).length, '张自定义卡面'],
    [(st.modPlan || []).length, '个第三方 Mod'], [(st.homeSwaps || []).length, '组主页插画'],
    [classicPlan(st).length, '个一代主战者'],
    // 复核 2026-12-11：只设置了战场背景、乐园小人（以及卡背、改名）时底栏不再说「还没有替换方案」，和 planCounts 算的一致
    [Object.keys(st.stages || {}).length, '个战场背景'], [Object.keys(st.stageSwaps || {}).length, '个场景互换'],
    [(st.avatar || []).length, '个乐园小人'],
    [(st.sleeves || []).length, '个卡背'], [Object.keys(st.names || {}).length, '张卡牌改名'],
  ].filter(([n]) => n).map(([n, t]) => `${n} ${t}`);
  if ((st.foilScenes || []).length) extra.push(`普卡闪卡(${foilFmt(st.foilScenes)})`);
  if (st.titleScreen && st.titleScreen.ok && st.titleScreen.mode === 'custom') extra.push('登录界面');
  if (petCfg(st).ok && petCfg(st).id) extra.push('伙伴显示');
  const parts = names.concat(extra);
  $('#mbarPlan').textContent = parts.length ? parts.join('，') : '还没有替换方案，先在下面选皮肤';
  const btn = $('#btnApply');
  const state = $('#mbarState');
  if (!parts.length) state.innerHTML = '';
  else if (st.dirty) state.innerHTML = '<span class="wait">有未应用的修改</span>';
  else if (Object.keys(st.failed || {}).length) state.innerHTML = `<span class="wait">${Object.keys(st.failed).length} 项没换成</span>`;
  else state.innerHTML = '<span class="on">已生效</span>';
  $('#mbarApply').disabled = btn.disabled;
  // 2026-12-11 统一用词：主操作电脑、手机都叫「一键替换」（原来手机叫「应用」，说明里两种叫法混着用）；
  // 4 个字和以前的「重新替换」「重新应用」一样长，360 像素宽的手机底栏放得下。已生效时「已生效」由左边状态显示
  // 复核 2026-12-11：方案清空、游戏里还有替换时，电脑上的主按钮叫「全部还原」（renderActions 先于这里跑），手机底栏跟着一样
  $('#mbarApplyText').textContent = $('#applyText').textContent === '全部还原' ? '全部还原'
    : (!parts.length && btn.disabled) || st.dirty ? '一键替换' : '重新替换';
}

/* 手机换皮分三页：'pick'（第 1、2 步，只有列表）/ 'review'（第 3 步确认页，只有这一组、预览和方案）。
   电脑上 CSS 不看这个属性，两栏照常同时显示。 */
function setMStep(step) {
  $('#app').dataset.mstep = step;
  if (step === 'review') scrollToEl($('.stage'));
}

/* 手机上把某个区域滚到顶部方案栏下面 */
/* 打开页面时聚焦搜索框：手机上不聚焦，不然一进页面就弹出键盘挡住半屏 */
function softFocus(el) { if (el && !isPhone()) el.focus(); }

function scrollToEl(el) {
  if (!el || !isPhone()) return;
  // 等这一轮重新渲染（换职业、刷新网格）完了再滚，不然位置会被布局变化打乱
  setTimeout(() => {
    window.scrollTo({ top: Math.max(0, window.scrollY + el.getBoundingClientRect().top - 8), behavior: 'auto' });
  }, 30);
}

/* 替换进度（B2）：居中弹窗，分步骤显示；可以「在后台继续」，右下角留一个小进度条，点一下再打开 */
const APPLY_STEPS = [['读取游戏文件', '找到要替换的游戏资源'], ['生成替换内容', ''], ['备份并写入游戏文件', '先备份原文件，再写入'], ['校验并完成', '']];
function applyStep(task) {
  const t = task.text || '';
  if (t === '完成') return 3;
  if (t.startsWith('写入游戏文件')) return 2;
  if (!task.total || !task.done || t.startsWith('准备') || t.startsWith('读取')) return 0;
  return 1;
}
function taskMini() {
  let m = $('#taskMini');
  if (!m) {
    m = document.createElement('button');
    m.type = 'button';
    m.id = 'taskMini';
    m.className = 'task-mini';
    m.title = '点一下：打开进度';
    m.innerHTML = '<span class="spinner sm"></span><span class="tm-t"></span><span class="tm-bar"><i></i></span>';
    m.addEventListener('click', () => { S.taskBg = false; renderTask(S.state && S.state.task); });
    document.body.appendChild(m);
  }
  return m;
}
function renderTask(task) {
  const el = $('#task');
  if (!task) {
    el.hidden = true;
    S.taskBg = false;
    S.taskKey = '';
    const m = $('#taskMini'); if (m) m.hidden = true;
    return;
  }
  const key = task.kind + '|' + (task.started || task.label);
  if (key !== S.taskKey) { S.taskKey = key; S.taskBg = false; }      // 新的一次任务：重新弹出
  const pct = task.total ? Math.min(100, Math.round((task.done / task.total) * 100)) : 0;
  const m = taskMini();
  m.hidden = !S.taskBg;
  m.querySelector('.tm-t').textContent = `正在${task.label} ${pct}%`;
  m.querySelector('.tm-bar i').style.width = pct + '%';
  el.hidden = !!S.taskBg;
  $('#ringFg').style.strokeDashoffset = String(RING * (1 - pct / 100));
  $('#ringFg').style.stroke = task.kind === 'revert' ? 'var(--danger, #ef5a5a)' : 'var(--violet)';
  $('#taskPct').textContent = `${pct}%`;
  $('#taskLabel').textContent = `正在${task.label}`;
  const isApply = task.kind === 'apply';
  // 取消替换（2026-12-21）：还没开始写游戏文件时才显示；点了之后显示「正在取消…」
  const cb = $('#taskCancel');
  if (cb) {
    cb.hidden = !(isApply && (task.cancellable || task.cancelling));
    cb.disabled = !!task.cancelling;
    cb.textContent = task.cancelling ? '正在取消…' : '取消替换';
  }
  const eta = isApply && task.eta != null ? (task.eta > 0 ? `预计还要约 ${fmtSecs(task.eta)}。` : '马上就好。') : '';
  $('#taskSub').textContent = isApply ? `${eta}替换期间请不要启动游戏。完成后这里会提示你。`
    : task.kind === 'revert' ? '还原期间请不要启动游戏。完成后这里会提示你。' : '请稍候，完成后这里会提示你。';
  const steps = $('#taskSteps');
  steps.hidden = !isApply;
  $('#taskText').hidden = isApply || !task.text;
  $('#taskText').textContent = task.text ? base(task.text) : '';
  if (!isApply) return;
  const cur = applyStep(task);
  const sum = S.state ? planSumParts(S.state) : [];
  const sub = (i) => {
    if (i !== cur) return APPLY_STEPS[i][1] && i > cur ? APPLY_STEPS[i][1] : '';
    if (i === 1) {
      const t = task.text ? base(task.text) : '';
      // 2026-12-14 增量替换：列出这次只重做的那几项；整套时说明原因
      if (task.mode === 'inc') {
        const its = task.items || [];
        return (task.n ? `只重做有变化的 ${task.n} 项：${its.slice(0, 8).join(' · ')}${its.length > 8 ? ' …' : ''}`
          : '设置没变，只重新核对主数据和游戏代码') + (t ? `\n当前：${t}` : '');
      }
      const why = task.mode === 'full' && task.why ? `整套重新替换（${task.why}）\n` : '';
      return `${why}共 ${task.total ? Math.max(0, task.total - 1) : '—'} 项${sum.length ? '：' + sum.join(' · ') : ''}${t ? `\n当前：${t}` : ''}`;
    }
    return APPLY_STEPS[i][1] || (task.text ? base(task.text) : '');
  };
  const stepPct = cur === 1 && task.total > 1 ? Math.min(100, Math.round((task.done / (task.total - 1)) * 100)) : 0;
  steps.innerHTML = APPLY_STEPS.map(([t], i) => {
    const st = i < cur ? 'done' : i === cur ? 'cur' : '';
    const s2 = sub(i);
    return `<li class="ts ${st}"><span class="ts-i">${i < cur ? '<svg class="ico"><use href="#i-check"/></svg>' : i === cur ? '<span class="spinner sm"></span>' : i + 1}</span>`
      + `<span class="ts-t"><b>${t}</b>${s2 ? `<small>${esc(s2)}</small>` : ''}${i === cur && i === 1 ? `<span class="ts-bar"><i style="width:${stepPct}%"></i></span>` : ''}</span>`
      + `<span class="ts-s">${i < cur ? '完成' : i === cur ? '进行中' : ''}</span></li>`;
  }).join('');
}
