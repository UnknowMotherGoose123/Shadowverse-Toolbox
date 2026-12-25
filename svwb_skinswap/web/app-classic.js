'use strict';
/* app-classic.js：一代主战者、位置调整（拖动缩放）。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 一代（怀旧服）主战者 */
function classicPlan(st) { return (st && st.classic && st.classic.plan) || []; }
function classicApplied(st) { return (st && st.classic && st.classic.applied) || []; }
// 一代主战者名字：有同名的一代主战者时后面带「 #编号」（2026-12-11，同 wbName，见 dupNames）
function classicName(id) {
  const L = (S.classicById || {})[id];
  return !L ? String(id) : dupNames(S.classic).has(L.name) ? `${L.name} #${L.id}` : L.name;
}
// 一代主战者网格的名字标签：重名时名字后面带灰色小编号
function classicTileName(L) { return dupNames(S.classic).has(L.name) ? `<span class="dup-l">${dupNameHtml(L.name, L.id)}</span>` : `<span>${esc(L.name)}</span>`; }
// 二代皮肤名字（纯文字）：有同名皮肤时后面带「 #编号」（2026-12-11，见 dupNames）；bare=true 只要名字（编号另外排版时用）
function wbName(id, bare) {
  const s = S.byId && S.byId.get(String(id));
  if (!s) return String(id);
  return !bare && skinDup(s.id) ? `${s.name} #${s.id}` : s.name;
}
function renderClassicBar(st) {
  const sel = classicPlan(st), done = classicApplied(st);
  const sum = $('#classicSum');
  const pk = st.classic && st.classic.pack;
  if (!pk) sum.textContent = '把怀旧服（初代）的主战者放进二代使用（先导入数据包）';
  else if (!sel.length && !done.length) sum.textContent = `数据包里有 ${pk.count} 个一代主战者`;
  else if (pairKey(sel) === pairKey(done) && !classicAdjSame(st)) sum.innerHTML = `<span class="on">${sel.length} 个</span> · 位置调整有改动，点「一键替换」生效`;
  else if (pairKey(sel) === pairKey(done)) sum.innerHTML = doneText(st, 'classic', sel.length, '个');
  else if (!sel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已选 ${sel.length} 个</span> · 点「一键替换」生效`;
  $('#btnClassic').disabled = !st.game.ok || !!st.task;
  $('#dotClassic').hidden = pairKey(sel) === pairKey(done) && classicAdjSame(st);    // 位置调整改了也标红点（2026-12-08）
  // 没导入数据包时菜单里这一项变暗、标「需数据包」：新用户点进去只有一段说明，先知道要什么再点（2026-12-14）
  const ct = document.querySelector('.tab[data-tab="classic"]');
  if (ct) ct.classList.toggle('tab-nopack', !pk && !sel.length && !done.length);
  if (S.tab === 'classic' && S.classicPackSeen !== JSON.stringify(pk)) openClassic();
}

async function openClassic() {
  const st = S.state || {};
  const pk = st.classic && st.classic.pack;
  S.classicPackSeen = JSON.stringify(pk);
  const patches = (pk && pk.patches) || [];
  if (pk) {
    $('#classicPackText').textContent = pk.hasMain === false
      ? `仅导入了补充包（${pk.count} 个主战者），请再导入完整版主数据包以解锁全部主战者`
      : `已导入数据包：${pk.count} 个一代主战者（${Math.round(pk.size / 1048576)} MB，${pk.texts ? '带台词字幕' : '没有台词字幕'}）`;
  } else {
    // 2026-12-11 没导入时只有一句「还没有导入」，新用户不知道数据包是什么、去哪拿、怎么用：说清楚这三件事。
    // 手机 App 拖不了文件，导入是去「下载（Download）」文件夹里找（android svapp.import_classic），所以说法不同
    const how = IN_APP
      ? '先把 .svpack 传到手机「下载（Download）」文件夹，再点「导入数据包…」'
      : '点「导入数据包…」选文件，或直接把 .svpack 拖进窗口';
    $('#classicPackText').innerHTML = '<b>还没有导入一代主战者数据包</b><ul class="classic-empty">'
      + '<li><b>是什么：</b>.svpack 文件，装着怀旧服（一代）主战者的立绘、动画、语音和台词，工具用它把一代主战者放进二代。</li>'
      // 复核 2026-12-11：渠道不在工具里公开，写成照着能做的「向谁要」；「补充包可以叠加」是用法，挪到「怎么用」；
      // 「怎么用」按页面上「① 我装备的 / ② 换成」两个格子来说，按钮名统一加「」
      + '<li><b>去哪找：</b>向工具作者或把工具发给你的人要，工具的更新页面里没有（文件名类似「影之诗一代主战者数据包-高清-v2.svpack」）。</li>'
      + `<li><b>怎么用：</b>${how}（补充包可以和主包一起导入，也可以之后再追加）→「我装备的」选二代皮肤，「换成」选一代主战者 → 点「加入方案」→ 点${IN_APP ? '底部的' : ''}「一键替换」。</li></ul>`;
  }
  $('#classicImport').textContent = pk ? '导入 / 追加数据包…' : '导入数据包…';
  $('#classicImport').title = '可按住 Ctrl 多选，或先导入完整主包再追加补充包（无需重下 2.6G 主包）';
  // 标题右边的数据包标签：高清 v2 / 高清 / 普通（含补充包数量）
  $('#classicPackChip').hidden = !pk;
  $('#classicPack').hidden = !!(pk && pk.hasMain !== false);      // 只有补充包没有主包时保留提示条
  if (pk) {
    const up = pk.upscaled || '';
    const baseLbl = !up ? '数据包 · 普通' : /v2/i.test(up) ? '数据包 · 高清 v2' : '数据包 · 高清';
    $('#classicPackName').textContent = patches.length ? `${baseLbl} +${patches.length}补充包` : baseLbl;
    $('#classicPackChip').title = `${pk.count} 个一代主战者，${Math.round(pk.size / 1048576)} MB${up ? '\n' + up : ''}`;
  }
  const pbox = $('#classicPatches');
  pbox.hidden = !patches.length;
  pbox.innerHTML = patches.length
    ? '<span>已叠加补充包：</span>' + patches.map((pt, idx) =>
        `<span class="classic-patch-tag" title="${esc(pt.upscaled || pt.made || '')}">${esc(pt.name)} (${Math.round(pt.size / 1048576)} MB)<button type="button" data-rm-patch="${idx}" title="移除该补充包">×</button></span>`
      ).join('')
    : '';
  $('#classicBody').hidden = !pk;
  $('#classicClear').hidden = !pk;
  if (!pk) return;
  S.classicSel = classicPlan(st).map((p) => ({ target: p.target, source: p.source, frame: p.frame !== false, evo1: p.evo1 === true }));
  S.classicPick = S.classicPick || { a: '', b: '', slot: 'a' };
  try {
    const d = await api('/api/classic');
    S.classic = d.leaders;
    S.classicById = Object.fromEntries(d.leaders.map((L) => [L.id, L]));
    S.classicTargets = new Set(d.targets);
    S.classicSpecial = new Set(d.special || []);
    S.classicFrame = new Set([...(d.frameTargets || []), ...(d.addTargets || [])]);
    S.classicAdd = new Set(d.addTargets || []);       // 自己没有专属边框，工具另外加一套（2026-12-24）
  } catch (e) { fail(e); return; }
  const sel = $('#classicClass');
  const cls = [...new Map(S.classic.map((L) => [L.cls, L.clsName])).entries()].sort((a, b) => a[0] - b[0]);
  sel.innerHTML = '<option value="">全部职业</option>' + cls.map(([c, n]) => `<option value="${c}">${esc(n)}</option>`).join('');
  renderClassic();
  setClassicPage(S.classicPage || 'pick');            // 重新打开时停在上次的分页（位置调整 2026-12-08）
}

function renderClassic() {
  const pk = S.classicPick;
  const slotA = $('#classicSlotA'), slotB = $('#classicSlotB');
  slotA.classList.toggle('active', pk.slot === 'a');
  slotA.classList.toggle('filled', !!pk.a);
  slotA.querySelector('b').textContent = pk.a ? wbName(pk.a) : '点下面的皮肤';
  slotA.querySelector('small').textContent = '① 我装备的' + (pk.slot === 'a' ? ' · 点下面的皮肤' : '');
  slotB.querySelector('small').textContent = '② 换成（一代）' + (pk.slot === 'b' ? ' · 点下面的主战者' : '');
  const setAv = (slot, url) => {
    const img = slot.querySelector('.cav');
    if (!url) { img.hidden = true; img.removeAttribute('src'); return; }
    if (img.getAttribute('src') !== url) { img.hidden = false; img.onerror = () => { img.hidden = true; }; img.src = url; }
  };
  setAv(slotA, pk.a ? imgSrc('icon', pk.a) : '');
  setAv(slotB, pk.b ? `/classic/head/${pk.b}.webp` : '');
  const sa = pk.a && S.byId.get(String(pk.a)), La = pk.b && (S.classicById || {})[pk.b];
  slotA.querySelector('.cmeta').textContent = sa ? [sa.clsName, (S.classicFrame || new Set()).has(pk.a) ? '可带边框' : ''].filter(Boolean).join(' · ') : '游戏里正在用的那个';
  slotB.querySelector('.cmeta').textContent = La ? [La.clsName, `语音 ${La.voices} 句`].join(' · ') : '怀旧服的主战者';
  slotB.classList.toggle('active', pk.slot === 'b');
  slotB.classList.toggle('filled', !!pk.b);
  slotB.querySelector('b').textContent = pk.b ? classicName(pk.b) : '点下面的主战者';
  $('#classicAdd').disabled = !pk.a || !pk.b;
  // 带边框：选了一代主战者才出现；勾上后二代皮肤只列能带一代边框的
  const fr = S.classicFrame || new Set();
  const Lb = pk.b ? (S.classicById || {})[pk.b] : null;
  $('#classicWantFrameWrap').hidden = !Lb;
  if (Lb) {
    $('#classicWantFrame').checked = !!pk.frame;
    $('#classicWantFrameText').textContent = (Lb.frame === 'own' || Lb.frame === 'group') ? '带专属边框' : '带一代通用边框';
  }
  const wantFrame = !!(Lb && pk.frame);
  // 换皮方案里同一个目标：包含主战者模型（或全部替换）→ 一代让出来；只换一部分（比如只换对战立绘用二代原生的开战立绘）→ 一代照常，只让出那几部分
  const planParts = new Map();
  (S.state && S.state.plan || []).forEach((x) => {
    const parts = x.parts || null;
    if (parts && parts.length === 1 && parts[0] === 'home') return;
    planParts.set(x.target, parts);
  });
  const PART_ZH = { model: '主战者模型', vs: '对战立绘', evolve: '进化演出', evo_point: '进化点插图', battle_ui: '战斗界面',
    portrait: '头像与卡组', voice: '语音', sfx: '音效', other: '其他', home: '主页插画', subtitle: '字幕' };
  const note = (t) => {
    if (!planParts.has(t)) return ['', ''];
    const parts = planParts.get(t);
    if (!parts || parts.includes('model')) return ['（以换皮方案为准）', '这个皮肤在「主战者换皮」里也有方案（含主战者模型），以那边为准'];
    const names = parts.filter((k) => k !== 'subtitle').map((k) => PART_ZH[k] || k).join('、');
    return [`（${names}用换皮方案）`, `「主战者换皮」里给这个皮肤设了${names}，这几部分用那边的来源，其余照常用一代主战者`];
  };
  const frTag = (p, i) => fr.has(p.target)
    ? `<button type="button" class="pair-frame${p.frame ? ' on' : ''}" data-fr="${i}" title="点一下切换：带一代边框 / 不带（边框保持二代原样）。改完点「一键替换」生效">${p.frame ? '带边框' : '不带边框'}</button>`
    : '';
  const evoOk = !!(S.state && S.state.classic && S.state.classic.evoSupported !== false);
  const evTag = (p, i) => evoOk
    ? `<button type="button" class="pair-frame${p.evo1 === true ? ' on' : ''}" data-ev="${i}" title="点一下切换：一代进化动画（随从进化时放大的卡牌放左上角，不挡脸）/ 二代进化动画（卡牌照原样放中间）。改完点「一键替换」生效">${p.evo1 === true ? '一代进化动画' : '二代进化动画'}</button>`
    : '';
  $('#classicPairs').innerHTML = S.classicSel.map((p, i) => { const [tag, tip] = note(p.target); return `<span class="home-pair"${tip ? ` title="${esc(tip)}"` : ''}>${esc(wbName(p.target))} → ${esc(classicName(p.source))}${esc(tag)}${frTag(p, i)}${evTag(p, i)}<button type="button" data-del="${i}" title="移除">×</button></span>`; }).join('');
  const q = $('#classicSearch').value.trim();
  const grid = $('#classicGrid');
  if (pk.slot === 'a') {
    const used = new Set(S.classicSel.map((p) => p.target));
    const list = (S.skins || []).filter((s) => S.classicTargets.has(s.id) && (!q || s.name.includes(q) || s.id.includes(q)) && (!wantFrame || fr.has(s.id)));
    grid.classList.remove('classic-sv1');
    const sp = S.classicSpecial || new Set();
    const tip = (id) => (S.classicAdd || new Set()).has(id) ? '普通皮肤：自己没有专属边框，选「带边框」后会给它加上一代主战者的战斗边框和进化点框，不影响别的皮肤'
      : fr.has(id) ? '可带一代边框：这个豪华皮肤独占一套专属边框，放一代主战者后战斗边框、进化点框换成一代主战者的边框（进化和超进化用普通皮肤的通用效果）'
      : sp.has(id) ? '特殊皮肤：放一代主战者后，进化和超进化改用普通皮肤的通用效果；它的专属边框和别的皮肤共用，不能换成一代边框，会换回普通的'
      : '没有专属边框，放一代主战者后不显示一代边框（要边框请选标「可带边框」的皮肤）';
    const mark = (id) => fr.has(id) ? '<i class="face-mark frame-ok">可带边框</i>' : sp.has(id) ? '<i class="face-mark">通用进化</i>' : '';
    grid.innerHTML = list.length ? list.map((s) => `<button type="button" class="home-tile${pk.a === s.id ? ' is-a' : ''}" data-id="${s.id}" title="${esc(s.name + '：' + tip(s.id))}">
      <img src="${thumbSrc(s.id)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${used.has(s.id) ? '<i class="face-mark">已选</i>' : mark(s.id)}${skinDup(s.id) ? `<span class="dup-l">${dupNameHtml(s.name, s.id)}</span>` : `<span>${esc(s.name)}</span>`}</button>`).join('')
      : '<div class="plan-empty">没有找到皮肤（皮肤的模型要先在游戏里下载）</div>';
    $('#classicCount').textContent = wantFrame ? `能带边框的 ${list.length} 个`
      : `可放的皮肤 ${list.length} 个（能带边框 ${[...fr].filter((x) => S.classicTargets.has(x)).length} 个）`;
    const hid = wantFrame ? (S.skins || []).filter((s) => S.classicTargets.has(s.id) && !fr.has(s.id)).length : 0;
    $('#classicNote').hidden = !wantFrame;
    $('#classicNote').textContent = wantFrame ? `已开启「带边框」：下面只列出能显示边框的二代皮肤，另外 ${hid} 个已隐藏。不要边框请关掉「带边框」。` : '';
  } else {
    const c = $('#classicClass').value;
    const list = (S.classic || []).filter((L) => (!c || String(L.cls) === c) && (!q || L.name.includes(q) || L.nameJp.includes(q) || L.id.includes(q)));
    grid.classList.add('classic-sv1');
    const FRAME_TIP = { own: '有一代专属边框', group: '有一代系列专属边框', default: '用一代通用边框' };
    grid.innerHTML = list.length ? list.map((L) => `<button type="button" class="home-tile${pk.b === L.id ? ' is-b' : ''}" data-id="${L.id}" title="${esc(L.name + (L.nameJp ? '（' + L.nameJp + '）' : '') + ' · ' + L.clsName + ' · 语音 ' + L.voices + ' 句' + (L.texts ? '' : ' · 没有台词字幕') + ' · ' + (FRAME_TIP[L.frame] || FRAME_TIP.default) + '：要显示边框，请放到标「可带边框」的皮肤上')}">
      <img src="/classic/head/${L.id}.webp" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${L.frame === 'own' || L.frame === 'group' ? '<i class="face-mark frame-ok">专属边框</i>' : ''}${classicTileName(L)}</button>`).join('')
      : '<div class="plan-empty">没有找到这个主战者</div>';
    $('#classicCount').textContent = `一代主战者 ${list.length} / ${(S.classic || []).length} 个`;
    $('#classicNote').hidden = true;
  }
}

