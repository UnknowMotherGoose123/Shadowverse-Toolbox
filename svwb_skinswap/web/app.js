'use strict';
/* app.js：基础：偏好、接口调用、提示、轮询和界面状态、顶部提示条。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* 影之诗工具箱 —— 界面逻辑（原生 JS，无依赖） */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const base = (p) => String(p).split('/').pop();

/* 图片加载失败时怎么办，写在 <img data-err="…"> 上：hide 先藏起来（之后加载成功再显示），remove 去掉，noimg 换成「无图」。
   页面的安全策略（server.py 的 CSP）不允许 onerror="…" 这类写在标签里的脚本。 */
document.addEventListener('error', (e) => {
  const el = e.target, how = el instanceof HTMLImageElement && el.dataset.err;
  if (how === 'hide') { el.style.visibility = 'hidden'; el.dataset.failed = '1'; }
  else if (how === 'remove') el.remove();
  else if (how === 'noimg') el.replaceWith(Object.assign(document.createElement('div'), { className: 'avatar-noimg', textContent: '无图' }));
}, true);
document.addEventListener('load', (e) => {
  const el = e.target;
  if (el instanceof HTMLImageElement && el.dataset.failed) { el.style.visibility = ''; delete el.dataset.failed; }
}, true);

const CLASSES = [
  { cls: 'all', name: '全部', icon: 'i-all' },
  { cls: 1, name: '精灵', icon: 'i-c1', color: 'var(--c1)' },
  { cls: 2, name: '皇家护卫', icon: 'i-c2', color: 'var(--c2)' },
  { cls: 3, name: '巫师', icon: 'i-c3', color: 'var(--c3)' },
  { cls: 4, name: '龙族', icon: 'i-c4', color: 'var(--c4)' },
  { cls: 5, name: '梦魇', icon: 'i-c5', color: 'var(--c5)' },
  { cls: 6, name: '主教', icon: 'i-c6', color: 'var(--c6)' },
  { cls: 7, name: '超越者', icon: 'i-c7', color: 'var(--c7)' },
  { cls: 99, name: '特殊', icon: 'i-c99', color: 'var(--c99)' },
  { cls: 0, name: '中立', icon: 'i-c0', color: 'var(--c0)' },
];
const CLS_COLOR = Object.fromEntries(CLASSES.filter((c) => c.color).map((c) => [c.cls, c.color]));
const RING = 2 * Math.PI * 52;

const S = {
  state: null,
  skins: [],
  byId: new Map(),
  skinsVer: -1,
  thumbVer: 0,
  cls: 'all',
  q: '',
  quick: new Set(),
  active: 'a',
  a: null,
  b: null,
  autoClass: false,
  preview: null,
  previewKey: '',
  previewSeq: 0,
  openCat: null,
  off: new Set(),        // 预览里取消勾选（不替换）的部分
  logSeq: 0,
  logs: [],
  unread: 0,
  resultSeq: null,
  offline: false,
  offlineSince: 0,
  offlineToast: null,
  toastSeen: {},
  dirOpen: false,
  dirDismissed: false,
  detected: null,
  planSig: '',
  banOff: null,          // 关掉的顶部提示：{ 提示 id: 内容指纹 }，存在 localStorage（2026-12-11）
  banMuted: {},          // 现在该出现、但被关掉了的提示（顶栏「⚠ N 条提示」的 N）
  ppOpen: null,          // 电脑版「③ 替换部位」是否展开成开关；null = 按默认（有要紧说明时展开，否则一行摘要）
  ck: null,              // 最近一次体检结果（2026-12-14）
  ckBusy: false,
};

/* ------------------------------------------------------------------ 偏好 */
function loadPrefs() {
  try {
    const p = JSON.parse(localStorage.getItem('svwb-prefs') || '{}');
    if (p.cls !== undefined) S.cls = p.cls;
    if (Array.isArray(p.quick)) S.quick = new Set(p.quick);
  } catch (e) { /* 忽略 */ }
}
function savePrefs() {
  try { localStorage.setItem('svwb-prefs', JSON.stringify({ cls: S.cls, quick: [...S.quick] })); } catch (e) { /* 忽略 */ }
}

