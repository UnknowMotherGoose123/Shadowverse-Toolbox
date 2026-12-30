const sv = window.SvWin || null;            // 手机悬浮窗：收起、关闭、大小、透明度、复制都交给安装包
if (sv) document.documentElement.classList.add('mini');
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const post = async (u, d) => {
  const r = await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-SVWB': '1' }, body: JSON.stringify(d || {}) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || '出错了');
  return j;
};
let tab = 'deck', st = null, last = {}, shown = '', say = '', sayT = 0, confirmOff = false;
try { if (localStorage.getItem('hide0') === '1') $('#hide0').checked = true; } catch (e) { /* 忽略 */ }

function tell(t) { say = t; clearTimeout(sayT); sayT = setTimeout(() => { say = ''; foot(); }, 3500); foot(); }
function foot() {
  const d = st && st.stage === 'ready' ? st.deck : null;
  $('#copy').hidden = !d;
  $('#site').hidden = !d || d.pick;                 // 官网只认构筑的卡组，双选的打开是 404
  $('#copy').textContent = $('#mCopy').textContent = d && d.pick ? '复制卡表' : '复制卡组码';
  $('#copy').title = d && d.pick ? '双选的卡组没有卡组码，复制的是卡名和张数' : '复制后在游戏里「输入卡组码」直接粘贴';
  let t = say;
  if (!t && st && st.stage === 'ready' && st.memError && (st.battle || st.deck)) t = `现在读不到游戏，上面是之前的记录。${st.memError}`;
  if (!t && st && st.stage === 'ready') {
    if (!st.battle) t = d ? '选好的卡组，开打后自动记' : '';
    else if (!st.total) t = (st.choices || []).length ? '' : '没读到卡组，只记打出的牌';
    else if (st.unseen) t = `有 ${st.unseen} 张离开牌库但看不到是哪张`;
    else if (!st.exact) t = '和游戏里的剩余张数对不上，仅供参考';
    if (st.battle && st.partial) t = '记牌器有改进：关掉游戏，在主窗口重新替换一次，才有增幅次数、对手的衍生法术、全明星双选的卡组';
    if (sv) t = t.replace('主窗口', '工具箱');
  }
  $('#note').textContent = t || '';
  $('#foot').hidden = !t && (!d || !!sv);
}
/* 双选的卡组没有卡组码：复制卡名和张数 */
function deckText(s) {
  if (!s.deck.pick) return s.deck.code;
  const own = s.cards.filter((c) => c.n);
  return [`${s.deck.cls} 双选 ${s.total} 张`, ...own.map((c) => `${c.n}× ${c.name}（${c.cost} 费）`)].join('\n');
}
const copied = () => st.deck.pick ? '已复制卡表' : '已复制卡组码';
const art = (id) => `<div class="art" style="background-image:url(/img/card/${id})"></div>`;
function empty(h, p, btn) { return `<div class="empty"><b>${h}</b>${p}${btn ? `<br><button class="go" id="go" type="button">${btn}</button>` : ''}</div>`; }

/* 对手手里的衍生法术：只有游戏公开过的；张数推不准的标「?」 */
let oppoShown = '';
function oppo(o) {
  const h = !o ? '' : o.cards.map((c) => `<div class="row r${c.rarity} t${c.type}" title="${esc(c.name)}：对手手里${c.sure ? `还有 ${c.n} 张` : `大约 ${c.n} 张，有牌离开手牌时没公开是哪张，或他可能还有别的同名牌`}">${art(c.id)}<span class="gem">${c.cost}</span><span class="nm">${esc(c.name)}</span><span class="n">${c.n}${c.sure ? '' : '<i>?</i>'}</span></div>`).join('')
    + (o.hidden ? `<p>另有最多 ${o.hidden} 张没公开是什么牌</p>` : '') + (o.late ? '<p>中途才开始记，之前加进去的不算</p>' : '');
  $('#oppo').hidden = !h;
  $('#sides').hidden = $('#oppo').hidden && $('#boost').hidden;
  if (h !== oppoShown) { $('#oppoList').innerHTML = h; oppoShown = h; }
}