async function saveClassic() {
  try { onState(await api('/api/classic/plan', { pairs: S.classicSel })); } catch (e) { fail(e); }
}

/* ---- 一代主战者「位置调整」分页（2026-12-08：自己调主战者的入场立绘和
   主战者头像在框内的位置，带预览图）。每位一代主战者、战斗头像框 / 入场立绘各一套：左右、上下（单位 = 头高，
   上为正）、大小（倍数，以头为中心）。后端 classic.place_params 按同样的数值摆骨骼，预览图 /api/classic/preview 现画。 */
const ADJ_KINDS = [
  { k: 'class', name: '战斗头像框', sub: '对战里的主战者头像（黄圈内能看到；低画质时的静态头像也按这里的值调）' },
  { k: 'vs', name: '入场立绘', sub: '匹配 / 对战开场的大立绘（黄线右边和上边看不到）' },
];
const ADJ_ROWS = [
  { f: 'x', label: '左右', min: -2, max: 2, nmin: -3, nmax: 3, tip: '正数往右、负数往左，单位是二代皮肤的头高' },
  { f: 'y', label: '上下', min: -2, max: 2, nmin: -3, nmax: 3, tip: '正数往上、负数往下，单位是二代皮肤的头高' },
  { f: 's', label: '大小', min: 0.5, max: 2, nmin: 0.3, nmax: 3, tip: '缩放倍数，以头部为中心放大缩小（1 = 自动摆放的大小）' },
];
function adjVal(v) { return { x: +(v && v.x) || 0, y: +(v && v.y) || 0, s: v && v.s != null && isFinite(+v.s) ? +v.s : 1 }; }
function adjIsDef(v) { return Math.abs(v.x) < 5e-4 && Math.abs(v.y) < 5e-4 && Math.abs(v.s - 1) < 5e-4; }
// 数字框显示：一般两位小数；手填了三位小数的照实显示（保存的就是三位），框里的字永远等于真正保存、出图用的值
function adjFmt(n) { return Math.abs(n * 100 - Math.round(n * 100)) < 1e-6 ? n.toFixed(2) : n.toFixed(3); }
function adjSaved(cid) { return (((S.state || {}).classic || {}).adjust || {})[cid] || {}; }
function adjApplied(cid) { return (((S.state || {}).classic || {}).adjustApplied || {})[cid] || {}; }
function classicAdjSame(st) {
  // 方案里用到的一代主战者：保存的调整和已替换进游戏的一样（不一样时一代页标红点）
  const c = (st && st.classic) || {};
  const used = new Set(classicPlan(st).map((p) => p.source));
  const pick = (m) => JSON.stringify(Object.keys(m || {}).filter((k) => used.has(k)).sort().map((k) => [k, m[k]]));
  return pick(c.adjust) === pick(c.adjustApplied);
}

