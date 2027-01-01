'use strict';
/* app-cards.js：卡面异画、卡牌风格、卡牌改名。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 卡面异画 */
function renderCardArt(st) {
  renderFoilPanel(st);
  const artNo = !!(st.game && st.game.cardArtOk === false);
  const sel = artNo ? [] : [...(st.cardArt || [])].sort(), done = [...(st.cardArtApplied || [])].sort();
  const fSel = (st.game && st.game.foilOk === false) ? [] : (st.foilScenes || []), fDone = st.foilScenesApplied || [];
  const fSame = JSON.stringify(fSel) === JSON.stringify(fDone);
  const sum = $('#cardArtSum');
  const qSame = JSON.stringify((st.cardQuiet || []).filter((x) => sel.includes(x)).sort()) === JSON.stringify([...(st.cardQuietApplied || [])].sort());
  // 兑换券专属入场特效（2026-12-17）：和生效记录比较用「实际会生效的」名单（没下载特效的卡不算）
  const xSel = [...(st.cardSetfx || [])], xEff = [...(st.cardSetfxEff || [])].sort(), xDone = [...(st.cardSetfxApplied || [])].sort();
  const xSame = JSON.stringify(xEff) === JSON.stringify(xDone);
  const artSame = JSON.stringify(sel) === JSON.stringify(done) && qSame && xSame;
  const fTxt = fSel.length ? `普卡闪卡(${foilFmt(fSel)})` : '';
  const xTxt = xSel.length ? `兑换券入场特效 ${xSel.length} 张` : '';
  if (!sel.length && !done.length && !fSel.length && !fDone.length && !xSel.length && !xDone.length) sum.textContent = '把普通卡显示成带动画的高级异画或官方闪卡';
  else if (artSame && fSame) {
    const segs = (sel.length ? [`${sel.length} 张异画`] : []).concat(fTxt ? [fTxt] : []).concat(xTxt ? [xTxt] : []);
    const bad = failedOf(st, 'art');
    sum.innerHTML = bad.length ? `${segs.join(' + ')} · 有没换成的：${esc(bad[0])}` : `<span class="on">${segs.join(' + ')} 已生效</span>`;
  } else if (!sel.length && !fSel.length && !xSel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原卡面';
  else {
    const segs = (sel.length ? [`已选 ${sel.length} 张异画`] : []).concat(fTxt ? [fTxt] : []).concat(xTxt ? [xTxt] : []);
    sum.innerHTML = `<span class="on">${segs.join(' + ')}</span> · 点「一键替换」生效`;
  }
  $('#btnCardArt').disabled = !st.game.ok || !!st.task;
  $('#dotArt').hidden = artSame && fSame;
}

async function openCards() {
  S.cardSel = new Set((S.state && S.state.cardArt) || []);
  S.cardQuiet = new Set((S.state && S.state.cardQuiet) || []);
  S.setfxSel = new Set((S.state && S.state.cardSetfx) || []);
  $('#cardSearch').value = '';
  if (!S.cards) {
    try { const r = await listApi('/api/cards'); S.cards = r.cards; S.setfx = r.setfx || []; } catch (e) { fail(e); return; }
  }
  renderCards();
  softFocus($('#cardSearch'));
}

const QUIET_TIP = '打出这张卡时，异画专属的人物立绘登场演出。关掉后卡面异画照样显示，只是登场时放普通版的演出。'
  + '注意：如果你本来就拥有这张卡的真异画版，它的入场立绘也会一起关掉。';

function updateCardCount() {
  const nArt = (S.cards || []).length;
  const nFx = (S.setfx || []).length;
  $('#cardCount').textContent = `已选 ${S.cardSel.size} / ${nArt}` + (nFx ? ` · 入场特效 ${S.setfxSel.size} / ${nFx}` : '');
}

/* 按搜索框过滤后的 [动态异画, 兑换券入场特效] */
function cardsFound() {
  const q = $('#cardSearch').value.trim();
  const hit = (c) => !q || c.name.includes(q) || String(c.id).includes(q);
  return [(S.cards || []).filter(hit), (S.setfx || []).filter(hit)];
}

function renderCards() {
  const [list, fx] = cardsFound();
  const fxMap = new Map((S.setfx || []).map((c) => [c.id, c]));
  const shown = new Set();
  // 2026-12-11：原来一行一张、缩略图是卡组列表的横条图（很窄，认不出是哪张卡），改成和卡面互换页一样的网格：
  // 竖版卡面小图（同一个 /img/cardtex 接口），名字在下面，选中的描金边 + 右上角打勾；「入场立绘」按钮放在名字下面，
  // 没选中时只隐藏不拿掉（visibility），勾选/取消时格子高度不跳。整个格子是 label，点哪里都能勾选。
  // 2026-12-18：兑换券专属入场特效直接合并到同一张网格里，并通过左上角角标（动态异画 / 入场特效）与蓝/金配色一眼区分。
  const artNo = !!(S.state && S.state.game && S.state.game.cardArtOk === false);
  const artNoTip = '手机版国际服暂不支持卡面异画（改不了安装包里的游戏代码），但下方的兑换券入场特效照常可用';
  const tiles = list.map((c) => {
    const on = !artNo && S.cardSel.has(c.id);
    const tip = artNo ? artNoTip : (c.downloaded ? `${c.name}（#${c.id}）：动态异画，勾选后可替换动态卡面并控制入场立绘` : '这张卡的异画资源还没下载：先在游戏里打开一次这张卡的异画（商店/收藏），再回来勾选');
    const quiet = S.cardQuiet.has(c.id);
    const fxc = fxMap.get(c.id);
    let fxBtn = '';
    if (fxc) {
      shown.add(c.id);
      const fxOn = S.setfxSel.has(fxc.id);
      fxBtn = `<button type="button" class="quiet-btn fx-btn${fxOn ? '' : ' off'}" data-fxbtn="${fxc.id}"${fxc.downloaded ? '' : ' disabled'} title="${esc(SETFX_TIP)}">入场特效：${fxOn ? '开' : '关'}</button>`;
    }
    const kindTag = `<i class="art-kind hp">${fxc ? '动态+特效' : '动态异画'}</i>`;
    const artDis = artNo || !c.downloaded;
    return `<label class="art-tile${on ? ' on' : ''}${artDis ? ' off' : ''}" title="${esc(tip)}">
      <input type="checkbox" data-id="${c.id}"${on ? ' checked' : ''}${artDis ? ' disabled' : ''}>
      <span class="art-img">${c.tex ? `<img src="/img/cardtex/${c.tex}" alt="" loading="lazy" data-err="hide">`
        : c.shop ? `<img class="art-img-hp" src="/img/hpcard/${c.shop}" alt="" loading="lazy" data-err="hide">` : ''}${kindTag}<i class="art-check" aria-hidden="true">✓</i>${artNo ? '<i class="art-miss">暂不支持</i>' : c.downloaded ? '' : '<i class="art-miss">未下载</i>'}${c.shop ? `<button type="button" class="art-peek" data-peek="${c.id}" title="看看换成动态异画后是什么样">看异画</button>` : ''}</span>
      <span class="art-nm">${esc(c.name)}</span>
      <button type="button" class="quiet-btn${quiet ? ' off' : ''}" data-quiet="${c.id}"${artNo ? ' disabled' : ''} title="${esc(artNo ? artNoTip : QUIET_TIP)}">入场立绘：${quiet ? '关' : '开'}</button>${fxBtn}
    </label>`;
  });
  for (const c of fx) {
    if (shown.has(c.id)) continue;
    const on = S.setfxSel.has(c.id);
    const tip = c.downloaded ? `${c.name}（#${c.id}）：兑换券风格专属入场特效（只加落场光效，卡面不变）` : '这张卡的入场特效资源还没下载：等游戏下载完整资源（或在对战里见过一次）后再来勾选';
    tiles.push(`<label class="art-tile fx-tile${on ? ' on' : ''}${c.downloaded ? '' : ' off'}" title="${esc(tip)}">
      <input type="checkbox" data-fx="${c.id}"${on ? ' checked' : ''}${c.downloaded ? '' : ' disabled'}>
      <span class="art-img">${c.tex ? `<img src="/img/cardtex/${c.tex}" alt="" loading="lazy" data-err="hide">` : ''}<i class="art-kind fx">入场特效</i><i class="art-check" aria-hidden="true">✓</i>${c.downloaded ? '' : '<i class="art-miss">未下载</i>'}</span>
      <span class="art-nm">${esc(c.name)}</span>
      <button type="button" class="quiet-btn fx-btn${on ? '' : ' off'}" data-fxbtn="${c.id}"${c.downloaded ? '' : ' disabled'} title="${esc(SETFX_TIP)}">入场特效：${on ? '开' : '关'}</button>
    </label>`);
  }
  $('#cardList').innerHTML = tiles.length ? tiles.join('') : '<div class="plan-empty">没有找到这张卡</div>';
  updateCardCount();
}

const SETFX_TIP = '用兑换券换来的卡牌风格，打出时有一段专属的落场特效（雷电、火焰等）。打开后不用装备风格也会播放，卡面不变（想换风格卡面到「卡牌风格」里选）。'
  + '只改你电脑上的显示，对手看不到；对手打出这几张卡时你这边也会看到特效。低画质时只放前半段。';

async function saveSetfx() {
  try { onState(await api('/api/card_setfx', { ids: [...S.setfxSel] })); } catch (e) { fail(e); }
}

/* 「看异画」：普通版卡面和换成动态异画后的样子并排看（2026-12-14）。异画本身是骨骼动画，这里用商店里的成品卡图 */
function openArtPeek(id) {
  const c = (S.cards || []).find((x) => x.id === id);
  if (!c || !c.shop) return;
  $('#artPeekTitle').textContent = c.name;
  const a = $('#artPeekA');
  a.hidden = !c.tex;
  if (c.tex) a.src = `/img/cardtex/${c.tex}`;
  $('#artPeekNoA').hidden = !!c.tex;
  $('#artPeekB').src = `/img/hpcard/${c.shop}`;
  const on = S.cardSel.has(id);
  const btn = $('#artPeekPick');
  const artNo = !!(S.state && S.state.game && S.state.game.cardArtOk === false);
  btn.disabled = artNo || !c.downloaded;
  btn.textContent = !c.downloaded ? '异画资源还没下载' : on ? '取消勾选' : '勾选这张';
  btn.onclick = () => {
    const box = document.querySelector(`#cardList input[data-id="${id}"]`);
    if (box && !box.disabled) { box.checked = !box.checked; box.dispatchEvent(new Event('change', { bubbles: true })); }
    $('#artPeekOverlay').hidden = true;
  };
  $('#artPeekOverlay').hidden = false;
}

async function saveCards() {
  try {
    const quiet = [...S.cardQuiet].filter((id) => S.cardSel.has(id));
    onState(await api('/api/card_art', { ids: [...S.cardSel], quiet }));
  } catch (e) { fail(e); }
}

async function setCardPicks(art, fx) {
  S.cardSel = art; S.setfxSel = fx;
  renderCards();
  await saveCards();
  await saveSetfx();
}

/* 全选：列表里能勾的都选上，已选的和入场立绘开关不动 */
function selectAllCards() {
  const artNo = !!(S.state && S.state.game && S.state.game.cardArtOk === false);
  const [list, fx] = cardsFound();
  const was = [S.cardSel, S.setfxSel];
  const art = artNo ? [] : list.filter((c) => c.downloaded && !was[0].has(c.id));
  const eff = fx.filter((c) => c.downloaded && !was[1].has(c.id));
  const miss = new Set([...(artNo ? [] : list), ...fx].filter((c) => !c.downloaded).map((c) => c.id)).size;
  const note = miss ? `${miss} 张还没下载资源，没有选` : '';
  if (!art.length && !eff.length) { toast('ok', '没有可以再选的卡了', note); return; }
  setCardPicks(new Set([...was[0], ...art.map((c) => c.id)]), new Set([...was[1], ...eff.map((c) => c.id)]));
  undoToast('已全选', `新选异画 ${art.length} 张、入场特效 ${eff.length} 张${note ? `；${note}` : ''}`, () => setCardPicks(...was));
}

/* ------------------------------------------------------------------ 卡牌风格 */
function styleKey(m) { return JSON.stringify(Object.keys(m || {}).sort().map((k) => [k, m[k]])); }
function renderCardStyle(st) {
  const sel = st.cardStyle || {}, done = st.cardStyleApplied || {};
  const n = Object.keys(sel).length, nd = Object.keys(done).length;
  // 暗金框逐张选（2026-12-07 起，原来是一个总开关），和风格一起显示在这一栏
  const goldNo = !!(st.game && st.game.goldOk === false);
  const g = goldNo ? [] : (st.frameGoldCards || []), gd = st.frameGoldApplied || [];
  const same = styleKey(sel) === styleKey(done) && JSON.stringify(g) === JSON.stringify(gd)
    && styleKey(st.cardStyleRename) === styleKey(st.cardStyleRenameApplied);
  const segs = (n ? [`${n} 张风格`] : []).concat(g.length ? [`暗金框 ${g.length} 张`] : []);
  // 2026-12-11：缺联动风格数据包的那几张不会生效，别只写「已生效」。复核 2026-12-11：「已生效」的张数也要扣掉它们，
  // 以前写「卡牌风格 N 张 已生效 · M 张缺数据包」，N 里含着 M，同一行自相矛盾
  const xm = xMissing(st), m = xm.ids.length;
  const segsOk = (n - m > 0 ? [`${n - m} 张风格`] : []).concat(g.length ? [`暗金框 ${g.length} 张`] : []);
  const sum = $('#cardStyleSum');
  if (!n && !nd && !g.length && !gd.length) sum.textContent = '把卡显示成联动、Q 版等其它卡牌风格';
  else if (same) sum.innerHTML = segsOk.length ? `<span class="on">${segsOk.join(' + ')} 已生效</span>` : '';
  else if (!segs.length) sum.innerHTML = '已全部恢复原版 · 点「一键替换」生效';
  else sum.innerHTML = `<span class="on">已选 ${segs.join(' + ')}</span> · 点「一键替换」生效`;
  if (m) sum.innerHTML += `${sum.innerHTML ? ' · ' : ''}<b class="xpack-warn">${same ? '' : '其中 '}${m} ${xm.short}、换不上</b>`;
  $('#btnCardStyle').disabled = !st.game.ok || !!st.task;
  $('#dotStyle').hidden = same;
}

function renderNameDot(st) {
  const want = st.names || {}, done = st.namesApplied || {};
  const changed = styleKey(want) !== styleKey(done);
  const dot = $('#dotName');
  if (dot) dot.hidden = !changed;
}

/* ------------------------------------------------------------------ 卡牌改名 */
async function openNames() {
  S.names = Object.assign({}, (S.state && S.state.names) || {});
  const q = $('#nameSearch');
  q.value = '';
  if (!S.nameCards) {
    try { S.nameCards = (await listApi('/api/names')).cards; } catch (e) { fail(e); return; }
  }
  renderNames();
  softFocus(q);
}

function renderNames() {
  const q = ($('#nameSearch').value || '').trim();
  const all = S.nameCards || [];
  const list = all.filter((c) => !q || c.name.includes(q) || String(c.id).includes(q));
  const shown = list.slice(0, 300);
  $('#nameList').innerHTML = shown.length ? shown.map((c) => {
    const v = S.names[c.id] || '';
    return `<div class="name-row"><div class="nm">${esc(c.name)}<small>#${c.id}</small></div>
      <input type="text" class="name-input" data-id="${c.id}" maxlength="40" value="${esc(v)}"
        placeholder="${esc(c.name)}" spellcheck="false"></div>`;
  }).join('') + (list.length > shown.length ? `<div class="plan-empty">还有 ${list.length - shown.length} 张没显示，输入卡名或 ID 继续找</div>` : '')
    : '<div class="plan-empty">没有找到这张卡</div>';
  renderNameCount();
}
function renderNameCount() {
  $('#nameCount').textContent = `已改 ${Object.keys(S.names).length} 张 / 共 ${(S.nameCards || []).length} 张`;
}

let nameTimer = 0;
function queueSaveNames() {
  clearTimeout(nameTimer);
  nameTimer = setTimeout(saveNames, 400);
}

async function saveNames() {
  try {
    onState(await api('/api/names', { names: S.names }));
  } catch (e) { fail(e); }
}

async function openStyles() {
  S.styleSel = Object.assign({}, (S.state && S.state.cardStyle) || {});
  S.styleRename = { ...((S.state && S.state.cardStyleRename) || {}) };
  S.styleKeep = new Set(((S.state && S.state.cardStyleKeepVoice) || []).map(String));
  S.styleFace = new Set(((S.state && S.state.cardStyleFaceVoice) || []).map(String));
  $('#styleVoiceAll').checked = !S.state || S.state.cardStyleVoice !== false;
  S.goldSel = new Set(((S.state && S.state.frameGoldCards) || []).map(String));
  $('#styleSearch').value = '';
  // 筛选每次进页面都回到「全部」（和以前的「只看已选」一样不记）；紧凑模式记在 localStorage
  S.styleCls = 'all';
  S.styleOpen = null;
  $('#stylePack').value = '';
  $('#styleSelFilter').value = '';
  $('#styleHasVoice').checked = false;
  $('#styleHasGold').checked = false;
  $('#styleCompact').checked = styleCompactOn();
  S.setfxSel = new Set((S.state && S.state.cardSetfx) || []);
  if (!S.styleCards) {
    try { S.styleCards = (await listApi('/api/card_styles')).cards; } catch (e) { fail(e); return; }
  }
  if (!S.setfx) {      // 哪些卡有兑换券入场特效（和卡面异画页同一份列表）
    try { const r = await listApi('/api/cards'); S.cards = S.cards || r.cards; S.setfx = r.setfx || []; } catch (e) { if (e === STALE) return; S.setfx = []; }
  }
  renderStyles();
  softFocus($('#styleSearch'));
}

/* 联动风格数据包（哥斯拉、王者基多拉）：2.5.4 起不随工具分发，GitHub 发布页单独附一份，这里点按钮才下载（手机版不提供） */
/* 选了联动风格、但因为没下载数据包（或数据包里没有这个风格）替换时会保持原版的卡（2026-12-11）。
   后端按配置算好放在 xstylePack.missingSel / missingNames；同一张卡选了卡面异画/自定义卡面的不算，手机版恒为空 */
function xMissing(st) {
  const x = (st && st.xstylePack) || {};
  const ids = x.supported ? (x.missingSel || []) : [];
  // have：有数据包、只是里面没有这些风格（旧数据包）；短标签据此说「缺数据包」还是「数据包里没有」（复核 2026-12-11）
  const have = !!x.have;
  return { ids, have, names: ids.map((id, i) => (x.missingNames || [])[i] || String(id)),
    short: have ? '张联动风格数据包里没有' : '张联动风格缺数据包' };
}

function renderXPack(st) {
  renderXPackBanner(st);
  const bar = $('#xpackBar');
  if (!bar) return;
  const x = st.xstylePack || {};
  const xm = xMissing(st);
  // 有数据包但里面没有选中的风格（数据包旧了）也要显示，好重新下载
  bar.hidden = !x.supported || (!!x.have && !xm.ids.length);
  if (bar.hidden) return;
  bar.classList.toggle('warn', xm.ids.length > 0);    // 有卡因此换不上时更醒目
  const busy = st.task && st.task.kind === 'xstyles';
  // 复核 2026-12-11：去掉了「你选过 N 张卡的联动风格，下载数据包后才会生效」那个分支：N（waiting）把同时选了
  // 动态异画/自定义卡面的卡也算进去，这些卡下好数据包也不会用联动风格，话是错的；会生效的都在 missingSel 里
  $('#xpackText').innerHTML = (xm.ids.length
    ? `<b>你选了 ${xm.ids.length} 张联动风格卡（${esc(xm.names.join('、'))}），${x.have ? '现有的数据包里没有这些风格' : '还没有下载数据包'}，替换时这几张会保持原版。下载好后再点「一键替换」。</b>`
    : '')
    + '国际服联动风格（哥斯拉、王者基多拉）需要另外下载数据包（约 26 MB），不下载也不影响其它风格。';
  const btn = $('#xpackBtn');
  btn.disabled = !!st.task;
  btn.textContent = busy ? '正在下载…' : '下载联动风格数据包';
}

/* 页面顶部的「联动风格缺数据包」提示（2026-12-11）：选了联动风格又没下载数据包时，以前只有卡牌风格页有一行字，
   替换还报成功，用户以为换上了。关掉后这次不再出现；数据包下好（missingSel 变空）自动消失 */
function renderXPackBanner(st) {
  const ban = $('#bannerXpack');
  if (!ban) return;
  const xm = xMissing(st);
  const x = st.xstylePack || {};
  const text = xm.ids.length ? `你选了 ${xm.ids.length} 张联动风格卡（${xm.names.join('、')}），`
    + `${x.have ? '现有的联动风格数据包里没有这些风格' : '还没有下载联动风格数据包'}，这几张卡替换时会保持原版。` : '';
  // 复核 2026-12-11：在卡牌风格页时页内已经有变成警告色的下载条，顶部再挂一条几乎一样的话和第二个下载按钮显得乱，只留页内的
  // （在这一页时也不算进顶栏的「N 条提示」）
  const active = !!xm.ids.length && S.tab !== 'style';
  S.banMuted.xpack = active && banIsOff('xpack', text);
  ban.hidden = !active || S.banMuted.xpack;
  ban.dataset.text = text;
  renderBanChip();
  if (ban.hidden) return;
  $('#xpackBanText').textContent = text;
  const busy = st.task && st.task.kind === 'xstyles';
  const btn = $('#xpackBanBtn');
  btn.disabled = !!st.task;
  btn.textContent = busy ? '正在下载…' : '去下载';
}

/* 顶部提示的「去下载」：跳到卡牌风格页（能看到下载条和进度，下好后顺手选风格、点一键替换），同时直接开始下载 */
function xpackBannerGo() {
  setTab('style');
  if (!(S.state && S.state.task)) downloadXPack();
}

async function downloadXPack() {
  try { onState(await api('/api/xstyles_download', {})); } catch (e) { fail(e); }
}

async function reloadStyleCards() {
  // 数据包下好后风格列表要多出联动风格：重新读，已选的不动
  S.styleCards = null;
  if (S.tab !== 'style') return;
  try { S.styleCards = (await listApi('/api/card_styles')).cards; } catch (e) { fail(e); return; }
  renderStyles();
}

/* 卡牌风格页的筛选（2026-12-11：137 张风格卡原来只能搜名字、一张张点，难找）。
   搜索、职业、卡包、带语音、有暗金框、已选/未选全部叠加；skipCls 用来给职业按钮算「其它条件下每个职业有几张」，
   和换皮页的职业按钮一样 */
function styleFiltered(skipCls) {
  const q = $('#styleSearch').value.trim();
  const pack = $('#stylePack').value, selF = $('#styleSelFilter').value;
  const voice = $('#styleHasVoice').checked, gold = $('#styleHasGold').checked;
  const gsel = S.goldSel || (S.goldSel = new Set());
  const cls = S.styleCls == null ? 'all' : S.styleCls;
  return (S.styleCards || []).filter((c) => {
    // 风格名也能搜（「哥斯拉」「王者基多拉」挂在阿尔比昂巴哈姆特、武皇的变貌·贝尔铁佐名下，只搜卡名找不到）
    if (q && !(c.name.includes(q) || String(c.id).includes(q)
        || (c.styles || []).some((s) => (s.name || '').includes(q) || (s.cardName || '').includes(q)))) return false;
    if (!skipCls && cls !== 'all' && Number(c.cls || 0) !== cls) return false;
    if (pack && String(c.pack || 0) !== pack) return false;
    if (voice && !(c.styles || []).some((s) => s.voice)) return false;
    if (gold && !c.gold) return false;          // 和卡名旁「暗金框」按钮出现的条件一样
    const picked = !!S.styleSel[c.id] || gsel.has(String(c.id));
    if (selF === 'sel' && !picked) return false;
    if (selF === 'unsel' && picked) return false;
    return true;
  });
}

function stylePackName(c) { return c.packName || `卡包 ${c.pack}`; }

/* 职业按钮（和换皮页同一套 CLASSES、同样的 .cchip 样式）和卡包下拉：只列风格卡里实际有的 */
function renderStyleFilters() {
  const all = S.styleCards || [];
  const present = new Set(all.map((c) => Number(c.cls || 0)));
  if (S.styleCls !== 'all' && !present.has(S.styleCls)) S.styleCls = 'all';
  const pool = styleFiltered(true);
  $('#styleClassBar').innerHTML = all.length ? CLASSES.filter((c) => c.cls === 'all' || present.has(c.cls)).map((c) => {
    const n = c.cls === 'all' ? pool.length : pool.filter((x) => Number(x.cls || 0) === c.cls).length;
    const on = S.styleCls === c.cls;
    return `<button type="button" class="cchip${on ? ' on' : ''}" data-cls="${c.cls}" aria-pressed="${on}"${c.color ? ` style="--cc:${c.color}"` : ''}>`
      + `<svg class="ico"><use href="#${c.icon}"/></svg>${esc(c.name)}<span class="n">${n}</span></button>`;
  }).join('') : '';
  const sel = $('#stylePack');
  const packs = new Map();
  all.forEach((c) => { if (c.pack && !packs.has(c.pack)) packs.set(c.pack, stylePackName(c)); });
  // 卡包下拉只在列表变了（第一次读、联动风格数据包下好后重读）时重建，免得每次重画把用户选的值冲掉
  const key = [...packs.keys()].join(',');
  if (sel.dataset.key !== key) {
    const v = sel.value;
    sel.dataset.key = key;
    sel.innerHTML = '<option value="">全部卡包</option>' + [...packs.entries()].sort((a, b) => a[0] - b[0])
      .map(([p, name]) => `<option value="${p}">${esc(name)}</option>`).join('');
    sel.value = packs.has(Number(v)) ? v : '';
  }
}

const STYLE_COMPACT_STORE = 'svwb.styleCompact';
// 复核 2026-12-11：多了职业、筛选两行后，矮屏（1366×768）普通模式只露两张半卡。没存过偏好、窗口不高于 820 时默认一屏多张
function styleCompactOn() {
  let v = null;
  try { v = localStorage.getItem(STYLE_COMPACT_STORE); } catch (e) { /* 忽略 */ }
  return v === null ? window.innerHeight <= 820 : v === '1';
}

/* 批量（2026-12-11）：只作用于当前筛选结果。只改选的风格；暗金框、保留原版语音是逐张的设置，不跟着批量改。
   实际要改的超过 20 张先问一句，免得筛选条件没设好一下子改了一大片 */
function styleBatch(kind) {
  const list = styleFiltered();
  if (!list.length) return;
  if (kind === 'first') {
    // 「第一个风格」= 列表里排第一个的风格；它的卡面没下载（按钮是灰的、点不了）就取下一个能选的，一个都没有就跳过。
    // 复核 2026-12-11：页面上没有「风格 1」这个叫法，按钮、确认框、提示统一说「第一个风格」
    const pick = list.map((c) => [c, (c.styles || []).find((s) => s.downloaded)]);
    const ok = pick.filter(([, s]) => s);
    if (!ok.length) { toast('warn', '筛选出的卡风格卡面都还没下载'); return; }
    const change = ok.filter(([c, s]) => Number(S.styleSel[c.id] || 0) !== s.sid);
    if (!change.length) { toast('ok', '筛选出的卡都已经换成第一个风格了'); return; }
    if (change.length > 20 && !confirm(`把筛选出的 ${change.length} 张卡都换成第一个风格？\n暗金框、语音设置不变。`)) return;
    change.forEach(([c, s]) => { S.styleSel[c.id] = s.sid; });
    const skip = list.length - ok.length;
    toast('ok', `已把 ${change.length} 张卡换成第一个风格`, (skip ? `${skip} 张的风格卡面还没下载，没改。` : '') + '点「一键替换」生效。');
  } else {
    const change = list.filter((c) => S.styleSel[c.id]);
    if (!change.length) { toast('ok', '筛选出的卡都已经是原版了'); return; }
    if (change.length > 20 && !confirm(`把筛选出的 ${change.length} 张卡都改回原版？\n暗金框、语音设置不变。`)) return;
    change.forEach((c) => { delete S.styleSel[c.id]; delete S.styleRename[c.id]; });
    toast('ok', `已把 ${change.length} 张卡改回原版`, '点「一键替换」生效。');
  }
  const top = $('#styleList').scrollTop;
  renderStyles();
  $('#styleList').scrollTop = top;
  saveStyles();
}

/* 选了卡牌风格、又在「一代卡面 / 卡面互换」里连语音一起换了的卡：语音用哪边的可以选（2026-12-24）。
   返回卡面替换那边的叫法；没有换语音的、选了动态异画的（以异画为准）返回空 */
function faceVoiceName(id) {
  const st = S.state || {};
  if ((st.cardArt || []).includes(Number(id))) return '';
  if ((st.cardFaces || []).some((p) => p.target === Number(id) && p.voice !== false)) return '卡面互换';
  return ((st.customCards || {})[String(id)] || {}).voiceSha1 ? '一代卡面' : '';
}
/* 这张卡选了风格，语音却用卡面替换那边的（联动风格的语音不能分开选） */
function faceVoiceOn(id) {
  const st = S.state || {}, sid = Number((st.cardStyle || {})[id] || 0);
  return !!sid && !(sid >= 81000000 && sid < 82000000) && (st.cardStyleFaceVoice || []).includes(Number(id)) && !!faceVoiceName(id);
}
function styleRenameHtml(c, sel) {
  if (!sel || !sel.cardName) return '';
  const manual = ((S.state || {}).names || {})[c.id];
  if (manual) return `<em>手动卡名：${esc(manual)}</em>`;
  // 以前联动包默认替换名字，游戏自带风格默认保留原名。
  const on = S.styleRename[c.id] ?? !!sel.intl;
  return `<button type="button" class="quiet-btn rename-btn${on ? '' : ' off'}" data-rename="${c.id}" data-default="${!!sel.intl}"
    aria-pressed="${on}" aria-label="跟随风格改名为${esc(sel.cardName)}" title="打开后显示为「${esc(sel.cardName)}」">改名：${on ? '开' : '关'}</button>`
    + `<em class="rename-preview"${on ? '' : ' hidden'}>改为「${esc(sel.cardName)}」</em>`;
}

function styleVoiceHtml(c, sel) {
  const id = String(c.id), other = sel && !sel.intl ? faceVoiceName(id) : '';
  const own = !!(sel && sel.voice && $('#styleVoiceAll').checked), keep = S.styleKeep.has(id);
  if (!other) return own ? `<button type="button" class="quiet-btn voice-btn${keep ? ' off' : ''}" data-voice="${id}" title="${esc(VOICE_TIP)}">语音：${keep ? '原版' : '风格版'}</button>` : '';
  const cur = S.styleFace.has(id) ? 'face' : own && !keep ? 'style' : 'orig';
  const o = (v, t) => `<option value="${v}"${cur === v ? ' selected' : ''}>${t}</option>`;
  return `<select class="quiet-btn voice-src" data-voice-src="${id}" title="${esc(VOICE_SRC_TIP)}" aria-label="${esc(c.name)} 的语音来源">`
    + (own ? o('style', '语音：来自卡牌风格') : '') + o('face', `语音：来自${other}`) + o('orig', '语音：原版') + '</select>';
}

function renderStyles() {
  const all = S.styleCards || [];
  const gsel = S.goldSel || (S.goldSel = new Set());
  const goldNo = !!(S.state && S.state.game && S.state.game.goldOk === false);
  renderStyleFilters();
  const list = styleFiltered();
  const selF = $('#styleSelFilter').value;
  const filtering = !!($('#styleSearch').value.trim() || S.styleCls !== 'all' || $('#stylePack').value || selF
    || $('#styleHasVoice').checked || $('#styleHasGold').checked);
  // 紧凑模式（2026-12-11）：每张卡缩成「卡名 + 当前选中风格的小图」，一行放好几张；点一张就地展开成原来的完整一行
  // （原版 + 各风格、语音、暗金框、同时换都在里面），再点「收起」或别的卡收回去
  const compact = $('#styleCompact').checked;
  $('#styleList').classList.toggle('compact', compact);
  const darkTip = '游戏里这个风格另有带暗金框的版本（两者插画相同）。选风格只换插画；要暗金框，点卡名旁边的「暗金框」按钮单独给这张卡打开。';
  $('#styleList').innerHTML = list.length ? list.map((c) => {
    const cur = Number(S.styleSel[c.id] || 0);
    if (compact && String(c.id) !== S.styleOpen) {
      const cs = c.styles.find((s) => (s.sids || [s.sid]).includes(cur));
      const g = gsel.has(String(c.id));
      return `<button type="button" class="style-mini${cur || g ? ' on' : ''}" data-open="${c.id}" title="${esc(c.name + ((c.also || []).length ? '\n同时换：' + c.also.join('、') : '') + '\n点一下选风格')}">
        <img src="/img/cardtex/${cs ? cs.tex : c.origTex}" alt="" loading="lazy" data-err="hide">
        ${g ? '<i class="gold-tag">暗金框</i>' : ''}<b>${esc(c.name)}</b><small>${esc(cs ? cs.name : '原版')}</small></button>`;
    }
    const opt = (s) => {
      const on = s ? (s.sids || [s.sid]).includes(cur) : !cur;
      const tip = s && !s.downloaded ? '这个风格的卡面还没下载' : s && s.darkGold ? darkTip : (s && s.cardName);
      return `<button type="button" class="style-opt${on ? ' on' : ''}" data-card="${c.id}" data-sid="${s ? s.sid : 0}"${s && !s.downloaded ? ' disabled' : ''}${tip ? ` title="${esc(tip)}"` : ''}>
        <img src="/img/cardtex/${s ? s.tex : c.origTex}" alt="" loading="lazy" data-err="hide">
        ${s && s.darkGold ? '<i class="gold-tag">暗金框</i>' : ''}<span>${esc(s ? s.name : '原版')}${s && s.voice ? ' · 语音' : ''}</span></button>`;
    };
    const also = (c.also || []).length ? `<em>同时换：${esc(c.also.join('、'))}</em>` : '';
    const sel = c.styles.find((s) => (s.sids || [s.sid]).includes(cur));
    const vbtn = styleVoiceHtml(c, sel);
    const gOn = gsel.has(String(c.id));
    const gbtn = c.gold
      ? `<button type="button" class="quiet-btn gold-btn${gOn ? '' : ' off'}" data-gold="${c.id}"${goldNo ? ' disabled' : ''} title="${esc(goldNo ? GOLD_TIP_INTL : GOLD_TIP)}">暗金框：${gOn ? '开' : '关'}</button>` : '';
    const fold = compact ? `<button type="button" class="quiet-btn off fold-btn" data-fold="${c.id}">收起</button>` : '';
    const fx = (S.setfx || []).find((x) => x.id === Number(c.id));
    const fxOn = !!(fx && S.setfxSel && S.setfxSel.has(fx.id));
    const xbtn = fx
      ? `<button type="button" class="quiet-btn setfx-btn${fxOn ? '' : ' off'}" data-setfx="${fx.id}"${fx.downloaded ? '' : ' disabled'} title="${esc(fx.downloaded ? SETFX_TIP : '这张卡的入场特效资源还没下载')}">入场特效：${fxOn ? '开' : '关'}</button>` : '';
    return `<div class="style-card${cur || gOn ? ' on' : ''}${compact ? ' open' : ''}" data-card-id="${c.id}">
      <div class="nm">${esc(c.name)}<small>#${c.id}</small>${also}${vbtn}${styleRenameHtml(c, sel)}${gbtn}${xbtn}${fold}</div>
      <div class="style-opts">${opt(null)}${c.styles.map(opt).join('')}</div>
    </div>`;
  }).join('') : `<div class="plan-empty">${!all.length ? '没有找到这张卡' : selF === 'sel' && !$('#styleSearch').value.trim() && S.styleCls === 'all'
    && !$('#stylePack').value && !$('#styleHasVoice').checked && !$('#styleHasGold').checked ? '还没有选任何风格' : '没有符合条件的卡'}</div>`;
  $('#styleCount').textContent = `已选 ${Object.keys(S.styleSel).length} 张 / 共 ${all.length} 张有风格`
    + (gsel.size ? ` · 暗金框 ${gsel.size} 张` : '');
  // 复核 2026-12-11：没筛选时「全部 N 张」和上面的「共 N 张有风格」重复，省出宽度免得筛选行折行
  $('#styleShown').textContent = filtering ? `筛选后 ${list.length} 张` : '';
  $('#styleBatchFirst').disabled = $('#styleBatchOrig').disabled = !list.length;
}

const GOLD_TIP = '给这张卡显示官方暗金框（普通版、闪卡版一起），其它卡不受影响。插画不变：没选风格就是原版插画 + 暗金框，'
  + '选了风格就是风格插画 + 暗金框。只有你自己的屏幕上看得到；改完要完全退出游戏再替换。';
const GOLD_TIP_INTL = '手机版国际服暂不支持暗金卡框（改不了安装包里的游戏代码）。';

const VOICE_TIP = '这个风格带专属语音（打出、攻击、进化、破坏时的台词）。默认跟着风格换；选「原版」就保留这张卡原来的语音，插画和特效照样换成风格的。'
  + '注意：如果你本来就拥有这个风格，它的语音也会一起变回原版。';

const VOICE_SRC_TIP = '这张卡选了卡牌风格，又在「一代卡面」或「卡面互换」里换了语音。卡面、特效用风格的，语音用哪边的在这里选。';

async function saveStyles() {
  try {
    const keepVoice = [...S.styleKeep].filter((id) => S.styleSel[id]).map(Number);
    const faceVoice = [...S.styleFace].filter((id) => S.styleSel[id]).map(Number);
    const voice = $('#styleVoiceAll').checked;
    const goldCards = [...(S.goldSel || [])].map(Number);
    onState(await api('/api/card_style', { styles: S.styleSel, keepVoice, faceVoice, voice, goldCards, rename: S.styleRename }));
  } catch (e) { fail(e); }
}