/* ------------------------------------------------------------------ 接口 */
let postsDone = 0;              // 存过几次设置：正在路上的状态查询是存之前的，回来晚了不能盖掉新的（见 poll）
async function api(path, body) {
  // X-SVWB：后台只接受带这个头的 POST（别的网站跨站带自定义头要先预检，后台不回应预检；2026-12-15 安全修复）
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-SVWB': '1' }, body: JSON.stringify(body) };
  let res;
  try {
    res = await fetch(path, opt);
  } catch (e) {
    throw new Error('无法连接到工具后台，请确认程序仍在运行');
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON */ }
  if (body !== undefined) postsDone++;
  if (!res.ok) {
    const err = new Error((data && data.error) || `请求失败（${res.status}）`);
    err.data = data;          // 2026-12-11 后台附带的字段（code: 'game_running' 等），按它弹「等游戏关闭后自动替换」
    throw err;
  }
  return data;
}

/* 读和游戏目录有关的列表：读的时候切换了区服 / 目录，读回来的是上一个游戏的，丢掉（onState 会让开着的那一页重新读） */
const STALE = new Error('换了游戏目录');
async function listApi(path) {
  const key = S.gameKey, r = await api(path);
  if (key !== S.gameKey) throw STALE;
  return r;
}
/* 保存排队：上一次存完、S.state 更新了再算下一次，不然连着点两下，后一次会把前一次的改动盖回去 */
let saveQueue = Promise.resolve();
function queued(fn) {
  const r = saveQueue.then(fn);
  saveQueue = r.catch(() => {});
  return r;
}
/* 内容没变就不重写：状态每秒刷新一次，重写会打断正在按的鼠标、丢掉键盘焦点 */
function setHtml(el, html) {
  if (el._html === html) return;
  el._html = html;
  el.innerHTML = html;
}

/* ------------------------------------------------------------------ 提示 */
function toast(kind, title, text, ms = 4200) {
  // 同一条提示 10 秒内只弹一次：后台被重启/接管时轮询会连续失败，别把提示堆成一片
  const key = kind + '|' + title + '|' + (text || '');
  const now = Date.now();
  if (S.toastSeen[key] && now - S.toastSeen[key] < 10000) return null;
  S.toastSeen[key] = now;
  const icon = { ok: 'i-check', err: 'i-warn', warn: 'i-warn', info: 'i-info' }[kind] || 'i-info';
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = `<svg class="ico"><use href="#${icon}"/></svg><div><b>${esc(title)}</b>${text ? esc(text) : ''}</div>`;
  $('#toasts').appendChild(el);
  const kill = () => { el.classList.add('out'); setTimeout(() => el.remove(), 220); };
  const t = ms > 0 ? setTimeout(kill, ms) : 0;      // ms 为 0：一直留着，点一下才关
  el.addEventListener('click', () => { clearTimeout(t); kill(); });
  return el;
}
const fail = (e) => (e === STALE ? null : toast('err', '操作失败', e.message || String(e), 6000));