function setClassicPage(p) {
  S.classicPage = p;
  $('#classicBody').classList.toggle('adj-mode', p === 'adj');
  document.querySelectorAll('#classicSeg [data-cpage]').forEach((b) => b.classList.toggle('on', b.dataset.cpage === p));
  const pk = S.state && S.state.classic && S.state.classic.pack;
  $('#classicClear').hidden = !pk || p === 'adj';
  if (p === 'adj') {
    if (!S.classicAdjId) {                  // 默认选已替换的第一位，没有就选方案里的第一位
      const first = ((((S.state || {}).classic || {}).applied) || []).concat(S.classicSel || [])
        .map((x) => x.source).find((id) => (S.classicById || {})[id]);
      if (first) classicAdjSelect(first);
    } else if (!S.classicAdjPending && !S.classicAdjSaving) {
      classicAdjSelect(S.classicAdjId);     // 离开这页期间可能载入了别的配置：按现在存着的重新填，不然动一项就把旧的整份存回去
    }
    renderClassicAdjGrid();
    renderClassicAdjPanel(false);
  }
}

function classicAdjSelect(cid) {
  classicAdjFlush();
  S.classicAdjId = cid;
  const sv = adjSaved(cid);
  S.classicAdjVal = { class: adjVal(sv.class), vs: adjVal(sv.vs) };
  renderClassicAdjPanel(true);
}