/* 自己的魔力增幅：这局几次，手上能被增幅的牌各几次 */
let boostShown = '';
function boost(o) {
  const h = !o ? '' : o.cards.map((c) => `<div class="row r${c.rarity} t${c.type}" title="${esc(c.name)}：这张牌已经被增幅 ${c.n} 次">${art(c.id)}<span class="gem">${c.cost}</span><span class="nm">${esc(c.name)}</span>${c.copies > 1 ? `<span class="tag">${c.copies} 张</span>` : ''}<span class="n">${c.n}</span></div>`).join('');
  $('#boost').hidden = !o;
  if (!o) { boostShown = ''; return; }
  $('#boostN').textContent = `${o.least ? '至少 ' : ''}${o.n} 次`;
  if (h !== boostShown) { $('#boostList').innerHTML = h; boostShown = h; }
}

function draw() {
  const s = st, ready = s.stage === 'ready', has = ready && (s.battle || s.deck);
  $('#pin').classList.toggle('on', s.win.top);
  $('#pin').title = s.win.top ? '已置顶，点一下取消' : '窗口置顶';
  if (sv) s.win.alpha = alphaNow;
  $('#mCopy').hidden = !(ready && s.deck);
  $('#dot').textContent = has ? s.count : '–';
  if (document.activeElement !== $('#alpha')) { $('#alpha').value = s.win.alpha; $('#alphaV').textContent = s.win.alpha + '%'; }
  $('#uninstall').hidden = !ready || !!s.intl;
  $('#tabs').hidden = !has;
  $('.count').hidden = !has;
  $('#cnt').textContent = has ? s.count : '';
  $('#tot').textContent = has && s.total ? '/' + s.total : '';
  $('#bar').style.width = has && s.total ? Math.min(100, s.count / s.total * 100) + '%' : '0';
  const pick = !!(ready && s.deck && s.deck.pick), cls = ready && s.deck ? s.deck.cls + (pick ? '双选' : '') : '';
  $('#line1').textContent = !has ? '记牌器' : !s.battle ? pick ? cls : `${cls}卡组` : s.battle.mulligan ? '换牌中' : sv ? `${s.battle.turn}回合` : `第 ${s.battle.turn} 回合`;
  $('#line2').textContent = !has ? '' : !s.battle ? pick && s.total < 30 ? `选牌中 ${s.total} / 30` : '等待开始' : [s.battle.first ? '先手' : '后手', sv ? '' : cls].filter(Boolean).join(' · ') + (s.memError ? sv ? ' 出错' : '（读取出错）' : s.running ? '' : sv ? ' 上次' : '（上次的记录）');
  $('#line2').title = $('#line2').textContent;
  $('#pn').textContent = has && s.plays.length ? s.plays.length : '';
  $('#fn').textContent = has && s.battle && s.foe && s.foe.n ? s.foe.n : '';
  let h = '';
  if (s.task) {
    h = empty('正在写入游戏…', esc(s.task.text || s.task.label) + (s.task.total ? `<br>${s.task.done} / ${s.task.total}` : ''));
  } else if (s.stage === 'nogame') h = empty('还没选游戏目录', sv ? '先回工具箱，等它找到影之诗。' : '先在工具主窗口里选好影之诗的安装目录。');
  else if (s.stage === 'unsupported') h = empty('用不了记牌器', esc(s.why || '记牌器只支持电脑版。'));
  else if (s.stage === 'install') {
    h = s.waiting ? empty('等游戏关闭', '关掉游戏后会自动装好，<br>再打开游戏就能用。')
      : sv ? empty('先装进游戏', '装一次就行。会改游戏代码，让游戏把你自己的卡组和牌写进手机的系统日志；对手那边只记公开过的衍生牌。会和替换方案一起写入。', '装上记牌器')
      : empty('先装进游戏', '装一次就行。会改游戏代码，让游戏把你自己的<br>卡组和牌写进日志；对手那边只记公开过的衍生牌。<br>会和主窗口里的替换方案一起写入。', '装上记牌器');
  } else if (s.intl && !has) h = s.memError ? empty('暂时读不到对局', esc(s.memError)) : s.mem === 'nogame' || !s.running && s.mem !== 'wait'
      ? empty('游戏没开', '打开国际服进对局就会自动记。<br>只读你自己的牌和对手打出过的牌，不改游戏文件。<br>国际服是测试功能，可能不准。')
      : empty('等对局开始', '在选卡组的界面停几秒，工具会记住你的卡组，<br>开打后自动认出是哪副。<br>只读你自己的牌和对手打出过的牌，不改游戏文件。<br>国际服是测试功能，可能不准。');
  else if (!has && s.memError) h = empty('暂时读不到对局', esc(s.memError));
  else if (!has) h = empty(s.running ? '等你选卡组' : '游戏没开', s.running ? '在匹配或练习界面选好卡组，<br>这里就会显示整副牌。' : '打开游戏，选好卡组就会显示。');
  else if (tab === 'deck') {
    h = s.total ? (s.picked ? '<button class="repick" id="repick" type="button">不是这副？重新选</button>' : '') + s.cards.map((c) => {
      const p = s.count > 0 && c.left ? (Math.min(1, c.left / s.count) * 100).toFixed(1) + '%' : '';
      const hit = last[c.id] !== undefined && last[c.id] > c.left;
      return `<div class="row r${c.rarity} t${c.type}${c.left ? '' : ' zero'}${hit ? ' hit' : ''}" title="${esc(c.name)}：还剩 ${c.left}${c.n ? ' / ' + c.n : '（不是卡组里的，效果放进牌库的）'}">${art(c.id)}<span class="gem">${c.cost}</span><span class="nm">${esc(c.name)}</span>${c.n ? '' : '<span class="tag">加入</span>'}<span class="pr">${p}</span><span class="n">${c.left}</span></div>`;
    }).join('') : (s.choices || []).length ? empty('用的是哪副卡组？', '这几副都对得上，点一下你用的那副。<br>抽到更多牌后也会自己认出来。')
      + `<div class="pick">${s.choices.map((c) => `<button type="button" data-k="${esc(c.key)}">${esc(c.name)}<small>${esc(c.cls)}</small></button>`).join('')}</div>`
      : s.intl ? empty('还没认出卡组', '这副卡组工具还没见过。<br>下局开打前在选卡组的界面停几秒，<br>记住一次以后就不用了。') : empty('没读到卡组', '重新打开一次选卡组的界面就能读到<br>（匹配、练习、乐园对战、广场赛都行）。');
  } else if (tab === 'foe') {
    const f = s.battle ? s.foe : null;
    h = f && f.cards.length ? `<p class="foehint">对手打出过 ${f.n} 张，按费用排${f.late ? '。中途才开始记，可能不全' : ''}</p>` + f.cards.map((c) => `<div class="row r${c.rarity} t${c.type}" title="${esc(c.name)}：对手打出过 ${c.n} 张">${art(c.id)}<span class="gem">${c.cost}</span><span class="nm">${esc(c.name)}</span>${c.token ? '<span class="tag">衍生</span>' : ''}<span class="n">${c.n}</span></div>`).join('')
      : !f ? empty('还没开打', '开打后，对手打出的牌会记在这里。')
      : f.known ? empty('对手还没打出牌', f.late ? '中途才开始记，之前打出的看不到。' : '打出的牌会按费用列在这里。')
      : empty('还没有对手的记录', !s.intl && s.partial ? `装的记牌器比较旧，记不到对手的牌。<br>关掉游戏，在${sv ? '工具箱' : '主窗口'}重新替换一次就有了。` : '等对局有动静后再看看。');
  } else {
    h = s.plays.length ? s.plays.map((c, i) => `<div class="row r${c.rarity} t${c.type}">${art(c.id)}<span class="gem">${c.cost}</span><span class="nm">${esc(c.name)}</span>${c.token ? '<span class="tag">衍生</span>' : ''}<span class="n">${i + 1}</span></div>`).reverse().join('')
      : empty('还没打出牌', '打出的牌会按顺序记在这里。');
  }
  boost(ready && s.battle && !s.task ? s.boost : null);
  oppo(ready && s.battle && !s.task ? s.oppo : null);
  const key = tab + h.replace(/ hit"/g, '"');
  if (key !== shown) {
    const m = $('#list'), top = m.scrollTop;
    m.innerHTML = h; m.scrollTop = top; shown = key;
    const go = $('#go');
    const pick = async (key) => { try { st = await post('/api/tracker/deck', { key }); draw(); } catch (e) { tell(e.message); } };
    document.querySelectorAll('.pick button').forEach((b) => { b.onclick = () => pick(b.dataset.k); });
    if ($('#repick')) $('#repick').onclick = () => pick('');
    if (go) go.onclick = async () => { go.disabled = true; try { st = await post('/api/tracker/install', { on: true }); draw(); } catch (e) { tell(e.message); go.disabled = false; } };
  }
  last = has && s.battle ? Object.fromEntries(s.cards.map((c) => [c.id, c.left])) : {};
  document.body.classList.toggle('hide0', $('#hide0').checked && !!(has && s.battle));
  foot();
}
async function tick() {
  try {
    const r = await fetch('/api/tracker'), j = await r.json();
    if (!r.ok) throw new Error(j.error);
    st = j; draw();
  } catch (e) {
    $('#line2').textContent = e instanceof TypeError ? '工具已关闭' : String(e.message || e);
    if (sv && !st) { $('#tabs').hidden = true; $('#list').innerHTML = empty('记牌器读不到数据', esc($('#line2').textContent)); shown = ''; }
  }
  setTimeout(tick, st && st.battle ? 500 : 900);
}
$('#tabs').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; tab = b.dataset.t; document.querySelectorAll('#tabs button').forEach((x) => x.classList.toggle('on', x === b)); $('#list').scrollTop = 0; if (st) draw(); };
let alphaNow = sv ? sv.alpha(0) : 100;
const win = async (d) => { try { st.win = await post('/api/tracker/win', d); draw(); } catch (e) { tell(e.message); } };
$('#pin').onclick = () => st && win({ top: !st.win.top });
$('#more').onclick = () => { const m = $('#menu'); m.hidden = !m.hidden; $('#more').setAttribute('aria-expanded', String(!m.hidden)); $('#more').classList.toggle('on', !m.hidden); };
let aT = 0;
$('#alpha').oninput = (e) => { $('#alphaV').textContent = e.target.value + '%'; clearTimeout(aT); if (sv) { alphaNow = sv.alpha(Number(e.target.value)); return; } aT = setTimeout(() => st && win({ alpha: Number(e.target.value) }), 60); };
$('#alpha').onchange = (e) => e.target.blur();
$('#hide0').onchange = (e) => { try { localStorage.setItem('hide0', e.target.checked ? '1' : '0'); } catch (x) { /* 忽略 */ } if (st) draw(); };
$('#uninstall').onclick = async () => {
  const b = $('#uninstall');
  if (!confirmOff) { confirmOff = true; b.textContent = '再点一次确认卸下'; setTimeout(() => { confirmOff = false; b.textContent = '从游戏里卸下记牌器'; }, 3000); return; }
  try { st = await post('/api/tracker/install', { on: false }); closeMenu(); draw(); } catch (e) { closeMenu(); tell(e.message); }
};
$('#copy').onclick = async () => { try { await navigator.clipboard.writeText(deckText(st)); tell(copied()); } catch (e) { tell('复制失败'); } };
$('#site').onclick = () => window.open(st.deck.url, '_blank');
window.addEventListener('pagehide', () => { for (const u of ['/api/tracker/stop', '/api/bye']) { try { fetch(u, { method: 'POST', keepalive: true, headers: { 'X-SVWB': '1' } }); } catch (e) { /* 忽略 */ } } });
const closeMenu = () => { if (sv && !$('#menu').hidden) $('#more').click(); };       // 小窗里菜单会挡住页脚的提示
if (sv) {
  $('#mSmall').onclick = () => sv.small();
  $('#mSize').onclick = (e) => { const z = e.target.dataset.z; if (z) sv.size(...z.split(',').map(Number)); };
  $('#mCopy').onclick = () => { closeMenu(); tell(sv.copy(deckText(st)) ? copied() : '复制失败'); };
  $('#mClose').onclick = () => sv.close();
}
// 没有系统标题栏的窗口（webwin.py）：顶上空白处按住拖动，右边两个是最小化、关闭；用 Edge 打开时没有这些
const host = window.chrome && window.chrome.webview;
if (host) {
  document.documentElement.classList.add('own');
  const edge = document.createElement('div');
  edge.className = 'wedge';
  document.body.append(edge);
  $('#wb').onclick = (e) => { const b = e.target.closest('button'); if (b) host.postMessage(b.dataset.w); };
  document.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target === edge) { e.preventDefault(); host.postMessage('top'); } else if (e.target.closest('header') && !e.target.closest('button')) { e.preventDefault(); host.postMessage('drag'); }
  });
  document.querySelector('header').addEventListener('contextmenu', (e) => { e.preventDefault(); host.postMessage('menu'); });
  host.postMessage('hello');
}
tick();