/* ------------------------------------------------------------------ 轮询 */
function updateStuck() {
  S.updating = null;
  $('#updText').textContent = '新版本没有自动打开，请到工具所在的文件夹重新双击 exe。';
  $('#updActions').hidden = false;
  $('#updGo').hidden = true;
}
async function poll() {
  try {
    const n = postsDone;
    const st = await api('/api/state');
    if (S.updating && st.app.version !== S.updating.from) { location.reload(); return; }   // 新版本起来了
    if (st.app.build && S.build && st.app.build !== S.build) { location.reload(); return; }   // 后台换成了另一份程序（重新打开了新的 exe）
    if (st.app.build) S.build = st.app.build;
    if (S.offline) {
      // 断线提示只在真的断了一段时间后才报；短闪断（后台重启/切换版本）直接静默恢复
      if (S.offlineSince && Date.now() - S.offlineSince > 2500) toast('ok', '已重新连接到后台');
      if (S.offlineToast) { S.offlineToast.remove(); S.offlineToast = null; }
      S.offlineSince = 0;
    }
    S.offline = false;
    if (S.updating && Date.now() - S.updating.t > 60000) updateStuck();      // 连得上，但起来的还是原来那份程序
    if (n === postsDone) onState(st);
  } catch (e) {
    if (S.updating && Date.now() - S.updating.t > 60000) updateStuck();
    if (!S.offline && !S.updating) {
      S.offline = true;
      S.offlineSince = Date.now();
      S.offlineToast = toast('err', '与工具后台的连接中断', '如果关掉了程序，请重新打开。', 8000);
      setDot('err');
    }
  }
  const fast = S.state && S.state.task;
  setTimeout(poll, fast ? 400 : 1000);
}

/* 换了游戏目录（切国服 / 国际服、重新选目录）：各页的列表都是按上一个游戏读的，全部作废，下次打开时重新读。
   2026-12-22 以前只有战场背景页会重新读，别的页还显示上一个游戏的卡牌、卡背。一代主战者页每次打开都重新读，不用清 */
function resetGameLists() {
  for (const k of ['cards', 'setfx', 'nameCards', 'styleCards', 'faces', 'faceById', 'homes', 'sleeves',
    'stageList', 'stSwapList', 'stSid', 'ccCid', 'c1Cid', 'c1From']) S[k] = null;
  S.preview = null; S.previewKey = ''; S.previewSeq++;       // 皮肤列表读完后（loadSkins）再按新的游戏预览
  $('#preview').hidden = true;
  if (S.c1Slot) showCards1('');
  avatarInit();
}