function renderClassicAdjGrid() {
  const grid = $('#classicAdjGrid');
  if (!grid) return;
  const q = $('#classicAdjSearch').value.trim();
  const onlyUsed = $('#classicAdjUsed').checked;
  const used = new Set((S.classicSel || []).map((p) => p.source));
  // 已经替换进游戏的排最前、标「已替换」，可以直接点选（2026-12-08 能直接选已经替换的主战者）
  const onSkin = {};
  for (const p of (((S.state || {}).classic || {}).applied || [])) (onSkin[p.source] = onSkin[p.source] || []).push(p.target);
  const done = (id) => !!onSkin[id];
  const adj = ((S.state || {}).classic || {}).adjust || {};
  let list = (S.classic || []).filter((L) => (!onlyUsed || used.has(L.id) || done(L.id)) && (!q || L.name.includes(q) || L.nameJp.includes(q) || L.id.includes(q)));
  list = list.filter((L) => done(L.id)).concat(list.filter((L) => !done(L.id) && used.has(L.id)), list.filter((L) => !done(L.id) && !used.has(L.id)));
  const where = (id) => done(id) ? ' · 已替换在 ' + onSkin[id].map((x) => wbName(x)).join('、') + ' 上' : '';
  const top = grid.scrollTop;
  grid.innerHTML = list.length ? list.map((L) => `<button type="button" class="home-tile${S.classicAdjId === L.id ? ' is-b' : ''}" data-id="${L.id}" title="${esc(L.name + ' · ' + L.clsName + where(L.id) + (used.has(L.id) ? ' · 在方案里' : '') + (adj[L.id] ? ' · 调整过位置' : ''))}">
      <img src="/classic/head/${L.id}.webp" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${done(L.id) ? '<i class="face-mark frame-ok">已替换</i>' : adj[L.id] ? '<i class="face-mark frame-ok">已调整</i>' : used.has(L.id) ? '<i class="face-mark">方案中</i>' : ''}${classicTileName(L)}</button>`).join('')
    : `<div class="plan-empty">${onlyUsed ? '还没有替换过一代主战者、方案里也没有，先到「选择主战者」里加入，或取消「只看已替换和方案里的」' : '没有找到这个主战者'}</div>`;
  grid.scrollTop = top;
  $('#classicAdjCount').textContent = `一代主战者 ${list.length} 个（已替换 ${Object.keys(onSkin).length} 个，方案里 ${used.size} 个）`;
}

function classicAdjStateText(cid) {
  if (S.classicAdjTimer) return '正在保存…';
  const used = (S.classicSel || []).some((p) => p.source === cid);
  const saved = adjSaved(cid), applied = adjApplied(cid);
  const any = Object.keys(saved).length > 0;
  if (!used) return any ? '已保存。这位不在方案里：到「选择主战者」里加入方案后，替换时才会用上' : '这位不在方案里：调好后到「选择主战者」里加入方案';
  if (JSON.stringify(saved) === JSON.stringify(applied)) return any ? '调整已生效' : '自动摆放（没有调整）';
  return '已保存 · 点「一键替换」生效';
}

// 位置调整页顶部的下拉框：已替换的、方案里的一代主战者（「二代皮肤 → 一代 名字」），当前这位选中；「其他…」跳到下面的网格
function renderClassicAdjPick() {
  const sel = $('#classicAdjPick');
  if (!sel) return;
  const cur = S.classicAdjId || '';
  const rows = [], seen = new Set();
  const add = (p, tag) => {
    const id = String(p.source);
    if (seen.has(id) || !(S.classicById || {})[id]) return;
    seen.add(id);
    rows.push([id, `${wbName(p.target)} → 一代 ${classicName(id)}${tag}`]);
  };
  for (const p of (((S.state || {}).classic || {}).applied || [])) add(p, '');
  for (const p of (S.classicSel || [])) add(p, '（未替换）');
  if (cur && !seen.has(cur) && (S.classicById || {})[cur]) rows.push([cur, `一代 ${classicName(cur)}（不在方案里）`]);
  const html = (cur ? '' : '<option value="" selected>选择要调整的一代主战者…</option>')
    + rows.map(([id, t]) => `<option value="${esc(id)}"${id === cur ? ' selected' : ''}>${esc(t)}</option>`).join('')
    + '<option value="__more">其他一代主战者…（在下面的列表里选）</option>';
  if (sel.dataset.k !== html) { sel.innerHTML = html; sel.dataset.k = html; }
  if (document.activeElement !== sel) sel.value = cur || '';
}
function renderClassicAdjPanel(rebuild) {
  renderClassicAdjPick();
  const cid = S.classicAdjId;
  const L = cid && (S.classicById || {})[cid];
  const av = $('#classicAdjAv');
  if (!L) {
    $('#classicAdjName').textContent = '先在下面选一位一代主战者';
    $('#classicAdjState').textContent = '方案里在用的排在最前面';
    av.hidden = true;
    $('#classicAdjCards').innerHTML = '';
    return;
  }
  $('#classicAdjName').textContent = `${L.name} · ${L.clsName}`;
  $('#classicAdjState').textContent = classicAdjStateText(cid);
  if (av.getAttribute('src') !== `/classic/head/${cid}.webp`) { av.hidden = false; av.onerror = () => { av.hidden = true; }; av.src = `/classic/head/${cid}.webp`; }
  if (!rebuild && $('#classicAdjCards').dataset.cid === cid) {
    // 同一位主战者但数据包换过（几何信息按 made 失效）：重新取，不然拖动/滚轮悄悄没反应
    if (!adjGeomOf(cid) && (L.imgs || []).includes('base')) adjLoadGeom(cid);
    return;
  }
  const noBase = !(L.imgs || []).includes('base');
  $('#classicAdjCards').dataset.cid = cid;
  const geom = adjGeomOf(cid);
  const stage = (pv, cap) => {
    const g = (geom && geom[pv]) || ADJ_PV_SIZE[pv];
    return `<figure class="adj-pv" data-pv="${pv}">${cap ? `<figcaption>${cap}</figcaption>` : ''}
      <div class="adj-stage" style="--ar:${g.w / g.h}" title="按住拖动改位置，滚轮（手机双指捏合）改大小">
        <img alt="预览" draggable="false"><i class="adj-gl adj-gl-v"></i><i class="adj-gl adj-gl-h"></i><i class="adj-hc"></i></div></figure>`;
  };
  $('#classicAdjCards').innerHTML = ADJ_KINDS.map((K) => {
    const v = S.classicAdjVal[K.k];
    const pvs = noBase ? '<div class="adj-pv"><div class="adj-empty">这位没有全身立绘，无法预览（调整照样生效）</div></div>'
      : K.k === 'vs' ? `<div class="adj-pvs two">${stage('vs', '高画质（骨骼动画）')}${stage('vslow', '低画质（静态图）')}</div>`
        : `<div class="adj-pvs">${stage(K.k, '')}</div>`;
    return `<div class="adj-card" data-kind="${K.k}">
      <div class="adj-title">${K.name}<small>${K.sub}</small></div>
      ${pvs}
      ${ADJ_ROWS.map((R) => `<div class="adj-row" title="${esc(R.tip)}"><span>${R.label}</span>
        <input type="range" data-f="${R.f}" min="${R.min}" max="${R.max}" step="0.01" value="${v[R.f]}">
        <input type="number" data-f="${R.f}" min="${R.nmin}" max="${R.nmax}" step="0.01" value="${adjFmt(v[R.f])}"></div>`).join('')}
      <div class="adj-acts"><span class="adj-hint"></span><button type="button" class="btn btn-ghost btn-sm" data-adj-reset title="回到自动摆放（不调整）">重置</button></div>
    </div>`;
  }).join('');
  ADJ_KINDS.forEach((K) => { classicAdjSync(K.k); classicAdjPreview(K.k, 0); });
  if (!geom && !noBase) adjLoadGeom(cid);
}