function onState(st) {
  const first = !S.state;
  S.state = st;
  const gk = `${st.game.dir}|${!!st.game.ok}`, switched = S.gameKey !== undefined && S.gameKey !== gk;
  S.gameKey = gk;
  if (switched) resetGameLists();

  $('#demoBadge').hidden = !st.app.demo;
  renderVersion(st);
  renderDir(st);
  renderBanners(st);
  const auto = $('#autoRescan');
  if (document.activeElement !== auto) auto.checked = !!st.options.autoRescan;
  $('#tabTracker').hidden = !!(st.game.phone && st.game.intl);      // 手机国际服没有能打补丁的热更新代码
  renderFps(st);
  renderIntl(st);
  renderGuide(st);
  renderWhatsNew(st);
  renderServer(st);
  if (JSON.stringify(st.ui || {}) !== S.uiSig && !S.uiBusy) { S.uiSig = JSON.stringify(st.ui || {}); applyUI(st.ui || {}); }

  if (st.skins.ver !== S.skinsVer && !st.skins.loading) loadSkins(st.skins.ver);
  if (st.skins.loading && !S.skins.length) renderSkeleton();

  const sig = JSON.stringify([st.plan, st.applied, st.dirty]);
  if (sig !== S.planSig) { S.planSig = sig; renderPlan(); renderGrid(); }
  renderActions(st);
  renderPlanSummary(st);
  renderMbar(st);
  renderCardArt(st);
  renderCardStyle(st);
  renderNameDot(st);
  renderHomeBar(st);
  renderSleeveBar(st);
  renderClassicBar(st);
  renderFaceBar(st);
  renderCustomCardBar(st);
  renderStageBar(st);
  renderModsBar(st);
  renderSideCounts(st);
  renderRightPanel(st);
  renderTask(st.task);
  renderXPack(st);
  if (switched && st.game.ok && S.paneInit) setTab(S.tab);       // 开着的那一页按新的游戏重新读
  if (switched && st.game.ok && S.tab === 'checkup') runCheckup();
  document.documentElement.style.setProperty('--sbar', `${Number(st.barPad) || 0}px`);

  if (st.logSeq !== S.logSeq) loadLogs();

  if (st.result) {
    if (S.resultSeq === null) {
      S.resultSeq = st.result.seq;
      // 打开页面时已经有的结果按旧结果跳过，只有「上次的自动替换没执行」（startup）要弹，见 showLostPend
      if (st.result.startup) showLostPend(st.result);
    } else if (st.result.seq !== S.resultSeq) {
      S.resultSeq = st.result.seq;
      const r = st.result;
      const nm = { revert: '还原', restore: '恢复', import: '导入', apply: '替换', update: '更新', intlkey: '获取口令', xstyles: '下载联动风格数据包', cache: '清理缓存' }[r.kind] || '操作';
      if (r.ok && r.kind === 'xstyles') reloadStyleCards();
      if (r.ok && r.kind === 'cache') loadCacheSize();
      if (r.ok && r.kind === 'revert' && S.tab && S.tab !== 'skin') setTab(S.tab);     // 方案到这时才清空：开着的那一页重新读，不然再改一下会把旧方案存回去
      if (r.ok && r.cancelled) toast('info', '替换已取消', r.summary, 7000);      // 2026-12-21 取消替换
      else if (r.ok && r.kind === 'update' && r.restart) showRestarting(r.version);
      else if (r.ok && r.kind === 'apply' && r.xstyleMissing > 0) {
        // 复核 2026-12-11：有联动风格卡没换上时别再弹绿色的「替换完成」7 秒就消失、缺包那句还埋在资源统计后面，
        // 界面上只写「成功」。改成警告：标题直接说没换上，正文先说原因和去哪下载，统计放后面，停久一点（点一下可关）
        const why = r.xstyleHave ? '现有的联动风格数据包里没有这些风格，到「卡牌风格」页重新下载最新的数据包'
          : '还没有下载联动风格数据包，到「卡牌风格」页下载';
        toast('warn', `替换完成，但有 ${r.xstyleMissing} 张联动风格卡没换上`,
          `${why}，下载好后再点「一键替换」。${r.failedN > 0 ? `另外有 ${r.failedN} 项没换成：${(r.failedWhy || []).join('；')}。结果` : '其它的已经换好'}：${r.baseSummary || r.summary}`, 20000);
      } else if (r.ok && r.kind === 'apply' && r.failedN > 0) {
        // 有文件没换成时不弹绿色的「替换完成」：先说原因，停久一点
        const why = (r.failedWhy || []).join('；');
        toast('warn', `替换完成，但有 ${r.failedN} 项没换成`, `${why ? `${why}。` : ''}其它的已经换好：${r.summary}`, 20000);
      } else if (r.ok && r.unreverted) toast('warn', `有 ${r.unreverted} 个文件没还原`, r.summary + '（点这里关闭）', 0);
      else if (r.ok) { if (r.kind === 'apply') applyDone(); toast('ok', `${nm}完成`, r.summary + (r.kind === 'apply' ? '。启动游戏即可看到效果。' : ''), 7000); }
      // 复核 2026-12-11：「游戏关闭后自动替换/还原」没能开始（r.auto）时用户多半没盯着工具，
      // 9 秒自动消失就等于没提示，界面和成功了一样。这种一直留着，点一下才关
      else if (r.startup) showLostPend(r);
      else if (r.auto) toast('err', `自动${nm}没能开始`, r.summary + '（点这里关闭）', 0);
      else toast('err', `${nm}失败`, r.summary, 9000);
    }
  } else if (S.resultSeq === null) S.resultSeq = 0;
  // 体检页开着时替换/还原做完了：结果变了，重新查一遍
  if (S.tab === 'checkup' && S.ckTask && !st.task) runCheckup();
  S.ckTask = !!st.task;
  if (S.tab === 'checkup' && S.ck) $('#ckRevert').disabled = !S.ck.canRevert || !!st.task;

  if (!st.game.ok && !S.dirOpen && !S.dirDismissed) { S.dirAuto = true; openDir(true); }
  else if (st.game.ok && S.dirOpen && S.dirAuto) { S.dirAuto = false; closeDir(); }   // 页面比游戏目录先载入好时自动弹的：载入后自己收起
  if (first) document.body.classList.add('ready');
  if (first) {
    let t = 'skin';
    try { t = localStorage.getItem('svwb.tab') || 'skin'; } catch (e) { /* 忽略 */ }
    setTab(t);
  } else if (S.tab !== 'skin' && st.game.ok && !S.paneInit) setTab(S.tab);   // 游戏目录载入后再初始化页面内容
}