function classicAdjSync(kind) {
  // 滑块、数字、提示跟着当前值走（不重建控件，拖动时不丢焦点）
  const card = document.querySelector(`#classicAdjCards .adj-card[data-kind="${kind}"]`);
  if (!card) return;
  const v = S.classicAdjVal[kind];
  card.querySelectorAll('input[data-f]').forEach((el) => {
    if (document.activeElement === el && el.type === 'number') return;
    el.value = el.type === 'number' ? adjFmt(v[el.dataset.f]) : v[el.dataset.f];
  });
  card.querySelector('.adj-hint').textContent = (adjIsDef(v) ? '自动摆放' : '已调整') + ' · 在图上拖动移位置，滚轮 / 双指捏合改大小';
  ADJ_PVS[kind].forEach((pv) => adjLive(pv));
}

/* ---- 在预览图上拖动 / 缩放（2026-12-14 按住拖动改位置，滚轮和双指缩放）
   像素 ↔ 调整值：后端 /api/classic/adjust_geom 给出每张预览图的像素大小 w×h、一个头高 = unit 像素、不调整时头部中心
   head=[u,v]（classic.preview_geom / vslow_geom，和出图同一套算式）。拖动 Δ 屏幕像素 → Δ 图像素 = Δ × w / 显示宽度，
   x += Δu / unit，y −= Δv / unit（图里 y 向下、调整值 y 向上为正）。缩放只改 s，中心固定在头部中心（place_params 的原点；
   调过 x/y 时中心是 head + (x, −y)·unit），所以拖动和缩放互不影响。拖出来的值取两位小数，和数字框显示的一模一样，
   直接填同样的数字出来的图完全相同。 */
const ADJ_PVS = { class: ['class'], vs: ['vs', 'vslow'] };
const ADJ_PV_SIZE = { class: { w: 360, h: 360 }, vs: { w: 456, h: 416 }, vslow: { w: 1024, h: 1024 } };   // 几何信息没到之前的占位
const ADJ_LIM = { x: [-3, 3], y: [-3, 3], s: [0.3, 3] };          // 和 classic.ADJ_LIMITS 一致
function adjKindOf(pv) { return pv === 'vslow' ? 'vs' : pv; }
function adjFig(pv) { return document.querySelector(`#classicAdjCards .adj-pv[data-pv="${pv}"]`); }
function adjClamp(f, v) { return Math.min(ADJ_LIM[f][1], Math.max(ADJ_LIM[f][0], v)); }
function adjQ(f, v) { return Math.round(adjClamp(f, v) * 100) / 100; }        // 取两位小数（= 数字框显示的值）
function adjGeomOf(cid) { const g = (S.classicAdjGeom || {})[cid]; return g && g.made === adjMade() ? g.geom : null; }
function adjMade() { return (((S.state || {}).classic || {}).pack || {}).made || ''; }

async function adjLoadGeom(cid) {
  try {
    const g = await api(`/api/classic/adjust_geom?id=${encodeURIComponent(cid)}`);
    S.classicAdjGeom = S.classicAdjGeom || {};
    S.classicAdjGeom[cid] = { made: adjMade(), geom: g };
  } catch (e) { return; }                   // 拿不到就只能用数字框（不影响保存）
  if (S.classicAdjId !== cid) return;
  for (const pv of ['class', 'vs', 'vslow']) {
    const fig = adjFig(pv), g = adjGeomOf(cid)[pv];
    if (fig && g) fig.querySelector('.adj-stage').style.setProperty('--ar', g.w / g.h);
    adjLive(pv);
  }
}

function adjPvUrl(pv, cid, v) {
  const q = `id=${cid}&x=${v.x.toFixed(3)}&y=${v.y.toFixed(3)}&s=${v.s.toFixed(3)}&p=${encodeURIComponent(adjMade())}`;
  return pv === 'vslow' ? `/api/classic/preview_low?${q}&size=480` : `/api/classic/preview?${q}&kind=${pv}`;
}

function adjPvLoad(pv) {
  // 一张图同时只请求一张：上一张回来了再按最新的值请求（拖动时不会堆一串请求），先在后台加载好再换上，不闪
  S.adjPvSt = S.adjPvSt || {};
  const st = S.adjPvSt[pv] || (S.adjPvSt[pv] = {});
  const fig = adjFig(pv);
  const img = fig && fig.querySelector('img');
  const cid = S.classicAdjId;
  if (!img || !cid || !S.classicAdjVal) return;
  const v = { ...S.classicAdjVal[adjKindOf(pv)] };
  const url = adjPvUrl(pv, cid, v);
  if (img.dataset.url === url || st.busy || st.failed === url) { if (img.dataset.url === url) fig.classList.remove('loading'); return; }
  st.busy = true;
  fig.classList.add('loading');
  const pre = new Image();
  const done = () => { st.busy = false; adjPvLoad(pv); };       // 期间换了主战者也照样接着出新面板的图
  pre.onload = () => {
    if (adjFig(pv) === fig) {
      fig.querySelector('.adj-stage').classList.remove('failed');   // 之前失败过、这次成功了：去掉「预览生成失败」
      img.src = url;
      img.dataset.url = url;
      img.dataset.v = JSON.stringify(v);       // 这张图是按哪组值画的（拖动中的即时预览按它换算）
      adjLive(pv);
    }
    done();
  };
  pre.onerror = () => {
    st.failed = url;
    if (adjFig(pv) === fig && !img.dataset.url) fig.querySelector('.adj-stage').classList.add('failed');
    done();
  };
  pre.src = url;
}

function adjLive(pv) {
  // 即时预览：新图还没回来时，把手上这张图按「它的值 → 当前值」的差做 CSS 变换（缩放以头部中心为原点），拖动跟手；
  // 中心线、头部中心标记也在这里摆
  const fig = adjFig(pv);
  const g = adjGeomOf(S.classicAdjId);
  if (!fig || !S.classicAdjVal) return;
  const img = fig.querySelector('img'), st = fig.querySelector('.adj-stage');
  const v = S.classicAdjVal[adjKindOf(pv)];
  const G = g && g[pv];
  if (!G) { img.style.transform = ''; return; }
  const W = st.clientWidth || 1, k = W / G.w;              // 显示像素 / 图像素
  const hx = G.head[0] + v.x * G.unit, hy = G.head[1] - v.y * G.unit;   // 当前头部中心（图像素）
  const hc = fig.querySelector('.adj-hc');
  hc.style.left = `${(hx / G.w) * 100}%`;
  hc.style.top = `${(hy / G.h) * 100}%`;
  fig.querySelector('.adj-gl-v').style.left = `${((G.mid != null ? G.mid : G.w / 2) / G.w) * 100}%`;
  let v0 = null;
  try { v0 = img.dataset.v ? JSON.parse(img.dataset.v) : null; } catch (e) { v0 = null; }
  if (!v0 || (v0.x === v.x && v0.y === v.y && v0.s === v.s)) { img.style.transform = ''; return; }
  const ox = G.head[0] + v0.x * G.unit, oy = G.head[1] - v0.y * G.unit;
  img.style.transformOrigin = `${ox * k}px ${oy * k}px`;
  img.style.transform = `translate(${(v.x - v0.x) * G.unit * k}px, ${-(v.y - v0.y) * G.unit * k}px) scale(${v.s / v0.s})`;
}

function classicAdjPreview(kind, delay = 0) {
  // 高画质预览随拖随出（一次一张）；低画质那张生成要 0.4 秒左右，停下 300ms 再出，拖动时先用 CSS 即时预览顶着
  S.classicAdjPv = S.classicAdjPv || {};
  ADJ_PVS[kind].forEach((pv) => {
    adjLive(pv);
    clearTimeout(S.classicAdjPv[pv]);
    const d = pv === 'vslow' ? Math.max(delay, 300) : delay;
    if (d) S.classicAdjPv[pv] = setTimeout(() => adjPvLoad(pv), d); else adjPvLoad(pv);
  });
}

function adjSet(kind, nv, save) {
  const cur = S.classicAdjVal[kind];
  const v = { x: adjQ('x', nv.x), y: adjQ('y', nv.y), s: adjQ('s', nv.s) };
  if (v.x === cur.x && v.y === cur.y && v.s === cur.s) return;
  S.classicAdjVal[kind] = v;
  if (save) classicAdjChanged(kind);
  else { classicAdjSync(kind); classicAdjPreview(kind); }
}