function setDot(kind) {
  const d = $('#dirDot');
  d.className = 'dot' + (kind ? ' ' + kind : '');
}

function renderDir(st) {
  const g = st.game;
  $('#dirText').textContent = g.dir || '未选择游戏目录';
  $('#dirChip').title = g.persist ? `资源目录：${g.persist}\n点击更换` : '点击选择游戏目录';
  setDot(st.task ? 'busy' : g.ok ? 'ok' : g.dir ? 'err' : '');
}

// 复核 2026-12-11：手机上「游戏关闭后自动替换」等着时工具被系统杀掉，重开后后台载入完游戏目录记一条（startup）。
// 页面打开时可能已经在了（按常规会被当成旧结果跳过），所以首次加载也要弹；同一条只弹一次（页面重载不重复）
function showLostPend(r) {
  if (localStorage.getItem('svLostPend') === String(r.time)) return;
  localStorage.setItem('svLostPend', String(r.time));
  toast('warn', `上次的自动${r.kind === 'revert' ? '还原' : '替换'}没有执行`, r.summary + '（点这里关闭）', 0);
}

function renderBanners(st) {
  const run = st.game.running;
  const pend = st.game.pending;
  // 2026-12-11 已经记下「等游戏关闭后自动替换」时只显示等待横幅，不再同时挂一条红色的「请先退出游戏」
  $('#bannerRunning').hidden = !run || !!pend;
  if (run) {
    $('#runningName').textContent = run;
    $('#runningHint').textContent = !st.game.canWait
      ? '替换和还原需要先完全退出游戏。'
      : st.game.phone
        ? '替换和还原要等游戏关闭（在最近任务里划掉）后进行，点「一键替换」可以选等它关闭后自动开始。'
        : '替换和还原会在游戏关闭后进行，点「一键替换」可以选等它关闭后自动开始。';
  }
  $('#bannerWait').hidden = !pend;
  if (pend) {
    // 复核 2026-12-11：「现在关闭游戏」没关掉（30 秒还在、或认不出游戏进程）时后台退回普通等待，这里提示手动关
    // 2026-12-11 手机版：从最近任务里划掉游戏才算关闭；工具在后台可能被系统冻住，回到工具才会接着开始
    const ph = !!st.game.phone;
    // 复核 2026-12-11：游戏已经查不到了，但后台要连续几轮（约 8 秒）确认才开始，这几秒别再叫人去划掉游戏
    $('#waitText').textContent = !run
      ? `游戏已关闭，几秒后自动开始${pend.label}…`
      : pend.closing
      ? `正在关闭游戏，关闭后自动${pend.label}…`
      : pend.closeFailed
        ? (ph ? `没能关掉游戏，请在最近任务里划掉游戏，关掉后自动${pend.label}…`
          : `没能关掉游戏，请手动关闭，关掉后自动${pend.label}…`)
        : (ph ? `等游戏关闭后自动${pend.label}：在最近任务里划掉游戏，回到这里就开始`
          : `等游戏关闭后自动${pend.label}…`);
  }
  $('#bannerExe').hidden = !st.exeReplaced;
  $('#bannerPlayed').hidden = !st.playedDir;
  if (st.playedDir) $('#playedDir').textContent = st.playedDir;
  const env = st.envProblem;
  $('#bannerEnv').hidden = !env;
  if (env) {
    $('#envText').textContent = env.text;
    $('#bannerEnv').classList.toggle('banner-danger', env.level === 'danger');
    $('#bannerEnv').classList.toggle('banner-warn', env.level !== 'danger');
  }
  const m = st.meta;
  const broken = !!(m && m.broken);
  const unreadable = !!(m && m.unreadable);
  $('#bannerMeta').hidden = !broken && !unreadable;
  if (unreadable) {
    $('#metaText').textContent = `读不了游戏的资源索引：${m.error || '原因不明'}。`
      + '请先完全退出游戏（游戏正在更新或运行时文件会被占用），再点「重新扫描」；还不行请把「日志」发给作者。';
    $('#btnRestoreMeta').hidden = true;
  } else if (broken) {
    $('#metaText').textContent = !m.canRestore
      ? `检测到游戏把资源索引重置了（会要求重新下载约 ${m.needGb} GB），但没有找到可用的备份，只能在游戏里重新下载。`
      : m.syncFailed
        ? `检测到游戏把资源索引重置了（会要求重新下载约 ${m.needGb} GB），缓存文件都还在。游戏上次登录时同步资源清单失败了，`
          + '现在恢复会被游戏再次清掉：请先启动一次游戏，出现下载提示时直接关掉（不要下载），再回来点“一键恢复”。'
        : `检测到游戏把资源索引重置了（会要求重新下载约 ${m.needGb} GB）。缓存文件其实都还在，点“一键恢复”即可，不用重新下载。`;
    $('#btnRestoreMeta').hidden = !m.canRestore;
    $('#btnRestoreMeta').disabled = !!run || !!st.task;
  }
  // 游戏文件被改过、当前数据目录里又没有替换记录：一键从官方资源服务器下载原版写回游戏。
  // 2026-12-11 不再断言「不是本工具改的」：便携版和安装版各用一份数据、或数据目录被清过时，本工具自己的替换也没有记录。
  // 后端在用过的数据目录里找到对得上的记录时（fo.elsewhere），先说那部分是本工具之前替换的，给「导入之前的替换记录」
  // 2026-12-11 复核：横幅压成一两句（1366×768 下原来要折五六行，把皮肤网格往下挤）；文件夹路径和完整名单放进鼠标悬停提示。
  // 只有本工具自己的替换、没有别人的 Mod 时（fo.n 为 0），不再显示「一键还原原版」：那时它唯一的作用是把自己的替换覆盖掉
  const fo = st.foreign;
  const ew = fo && fo.elsewhere;
  const isIntl = !!(st.game && st.game.intl) || !!(st.intl && st.intl.encrypted);
  let fText = '';
  let fTip = '';
  const nameOnly = (x) => String(x).replace(/\(#\d+\)$/, '');
  const whoShort = (skins, master) => {
    const who = skins.slice(0, 2).map(nameOnly).join('、') + (skins.length > 2 ? ' 等' : '');
    return who ? `（主战者：${who}）` : master ? '（游戏主数据）' : '';
  };
  const whoFull = (skins, master) => skins.join('、') + (master ? (skins.length ? '，以及游戏主数据' : '游戏主数据') : '');
  // 复核 2026-12-11：开头不用「这 N 个文件」（横幅前面没有别的内容，指代不明）；
  // 后端的一键还原原版现在会跳过之前替换的那部分，只还原真正没记录的，提示里照实说
  if (ew) {
    fText = `有 ${ew.n} 个游戏文件是本工具之前替换的${whoShort(ew.skins, ew.master)}，记录在另一个文件夹里。`
      + '点「导入之前的替换记录」后就能照常还原和替换。';
    fTip = `替换记录在：${ew.dir}\n涉及：${whoFull(ew.skins, ew.master) || '—'}`;
    if (fo.n) {
      fText += `另有 ${fo.n} 个文件改过但没有记录（可能是别的 Mod）。`;
      fTip += `\n没有记录的：${whoFull(fo.skins, fo.master) || '—'}`
        + (isIntl ? '\n国际服暂不支持无备份时自动下载原版，可以先「导出成 Mod」保存。'
          : '\n「一键还原原版」只把没有记录的这些换回官方原版，之前替换的不动。');
    }
  } else if (fo) {
    fText = `有 ${fo.n} 个游戏文件改过、工具里没有替换记录${whoShort(fo.skins, fo.master)}，可能是别的 Mod。`
      + (isIntl ? '列表按改过的样子显示（标了「Mod」），可以点「导出成 Mod」保存（国际服暂不支持无备份时自动下载原版）。'
        : '列表按改过的样子显示（标了「Mod」），「一键还原原版」会下载官方原版覆盖它们。');
    fTip = `涉及：${whoFull(fo.skins, fo.master) || '—'}`
      + (isIntl ? '' : '\n如果其实是本工具之前替换的（记录在别的文件夹、这里没找到），一键还原原版也会把它覆盖。');
  }
  S.banMuted.foreign = !!fo && banIsOff('foreign', fText);
  const showF = !!fo && !S.banMuted.foreign;
  $('#bannerForeign').hidden = !showF;
  if (showF) {
    $('#foreignText').textContent = fText;
    $('#foreignText').title = fTip;
    $('#btnRestoreForeign').disabled = !!run || !!st.task;
    $('#btnRestoreForeign').hidden = isIntl || (!!ew && !fo.n);
    $('#btnImportElsewhere').hidden = !ew;
    $('#btnExportForeign').hidden = !fo.n;
    $('#btnImportElsewhere').disabled = !!st.task;
    if (ew) $('#btnImportElsewhere').title = `把「${ew.dir}」里的替换记录和原版备份复制过来，之后这些文件可以照常还原和替换`;
    // 有可导入的记录时导入是主按钮（金色），一键还原原版退成普通按钮，免得顺手点了把自己的替换覆盖掉
    $('#btnRestoreForeign').classList.toggle('btn-gold', !ew);
  }
  const h = st.health;
  // 2026-12-11 复核：「替换需要更新」的原因都是固定句子，按内容记住「已关掉」会让下次游戏更新、原因一字不差时再也不弹。
  // 已经重新替换过（need 变成假）就把关掉的记录删掉，下次需要更新时当新提示弹出来
  if (h && !h.need && banOffMap().health) banSetOff('health', null);
  // 方案只看主战者（st.plan）的话，只换卡牌风格/卡面的人永远看不到这条，改用 planCounts 算全部方案。
  // 2026-12-11：游戏更新冲掉了替换（h.game）时，就算还有没替换的设置改动也要提示，不然只看到「有改动」，看不出游戏把替换变回了原版
  const needH = !!(h && h.need && planCounts(st).plan && (!st.dirty || h.game) && !st.task);
  S.banMuted.health = needH && banIsOff('health', h.reason || '');
  // 2026-12-14：工具升级后要重做（几条原因合并成一条）。自动重做了的（auto）不再弹，日志里有记录
  // 2026-12-21：上次替换没有正常完成。和下面两条要做的是同一件事（整套重做），显示它时那两条不再弹
  const it = st.interrupted;
  const iKey = it ? String(it.since || 0) : '';
  const needI = !!it && !st.task;
  S.banMuted.interrupted = needI && banIsOff('interrupted', iKey);
  const showI = needI && !S.banMuted.interrupted;
  $('#bannerInterrupted').hidden = !showI;
  if (showI) {
    $('#interruptedText').textContent = '上次替换没有正常完成（可能是中途关掉了工具、电脑断电或出错），游戏里可能一半是新的、一半是旧的。'
      + '点「重新替换」整套重做一次，或「全部还原」恢复原版。';
    $('#interruptedRedo').disabled = !!run && !(st.game && st.game.canWait);
    $('#interruptedRevert').disabled = !!run && !(st.game && st.game.canWait);
  }
  const un = st.upgradeNotice;
  // 方案已经清空时不提示（这时「现在重做」等于全部还原，走主按钮的确认框）
  const showU = !!(un && !un.auto && !st.task && !S.upgradeLater && planCounts(st).plan) && !showI;
  $('#bannerUpgrade').hidden = !showU;
  if (showU) {
    $('#upgradeText').textContent = `工具升级后要重做一次替换（${un.items.length} 项）。${un.text}。`;
    $('#upgradeText').title = un.items.map((x, i) => `${i + 1}. ${x.fix || x.text}${x.affects ? `\n   影响：${x.affects}` : ''}${x.risk ? `\n   不重做：${x.risk}` : ''}`).join('\n');
    $('#upgradeNow').disabled = !!run && !(st.game && st.game.canWait);
  }
  const showH = needH && !S.banMuted.health && !showU && !showI;      // 升级提示里已经说了，同一件事不再弹第二条
  $('#bannerHealth').hidden = !showH;
  if (showH) $('#healthText').textContent = `替换需要更新：${h.reason}。`;
  // 游戏开着也能点：会弹「游戏关闭后自动替换 / 现在关闭游戏」（runOrWait）；不能等待的（演示模式）才灰掉
  $('#bannerApply').disabled = !!run && !(st.game && st.game.canWait);
  renderCheckupBanner(st);
  renderBanChip();
}

/* 体检提示（2026-12-14）：上次游戏的日志里有已知错误时提示一次。按那份日志记住（banOff 里的 checkup），
   点 × 或进过体检页就不再弹；下次游戏再出错是另一份日志，会重新提示。不算进顶栏「N 条提示」：体检页随时能从设置里进 */
function renderCheckupBanner(st) {
  const a = st && st.checkupAlert;
  const show = !!a && S.tab !== 'checkup' && !banIsOff('checkup', a.file || '');
  $('#bannerCheckup').hidden = !show;
  if (show) $('#checkupBanText').textContent = a.text;
}
function ckMarkSeen() {
  const a = S.state && S.state.checkupAlert;
  if (a) banSetOff('checkup', a.file || '');
  if (S.state) renderCheckupBanner(S.state);
}

/* 顶部提示条点 × 之后（2026-12-11）：以前只是这次打开期间不显示，下次打开工具又整块出现，1366×768 上一条就占掉三四行，
   皮肤网格只剩一行半。现在按提示内容记在 localStorage：内容不变就一直关着，只在顶栏留一个「⚠ N 条提示」小标记，
   点它重新展开；内容变了（比如被 Mod 改过的文件数变了、又多选了联动风格卡）就当成新提示再出现。
   只有带 × 的三条（别的 Mod 改过 / 替换需要更新 / 联动风格缺数据包）能这样关；游戏在运行、索引被重置这些必须处理的不让关 */
const BAN_STORE = 'svwb.banOff';
function banOffMap() {
  if (!S.banOff) {
    try { S.banOff = JSON.parse(localStorage.getItem(BAN_STORE) || '{}') || {}; } catch (e) { S.banOff = {}; }
  }
  return S.banOff;
}
// 只存内容的短指纹，不把整段文字（里面有皮肤名字）存进去
function banSig(text) {
  let h = 5381;
  for (let i = 0; i < text.length; i++) h = ((h * 33) ^ text.charCodeAt(i)) >>> 0;
  return `${h.toString(36)}.${text.length}`;
}
function banIsOff(id, text) { return banOffMap()[id] === banSig(text); }
function banSetOff(id, text) {
  const m = banOffMap();
  if (text == null) delete m[id]; else m[id] = banSig(text);
  try { localStorage.setItem(BAN_STORE, JSON.stringify(m)); } catch (e) { /* 忽略 */ }
}
function renderBanChip() {
  const n = Object.values(S.banMuted).filter(Boolean).length;
  const chip = $('#banChip');
  chip.hidden = !n;
  if (n) {
    $('#banChipText').textContent = `${n} 条提示`;
    chip.setAttribute('aria-label', `有 ${n} 条收起的提示，点一下展开`);
  }
}
function reopenBanners() {
  for (const [id, muted] of Object.entries(S.banMuted)) if (muted) banSetOff(id, null);
  if (S.state) { renderBanners(S.state); renderXPackBanner(S.state); }
}