function adjBindStage(root) {
  // 预览图上的指针（鼠标 / 触摸 / 笔统一用 Pointer Events）：一根手指 = 拖动，两根 = 捏合缩放 + 平移；松手后才保存
  const drag = { pts: new Map(), base: null };
  const info = (e) => {
    const st = e.target.closest && e.target.closest('.adj-stage');
    const fig = st && st.closest('.adj-pv');
    const g = fig && adjGeomOf(S.classicAdjId);
    return g && g[fig.dataset.pv] ? { st, pv: fig.dataset.pv, kind: adjKindOf(fig.dataset.pv), G: g[fig.dataset.pv] } : null;
  };
  const rebase = () => {
    // 手指数变了（加了 / 抬起一根）就以当前值、当前位置重新起算，不会跳
    const ps = [...drag.pts.values()];
    if (!drag.ctx || !ps.length) { drag.base = null; return; }
    const mx = ps.reduce((a, p) => a + p.x, 0) / ps.length, my = ps.reduce((a, p) => a + p.y, 0) / ps.length;
    const d = ps.length > 1 ? Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y) : 0;
    drag.base = { mx, my, d, v: { ...S.classicAdjVal[drag.ctx.kind] } };
  };
  // 数字框有焦点时 classicAdjSync 不改它（怕打断打字）；在图上拖动/滚轮前先让它失焦，框里的数字才跟着变
  const blurNum = () => { const a = document.activeElement; if (a && a.matches && a.matches('#classicAdjCards input[type=number]')) a.blur(); };
  root.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const c = info(e);
    if (!c || (drag.ctx && drag.ctx.st !== c.st)) return;
    e.preventDefault();
    blurNum();
    try { c.st.setPointerCapture(e.pointerId); } catch (_) { /* 有的浏览器不支持也照样能拖 */ }
    drag.ctx = c;
    drag.pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    c.st.closest('.adj-pv').classList.add('dragging');
    rebase();
  });
  root.addEventListener('pointermove', (e) => {
    if (!drag.ctx || !drag.pts.has(e.pointerId) || !drag.base) return;
    drag.pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const { st, kind, G } = drag.ctx, b = drag.base;
    const k = G.w / (st.clientWidth || 1);                  // 屏幕像素 → 图像素
    const ps = [...drag.pts.values()];
    const mx = ps.reduce((a, p) => a + p.x, 0) / ps.length, my = ps.reduce((a, p) => a + p.y, 0) / ps.length;
    let s = b.v.s;
    if (ps.length > 1 && b.d > 4) s = b.v.s * Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y) / b.d;
    adjSet(kind, { x: b.v.x + (mx - b.mx) * k / G.unit, y: b.v.y - (my - b.my) * k / G.unit, s }, false);
  });
  const up = (e) => {
    if (!drag.pts.has(e.pointerId)) return;
    drag.pts.delete(e.pointerId);
    if (drag.pts.size) { rebase(); return; }
    const c = drag.ctx;
    drag.ctx = null;
    drag.base = null;
    c.st.closest('.adj-pv').classList.remove('dragging');
    const sv = adjSaved(S.classicAdjId)[c.kind];
    if (JSON.stringify(adjVal(sv)) !== JSON.stringify(S.classicAdjVal[c.kind]) || S.classicAdjPending) classicAdjChanged(c.kind);   // 松手才保存（防抖）
  };
  root.addEventListener('pointerup', up);
  root.addEventListener('pointercancel', up);
  root.addEventListener('wheel', (e) => {
    const c = info(e);
    if (!c) return;
    e.preventDefault();
    blurNum();
    // 滚轮：每格约 ±10%；触控板的细小滚动累计在未取整的值上，不会被两位小数吃掉
    const dy = e.deltaY * (e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 400 : 1);
    const w = S.adjWheel && S.adjWheel.kind === c.kind && Date.now() - S.adjWheel.t < 800 ? S.adjWheel : { kind: c.kind, s: S.classicAdjVal[c.kind].s };
    w.s = adjClamp('s', w.s * Math.exp(-dy * 0.001));
    w.t = Date.now();
    S.adjWheel = w;
    const fig = c.st.closest('.adj-pv');
    fig.classList.add('dragging');
    clearTimeout(S.adjWheelT);
    S.adjWheelT = setTimeout(() => fig.classList.remove('dragging'), 700);
    adjSet(c.kind, { ...S.classicAdjVal[c.kind], s: w.s }, true);
  }, { passive: false });
}

function classicAdjChanged(kind) {
  classicAdjSync(kind);
  classicAdjPreview(kind);
  clearTimeout(S.classicAdjTimer);
  const cid = S.classicAdjId, val = JSON.parse(JSON.stringify(S.classicAdjVal));
  S.classicAdjPending = { cid, val };
  S.classicAdjTimer = setTimeout(() => classicAdjFlush(), 500);
  $('#classicAdjState').textContent = '正在保存…';
}

async function classicAdjFlush() {
  // 把还没保存的调整立刻存下（切换主战者、离开分页时也调用）
  const p = S.classicAdjPending;
  clearTimeout(S.classicAdjTimer);
  S.classicAdjTimer = null;
  S.classicAdjPending = null;
  if (!p) return;
  S.classicAdjSaving = (S.classicAdjSaving || 0) + 1;
  try {
    onState(await api('/api/classic/adjust', { id: p.cid, adjust: p.val }));
  } catch (e) { fail(e); } finally { S.classicAdjSaving--; }
  if (S.classicPage === 'adj') {
    renderClassicAdjGrid();
    if (S.classicAdjId) $('#classicAdjState').textContent = classicAdjStateText(S.classicAdjId);
  }
}
