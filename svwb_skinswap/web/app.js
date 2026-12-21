'use strict';
/* 影之诗工具箱 —— 界面逻辑（原生 JS，无依赖） */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const base = (p) => String(p).split('/').pop();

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
  if (!res.ok) {
    const err = new Error((data && data.error) || `请求失败（${res.status}）`);
    err.data = data;          // 2026-12-11 后台附带的字段（code: 'game_running' 等），按它弹「等游戏关闭后自动替换」
    throw err;
  }
  return data;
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
const fail = (e) => toast('err', '操作失败', e.message || String(e), 6000);

/* ------------------------------------------------------------------ 轮询 */
async function poll() {
  try {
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
    onState(st);
  } catch (e) {
    if (S.updating && Date.now() - S.updating.t > 60000) {
      S.updating = null;
      $('#updText').textContent = '新版本没有自动打开，请到工具所在的文件夹重新双击 exe。';
      $('#updActions').hidden = false;
      $('#updGo').hidden = true;
    }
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

function onState(st) {
  const first = !S.state;
  S.state = st;

  $('#demoBadge').hidden = !st.app.demo;
  renderVersion(st);
  renderDir(st);
  renderBanners(st);
  const auto = $('#autoRescan');
  if (document.activeElement !== auto) auto.checked = !!st.options.autoRescan;
  $('#tabTracker').hidden = !!st.game.phone;
  renderFps(st);
  renderIntl(st);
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
      const nm = { revert: '还原', restore: '恢复', import: '导入', apply: '替换', update: '更新', intlkey: '获取口令', xstyles: '下载联动风格数据包' }[r.kind] || '操作';
      if (r.ok && r.kind === 'xstyles') reloadStyleCards();
      if (r.ok && r.cancelled) toast('info', '替换已取消', r.summary, 7000);      // 2026-12-21 取消替换
      else if (r.ok && r.kind === 'update' && r.restart) showRestarting(r.version);
      else if (r.ok && r.kind === 'apply' && r.xstyleMissing > 0) {
        // 复核 2026-12-11：有联动风格卡没换上时别再弹绿色的「替换完成」7 秒就消失、缺包那句还埋在资源统计后面，
        // 用户只看到「成功」。改成警告：标题直接说没换上，正文先说原因和去哪下载，统计放后面，停久一点（点一下可关）
        const why = r.xstyleHave ? '现有的联动风格数据包里没有这些风格，到「卡牌风格」页重新下载最新的数据包'
          : '还没有下载联动风格数据包，到「卡牌风格」页下载';
        toast('warn', `替换完成，但有 ${r.xstyleMissing} 张联动风格卡没换上`,
          `${why}，下载好后再点「一键替换」。其它的已经换好：${r.baseSummary || r.summary}`, 20000);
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

/* ------------------------------------------------------------------ 皮肤列表 */
async function loadSkins(ver) {
  S.skinsVer = ver;
  try {
    const d = await api('/api/skins');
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
    if (S.a && S.b) loadPreview();
    // 一代主战者页在皮肤列表加载完之前打开过（比如工具启动时停在这一页），当时拿到的可放皮肤是空的：重新取一次
    if (S.tab === 'classic' && S.state && S.state.classic && S.state.classic.pack) openClassic();
  } catch (e) {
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
   用了第三方 Mod 或换皮后名字也可能撞（名字来自游戏主数据），用户看到「芙莉莲 → 芙莉莲」分不出是哪两个。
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
function rpStatus(ok, st) {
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
  push(card, 'customcard', 'i-image', `自定义卡面 ${n(st.customCards)} 张`, n(st.customCards), '#dotCustomCard');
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
  const av = st.avatar || [], avd = st.avatarApplied || [];
  const avWait = JSON.stringify(av) !== JSON.stringify(avd);
  if (av.length || avWait) other.push({ tab: 'avatar', icon: 'i-user', title: av.length ? `乐园小人 ${av.length} 个` : '乐园小人 · 已全部取消', ok: !avWait, cnt: av.length });
  return { card, other };
}
function renderRightPanel(st) {
  const body = $('#rpBody');
  if (!body || !st) return;
  const tab = S.tab || 'skin';
  const sig = (x) => `${x.target}>${x.source}>${JSON.stringify(x.parts || null)}`;
  const applied = new Set(st.applied.map(sig));
  const cpl = classicPlan(st), cap = classicApplied(st);
  const evoOk = !!(st.classic && st.classic.evoSupported !== false);
  const cSig = (p) => `${p.target}>${p.source}>${p.frame !== false}>${evoOk ? p.evo1 === true : ''}`;
  const cApplied = new Set(cap.map(cSig));
  const { card, other } = rpFeatures(st);
  // 二代换皮每一组也能选「一代进化动画」（进化卡牌放左上角）：开关状态和已替换进游戏的名单不一致时算未应用
  const evOn = new Set(st.swapEvo1 || []), evDone = new Set(st.evoApplied || []);
  const skinOk = (x) => applied.has(sig(x)) && (!evoOk || evOn.has(x.target) === evDone.has(x.target));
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
    const ok = skinOk(x);
    if (!ok) { wait++; waitNames.push(A ? A.name : x.target); }   // 每组算一次；收起的那一行（skinLine）不再另算
    const ps = partsSummary(x.parts) || '全部部位';
    const evBit = evoOk ? `<label class="mini-switch" title="打开：用一代的进化动画，随从进化时放大的卡牌放到左上角（不挡主战者的脸）；关掉：用二代的进化动画，卡牌照原样放在中间。改完点「一键替换」生效"><input type="checkbox" data-ev-s="${x.target}"${evOn.has(x.target) ? ' checked' : ''}><span class="switch-track"><span class="switch-thumb"></span></span>进化卡牌放左上角</label>` : '';
    const cur = tab === 'skin' && S.a === x.target && S.b === x.source;
    return `<div class="rp-item${cur ? ' cur' : ''}" data-skin="${x.target}" data-s="${x.source}" tabindex="0" title="点一下：在上面打开这一组">
      <span class="rp-avs"><img src="${imgSrc('icon', x.target)}" alt="" onerror="this.style.visibility='hidden'"><img src="${imgSrc('icon', x.source)}" alt="" onerror="this.style.visibility='hidden'"></span>
      <span class="rp-txt">${rpPair(rpSide(A ? A.name : x.target, A ? x.target : null), rpSide(B ? B.name : x.source, B ? x.source : null))}<small><span title="${esc(ps)}">${esc(ps)}</span>${evBit}</small></span>
      ${rpStatus(ok, st)}
      <button type="button" class="rp-x" data-del-skin="${x.target}" title="从方案中移除" aria-label="移除"><svg class="ico"><use href="#i-close"/></svg></button></div>`;
  });
  const removed = st.applied.filter((x) => !st.plan.some((p) => p.target === x.target && p.source === x.source));
  if (!st.plan.length && removed.length) { wait++; skinRows.push(`<div class="rp-note">方案已清空，游戏里仍有 ${removed.length} 组换皮生效中，点「一键替换」撤销。</div>`); }
  const skinLine = (st.plan.length || removed.length)
    ? { tab: 'skin', icon: 'i-crown', title: st.plan.length ? `主战者换皮 ${st.plan.length} 组` : '主战者换皮 · 已全部取消', ok: st.plan.every(skinOk) && !removed.length, noCount: true } : null;
  if (tab === 'skin' && skinRows.length) out.push(sec('主战者换皮', st.plan.length, skinRows.join('')));
  // 一代主战者
  let classicLine = null;
  if (cpl.length || cap.length) {
    const fr = S.classicFrame || new Set();
    const rows = cpl.map((p, i) => {
      const ok = cApplied.has(cSig(p));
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
        <span class="rp-avs"><img src="${imgSrc('icon', p.target)}" alt="" onerror="this.style.visibility='hidden'"><img class="c1" src="/classic/head/${p.source}.webp" alt="" onerror="this.style.visibility='hidden'"></span>
        <span class="rp-txt">${rpPair(rpSide(wbName(p.target, true), skinDup(p.target) ? p.target : null), rpSide('一代 ' + classicName(p.source), null))}<small>${frBit}${evBit}</small></span>
        ${rpStatus(ok, st)}
        <button type="button" class="rp-x" data-del-c="${i}" title="从方案中移除" aria-label="移除"><svg class="ico"><use href="#i-close"/></svg></button></div>`;
    });
    if (!cpl.length) { wait++; rows.push('<div class="rp-note">一代主战者已全部取消，点「一键替换」恢复原样。</div>'); }
    if (tab === 'classic') out.push(sec('一代主战者', cpl.length, rows.join('')));
    else classicLine = { tab: 'classic', icon: 'i-history', title: cpl.length ? `一代主战者 ${cpl.length} 位` : '一代主战者 · 已全部取消', ok: cpl.length > 0 && cpl.every((p) => cApplied.has(cSig(p))) && cap.length === cpl.length, noCount: true };
    if (cpl.some((p) => !(S.classicById || {})[p.source]) && !S.classicLoading && st.classic && st.classic.pack) loadClassicMeta();
  }
  const heads = [tab !== 'skin' ? skinLine : null, classicLine].filter(Boolean);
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
  const warnN = card.concat(other).filter((f) => f.warn).length;   // 2026-12-11：联动风格缺数据包时别再显示「全部已生效」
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
    const d = await api('/api/classic');
    S.classic = d.leaders;
    S.classicById = Object.fromEntries(d.leaders.map((L) => [L.id, L]));
    S.classicTargets = new Set(d.targets);
    S.classicSpecial = new Set(d.special || []);
    S.classicFrame = new Set(d.frameTargets || []);
    S.rpHtml = '';
    if (S.state) renderRightPanel(S.state);
  } catch (e) { /* 右栏只是显示名字，取不到就显示编号 */ } finally { S.classicLoading = false; }
}
async function rpClassicEdit(fn) {
  const pairs = classicPlan(S.state).map((p) => ({ target: p.target, source: p.source, frame: p.frame !== false, evo1: p.evo1 === true }));
  fn(pairs);
  S.classicSel = pairs;
  if (S.tab === 'classic' && S.classicPick && $('#classicGrid')) renderClassic();
  try { onState(await api('/api/classic/plan', { pairs })); } catch (e) { fail(e); }
}

/* 左侧菜单的数量角标：有方案就显示数量，有没应用的改动时变成主题色 */
function renderSideCounts(st) {
  const n = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
  const cnt = { skin: st.plan.length, classic: classicPlan(st).length, avatar: n(st.avatar), art: n(st.cardArt), face: n(st.cardFaces),
    customcard: n(st.customCards), style: n(st.cardStyle), name: n(st.names), sleeve: n(st.sleeves), home: n(st.homeSwaps), mods: n(st.modPlan), stage: n(st.stages) + n(st.stageSwaps) };
  const sig = (x) => `${x.target}>${x.source}>${JSON.stringify(x.parts || null)}`;
  const skinWait = !!st.dirty && JSON.stringify(st.plan.map(sig).sort()) !== JSON.stringify(st.applied.map(sig).sort());
  const dotOf = { classic: '#dotClassic', art: '#dotArt', face: '#dotFace', customcard: '#dotCustomCard', style: '#dotStyle', name: '#dotName', sleeve: '#dotSleeve', home: '#dotHome', mods: '#dotMods', stage: '#dotStage' };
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

async function savePlan(plan, okMsg) {
  try {
    const st = await api('/api/plan', { plan });
    onState(st);
    if (okMsg) toast('ok', okMsg[0], okMsg[1]);
  } catch (e) { fail(e); }
}

function addToPlan() {
  const p = S.preview;
  if (!p || !S.state) return;
  const parts = selectedParts(p);
  const item = { target: p.target, source: p.source };
  if (parts) item.parts = [...parts].sort();
  const plan = S.state.plan.filter((x) => x.target !== p.target).concat([item]);
  const note = parts ? `（${partsSummary(parts)}）` : '';
  savePlan(plan, ['已加入方案', `「${wbName(p.target)}」将显示为「${wbName(p.source)}」${note}。`
    + (isPhone() ? '点底部的「一键替换」生效。' : '点「一键替换」生效。')]).then(() => {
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
      <img class="av a" src="${imgSrc('icon', x.target)}" alt="" onerror="this.style.visibility='hidden'">
      <span class="nm">${esc(A ? A.name : x.target)}<small>#${x.target}</small></span>
      <svg class="ico to"><use href="#i-arrow"/></svg>
      <img class="av b" src="${imgSrc('icon', x.source)}" alt="" onerror="this.style.visibility='hidden'">
      <span class="nm">${esc(B ? B.name : x.source)}<small>#${x.source}${ps ? ` · <span class="parts" title="${esc(ps)}">${esc(ps)}</span>` : ''}</small></span>
      ${ok ? '<span class="pill pill-ok"><svg class="ico"><use href="#i-check"/></svg>已生效</span>' : '<span class="pill pill-wait">待应用</span>'}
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
  if (n(st.customCards)) parts.push(`自定义卡面 ${n(st.customCards)} 张`);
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
    + (st.titleScreen && st.titleScreen.ok && st.titleScreen.mode === 'custom' ? 1 : 0);
  const applied = st.applied.length + n(st.cardArtApplied) + n(st.cardStyleApplied) + n(st.homeApplied) + n(st.sleevesApplied)
    + (n(st.foilScenesApplied) ? 1 : 0) + n(st.cardFacesApplied) + n(st.customCardsApplied) + n(st.modApplied) + classicApplied(st).length
    + n(st.stagesApplied) + n(st.stageSwapsApplied) + n(st.avatarApplied) + n(st.namesApplied) + n(st.frameGoldApplied) + n(st.cardSetfxApplied)
    + (st.titleScreen && (st.titleScreen.applied || st.titleScreen.appliedCustom) ? 1 : 0);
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
  // 免模拟器启动：电脑上找到了合作版启动器才显示；游戏在运行或正在替换时不能点
  $('#btnLaunch').hidden = !st.game.launcher;
  $('#btnLaunch').disabled = !!st.game.running || !!st.task;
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
  b.disabled = true;
  try {
    onState(await api('/api/launch', {}));
    toast('ok', '正在启动游戏', '不经过 MuMu 模拟器，直接启动影之诗高清版。', 5000);
  } catch (e) { fail(e); b.disabled = false; }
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
    [(st.cardFaces || []).length, '张卡面互换'], [Object.keys(st.customCards || {}).length, '张自定义卡面'],
    [(st.modPlan || []).length, '个第三方 Mod'], [(st.homeSwaps || []).length, '组主页插画'],
    [classicPlan(st).length, '个一代主战者'],
    // 复核 2026-12-11：只设置了战场背景、乐园小人（以及卡背、改名）时底栏不再说「还没有替换方案」，和 planCounts 算的一致
    [Object.keys(st.stages || {}).length, '个战场背景'], [Object.keys(st.stageSwaps || {}).length, '个场景互换'],
    [(st.avatar || []).length, '个乐园小人'],
    [(st.sleeves || []).length, '个卡背'], [Object.keys(st.names || {}).length, '张卡牌改名'],
  ].filter(([n]) => n).map(([n, t]) => `${n} ${t}`);
  if ((st.foilScenes || []).length) extra.push(`普卡闪卡(${foilFmt(st.foilScenes)})`);
  if (st.titleScreen && st.titleScreen.ok && st.titleScreen.mode === 'custom') extra.push('登录界面');
  const parts = names.concat(extra);
  $('#mbarPlan').textContent = parts.length ? parts.join('，') : '还没有替换方案，先在下面选皮肤';
  const btn = $('#btnApply');
  const state = $('#mbarState');
  if (!parts.length) state.innerHTML = '';
  else if (st.dirty) state.innerHTML = '<span class="wait">有未应用的修改</span>';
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

/* ------------------------------------------------------------------ 120 帧 */
function renderFps(st) {
  const f = st.fps, box = $('#fpsSwitch'), inp = $('#fps120');
  box.hidden = !f;                 // 演示模式 / 还没选游戏目录
  $('#fpsRow').hidden = !f;
  if (f && f.phone) {
    $('#fpsNote').textContent = f.intl
      ? '手机版国际服暂不支持 120 帧：国际服的帧率代码直接编译在游戏安装包内（libil2cpp.so），免 Root 下 Shizuku 无法修改安装包签名与原生代码。'
      : '开启后游戏设置里的「帧率」选项变成 120 / 60（原版是 60 / 30）。为了降低发热，最高渲染分辨率会限制在 894'
        + '（游戏设置里「相机分辨率」100% 档原来是手机原生分辨率），帧率仍是 120；还是发烫的话，可以在游戏设置里把画质调低一档。'
        + '游戏提示有版本更新时，请先关闭本开关，更新完成后再开启。';
  }
  if (!f || S.fpsBusy) return;
  const on = f.state === '120';
  inp.checked = on;
  const running = !!st.game.running;
  inp.disabled = running || !!st.task || !(on ? f.canOff : f.canOn);
  box.classList.toggle('is-disabled', inp.disabled);
  const tip = [];
  const intl = !!f.intl;
  if (f.state === 'unknown') tip.push(intl && f.phone
    ? (f.error || '手机版国际服暂不支持 120 帧')
    : intl
      ? `这一版国际服的 GameAssembly.dll 认不出来，暂时开不了 120 帧（${f.error || '游戏可能更新了'}）`
      : `这一版游戏代码认不出来，暂时开不了 120 帧（${f.error || '游戏可能更新了'}）`);
  else if (on) tip.push(intl
    ? '已开启 120 帧：游戏设置里选「60」那一档实际跑 120 帧（国际服的档位文字改不了，界面仍显示 60 / 30）'
    : '已开启 120 帧：在游戏设置里把「帧率」选成 120 即可',
    '游戏提示有版本更新时，请先关闭本开关，更新完成后再开启。', '关掉开关恢复原版 60 帧');
  else tip.push(intl
    ? '开启后：游戏设置里选「60」那一档实际跑 120 帧（国际服的档位文字改不了，界面仍显示 60 / 30）'
    : '开启后游戏设置里的「帧率」选项变成 120 / 60（原版是 60 / 30）');
  if (f.phone && f.state !== 'unknown') tip.push('手机上开启时，为了降低发热，最高渲染分辨率限制在 894（游戏设置里「相机分辨率」100% 档原来是手机原生分辨率），帧率仍是 120');
  if (f.want && !on && f.state !== 'unknown') tip.push('游戏更新把 120 帧补丁覆盖了，打开开关即可重新开启');
  if (running) tip.push('游戏正在运行，退出游戏后才能切换');
  if (f.hz && f.hz < 120) tip.push(`注意：显示器现在是 ${f.hz}Hz，要 120Hz 以上才看得出区别`);
  if (f.version) tip.push(`游戏代码版本 ${f.version}`);
  box.title = tip.join('\n');
}

async function onFpsToggle(e) {
  const on = e.target.checked;
  S.fpsBusy = true;
  e.target.disabled = true;
  let st = null;
  try {
    st = await api('/api/fps', { on });
  } catch (err) {
    e.target.checked = !on;
    fail(err);
  }
  S.fpsBusy = false;
  if (st) {
    onState(st);
    const hz = st.fps && st.fps.hz;
    if (on) toast('ok', '已开启 120 帧', '重新打开游戏，在游戏设置里把「帧率」选成 120。'
      + (hz && hz < 120 ? `你的显示器现在是 ${hz}Hz，要 120Hz 以上才看得出区别。` : '')
      + ' 注意：游戏提示有版本更新时，请先关闭本开关，更新完成后再开启。', 12000);
    else toast('ok', '已恢复原版 60 帧', '重新打开游戏生效，帧率选项回到 60 / 30。', 5000);
  } else if (S.state) renderFps(S.state);
}

/* ------------------------------------------------------------------ 国际服口令 */
function renderIntl(st) {
  const it = st.intl || {};
  const btn = $('#btnIntlKey');
  btn.hidden = !(it.encrypted && it.canAuto);        // 只有加密的国际服 meta 才显示
  if (btn.hidden) return;
  const running = !!(st.game && st.game.running);
  btn.disabled = running || !!st.task;
  const tip = [];
  if (!it.keyFile) tip.push('现在用的是内置口令，游戏更新后可能失效；失效时点这里自动获取一次');
  else tip.push('已经用自动获取的口令了；游戏更新后口令变了就再点一次');
  tip.push('会启动游戏一次（约 20 秒）读出口令，读完自动关掉游戏；只读口令，不改游戏文件。');
  if (running) tip.push('游戏正在运行：请先完全退出游戏');
  else if (st.task) tip.push(`正在${st.task.label}，完成后再试`);
  btn.title = tip.join('\n');
}

function openIntl() {
  const st = S.state;
  if (st && st.game && st.game.running) { toast('warn', '游戏正在运行', '自动获取口令需要先完全退出游戏。', 5000); return; }
  if (st && st.task) { toast('warn', '正在忙', `正在${st.task.label}，完成后再试。`, 4000); return; }
  $('#intlOverlay').hidden = false;
  $('#intlNo').focus();
}
function closeIntl() { $('#intlOverlay').hidden = true; }
async function doIntlKey() {
  closeIntl();
  try { onState(await api('/api/intl_key', {})); } catch (e) { fail(e); }
}

async function doApply() {
  const st = S.state;
  if (!st) return;
  // 和主按钮叫「全部还原」用同一个判断（planCounts），按钮写着全部还原就一定先弹确认框
  const c = planCounts(st);
  if (!c.plan && c.applied) { openConfirm(); return; }
  await runOrWait('apply', {});
}

/* ------------------------------------------------------------------ 游戏开着时替换/还原（2026-12-11） */
// 以前游戏开着时只报错「请先退出游戏」，人得盯着等关完再回来点。改成弹窗三选一：
// 游戏关闭后自动开始 / 现在关闭游戏再开始 / 取消。
// 手机版也有（2026-12-11）：「现在关闭游戏」要新版 APK（canClose），只装了更新包的旧 APK 不显示这个按钮；
// canWait 为假（演示模式等）时照旧报错
const WAIT = { kind: 'apply', body: {}, name: '', phone: false };
async function runOrWait(kind, body) {
  const st = S.state;
  const canWait = !!(st && st.game && st.game.canWait);
  if (canWait && st.game.running) { openWait(kind, body, st.game.running); return; }
  try { onState(await api(kind === 'revert' ? '/api/revert' : '/api/apply', body)); }
  catch (e) {
    // 界面上的状态每几秒刷新一次，刚打开游戏时可能还没显示；以后台现场查的为准
    if (canWait && e.data && e.data.code === 'game_running') openWait(kind, body, e.data.running);
    else fail(e);
  }
}
function waitWord() { return WAIT.kind === 'revert' ? '还原' : '替换'; }
function openWait(kind, body, name) {
  WAIT.kind = kind;
  WAIT.body = body || {};
  WAIT.name = name || '';
  const g = (S.state && S.state.game) || {};
  WAIT.phone = !!g.phone;
  $('#waitKill').hidden = !g.canClose;
  const w = waitWord();
  $('#waitYes').textContent = `游戏关闭后自动${w}`;
  $('#waitKill').textContent = `现在关闭游戏并${w}`;
  $('#waitKillYes').textContent = `关闭游戏并${w}`;
  waitStep(1);
  $('#waitOverlay').hidden = false;
  $('#waitYes').focus();
}
function waitStep(n) {
  const w = waitWord();
  $('#waitStep1').hidden = n !== 1;
  $('#waitStep2').hidden = n !== 2;
  if (n === 2) {
    $('#waitTitle').textContent = '直接关闭游戏？';
    $('#waitSub').textContent = (WAIT.phone
      ? '会强行停止游戏（和系统设置里的「强行停止」一样），正在打的对局会中断。'
      : `会直接结束游戏进程${WAIT.name ? `（${WAIT.name}）` : ''}，正在打的对局会中断。`)
      + `游戏关掉后几秒内开始${w}。`;
    $('#waitBack').focus();
  } else {
    $('#waitTitle').textContent = '游戏正在运行';
    // 复核 2026-12-11：标题已经是「游戏正在运行」，正文别再重复一遍；带上进程名，说清要等什么
    $('#waitSub').textContent = WAIT.phone
      ? `游戏还开着，${w}要等它关闭后进行。选「游戏关闭后自动${w}」后，在最近任务里划掉游戏，再回到这里就会开始。`
      : WAIT.name ? `${WAIT.name} 还开着，${w}要等它关闭后进行。` : `${w}要在游戏关闭后进行，选一种：`;
  }
}
function closeWait() { $('#waitOverlay').hidden = true; }
async function doWait(action) {
  closeWait();
  const w = waitWord();
  const b = WAIT.body || {};
  try {
    const st = await api('/api/when_closed', { action, kind: WAIT.kind, groups: b.groups, clearPlan: b.clearPlan, full: !!b.full });
    onState(st);
    // 弹窗开着时游戏刚好关了，后台会直接开始，就不用再提示「会等」
    if (st.game && st.game.pending) {
      if (action === 'close') toast('info', '正在关闭游戏', `关掉后自动开始${w}。`, 5000);
      else toast('info', `游戏关闭后自动${w}`, WAIT.phone ? '在最近任务里划掉游戏，再回到这里就会开始。顶部可以随时取消。'
        : '顶部可以随时取消。', WAIT.phone ? 8000 : 5000);
    }
  } catch (e) { fail(e); }
}
async function cancelWait() {
  try { onState(await api('/api/when_closed', { action: 'cancel' })); } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 把别的 Mod 导出成压缩包（2026-12-13）*/
const MEX = { items: [], sel: {}, open: {} };
const fmtSize = (n) => n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
async function openMex() {
  $('#mexOverlay').hidden = false;
  $('#mexList').innerHTML = '<div class="detected-loading"><div class="spinner"></div>正在检查游戏文件…</div>';
  let d;
  try { d = await api('/api/foreign_mods', {}); } catch (e) { fail(e); closeMex(); return; }
  MEX.items = d.items || [];
  // 手机上打不开文件夹：按钮藏起来，导出后提示里写完整路径
  $('#mexOpenDir').hidden = !!(S.state && S.state.game && S.state.game.phone);
  MEX.sel = {}; MEX.open = {};
  for (const it of MEX.items) MEX.sel[it.sid] = new Set([...it.files.map((f) => f.name), ...(it.labels.length ? ['@labels'] : [])]);
  if (MEX.items.length === 1) MEX.open[MEX.items[0].sid] = true;
  renderMex();
}
function closeMex() { $('#mexOverlay').hidden = true; }
function mexGroups(it, sel) {
  const g = {};
  for (const f of it.files) if (!sel || sel.has(f.name)) (g[f.groupName] = g[f.groupName] || []).push(f);
  return g;
}
function renderMex() {
  const box = $('#mexList');
  if (!MEX.items.length) { box.innerHTML = '<div class="pick-empty">现在没有被别的 Mod 改过的主战者文件（可能已经还原了）</div>'; return; }
  box.innerHTML = MEX.items.map((it) => {
    const sel = MEX.sel[it.sid];
    const n = sel.size;
    const total = it.files.length + (it.labels.length ? 1 : 0);
    const chips = Object.entries(mexGroups(it, null)).map(([g, fs]) => `<span class="mex-chip">${esc(g)} ${fs.length}</span>`).join('')
      + (it.labels.length ? `<span class="mex-chip">名字/字幕 ${it.labels.length} 条</span>` : '');
    let body = '';
    if (MEX.open[it.sid]) {
      body = '<div class="mex-files">' + Object.entries(mexGroups(it, null)).map(([g, fs]) => `
        <div class="mex-group">${esc(g)}</div>` + fs.map((f) => `
        <label class="mex-file${sel.has(f.name) ? ' on' : ''}" title="${esc(f.name)}">
          <input type="checkbox" data-sid="${esc(it.sid)}" data-name="${esc(f.name)}"${sel.has(f.name) ? ' checked' : ''}>
          <span class="mex-detail">${esc(f.detail)}</span>
          <span class="mex-name">${esc(f.name.split('/').pop())}</span>
          <span class="mex-size">${f.size ? fmtSize(f.size) : ''}</span>
        </label>`).join('')).join('')
        + (it.labels.length ? `<div class="mex-group">名字/字幕</div>
        <label class="mex-file${sel.has('@labels') ? ' on' : ''}" title="${esc(it.labels.map((x) => `${x.key} = ${x.text}`).join('\n'))}">
          <input type="checkbox" data-sid="${esc(it.sid)}" data-name="@labels"${sel.has('@labels') ? ' checked' : ''}>
          <span class="mex-detail">改过的名字和字幕 ${it.labels.length} 条</span>
          <span class="mex-name">${esc(it.labels.slice(0, 2).map((x) => x.text.replace(/\n/g, ' ')).join('；'))}</span>
          <span class="mex-size"></span>
        </label>` : '') + '</div>';
    }
    return `
      <div class="mex-item${n ? ' on' : ''}">
        <div class="mex-head">
          <input type="checkbox" class="mex-all" data-sid="${esc(it.sid)}"${n === total ? ' checked' : ''}>
          <div class="pick-main">
            <div class="pick-label">${esc(it.name)} <span class="mex-sid">#${esc(it.sid)}</span></div>
            <div class="mex-chips">${chips}</div>
          </div>
          <button class="btn btn-ghost btn-sm mex-toggle" data-sid="${esc(it.sid)}" type="button">${MEX.open[it.sid] ? '收起' : `看明细（${total}）`}</button>
          <button class="btn btn-gold btn-sm mex-go" data-sid="${esc(it.sid)}" type="button"${n ? '' : ' disabled'}>导出${n < total ? `选中的 ${n} 项` : ''}</button>
        </div>${body}
      </div>`;
  }).join('');
  for (const el of box.querySelectorAll('.mex-all')) el.indeterminate = (() => { const it = MEX.items.find((x) => x.sid === el.dataset.sid); const n = MEX.sel[it.sid].size; return n > 0 && n < it.files.length + (it.labels.length ? 1 : 0); })();
}
async function doMex(sid) {
  const it = MEX.items.find((x) => x.sid === sid);
  const sel = MEX.sel[sid];
  const btn = $(`.mex-go[data-sid="${CSS.escape(sid)}"]`);
  if (btn) { btn.disabled = true; btn.textContent = '正在导出…'; }
  try {
    const r = await api('/api/foreign_mods/export', {
      sid, files: it.files.map((f) => f.name).filter((n) => sel.has(n)), labels: sel.has('@labels'),
      author: $('#mexAuthor').value.trim(),
    });
    const ph = !!(S.state && S.state.game && S.state.game.phone);
    const fn = ph ? String(r.path || '') : String(r.path || '').split(/[\\/]/).pop();
    toast('ok', '已导出', `${fn}（内容：${r.summary}）` + (r.skipped && r.skipped.length ? `；${r.skipped.length} 个文件读不到，没导出` : ''), 8000);
  } catch (e) { fail(e); }
  renderMex();
}
function initMex() {
  $('#btnExportForeign').addEventListener('click', openMex);
  $('#mexClose').addEventListener('click', closeMex);
  $('#mexOpenDir').addEventListener('click', async () => { try { await api('/api/open', { what: 'modexport' }); } catch (e) { fail(e); } });
  $('#mexList').addEventListener('click', (ev) => {
    const t = ev.target.closest('.mex-toggle, .mex-go');
    if (!t) return;
    const sid = t.dataset.sid;
    if (t.classList.contains('mex-toggle')) { MEX.open[sid] = !MEX.open[sid]; renderMex(); } else doMex(sid);
  });
  $('#mexList').addEventListener('change', (ev) => {
    const t = ev.target;
    const it = MEX.items.find((x) => x.sid === t.dataset.sid);
    if (!it) return;
    const sel = MEX.sel[it.sid];
    if (t.classList.contains('mex-all')) {
      sel.clear();
      if (t.checked) { it.files.forEach((f) => sel.add(f.name)); if (it.labels.length) sel.add('@labels'); }
    } else if (t.checked) sel.add(t.dataset.name); else sel.delete(t.dataset.name);
    renderMex();
  });
}

/* ------------------------------------------------------------------ 只替换选中的 */
const PICK_ST = { done: '已生效', new: '待应用', changed: '有改动', remove: '待取消' };
const PICK_KIND = { stage: '战场背景', stageswap: '场景互换', skin: '换皮', classic: '一代主战者', home: '主页插画', cards: '卡面', sleeve: '卡背', customcard: '自定义卡面', mod: '第三方 Mod', avatar: '乐园小人' };
async function openPick() {
  const st = S.state;
  if (st && st.game && st.game.running && !st.game.canWait) { toast('warn', '游戏正在运行', '替换前请先完全退出游戏。', 5000); return; }
  let d;
  try { d = await api('/api/groups'); } catch (e) { fail(e); return; }
  S.pickGroups = d.groups || [];
  S.pickSel = new Set(S.pickGroups.filter((g) => g.status !== 'done').map((g) => g.key));
  if (d.stale) toast('info', '工具更新了替换方式', '建议点「全部重新替换」整套重做一次。', 6000);
  renderPick();
  $('#pickOverlay').hidden = false;
}
function renderPick() {
  const box = $('#pickList');
  const gs = S.pickGroups || [];
  if (!gs.length) box.innerHTML = '<div class="pick-empty">还没有替换方案</div>';
  else {
    box.innerHTML = gs.map((g) => `
      <label class="pick-item${S.pickSel.has(g.key) ? ' on' : ''}">
        <input type="checkbox" data-key="${esc(g.key)}"${S.pickSel.has(g.key) ? ' checked' : ''}>
        <div class="pick-main">
          <div class="pick-label" title="${esc(g.label)}">${esc(g.label)}</div>
          ${g.was ? `<div class="pick-was" title="${esc(g.was)}">游戏里现在：${esc(g.was)}</div>` : ''}
        </div>
        <span class="pick-kind">${esc(PICK_KIND[g.kind] || '')}</span>
        <span class="pick-st ${g.status}">${PICK_ST[g.status] || g.status}</span>
      </label>`).join('');
  }
  const n = S.pickSel.size;
  $('#pickCount').textContent = `共 ${gs.length} 项 · 已选 ${n} 项`;
  $('#pickYesText').textContent = n ? `替换选中的（${n} 项）` : '替换选中的';
  $('#pickYes').disabled = !n || !!(S.state && S.state.task);
}
function closePick() { $('#pickOverlay').hidden = true; }
async function doPick() {
  const keys = [...S.pickSel];
  if (!keys.length) return;
  closePick();
  await runOrWait('apply', { groups: keys });
}

function renderFoilPanel(st) {
  // 2026-12-16 电脑版国际服也有了（GameAssembly.dll 补丁 ⑦）；只有手机国际服改不了
  const intl = !!(st.game && st.game.foilOk === false);
  const sc = st.foilScenes || [];
  if (sc.length) S.foilLast = sc.slice();
  const en = $('#foilEnable');
  if (en) {
    en.checked = sc.length > 0;
    en.disabled = intl || !!st.task;
  }
  const shown = sc.length ? sc : (S.foilLast || ['battle']);
  $$('#foilScenesWrap input[name="foilScene"]').forEach((cb) => {
    cb.checked = shown.includes(cb.value);
    cb.disabled = intl || !sc.length || !!st.task;
    cb.closest('label').classList.toggle('off', cb.disabled);
  });
  const note = $('#foilNote');
  if (note) {
    note.textContent = intl
      ? '手机版国际服暂时不支持“普卡显示为官方闪卡”（国服和电脑版国际服可以用）。'
      : '仅修改所选场景的客户端视觉效果，100% 不影响抽卡包开包、分解合成与对手视角；改动后点「一键替换」生效。';
  }
}

async function saveFoilScenes(scenes) {
  try { onState(await api('/api/foil_scenes', { scenes })); } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 卡面异画 */
function renderCardArt(st) {
  renderFoilPanel(st);
  const sel = [...(st.cardArt || [])].sort(), done = [...(st.cardArtApplied || [])].sort();
  const fSel = st.foilScenes || [], fDone = st.foilScenesApplied || [];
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
    sum.innerHTML = `<span class="on">${segs.join(' + ')} 已生效</span>`;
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
    try { const r = await api('/api/cards'); S.cards = r.cards; S.setfx = r.setfx || []; } catch (e) { fail(e); return; }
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

function renderCards() {
  const q = $('#cardSearch').value.trim();
  const all = S.cards || [];
  const list = all.filter((c) => !q || c.name.includes(q) || String(c.id).includes(q));
  const fxMap = new Map((S.setfx || []).map((c) => [c.id, c]));
  const shown = new Set();
  const fx = (S.setfx || []).filter((c) => !q || c.name.includes(q) || String(c.id).includes(q));
  // 2026-12-11：原来一行一张、缩略图是卡组列表的横条图（很窄，认不出是哪张卡），改成和卡面互换页一样的网格：
  // 竖版卡面小图（同一个 /img/cardtex 接口），名字在下面，选中的描金边 + 右上角打勾；「入场立绘」按钮放在名字下面，
  // 没选中时只隐藏不拿掉（visibility），勾选/取消时格子高度不跳。整个格子是 label，点哪里都能勾选。
  // 2026-12-18：兑换券专属入场特效直接合并到同一张网格里，并通过左上角角标（动态异画 / 入场特效）与蓝/金配色一眼区分。
  const tiles = list.map((c) => {
    const on = S.cardSel.has(c.id);
    const tip = c.downloaded ? `${c.name}（#${c.id}）：动态异画，勾选后可替换动态卡面并控制入场立绘` : '这张卡的异画资源还没下载：先在游戏里打开一次这张卡的异画（商店/收藏），再回来勾选';
    const quiet = S.cardQuiet.has(c.id);
    const fxc = fxMap.get(c.id);
    let fxBtn = '';
    if (fxc) {
      shown.add(c.id);
      const fxOn = S.setfxSel.has(fxc.id);
      fxBtn = `<button type="button" class="quiet-btn fx-btn${fxOn ? '' : ' off'}" data-fxbtn="${fxc.id}"${fxc.downloaded ? '' : ' disabled'} title="${esc(SETFX_TIP)}">入场特效：${fxOn ? '开' : '关'}</button>`;
    }
    const kindTag = `<i class="art-kind hp">${fxc ? '动态+特效' : '动态异画'}</i>`;
    return `<label class="art-tile${on ? ' on' : ''}${c.downloaded ? '' : ' off'}" title="${esc(tip)}">
      <input type="checkbox" data-id="${c.id}"${on ? ' checked' : ''}${c.downloaded ? '' : ' disabled'}>
      <span class="art-img">${c.tex ? `<img src="/img/cardtex/${c.tex}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`
        : c.shop ? `<img class="art-img-hp" src="/img/hpcard/${c.shop}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">` : ''}${kindTag}<i class="art-check" aria-hidden="true">✓</i>${c.downloaded ? '' : '<i class="art-miss">未下载</i>'}${c.shop ? `<button type="button" class="art-peek" data-peek="${c.id}" title="看看换成动态异画后是什么样">看异画</button>` : ''}</span>
      <span class="art-nm">${esc(c.name)}</span>
      <button type="button" class="quiet-btn${quiet ? ' off' : ''}" data-quiet="${c.id}" title="${esc(QUIET_TIP)}">入场立绘：${quiet ? '关' : '开'}</button>${fxBtn}
    </label>`;
  });
  for (const c of fx) {
    if (shown.has(c.id)) continue;
    const on = S.setfxSel.has(c.id);
    const tip = c.downloaded ? `${c.name}（#${c.id}）：兑换券风格专属入场特效（只加落场光效，卡面不变）` : '这张卡的入场特效资源还没下载：等游戏下载完整资源（或在对战里见过一次）后再来勾选';
    tiles.push(`<label class="art-tile fx-tile${on ? ' on' : ''}${c.downloaded ? '' : ' off'}" title="${esc(tip)}">
      <input type="checkbox" data-fx="${c.id}"${on ? ' checked' : ''}${c.downloaded ? '' : ' disabled'}>
      <span class="art-img">${c.tex ? `<img src="/img/cardtex/${c.tex}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">` : ''}<i class="art-kind fx">入场特效</i><i class="art-check" aria-hidden="true">✓</i>${c.downloaded ? '' : '<i class="art-miss">未下载</i>'}</span>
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
  btn.disabled = !c.downloaded;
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

/* ------------------------------------------------------------------ 卡牌风格 */
function styleKey(m) { return JSON.stringify(Object.keys(m || {}).sort().map((k) => [k, m[k]])); }
function renderCardStyle(st) {
  const sel = st.cardStyle || {}, done = st.cardStyleApplied || {};
  const n = Object.keys(sel).length, nd = Object.keys(done).length;
  // 暗金框逐张选（2026-12-07 起，原来是一个总开关），和风格一起显示在这一栏
  const g = st.frameGoldCards || [], gd = st.frameGoldApplied || [];
  const same = styleKey(sel) === styleKey(done) && JSON.stringify(g) === JSON.stringify(gd);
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
  const changed = Object.keys(want).length > 0 && styleKey(want) !== styleKey(done);
  const dot = $('#dotName');
  if (dot) dot.hidden = !changed;
}

/* ------------------------------------------------------------------ 卡牌改名 */
async function openNames() {
  S.names = Object.assign({}, (S.state && S.state.names) || {});
  const q = $('#nameSearch');
  q.value = '';
  if (!S.nameCards) {
    try { S.nameCards = (await api('/api/names')).cards; } catch (e) { fail(e); return; }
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
  $('#nameCount').textContent = `已改 ${Object.keys(S.names).length} 张 / 共 ${all.length} 张`;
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
  S.styleKeep = new Set(((S.state && S.state.cardStyleKeepVoice) || []).map(String));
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
    try { S.styleCards = (await api('/api/card_styles')).cards; } catch (e) { fail(e); return; }
  }
  if (!S.setfx) {      // 哪些卡有兑换券入场特效（和卡面异画页同一份列表）
    try { const r = await api('/api/cards'); S.cards = S.cards || r.cards; S.setfx = r.setfx || []; } catch (e) { S.setfx = []; }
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
  try { S.styleCards = (await api('/api/card_styles')).cards; } catch (e) { fail(e); return; }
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
    if (q && !(c.name.includes(q) || String(c.id).includes(q) || (c.styles || []).some((s) => (s.name || '').includes(q)))) return false;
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
    change.forEach((c) => { delete S.styleSel[c.id]; });
    toast('ok', `已把 ${change.length} 张卡改回原版`, '点「一键替换」生效。');
  }
  const top = $('#styleList').scrollTop;
  renderStyles();
  $('#styleList').scrollTop = top;
  saveStyles();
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
        <img src="/img/cardtex/${cs ? cs.tex : c.origTex}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">
        ${g ? '<i class="gold-tag">暗金框</i>' : ''}<b>${esc(c.name)}</b><small>${esc(cs ? cs.name : '原版')}</small></button>`;
    }
    const opt = (s) => {
      const on = s ? (s.sids || [s.sid]).includes(cur) : !cur;
      const tip = s && !s.downloaded ? '这个风格的卡面还没下载' : s && s.darkGold ? darkTip : '';
      return `<button type="button" class="style-opt${on ? ' on' : ''}" data-card="${c.id}" data-sid="${s ? s.sid : 0}"${s && !s.downloaded ? ' disabled' : ''}${tip ? ` title="${esc(tip)}"` : ''}>
        <img src="/img/cardtex/${s ? s.tex : c.origTex}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">
        ${s && s.darkGold ? '<i class="gold-tag">暗金框</i>' : ''}<span>${esc(s ? s.name : '原版')}${s && s.voice ? ' · 语音' : ''}</span></button>`;
    };
    const also = (c.also || []).length ? `<em>同时换：${esc(c.also.join('、'))}</em>` : '';
    const sel = c.styles.find((s) => (s.sids || [s.sid]).includes(cur));
    const keep = S.styleKeep.has(String(c.id));
    const vbtn = sel && sel.voice && $('#styleVoiceAll').checked
      ? `<button type="button" class="quiet-btn voice-btn${keep ? ' off' : ''}" data-voice="${c.id}" title="${esc(VOICE_TIP)}">语音：${keep ? '原版' : '风格版'}</button>` : '';
    const gOn = gsel.has(String(c.id));
    const gbtn = c.gold
      ? `<button type="button" class="quiet-btn gold-btn${gOn ? '' : ' off'}" data-gold="${c.id}"${goldNo ? ' disabled' : ''} title="${esc(goldNo ? GOLD_TIP_INTL : GOLD_TIP)}">暗金框：${gOn ? '开' : '关'}</button>` : '';
    const fold = compact ? `<button type="button" class="quiet-btn off fold-btn" data-fold="${c.id}">收起</button>` : '';
    const fx = (S.setfx || []).find((x) => x.id === Number(c.id));
    const fxOn = !!(fx && S.setfxSel && S.setfxSel.has(fx.id));
    const xbtn = fx
      ? `<button type="button" class="quiet-btn setfx-btn${fxOn ? '' : ' off'}" data-setfx="${fx.id}"${fx.downloaded ? '' : ' disabled'} title="${esc(fx.downloaded ? SETFX_TIP : '这张卡的入场特效资源还没下载')}">入场特效：${fxOn ? '开' : '关'}</button>` : '';
    return `<div class="style-card${cur || gOn ? ' on' : ''}${compact ? ' open' : ''}" data-card-id="${c.id}">
      <div class="nm">${esc(c.name)}<small>#${c.id}</small>${also}${vbtn}${gbtn}${xbtn}${fold}</div>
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

async function saveStyles() {
  try {
    const keepVoice = [...S.styleKeep].filter((id) => S.styleSel[id]).map(Number);
    const voice = $('#styleVoiceAll').checked;
    const goldCards = [...(S.goldSel || [])].map(Number);
    onState(await api('/api/card_style', { styles: S.styleSel, keepVoice, voice, goldCards }));
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 选项卡 */
const TAB_PANES = { stage: '#stageOverlay', title: '#titleOverlay', art: '#cardOverlay', style: '#styleOverlay', name: '#nameOverlay', face: '#faceOverlay', customcard: '#customCardOverlay', home: '#homeOverlay', sleeve: '#sleeveOverlay', mods: '#modsOverlay', classic: '#classicOverlay', avatar: '#avatarOverlay', morph: '#morphOverlay' };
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
  try { await api('/api/tracker/open', {}); } catch (e) { fail(e); }
}

function setTab(t) {
  if (!['skin', 'art', 'style', 'name', 'avatar', 'morph', 'face', 'customcard', 'home', 'sleeve', 'mods', 'classic', 'stage', 'title', 'settings', 'plan', 'checkup'].includes(t)) t = 'skin';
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
  if (t === 'settings') { renderSwatches(); loadProfiles(); }
  S.paneInit = !!(S.state && S.state.game.ok);
  if (S.paneInit) {
    if (t === 'art') openCards();
    else if (t === 'style') openStyles();
    else if (t === 'name') openNames();
    else if (t === 'home') openHomes();
    else if (t === 'sleeve') openSleeves();
    else if (t === 'face') openFaces();
    else if (t === 'customcard') openCustomCards();
    else if (t === 'stage') openStages();
    else if (t === 'title') renderTitle();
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
function pairKey(list) { return JSON.stringify((list || []).map((p) => [p.target, p.source]).sort()); }
// 主页插画名字：有同名插画时后面带「 #编号」（2026-12-11，同 wbName，见 dupNames）
function homeName(id) {
  const h = (S.homes || []).find((x) => x.id === String(id));
  return !h ? String(id) : dupNames(S.homes).has(h.name) ? `${h.name} #${h.id}` : h.name;
}
function renderHomeBar(st) {
  const sel = st.homeSwaps || [], done = st.homeApplied || [];
  const sum = $('#homeSum');
  if (!sel.length && !done.length) sum.textContent = '把你装备的主页插画显示成其它任意一张';
  else if (pairKey(sel) === pairKey(done)) sum.innerHTML = `<span class="on">${sel.length} 组已生效</span>`;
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
    try { S.homes = (await api('/api/homes')).homes; } catch (e) { fail(e); return; }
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
      <img src="/img/home/${h.id}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${badge}${h.voice ? '<i class="home-vo">语音</i>' : ''}${dup.has(h.name) ? `<span class="dup-l">${dupNameHtml(h.name, h.id)}</span>` : `<span>${esc(h.name)}</span>`}</button>`;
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
function sleeveName(id) { const x = (S.sleeves || []).find((v) => v.id === String(id)); return x ? x.name : String(id); }
function renderSleeveBar(st) {
  const sel = st.sleeves || [], done = st.sleevesApplied || [];
  const sum = $('#sleeveSum');
  if (!sel.length && !done.length) sum.textContent = '把你装备的卡背显示成其它任意一个';
  else if (pairKey(sel) === pairKey(done)) sum.innerHTML = `<span class="on">${sel.length} 组已生效</span>`;
  else if (!sel.length) sum.innerHTML = '已全部取消 · 点「一键替换」恢复原样';
  else sum.innerHTML = `<span class="on">已选 ${sel.length} 组</span> · 点「一键替换」生效`;
  $('#btnSleeve').disabled = !st.game.ok || !!st.task;
  $('#dotSleeve').hidden = pairKey(sel) === pairKey(done);
  renderSleeve1(st);
  const sleevePane = $('#pane-sleeve');
  if (!S.sleeves && sleevePane && !sleevePane.hidden && !S.sleevesLoading) {
    // 刚导入/换了一代卡背数据包：重新读卡背列表
    S.sleevesLoading = true;
    api('/api/sleeve_list').then((r) => { S.sleeves = r.sleeves; renderSleeves(); })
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
    try { S.sleeves = (await api('/api/sleeve_list')).sleeves; } catch (e) { fail(e); return; }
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
  $('#sleevePairs').innerHTML = S.sleeveSel.map((p, i) => `<span class="home-pair">${esc(sleeveName(p.target))} → ${esc(sleeveName(p.source))}<button type="button" data-del="${i}" title="移除">×</button></span>`).join('');
  const q = $('#sleeveSearch').value.trim();
  const animOnly = $('#sleeveAnimOnly').checked;
  const gen = $('#sleeveGen').value;          // '' 全部 / 'wb' 二代 / 'c1' 一代
  const all = S.sleeves || [];
  const list = all.filter((x) => (!q || x.name.includes(q) || (x.nameJp || '').includes(q) || x.id.includes(q) || (x.cat || '').includes(q))
    && (!animOnly || x.anim) && (!gen || (gen === 'mod' ? !!x.mod : (gen === 'c1') === !!x.classic && !x.mod)));
  const used = new Set(S.sleeveSel.map((p) => p.target));
  setTiles($('#sleeveGrid'), S.sleeves, list.map((x) => `<button type="button" class="home-tile sleeve-tile${pk.a.includes(x.id) ? ' is-a' : ''}${pk.b === x.id ? ' is-b' : ''}" data-id="${x.id}"${x.downloaded ? '' : ' disabled title="这个卡背还没下载"'} title="${esc(x.name)}${x.nameJp ? '（日文名：' + esc(x.nameJp) + '）' : ''}（${x.id}${x.cat ? ' · ' + esc(x.cat) : ''}）">
      <img src="${x.mod ? esc(x.thumbUrl || '') : '/img/sleeve/' + x.id}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${used.has(x.id) ? '<i class="face-mark">已换</i>' : ''}${x.anim || x.classic || x.mod ? `<i class="home-vo${x.classic || x.mod ? ' gen-c1' : ''}">${[x.classic && '一代', x.mod && 'Mod', x.anim && '动态'].filter(Boolean).join(' · ')}</i>` : ''}<span>${esc(x.name)}</span></button>`),
    `<div class="plan-empty">${gen === 'c1' && !all.some((x) => x.classic) ? '还没有导入一代卡背数据包：点上面的「导入一代卡背…」'
      : gen === 'mod' && !all.some((x) => x.mod) ? '还没有导入卡背 Mod：点上面的「导入卡背 Mod…」' : '没有找到这个卡背'}</div>`);
  const nC1 = all.filter((x) => x.classic || x.mod).length;
  $('#sleeveGen').querySelector('option[value="wb"]').textContent = `只看二代卡背（${all.length - nC1}）`;
  $('#sleeveCount').textContent = `已选 ${S.sleeveSel.length} 组 · 显示 ${list.length} / ${all.length}`;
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
  else if (pairKey(sel) === pairKey(done)) sum.innerHTML = `<span class="on">${sel.length} 个已生效</span>`;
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
    S.classicFrame = new Set(d.frameTargets || []);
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
  // 带边框：选了一代主战者才出现；勾上后二代皮肤只列能放一代边框的（独占专属边框的豪华皮肤）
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
    const tip = (id) => fr.has(id) ? '可带一代边框：这个豪华皮肤独占一套专属边框，放一代主战者后战斗边框、进化点框换成一代主战者的边框（进化和超进化用普通皮肤的通用效果）'
      : sp.has(id) ? '特殊皮肤：放一代主战者后，进化和超进化改用普通皮肤的通用效果；它的专属边框和别的皮肤共用，不能换成一代边框，会换回普通的'
      : '普通皮肤：没有专属边框，放一代主战者后不显示一代边框（要边框请选标「可带边框」的豪华皮肤）';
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
    grid.innerHTML = list.length ? list.map((L) => `<button type="button" class="home-tile${pk.b === L.id ? ' is-b' : ''}" data-id="${L.id}" title="${esc(L.name + (L.nameJp ? '（' + L.nameJp + '）' : '') + ' · ' + L.clsName + ' · 语音 ' + L.voices + ' 句' + (L.texts ? '' : ' · 没有台词字幕') + ' · ' + (FRAME_TIP[L.frame] || FRAME_TIP.default) + '：要显示边框，请放到标「可带边框」的豪华皮肤上')}">
      <img src="/classic/head/${L.id}.webp" alt="" loading="lazy" onerror="this.style.visibility='hidden'">${L.frame === 'own' || L.frame === 'group' ? '<i class="face-mark frame-ok">专属边框</i>' : ''}${classicTileName(L)}</button>`).join('')
      : '<div class="plan-empty">没有找到这个主战者</div>';
    $('#classicCount').textContent = `一代主战者 ${list.length} / ${(S.classic || []).length} 个`;
    $('#classicNote').hidden = true;
  }
}

async function saveClassic() {
  try { onState(await api('/api/classic/plan', { pairs: S.classicSel })); } catch (e) { fail(e); }
}

/* ---- 一代主战者「位置调整」分页（2026-12-08 用户：「在一代主战者的那个页面加一个分页面，可以自己调主战者的入场立绘和
   主战者头像在框内位置，并且要提供预览图」）。每位一代主战者、战斗头像框 / 入场立绘各一套：左右、上下（单位 = 头高，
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
  // 已经替换进游戏的排最前、标「已替换」，可以直接点选（2026-12-08 用户：「位置调整要能主动选择已经替换的主战者」）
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

/* ---- 在预览图上拖动 / 缩放（2026-12-14 用户要「按住拖动改位置、滚轮和双指缩放」）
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
  try {
    onState(await api('/api/classic/adjust', { id: p.cid, adjust: p.val }));
  } catch (e) { fail(e); }
  if (S.classicPage === 'adj') {
    renderClassicAdjGrid();
    if (S.classicAdjId) $('#classicAdjState').textContent = classicAdjStateText(S.classicAdjId);
  }
}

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
    : item ? (done && stKey({ a: item }) === stKey({ a: done }) ? '已生效' : '已设置 · 点「一键替换」生效')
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
  let msg = cur ? (same ? '已生效：对战时加载这个场景，开场演出、场景音效一起换。只改你电脑上的显示。'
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
  else if (ccKey(cur) === ccKey(done)) sum.innerHTML = `<span class="on">${n} 张已生效</span>`;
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
  else if (modKey(sel) === modKey(done)) sum.innerHTML = `<span class="on">${sel.length} 组已生效</span>`;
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

/* ------------------------------------------------------------------ 工具新版本 */
function renderVersion(st) {
  const u = st.appUpdate || {};
  const cur = `v${st.app.version}`;
  const chip = $('#verChip');
  let text = cur, cls = '', title = '点一下：检查 GitHub 上有没有新版本';
  if (u.checking) { text = `${cur} · 检查中…`; cls = 'checking'; }
  else if (u.error) { text = `${cur} · 检查失败`; cls = 'err'; title = `检查新版本失败：${u.error}\n点一下重试`; }
  else if (u.newer) {
    text = `新版本 v${u.latest}`; cls = 'new';
    title = `当前 ${cur}，${u.sourceName || 'GitHub'} 上已有 v${u.latest}。点一下更新${u.notes ? '\n\n' + u.notes.slice(0, 300) : ''}`;
  } else if (u.latest) { text = `${cur} · 已是最新`; cls = 'ok'; title = `${u.sourceName || 'GitHub'} 上是 v${u.latest}。点一下重新检查`; }
  chip.className = 'ver-chip' + (cls ? ' ' + cls : '');
  $('#verText').textContent = text;
  chip.title = title;
  const up = $('#btnUpdatePhoneText');
  if (up) up.textContent = u.newer ? `更新到 v${u.latest}` : u.checking ? '检查更新中…' : `检查更新（v${st.app.version}）`;
  const sv = $('#sideVer');
  if (sv) {
    sv.className = 'side-ver' + (cls ? ' ' + cls : '');
    sv.title = title;
    $('#sideVerText').textContent = text.replace('已是最新', '已是最新版本');
  }
  // 结果提示：发现新版本只提示一次；手动检查完成时提示结果
  if (!u.checking && u.time && u.time !== S.verSeen) {
    const manual = S.verManual;
    S.verSeen = u.time;
    S.verManual = false;
    const where = isPhone() ? '点右上角「⋮」里的「检查更新」' : document.documentElement.dataset.ui === 'cinema' ? '点右上角的版本号' : '点左下角的版本号';
    if (u.newer) toast('warn', `发现新版本 v${u.latest}`, u.canInstall ? `${where}即可自动更新${u.mode === 'patch' ? '（只需下载几 MB 的更新包）' : ''}。` : `${where}打开下载页。`, 8000);
    // 手机上入口藏在「⋮」菜单里不好找：能一键安装时直接弹出更新窗口（每个版本只弹一次）
    if (u.newer && u.canInstall && isPhone() && !S.updating && localStorage.getItem('svAutoUpd') !== u.latest) {
      localStorage.setItem('svAutoUpd', u.latest);
      openUpdate();
    }
    else if (manual && u.error) toast('err', '检查新版本失败', u.error, 6500);
    else if (manual) toast('ok', '已是最新版本', `当前 ${cur}，${u.sourceName || 'GitHub'} 上是 v${u.latest}。`);
  }
}

async function onVersionClick() {
  const u = (S.state && S.state.appUpdate) || {};
  // 2026-12-11 用户：手机上点更新没反应。检查还没结束时以前直接忽略这次点击，连 GitHub 慢的人就像按钮坏了
  if (u.checking) { S.verManual = true; toast('info', '正在检查新版本…', '连 GitHub 比较慢时要等十几秒，查完会提示结果。'); return; }
  if (S.state && S.state.task && S.state.task.kind === 'update') { S.taskBg = false; renderTask(S.state.task); return; }
  try {
    if (u.newer) { openUpdate(); return; }
    S.verManual = true;
    onState(await api('/api/app_update', {}));
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 工具自动更新 */
function openUpdate() {
  const u = (S.state && S.state.appUpdate) || {};
  $('#updTitle').textContent = `更新到 v${u.latest}？`;
  const patch = u.mode === 'patch';
  const sz = patch ? (u.patch && u.patch.size) : u.size;
  const mb = sz ? `（约 ${(sz / 1048576).toFixed(patch ? 1 : 0)} MB）` : '';
  const reopen = u.phone ? '自动重启 App' : '自动重新打开工具';
  $('#updText').textContent = !u.canInstall
    ? `当前 v${u.current}。${u.installWhy || '没法自动更新'}，请打开更新页面手动下载。`
    : patch
      ? `当前 v${u.current}。只需从 ${u.sourceName || 'GitHub'} 下载更新包${mb}（只更新程序代码，不用重新下载安装包），校验通过后${reopen}，替换方案和设置都会保留。`
      : `当前 v${u.current}。会从 ${u.sourceName || 'GitHub'} 下载新版本${mb}，校验通过后自动替换并重新打开工具，替换方案和设置都会保留。`;
  $('#updNotes').hidden = !u.notes;
  $('#updNotes').textContent = u.notes || '';
  $('#updGo').hidden = !u.canInstall;
  $('#updActions').hidden = false;
  $('#updOverlay').hidden = false;
}
function closeUpdate() { if (!S.updating) $('#updOverlay').hidden = true; }
async function doInstall() {
  $('#updOverlay').hidden = true;
  try { onState(await api('/api/app_update/install', {})); } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 从本地文件安装更新包
   2026-12-08 用户：「以后你出的更新包要可以直接从文件夹拖到工具窗口范围内，拖进来之后直接加载更新」。
   拖进窗口或点「从文件安装更新包」→ 把 zip 原样 POST 给后台（server.install_patch_file 检查版本/完整性），
   装好后和在线更新一样由任务结果触发 showRestarting，等新版本起来自动刷新。 */
const PATCH_MAX = 64 * 1048576;          // 和 server.Handler.UPLOAD_MAX 一致
async function installPatchFile(f) {
  if (!f) return;
  // 2026-12-11：手机上从 QQ / 微信 / 网盘转存的文件常被改名（.zip.1、扩展名丢了），以前光看名字就拒了。
  // 名字不是 .zip 时再看文件开头是不是 zip（PK\x03\x04），是就交给后台按内容检查
  let isZip = /\.zip$/i.test(f.name || '');
  if (!isZip && f.size >= 4 && f.size <= PATCH_MAX) {
    try { const h = new Uint8Array(await f.slice(0, 4).arrayBuffer()); isZip = h[0] === 0x50 && h[1] === 0x4b && h[2] === 3 && h[3] === 4; } catch (e) { /* 读不了就按名字判断 */ }
  }
  if (!isZip) {
    toast('warn', '这不是更新包', `更新包是 Shadowverse-Toolbox-v…-patch-r….zip，「${f.name}」不是。`, 7000);
    return;
  }
  if (f.size > PATCH_MAX) {
    toast('warn', '这不是更新包', `「${f.name}」有 ${(f.size / 1048576).toFixed(0)} MB，更新包只有几 MB。`, 7000);
    return;
  }
  if (S.state && S.state.task) { toast('warn', '请稍候', `正在执行：${S.state.task.label}，完成后再装更新包`); return; }
  const t = toast('info', '正在检查更新包…', f.name, 20000);
  try {
    const buf = await f.arrayBuffer().catch(() => { throw new Error('读取文件失败'); });
    let res;
    try {
      res = await fetch('/api/app_update/install_file', {
        method: 'POST', body: buf,
        headers: { 'Content-Type': 'application/zip', 'X-File-Name': encodeURIComponent(f.name), 'X-SVWB': '1' },
      });
    } catch (e) { throw new Error('无法连接到工具后台，请确认程序仍在运行'); }
    let data = null;
    try { data = await res.json(); } catch (e) { /* 非 JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `请求失败（${res.status}）`);
    onState(data);                       // 后台开始安装：结果（成功→正在重新打开 / 失败原因）走任务结果提示
  } catch (e) {
    toast('err', '没有安装更新包', e.message || String(e), 9000);
  } finally { if (t) t.remove(); }
}
/* 2026-12-11 一代主战者数据包（.svpack）也能直接拖进电脑版窗口导入。数据包很大（高清主包约 2.9 GB），
   绝不能 arrayBuffer() 读进内存：fetch 直接拿 File 当请求体，浏览器边读边发；后台边收边写到数据目录，
   收完马上在同一个任务里登记（server.receive_classic_upload，进度条照常显示）。
   一次拖多个时：先把每个文件的文件头都查完、再按总大小问一次放不放得下，然后才开始传；一个传完登记好再传下一个，
   中途失败时前面的已经登记、能用，这个文件后台会删掉，不会留下没人认领的几 GB（复核 2026-12-11）。
   按大小从大到小传：主包先登记，补充包后面叠上去，提示也更顺。 */
async function importClassicFiles(fs) {
  if (S.state && S.state.task) { toast('warn', '请稍候', `正在执行：${S.state.task.label}，完成后再导入数据包`); return; }
  const files = Array.from(fs).sort((x, y) => y.size - x.size);
  let msg = '', done = 0;
  try {
    for (const f of files) {
      // 数据包是 zip：先看开头两个字节（只读 4 字节），不是的话不用白传几 GB
      const head = new Uint8Array(await f.slice(0, 4).arrayBuffer().catch(() => { throw new Error(`读取「${f.name}」失败`); }));
      if (head[0] !== 0x50 || head[1] !== 0x4b) throw new Error(`「${f.name}」不是有效的一代主战者数据包，这次一个都没有导入`);
    }
    const total = files.reduce((n, f) => n + f.size, 0);
    await api('/api/classic/upload_check', { name: files.length > 1 ? `这 ${files.length} 个数据包` : files[0].name, size: total });   // 正忙 / 放不下先说
    for (const f of files) {
      let res;
      try {
        res = await fetch('/api/classic/upload', {
          method: 'POST', body: f,
          headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent(f.name), 'X-SVWB': '1' },
        });
      } catch (e) { throw new Error(`「${f.name}」没有传完（与工具后台的连接中断），请重新拖入`); }
      let data = null;
      try { data = await res.json(); } catch (e) { /* 非 JSON */ }
      if (!res.ok || !data || !data.path) throw new Error((data && data.error) || `请求失败（${res.status}）`);
      msg = data.msg || msg;
      done++;
    }
    toast('ok', '已导入数据包', msg, 7000);
    if (S.tab !== 'classic') setTab('classic');
  } catch (e) {
    toast('err', done ? `导入了 ${done} 个，后面的没导入` : '没有导入数据包',
      (e.message || String(e)) + (done ? `。前面 ${done} 个已经能用，只要重新拖剩下的` : ''), 9000);
  } finally {
    try { onState(await api('/api/state')); } catch (e) { /* 下次轮询会更新 */ }
  }
}
function initPatchDrop() {
  const mask = $('#dropMask');
  let depth = 0;
  const hasFiles = (e) => !!e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
  // 拖着的时候拿不到文件名，只能看类型：Windows 上 zip 是 application/x-zip-compressed，有时是空的；
  // .svpack 系统不认识，类型是空的。所以：zip 类型 → 更新包；空类型 → 两种都可能（多个只可能是一代数据包，
  // 更新包一次一个）；别的类型 → 不支持。松手后按文件名再分（2026-12-11）
  const dragKind = (e) => {
    const it = Array.from((e.dataTransfer && e.dataTransfer.items) || []).filter((x) => x.kind === 'file');
    const blank = (x) => !x.type || /octet-stream/i.test(x.type);
    if (it.length === 1 && /zip/i.test(it[0].type)) return 'zip';
    if (it.length && it.every(blank)) return it.length === 1 ? 'any' : 'pack';
    return 'bad';
  };
  const MASK = {
    zip: ['松开安装更新包', 'Shadowverse-Toolbox-v…-patch-r….zip，装好后自动重新打开'],
    pack: ['松开导入一代主战者数据包', '.svpack 主包和补充包可以一起拖'],
    any: ['松开导入', '工具更新包（.zip）或一代主战者数据包（.svpack）'],
    // 复核 2026-12-11：写全「一代主战者数据包」，免得和一代卡背数据包（.svsleeve，不能从这里拖）混
    bad: ['这里只能拖入更新包或一代主战者数据包', '更新包 .zip 一次一个；一代主战者数据包 .svpack 可以多个'],
  };
  const show = (on, e) => {
    if (!on) { mask.hidden = true; return; }
    const k = dragKind(e);
    mask.classList.toggle('bad', k === 'bad');
    $('#dropMaskText').textContent = MASK[k][0];
    $('#dropMaskSub').textContent = MASK[k][1];
    mask.hidden = false;
  };
  // 整个窗口都接：dragover/drop 必须 preventDefault，不然浏览器会直接打开/下载这个文件
  window.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; show(true, e); });
  window.addEventListener('dragover', (e) => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
  window.addEventListener('dragleave', (e) => { if (!hasFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) show(false); });
  window.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0; show(false);
    const fs = Array.from(e.dataTransfer.files || []);
    if (!fs.length) return;
    // 复核 2026-12-11：一代卡背数据包（.svsleeve）拖着时类型也是空的、遮罩显示「松开导入」，松手后以前只报「不支持」，
    // 用户不知道该去哪导。单独说去哪里导（卡背数据包导入要选文件、登记方式不同，这里不接）
    if (fs.some((f) => /\.svsleeve$/i.test(f.name || ''))) {
      toast('warn', '一代卡背数据包不能拖进来', '请到「卡背」页点「导入一代卡背…」，选这个文件导入。', 8000);
      return;
    }
    const packs = fs.filter((f) => /\.svpack$/i.test(f.name || ''));
    if (packs.length === fs.length) { importClassicFiles(fs); return; }
    if (packs.length) { toast('warn', '请分开拖', '一代主战者数据包（.svpack）要单独拖进来，不要和别的文件一起拖。', 6000); return; }
    if (fs.length !== 1) { toast('warn', '一次只能拖一个更新包', '请只拖 Shadowverse-Toolbox-v…-patch-r….zip 这一个文件。', 6000); return; }
    if (!/\.zip$/i.test(fs[0].name || '')) {
      toast('warn', '不支持这个文件', `只能拖入工具更新包（Shadowverse-Toolbox-v…-patch-r….zip）或一代主战者数据包（.svpack），「${fs[0].name}」都不是。`, 7000);
      return;
    }
    installPatchFile(fs[0]);
  });
  const pick = () => $('#patchFile').click();
  $('#btnPatchFile').addEventListener('click', pick);
  $('#btnPatchFilePhone').addEventListener('click', pick);
  // 设置页里单独一个（2026-12-08 用户：「手机版拖不进去，所以得在设置里加一个单独的导入更新包按钮」）
  $('#btnPatchFileSet').addEventListener('click', pick);
  $('#patchFile').addEventListener('change', (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    if (f) installPatchFile(f);
  });
}
function renderWhatsNew(st) {
  const w = st.whatsNew;
  if (!w || S.newsShown || S.updating) return;
  S.newsShown = true;
  $('#newsTitle').textContent = `已更新到 v${w.to}`;
  $('#newsSub').textContent = w.from ? `从 v${w.from} 升级，这次更新了这些内容：` : '这次更新了这些内容：';
  const list = $('#newsList');
  list.innerHTML = '';
  for (const n of w.notes || []) {
    const item = document.createElement('div');
    item.className = 'news-item';
    const h = document.createElement('h3');
    h.textContent = `v${n.version}`;
    if (n.published) {
      const d = document.createElement('small');
      d.textContent = String(n.published).slice(0, 10);
      h.appendChild(d);
    }
    item.appendChild(h);
    const parsed = parseReleaseNotes(n.notes);
    if (parsed) {
      if (parsed.summary) {
        const p = document.createElement('p');
        p.className = 'news-sum';
        p.textContent = parsed.summary;
        item.appendChild(p);
      }
      for (const b of parsed.blocks) item.appendChild(b.items ? newsSection(b) : newsPara(b.text));
    } else {
      // 认不出格式（比如以后换了写法）：照旧整段原文显示，内容一个字不丢
      const pre = document.createElement('pre');
      pre.className = 'upd-notes';
      pre.textContent = n.notes;
      item.appendChild(pre);
    }
    list.appendChild(item);
  }
  list.scrollTop = 0;
  $('#newsOverlay').hidden = false;
  $('#newsOk').focus();
}
/* 更新公告按节显示（2026-12-11）：以前把发版说明原文整段贴出来，第一行还把「v2.5.4：……」又重复一遍版本号，
   跨好几个版本升级时一屏全是字。发版说明（就是发版提交的说明，见 tools/release_notes.py）的写法是：
     第一行「v2.5.4：一句话概括」，空一行；
     然后若干节：一行节名（「修复」「手机版」，旧版本带全角冒号「改名：」），下面是「- 」开头的条目；
     节外也可能有一句单独的话（比如「打开工具后会提示重新替换一次」）。
   拆成 { summary, blocks: [{ name, items: [] } 或 { text }] }；一节都拆不出来就返回 null，调用方退回原文显示。
   条目折行（缩进的续行）接到上一条后面；节名下面没有条目的单独一行当作普通一句话，不会丢 */
const NEWS_SHOW = 3;        // 每节默认显示几条，多的折起来
function parseReleaseNotes(text) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n').map((x) => x.replace(/\s+$/, ''));
  const isItem = (x) => /^\s*[-*•·]\s+/.test(x);
  const itemText = (x) => x.replace(/^\s*[-*•·]\s+/, '').trim();
  let i = 0;
  while (i < lines.length && !lines[i].trim()) i++;
  let summary = '';
  if (i < lines.length && !isItem(lines[i])) {
    const m = lines[i].trim().match(/^v?\d+(?:\.\d+)+\s*[：:]\s*(.*)$/i);
    let j = i + 1;
    while (j < lines.length && !lines[j].trim()) j++;
    // 第一行是「v版本号：概括」，或者是后面空一行、且不是节名（下面不直接跟条目）的一句话，才当概括
    if (m) { summary = m[1].trim(); i++; } else if (j > i + 1 && !(j < lines.length && isItem(lines[j]))) { summary = lines[i].trim(); i++; }
  }
  const blocks = [];
  let sec = null;                 // 当前这一节
  let last = -1;                  // 当前这一节最后一条的下标（续行接到它后面）
  for (; i < lines.length; i++) {
    const raw = lines[i];
    if (!raw.trim()) { last = -1; continue; }
    if (isItem(raw)) {
      if (!sec) { sec = { name: '', items: [] }; blocks.push(sec); }
      sec.items.push(itemText(raw));
      last = sec.items.length - 1;
      continue;
    }
    if (/^\s+/.test(raw) && sec && last >= 0) {      // 缩进的续行
      const add = raw.trim();
      sec.items[last] += (/\w$/.test(sec.items[last]) && /^\w/.test(add) ? ' ' : '') + add;
      continue;
    }
    // 不是条目：下一个非空行是条目 → 节名；否则是一句单独的话
    let j = i + 1;
    while (j < lines.length && !lines[j].trim()) j++;
    if (j < lines.length && isItem(lines[j])) {
      sec = { name: raw.trim().replace(/^#+\s*/, '').replace(/^\*\*(.*)\*\*$/, '$1').replace(/\s*[：:]$/, ''), items: [] };
      blocks.push(sec);
    } else {
      sec = null;
      blocks.push({ text: raw.trim() });
    }
    last = -1;
  }
  if (!blocks.some((b) => b.items && b.items.length)) return null;
  return { summary, blocks };
}
function newsSection(b) {
  const box = document.createElement('div');
  box.className = 'news-sec';
  if (b.name) {
    const h = document.createElement('h4');
    h.textContent = b.name;
    box.appendChild(h);
  }
  const ul = document.createElement('ul');
  b.items.forEach((t, k) => {
    const li = document.createElement('li');
    li.textContent = t;
    if (k >= NEWS_SHOW) li.hidden = true;
    ul.appendChild(li);
  });
  box.appendChild(ul);
  if (b.items.length > NEWS_SHOW) {
    const more = document.createElement('button');
    more.type = 'button';
    more.className = 'news-more';
    const label = () => { more.textContent = box.classList.contains('open') ? '收起' : `展开全部 ${b.items.length} 条`; };
    label();
    more.addEventListener('click', () => {
      const open = !box.classList.contains('open');
      box.classList.toggle('open', open);
      ul.querySelectorAll('li').forEach((li, k) => { li.hidden = !open && k >= NEWS_SHOW; });
      more.setAttribute('aria-expanded', String(open));
      label();
    });
    more.setAttribute('aria-expanded', 'false');
    box.appendChild(more);
  }
  return box;
}
function newsPara(text) {
  const p = document.createElement('p');
  p.className = 'news-note';
  p.textContent = text;
  return p;
}
async function closeWhatsNew() {
  $('#newsOverlay').hidden = true;
  try { onState(await api('/api/whats_new/ack', {})); } catch (e) { /* 只是不再弹出，失败无所谓 */ }
}

function showRestarting(ver) {
  S.updating = { from: S.state.app.version, to: ver, t: Date.now() };
  $('#updTitle').textContent = `已更新到 v${ver}`;
  $('#updText').textContent = '正在重新打开工具，几秒后这个窗口会自动刷新…';
  $('#updNotes').hidden = true;
  $('#updActions').hidden = true;
  $('#updOverlay').hidden = false;
}

async function doCheck() {
  const btn = $('#btnCheck');
  btn.disabled = true;
  try {
    const r = await api('/api/check', {});
    onState(r.state);
    if (r.need) toast('warn', '需要更新', `${r.reason}。点「一键替换」即可更新。`, 6500);
    else toast('ok', '检查完成', r.reason === '没有变化' ? '替换仍然有效，没有新增资源。' : r.reason);
  } catch (e) { fail(e); } finally { btn.disabled = false; }
}

/* ------------------------------------------------------------------ 确认还原 */
function openConfirm() {
  const st = S.state;
  const { card, other } = rpFeatures(st);
  const items = [];
  if (st.plan.length || st.applied.length) items.push(`主战者换皮 ${Math.max(st.plan.length, st.applied.length)} 组`);
  const nc = Math.max(classicPlan(st).length, classicApplied(st).length);
  if (nc) items.push(`一代主战者 ${nc} 位`);
  for (const f of card.concat(other)) items.push(f.title.replace(/（.*?）/g, ''));
  $('#confirmText').textContent = items.length ? '下面这些都会从游戏里撤掉，恢复成原本的样子：' : '替换方案会被清空。';
  $('#confirmList').innerHTML = items.map((t) => `<span>${esc(t)}</span>`).join('');
  const n = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
  const kept = [nc ? '一代主战者' : '', n(st.avatar) ? '乐园小人' : ''].filter(Boolean);
  const pics = n(st.customCards) || n(st.stages);
  $('#confirmNote').textContent = `选好的方案也会清空${kept.length ? `（${kept.join('、')}的选择会留着）` : ''}${pics ? '，自己上传的卡面、战场图片不存配置就找不回来' : ''}。以后还想用，先存一份配置。`;
  $('#confirmOverlay').hidden = false;
  $('#confirmNo').focus();
}
async function saveThenRevert() {
  const d = new Date(), z = (x) => String(x).padStart(2, '0');
  const name = `还原前 ${z(d.getMonth() + 1)}-${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}`;
  try { await profileAct('save', name); } catch (e) { fail(e); return; }       // 没存成就不还原
  toast('ok', '已存成配置', `「${name}」，在「设置 → 配置方案」里能载入回来。`, 8000);
  doRevert();
}
function closeConfirm() { $('#confirmOverlay').hidden = true; }
async function doRevert() {
  closeConfirm();
  await runOrWait('revert', { clearPlan: true });
  if (S.tab && S.tab !== 'skin') setTab(S.tab);
}

/* ------------------------------------------------------------------ 目录 */
function openDir(firstRun = false) {
  S.dirOpen = true;
  const st = S.state;
  $('#dirOverlay').hidden = false;
  $('#dirCancel').hidden = !(st && st.game.ok);
  $('#dirDiag').hidden = $('#dirPatch').hidden = !(st && !st.game.ok && st.game.phone);
  $('#dirError').hidden = !(st && st.game.error && !st.game.ok);
  if (st && st.game.error && !st.game.ok) $('#dirError').textContent = st.game.error;
  $('#dirInput').value = (st && st.game.dir) || '';
  $('#dirTitle').textContent = firstRun ? '先告诉我影之诗装在哪里' : '更换影之诗的安装目录';
  renderDetected();
  if (!S.detected) {
    api('/api/detect').then((d) => { S.detected = d.dirs || []; renderDetected(); }).catch(() => { S.detected = []; renderDetected(); });
  }
}
function closeDir() {
  if (!(S.state && S.state.game.ok)) return;
  S.dirOpen = false;
  $('#dirOverlay').hidden = true;
}
function renderDetected() {
  const box = $('#detected');
  if (!S.detected) { box.innerHTML = '<div class="detected-loading"><div class="spinner"></div>正在自动查找…</div>'; return; }
  if (!S.detected.length) { box.innerHTML = `<div class="detected-none">没有自动找到，请点「${$('#dirBrowse').textContent.trim()}」或在下面粘贴路径。</div>`; return; }
  const cur = (S.state && S.state.game.ok && S.state.game.dir || '').toLowerCase();
  box.innerHTML = S.detected.map((d) => {
    const isCur = d.dir.toLowerCase() === cur;
    return `<button type="button" class="detected-item${isCur ? ' current' : ''}" data-dir="${esc(d.dir)}">
      <svg class="ico"><use href="#i-folder"/></svg>
      <span class="p">${esc(d.dir)}<span class="s" style="display:block">${d.kind === 'cn' ? '国服 · ' : d.kind === 'intl' ? '国际服 · ' : ''}自动检测到</span></span>
      <span class="go">${isCur ? '当前使用' : '使用这个'}</span></button>`;
  }).join('');
}
async function useDir(path) {
  path = (path || '').trim().replace(/^"|"$/g, '');
  if (!path) { showDirError('请输入游戏目录'); return; }
  $('#dirError').hidden = true;
  try {
    const st = await api('/api/dir', { path });
    S.skinsVer = -1;
    S.a = S.b = null;
    renderSlots();
    loadPreview();
    onState(st);
    S.dirOpen = false;
    $('#dirOverlay').hidden = true;
    toast('ok', '已载入游戏目录', path);
  } catch (e) { showDirError(e.message); }
}
function showDirError(msg) { const el = $('#dirError'); el.hidden = false; el.textContent = msg; }
async function browseDir() {
  const btn = $('#dirBrowse');
  btn.disabled = true;
  try {
    const r = await api('/api/browse', {});
    if (r.path) {
      S.skinsVer = -1;
      S.a = S.b = null;
      renderSlots();
      loadPreview();
      onState(r.state);
      S.dirOpen = false;
      $('#dirOverlay').hidden = true;
      toast('ok', '已载入游戏目录', r.path);
    }
  } catch (e) { showDirError(e.message); } finally { btn.disabled = false; }
}

/* ------------------------------------------------------------------ 日志 */
async function loadLogs() {
  try {
    const d = await api(`/api/log?after=${S.logSeq}`);
    S.logSeq = d.seq;
    const open = !$('#logDrawer').hidden;
    for (const l of d.lines) {
      S.logs.push(l);
      if (!open && (l.level === 'warn' || l.level === 'error')) S.unread++;
    }
    if (S.logs.length > 800) S.logs.splice(0, S.logs.length - 800);
    renderLogBadge();
    if (open) renderLogs();
  } catch (e) { /* 下次再拉 */ }
}
function renderLogBadge() {
  const b = $('#logBadge');
  b.hidden = !S.unread;
  b.textContent = S.unread > 99 ? '99+' : S.unread;
}
function renderLogs() {
  const showDebug = $('#showDebug').checked;
  const box = $('#logList');
  const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  box.innerHTML = S.logs.filter((l) => showDebug || l.level !== 'debug')
    .map((l) => `<div class="logline ${l.level}"><span class="t">${l.t}</span><span class="x">${esc(l.text)}</span></div>`).join('') ||
    '<div class="logline"><span class="x" style="color:var(--text3)">暂无日志</span></div>';
  if (stick) box.scrollTop = box.scrollHeight;
}
function toggleLog(force) {
  const d = $('#logDrawer');
  const open = force !== undefined ? force : d.hidden;
  d.hidden = !open;
  if (open) { S.unread = 0; renderLogBadge(); renderLogs(); const box = $('#logList'); box.scrollTop = box.scrollHeight; }
}

async function exportRecentLogs() {
  const btn = $('#btnLogExport');
  if (btn) btn.disabled = true;
  try {
    const res = await fetch('/api/log/export', { cache: 'no-store' });
    if (!res.ok) throw new Error(`导出失败（${res.status}）`);
    const blob = await res.blob();
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
    const fname = `影之诗工具箱日志-${stamp}.txt`;
    if (window.SvApp && (window.SvApp.share || window.SvApp.copy)) {
      const text = await blob.text();
      if (window.SvApp.share) {
        window.SvApp.share(text);
        toast('ok', '已调起分享日志', '可保存或发送到其他应用');
      } else if (window.SvApp.copy(text)) {
        toast('ok', '已复制最近日志', '日志内容已复制到剪贴板');
      }
      return;
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    toast('ok', '已导出最近日志', `文件名：${fname}`);
  } catch (e) {
    fail(e);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ------------------------------------------------------------------ 体检（2026-12-14） */
const CK_ICON = { ok: 'i-check', warn: 'i-warn', bad: 'i-warn', off: 'i-info', info: 'i-info' };
function ckStamp() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}
async function runCheckup() {
  if (S.ckBusy) return;
  S.ckBusy = true;
  $('#ckRerun').disabled = true;
  $('#ckSummary').dataset.level = 'busy';
  $('#ckSummaryText').textContent = '检查中…';
  $('#ckSummarySub').textContent = '只读检查，不改游戏文件；要读一遍写过的游戏文件，可能要几秒';
  try {
    S.ck = await api('/api/checkup');
    renderCheckup();
  } catch (e) {
    $('#ckSummary').dataset.level = 'bad';
    $('#ckSummaryText').textContent = '体检没做完';
    $('#ckSummarySub').textContent = e.message || String(e);
  } finally {
    S.ckBusy = false;
    $('#ckRerun').disabled = false;
  }
}
function renderCheckup() {
  const r = S.ck;
  if (!r) return;
  const d = new Date(r.time * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  $('#ckTime').textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())} 检查`;
  $('#ckSummary').dataset.level = r.level;
  $('#ckSummaryText').textContent = r.summary;
  $('#ckSummarySub').textContent = r.demo ? '演示模式：读游戏的项目不检查'
    : r.running ? `游戏正在运行（${r.running}），资源索引等几项要退出游戏后再检查`
      : r.level === 'ok' ? '游戏和工具的状态都正常' : '红色是要处理的问题，黄色是要注意的地方；看不懂可以导出体检报告发给作者';
  $('#ckDiagOff').hidden = !r.diagOn;
  const st = S.state;
  $('#ckRevert').disabled = !r.canRevert || !!(st && st.task);
  $('#ckBody').innerHTML = (r.sections || []).map((sec) => `<div class="set-card ck-card" data-key="${esc(sec.key)}">
      <h3>${esc(sec.title)}</h3>
      ${(sec.items || []).map((it) => `<div class="ck-row" data-st="${esc(it.status)}">
        <svg class="ico ck-ico"><use href="#${CK_ICON[it.status] || 'i-info'}"/></svg>
        <div class="ck-main">
          <div class="ck-line"><span class="ck-label">${esc(it.label)}</span><span class="ck-val">${esc(it.value || '')}</span></div>
          ${it.hint ? `<small class="ck-hint">${esc(it.hint)}</small>` : ''}
          ${it.list && it.list.length ? `<ul class="ck-list">${it.list.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        </div>
      </div>`).join('')}
    </div>`).join('');
}
/* 导出体检报告：电脑上下载 zip（和「导出最近日志」一样用浏览器下载）；
   手机 App 的外壳只能分享文字：zip 存到手机的「下载」文件夹，再调起分享体检报告文本 */
async function exportCheckup() {
  const btn = $('#ckExport');
  btn.disabled = true;
  try {
    if (window.SvApp && (window.SvApp.share || window.SvApp.copy)) {
      const r = await api('/api/checkup/save', {});
      if (window.SvApp.share) window.SvApp.share(r.text);
      else window.SvApp.copy(r.text);
      toast('ok', r.path ? '已导出体检报告' : '已调起分享体检报告',
        r.path ? `压缩包（含工具日志）存在手机的「下载」文件夹：${r.path.split('/').pop()}，发给作者时一起发` : '压缩包没能存到「下载」文件夹，先把分享出去的文字发给作者', 9000);
      return;
    }
    const res = await fetch('/api/checkup/export', { cache: 'no-store' });
    if (!res.ok) {
      let msg = `导出失败（${res.status}）`;
      try { msg = (await res.json()).error || msg; } catch (e) { /* 非 JSON */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    const fname = `影之诗工具箱体检-${ckStamp()}.zip`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    toast('ok', '已导出体检报告', `文件名：${fname}（体检结果、工具日志、最近几份游戏日志），发给作者即可`, 7000);
  } catch (e) {
    fail(e);
  } finally {
    btn.disabled = false;
  }
}
async function ckDiagOff() {
  try {
    onState(await api('/api/options', { diagBattle: false }));
    toast('ok', '已关掉诊断补丁的开关', isPhone() ? '点底部的「一键替换」后才会从游戏代码里去掉。' : '点「一键替换」后才会从游戏代码里去掉。', 7000);
    runCheckup();
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 事件 */
function bind() {
  $('#classBar').addEventListener('click', (e) => {
    const b = e.target.closest('.cchip');
    if (!b) return;
    const v = b.dataset.cls;
    setClass(v === 'all' ? 'all' : Number(v));
  });
  document.querySelectorAll('.qchip').forEach((b) => {
    b.classList.toggle('on', S.quick.has(b.dataset.q));
    b.addEventListener('click', () => {
      const q = b.dataset.q;
      S.quick.has(q) ? S.quick.delete(q) : S.quick.add(q);
      b.classList.toggle('on', S.quick.has(q));
      savePrefs();
      renderClassBar();
      renderGrid();
    });
  });
  let t;
  $('#search').addEventListener('input', (e) => {
    clearTimeout(t);
    t = setTimeout(() => { S.q = e.target.value; renderClassBar(); renderGrid(); }, 120);
  });
  $('#clearFilters').addEventListener('click', () => {
    S.q = ''; $('#search').value = ''; S.quick.clear();
    document.querySelectorAll('.qchip').forEach((b) => b.classList.remove('on'));
    setClass('all');
  });
  $('#grid').addEventListener('click', (e) => {
    const c = e.target.closest('.skin');
    if (c) pick(c.dataset.id);
  });
  // 点某一侧：改选那一侧（手机上回到列表页重新选）
  const reSlot = (k) => {
    setActive(k);
    if (isPhone()) { setMStep('pick'); scrollToEl($('.browser')); }
  };
  $('#slotA').addEventListener('click', () => reSlot('a'));
  $('#slotB').addEventListener('click', () => reSlot('b'));
  $('#mBack').addEventListener('click', () => { setMStep('pick'); scrollToEl($('.browser')); });
  $('#btnHelp').addEventListener('click', () => { $('#helpOverlay').hidden = false; });
  $('#helpClose').addEventListener('click', () => {
    $('#helpOverlay').hidden = true;
    try { localStorage.setItem('svHelpSeen', '1'); } catch (e) { /* 忽略 */ }
  });
  $('#mMore').addEventListener('click', newPair);
  $('.mbar-text').addEventListener('click', () => {        // 点底部方案栏：去「替换方案」总览页（所有功能的改动、是否生效、全部还原）
    if (S.tab === 'plan') { window.scrollTo({ top: 0, behavior: 'smooth' }); return; }
    setTab('plan'); window.scrollTo(0, 0);
  });
  $('#cats').addEventListener('click', (e) => {
    const all = e.target.closest('.cats-all');
    if (all && S.preview) {
      S.off = all.dataset.all === '1' ? new Set() : new Set(S.preview.categories.map((c) => c.key));
      renderPreview();
      return;
    }
    const chk = e.target.closest('.cat-chk');
    if (chk) {
      const k = chk.dataset.key;
      togglePart(k, S.off.has(k));
      renderPreview();
      return;
    }
    const b = e.target.closest('.cat-lbl');
    if (!b) return;
    S.openCat = S.openCat === b.dataset.key ? null : b.dataset.key;
    document.querySelectorAll('.cat').forEach((x) => x.classList.toggle('on', x.dataset.key === S.openCat));
    renderCatDetail();
  });
  $('#btnAdd').addEventListener('click', addToPlan);
  // 电脑版选择卡（A 版界面）
  $('#pslotA').addEventListener('click', () => setActive('a'));
  $('#pslotB').addEventListener('click', () => setActive('b'));
  $('#pAdd').addEventListener('click', () => ($('#pAdd').dataset.again ? newPair() : addToPlan()));
  $('#ppChips').addEventListener('click', (e) => {
    if (e.target.closest('.pp-sum, .pp-sum-tip')) { S.ppOpen = true; renderPicker(); return; }   // 点摘要也能展开
    const c = e.target.closest('.pp-chip');
    if (!c || !S.preview) return;
    togglePart(c.dataset.key, S.off.has(c.dataset.key));
    renderPreview();
  });
  $('#ppEdit').addEventListener('click', () => {
    S.ppOpen = $('#ppEdit').getAttribute('aria-expanded') !== 'true';   // 按现在看到的展开/收起反过来（默认展开时 ppOpen 还是 null）
    renderPicker();
  });
  $('#ppAll').addEventListener('click', (e) => {
    if (!S.preview) return;
    S.off = e.currentTarget.dataset.all === '1' ? new Set() : new Set(S.preview.categories.map((c) => c.key));
    renderPreview();
  });
  // 电脑版右栏：替换方案
  $('#rpBody').addEventListener('click', (e) => {
    const ds = e.target.closest('[data-del-skin]');
    if (ds) {
      const t = ds.dataset.delSkin;
      const was = S.state.plan;
      const live = S.state.applied.some((x) => x.target === t);
      savePlan(was.filter((x) => x.target !== t)).then(() => undoToast('已从方案中移除', wbName(t) + (live ? '（点「一键替换」后生效）' : ''), () => savePlan(was)));
      return;
    }
    const dc = e.target.closest('[data-del-c]');
    if (dc) {
      const i = Number(dc.dataset.delC);
      let was, gone;
      rpClassicEdit((pairs) => { was = pairs.map((x) => ({ ...x })); gone = pairs.splice(i, 1)[0]; })
        .then(() => undoToast('已从方案中移除', `${wbName(gone.target)} → 一代 ${classicName(gone.source)}`, () => rpClassicEdit((pairs) => pairs.splice(0, pairs.length, ...was))));
      return;
    }
    if (e.target.closest('.mini-switch')) return;
    const go = e.target.closest('[data-go]');
    if (go) { setTab(go.dataset.go); return; }
    const row = e.target.closest('[data-skin]');
    if (row) {
      if (S.tab !== 'skin') setTab('skin');
      S.a = row.dataset.skin; S.b = row.dataset.s;
      setActive('b');
      renderSlots();
      loadPreview();
      return;
    }
    if (e.target.closest('[data-classic]') && S.tab !== 'classic') setTab('classic');
  });
  $('#rpBody').addEventListener('change', (e) => {
    const es = e.target.closest('[data-ev-s]');
    if (es) { setSwapEvo(es.dataset.evS, es.checked); return; }
    const ev = e.target.closest('[data-ev-c]');
    if (ev) {
      const i = Number(ev.dataset.evC), on = ev.checked;
      rpClassicEdit((pairs) => { if (pairs[i]) pairs[i].evo1 = on; });
      return;
    }
    const f = e.target.closest('[data-fr-c]');
    if (!f) return;
    const i = Number(f.dataset.frC), on = f.checked;
    rpClassicEdit((pairs) => { if (pairs[i]) pairs[i].frame = on; });
  });
  $('#rpBody').addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('[data-skin]')) { e.preventDefault(); e.target.click(); }
  });
  $('#taskBg').addEventListener('click', () => { S.taskBg = true; renderTask(S.state && S.state.task); });
  $('#taskCancel').addEventListener('click', async () => {
    const b = $('#taskCancel');
    b.disabled = true;
    try {
      onState(await api('/api/apply/cancel', {}));
    } catch (e) {
      toast('warn', '不能取消', e.message, 7000);
      b.disabled = false;
    }
  });
  $('#taskLog').addEventListener('click', () => { S.taskBg = true; renderTask(S.state && S.state.task); toggleLog(true); });
  $('#bannerHealthX').addEventListener('click', () => {
    const h = S.state && S.state.health;
    banSetOff('health', (h && h.reason) || '');
    if (S.state) renderBanners(S.state);
  });
  $('#btnHelpDesk').addEventListener('click', () => { $('#helpOverlay').hidden = false; });
  $('#sideVer').addEventListener('click', onVersionClick);
  $('#classicHelpBtn').addEventListener('click', () => {
    const el = $('#classicLong');
    el.hidden = !el.hidden;
    $('#classicHelpBtn').classList.toggle('on', !el.hidden);
    introSave('classic', !el.hidden);
  });
  $('#planList').addEventListener('click', (e) => {
    const row = e.target.closest('.plan-row');
    if (!row || e.target.closest('.mini-switch')) return;
    if (e.target.closest('.rm')) {
      const plan = S.state.plan.filter((x) => x.target !== row.dataset.t);
      savePlan(plan, ['已从方案中移除', `${wbName(row.dataset.t)}（点「一键替换」后生效）`]);
      return;
    }
    S.a = row.dataset.t; S.b = row.dataset.s;
    setActive('b');
    renderSlots();
    loadPreview();
  });
  $('#planList').addEventListener('change', (e) => {
    const es = e.target.closest('[data-ev-s]');
    if (es) setSwapEvo(es.dataset.evS, es.checked);
  });
  $('#planList').addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList.contains('plan-row')) { e.preventDefault(); e.target.click(); }
  });
  $('#planSummary').addEventListener('click', () => setTab(S.tab === 'plan' ? (S.prevTab || 'skin') : 'plan'));
  $('#planBack').addEventListener('click', () => setTab(S.prevTab || 'skin'));
  $('#btnApply').addEventListener('click', doApply);
  $('#mbarApply').addEventListener('click', doApply);
  // 一键还原原版：点两次确认（第一次变成「确定还原？」，5 秒内再点才执行）
  $('#btnRestoreForeign').addEventListener('click', async () => {
    const b = $('#btnRestoreForeign');
    if (!b.dataset.armed) {
      b.dataset.armed = '1';
      b.textContent = '确定还原？再点一次';
      setTimeout(() => { delete b.dataset.armed; b.textContent = '一键还原原版'; }, 5000);
      return;
    }
    delete b.dataset.armed;
    b.textContent = '一键还原原版';
    try { onState(await api('/api/restore_foreign', {})); } catch (e) { fail(e); }
  });
  // 导入别的数据目录里的替换记录（2026-12-11）：只往当前数据目录拷记录和备份，不写游戏文件，不用二次确认
  $('#btnImportElsewhere').addEventListener('click', async () => {
    try { onState(await api('/api/import_elsewhere', {})); } catch (e) { fail(e); }
  });
  $('#bannerForeignX').addEventListener('click', () => {
    banSetOff('foreign', $('#foreignText').textContent);
    if (S.state) renderBanners(S.state);
  });
  $('#banChip').addEventListener('click', reopenBanners);
  $('#btnRestartExe').addEventListener('click', async () => {
    $('#btnRestartExe').disabled = true;
    try {
      await api('/api/restart_replaced', {});
      toast('ok', '正在重新打开新版本', '窗口会自动连上新版并刷新');
    } catch (e) { $('#btnRestartExe').disabled = false; fail(e); }
  });
  $('#btnRestoreMeta').addEventListener('click', async () => {
    try { onState(await api('/api/restore_meta', {})); } catch (e) { fail(e); }
  });
  $('#bannerApply').addEventListener('click', doApply);
  $('#btnFull').addEventListener('click', () => runOrWait('apply', { full: true }));
  $('#upgradeNow').addEventListener('click', () => {
    const c = S.state ? planCounts(S.state) : { plan: 1, applied: 0 };
    if (!c.plan && c.applied) { openConfirm(); return; }       // 方案清空了：重做就是全部还原，先确认
    runOrWait('apply', { full: true });
  });
  $('#upgradeLater').addEventListener('click', () => {
    S.upgradeLater = true;
    $('#bannerUpgrade').hidden = true;
    // 同一件事别马上换成「替换需要更新」横幅再弹一次：把当前这条原因也记成已关掉（原因变了照样弹）
    const h = S.state && S.state.health;
    // 只静音「正是这件升级的事」：游戏把替换冲掉（h.game）那条照样要提示（复核修正）
    const up = ((S.state && S.state.upgradeNotice) || {}).items || [];
    if (h && h.need && !h.game && up.some((x) => (x.text || x.reason || x) === h.reason)) banSetOff('health', h.reason || '');
    api('/api/upgrade_notice/ack', {}).then(onState).catch(() => {});
  });
  $('#btnRevert').addEventListener('click', openConfirm);
  $('#interruptedRedo').addEventListener('click', () => {
    const c = S.state ? planCounts(S.state) : { plan: 1, applied: 0 };
    if (!c.plan && c.applied) { openConfirm(); return; }       // 方案清空了：重做就是全部还原，先确认
    runOrWait('apply', { full: true });
  });
  $('#interruptedRevert').addEventListener('click', openConfirm);
  $('#interruptedX').addEventListener('click', () => {
    const it = S.state && S.state.interrupted;
    banSetOff('interrupted', String((it && it.since) || 0));
    if (S.state) renderBanners(S.state);
  });
  $('#newsOk').addEventListener('click', closeWhatsNew);
  $('#updLater').addEventListener('click', closeUpdate);
  $('#updPage').addEventListener('click', () => {
    closeUpdate();
    // 手机版 App：后台打不开网页，交给安卓系统的浏览器（App 只放行本仓库的地址）
    const u = (S.state && S.state.appUpdate) || {};
    if (window.SvApp && window.SvApp.openUrl) {
      if (!window.SvApp.openUrl(u.url || 'https://github.com/UnknowMotherGoose123/Shadowverse-Toolbox/releases')) toast('err', '打不开浏览器');
      return;
    }
    api('/api/open', { what: 'release' }).catch(fail);
  });
  $('#updGo').addEventListener('click', doInstall);
  initPatchDrop();
  initMex();
  $('#confirmSave').addEventListener('click', saveThenRevert);
  $('#confirmNo').addEventListener('click', closeConfirm);
  $('#confirmYes').addEventListener('click', doRevert);
  $('#waitYes').addEventListener('click', () => doWait('wait'));
  $('#waitKill').addEventListener('click', () => waitStep(2));
  $('#waitBack').addEventListener('click', () => waitStep(1));
  $('#waitKillYes').addEventListener('click', () => doWait('close'));
  $('#waitNo').addEventListener('click', closeWait);
  $('#btnWaitCancel').addEventListener('click', cancelWait);
  $('#tabs').addEventListener('click', (e) => {
    const b = e.target.closest('.tab');
    if (!b) return;
    const was = S.tab;
    if (b.dataset.tab === 'tracker') { openTracker(); return; }      // 记牌器不是页面：点一下直接弹出小窗
    setTab(b.dataset.tab);
    if (isPhone()) { setMSheet(false); if (was !== S.tab) window.scrollTo(0, 0); }
  });
  $('#mnav').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    const g = b.dataset.go;
    if (g === 'all') { setMSheet(!$('#app').classList.contains('msheet-open')); return; }
    setMSheet(false); setMMenu(false);
    if (S.tab === g) { window.scrollTo({ top: 0, behavior: 'smooth' }); return; }       // 再点一次当前页：回到顶部
    setTab(g); window.scrollTo(0, 0);
  });
  $('#msheetMask').addEventListener('click', () => setMSheet(false));
  $('#btnMore').addEventListener('click', () => setMMenu(!$('#app').classList.contains('mmenu-open')));
  $('#mmenuMask').addEventListener('click', () => setMMenu(false));
  $('.top-actions').addEventListener('click', (e) => { if (e.target.closest('.btn')) setMMenu(false); });
  // 各功能的提示点变化时，同步到底部导航
  new MutationObserver(() => renderMNav()).observe($('#tabs'), { subtree: true, attributes: true, attributeFilter: ['hidden'] });
  $('#btnSettings').addEventListener('click', () => { setTab('settings'); window.scrollTo(0, 0); });
  $('#serverSeg').addEventListener('click', (e) => { const b = e.target.closest('button[data-kind]'); if (b) switchServer(b.dataset.kind); });
  $('#themeSeg').addEventListener('click', (e) => { const b = e.target.closest('button[data-theme]'); if (b) saveUI({ theme: b.dataset.theme }); });
  $('#accentSwatches').addEventListener('click', (e) => { const b = e.target.closest('.swatch[data-accent]'); if (b) saveUI({ accent: b.dataset.accent }); });
  $('#accentCustom').addEventListener('input', (e) => applyUI(Object.assign({}, S.ui, { accent: e.target.value })));
  $('#accentCustom').addEventListener('change', (e) => saveUI({ accent: e.target.value }));
  $('#bgPick').addEventListener('click', () => $('#bgFile').click());
  $('#bgFile').addEventListener('change', onBgFile);
  $('#bgClear').addEventListener('click', onBgClear);
  $('#bgAlpha').addEventListener('input', (e) => {
    const v = +e.target.value;
    $('#bgAlphaVal').textContent = `${v}%`;
    applyUI(Object.assign({}, S.ui, { bgAlpha: v }));
  });
  $('#bgAlpha').addEventListener('change', (e) => saveUI({ bgAlpha: +e.target.value }));
  document.querySelectorAll('input[data-glass]').forEach((x) => {
    const k = x.dataset.glass;
    const withV = () => Object.assign({}, glassVals(S.ui), { [k]: +x.value });
    x.addEventListener('input', () => {
      x.parentElement.querySelector('span').textContent = `${x.value}%`;
      applyUI(Object.assign({}, S.ui, { glassA: withV() }));
    });
    x.addEventListener('change', () => saveUI({ glassA: withV() }));
  });
  $('#btnPick').addEventListener('click', openPick);
  $('#pickNo').addEventListener('click', closePick);
  $('#pickYes').addEventListener('click', doPick);
  $('#pickAll').addEventListener('click', () => { S.pickSel = new Set((S.pickGroups || []).map((g) => g.key)); renderPick(); });
  $('#pickChanged').addEventListener('click', () => { S.pickSel = new Set((S.pickGroups || []).filter((g) => g.status !== 'done').map((g) => g.key)); renderPick(); });
  $('#pickNone').addEventListener('click', () => { S.pickSel = new Set(); renderPick(); });
  $('#pickList').addEventListener('change', (e) => {
    const k = e.target.dataset && e.target.dataset.key;
    if (!k) return;
    if (e.target.checked) S.pickSel.add(k); else S.pickSel.delete(k);
    renderPick();
  });
  $('#profSave').addEventListener('click', onProfileSave);
  $('#profName').addEventListener('keydown', (e) => { if (e.key === 'Enter') onProfileSave(); });
  $('#profList').addEventListener('click', onProfileClick);
  $('#profImport').addEventListener('click', () => $('#profFile').click());
  $('#profFile').addEventListener('change', onProfileFile);
  document.querySelectorAll('[data-goto]').forEach((b) => b.addEventListener('click', () => setTab(b.dataset.goto)));
  $('#homeClear').addEventListener('click', () => {
    const was = [...S.homeSel];
    const cnt = Array.isArray(was) ? was.length : Object.keys(was).length;
    if (!cnt) return;
    S.homeSel = []; renderHomes(); saveHomes();
    undoToast('已全部清空', `${cnt} 张主页插画`, () => { S.homeSel = was; renderHomes(); saveHomes(); });
  });
  $('#homeSearch').addEventListener('input', renderHomes);
  $('#homeSlotA').addEventListener('click', () => { S.homePick.slot = 'a'; renderHomes(); });
  $('#homeSlotB').addEventListener('click', () => { S.homePick.slot = 'b'; renderHomes(); });
  $('#homeAdd').addEventListener('click', () => {
    const { b } = S.homePick;
    const a = S.homePick.a.filter((x) => x !== b);
    if (!a.length || !b) return;
    S.homeSel = S.homeSel.filter((p) => !a.includes(p.target)).concat(a.map((t) => ({ target: t, source: b })));
    S.homePick = { a: [], b: '', slot: 'a' };
    renderHomes();
    saveHomes();
  });
  $('#homePairs').addEventListener('click', (e) => {
    const b = e.target.closest('[data-del]');
    if (!b) return;
    S.homeSel.splice(Number(b.dataset.del), 1);
    renderHomes();
    saveHomes();
  });
  $('#homeGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.home-tile');
    if (!t || t.disabled) return;
    const pk = S.homePick, id = t.dataset.id;
    if (pk.slot === 'a') {
      // 「我装备的」可以多选：再点一次取消（随机主页时随机列表里的每张都要换）
      pk.a = pk.a.includes(id) ? pk.a.filter((x) => x !== id) : pk.a.concat([id]);
    } else {
      pk.b = id;
    }
    const top = $('#homeGrid').scrollTop;
    renderHomes();
    $('#homeGrid').scrollTop = top;
  });
  $('#sleeveClear').addEventListener('click', () => {
    const was = [...S.sleeveSel];
    const cnt = Array.isArray(was) ? was.length : Object.keys(was).length;
    if (!cnt) return;
    S.sleeveSel = []; renderSleeves(); saveSleeves();
    undoToast('已全部清空', `${cnt} 个卡背`, () => { S.sleeveSel = was; renderSleeves(); saveSleeves(); });
  });
  $('#sleeveSearch').addEventListener('input', renderSleeves);
  $('#sleeveAnimOnly').addEventListener('change', renderSleeves);
  $('#sleeveGen').addEventListener('change', renderSleeves);
  $('#sleeveModImport').addEventListener('click', async () => {
    const btn = $('#sleeveModImport');
    btn.disabled = true;
    try {
      const r = await api('/api/mods/import', { mode: 'file' });
      if (r.state) onState(r.state);
      if (!r.cancelled && r.imported) {
        S.sleeves = (await api('/api/sleeve_list')).sleeves;
        if (r.kind === 'sleeve') {
          S.sleevePick.b = 'mod:' + r.imported;
          if (S.sleevePick.a.length) S.sleevePick.slot = 'b';
          $('#sleeveGen').value = '';
          toast('ok', '卡背 Mod 已导入', '已经选在「换成」，再点「我装备的」卡背、点「加入方案」');
        } else {
          toast('info', '这是主战者 Mod', '已导入，到「第三方 Mod」页里用');
        }
        renderSleeves();
      }
    } catch (e) { fail(e); } finally { btn.disabled = false; }
  });
  $('#sleeve1Import').addEventListener('click', async () => {
    try { onState(await api('/api/sleeve1/import', {})); } catch (e) { fail(e); }
  });
  $('#sleeveSlotA').addEventListener('click', () => { S.sleevePick.slot = 'a'; renderSleeves(); });
  $('#sleeveSlotB').addEventListener('click', () => { S.sleevePick.slot = 'b'; renderSleeves(); });
  $('#sleeveAdd').addEventListener('click', () => {
    const { b } = S.sleevePick;
    const a = S.sleevePick.a.filter((x) => x !== b);
    if (!a.length || !b) return;
    S.sleeveSel = S.sleeveSel.filter((p) => !a.includes(p.target)).concat(a.map((t) => ({ target: t, source: b })));
    S.sleevePick = { a: [], b: '', slot: 'a' };
    renderSleeves();
    saveSleeves();
  });
  $('#sleevePairs').addEventListener('click', (e) => {
    const b = e.target.closest('[data-del]');
    if (!b) return;
    S.sleeveSel.splice(Number(b.dataset.del), 1);
    renderSleeves();
    saveSleeves();
  });
  $('#sleeveGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.home-tile');
    if (!t || t.disabled) return;
    const pk = S.sleevePick, id = t.dataset.id;
    if (pk.slot === 'a' && (id.startsWith('c1_') || id.startsWith('mod:'))) {
      // 一代卡背、卡背 Mod 游戏里装备不了，只能当「换成」
      pk.b = id;
      if (pk.a.length) pk.slot = 'b';
      toast('info', `${id.startsWith('mod:') ? '卡背 Mod' : '一代卡背'}只能选在「换成」`, '「我装备的」要选你在二代里装备的卡背');
    } else if (pk.slot === 'a') pk.a = pk.a.includes(id) ? pk.a.filter((x) => x !== id) : pk.a.concat([id]);
    else pk.b = id;
    const top = $('#sleeveGrid').scrollTop;
    renderSleeves();
    $('#sleeveGrid').scrollTop = top;
  });
  $('#btnDiag').addEventListener('click', openDiag);
  $('#btnUpdatePhone').addEventListener('click', onVersionClick);
  $('#diagClose').addEventListener('click', () => { $('#diagOverlay').hidden = true; });
  $('#diagCopy').addEventListener('click', () => {
    const t = $('#diagText').textContent;
    let ok = false;
    try { ok = !!(window.SvApp && window.SvApp.copy(t)); } catch (e) { /* 忽略 */ }
    if (!ok && navigator.clipboard) { navigator.clipboard.writeText(t).then(() => toast('ok', '已复制', '诊断报告已复制到剪贴板')).catch(() => toast('err', '复制失败', '请长按报告文字手动复制')); return; }
    toast(ok ? 'ok' : 'err', ok ? '已复制' : '复制失败', ok ? '诊断报告已复制到剪贴板' : '请长按报告文字手动复制');
  });
  $('#diagShare').addEventListener('click', () => {
    try { window.SvApp.share($('#diagText').textContent); } catch (e) { toast('err', '分享失败', '请用「复制」'); }
  });
  $('#classicImport').addEventListener('click', async () => {
    try { onState(await api('/api/classic/import', {})); } catch (e) { fail(e); }
  });
  $('#classicPatches').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-rm-patch]');
    if (!b) return;
    const patches = (((S.state || {}).classic || {}).pack || {}).patches || [];
    const pt = patches[Number(b.dataset.rmPatch)];
    if (!pt) return;
    try { onState(await api('/api/classic/remove_patch', { path: pt.path })); } catch (err) { fail(err); }
  });
  $('#classicClear').addEventListener('click', () => {
    const was = [...S.classicSel];
    const cnt = Array.isArray(was) ? was.length : Object.keys(was).length;
    if (!cnt) return;
    S.classicSel = []; renderClassic(); saveClassic();
    undoToast('已全部清空', `${cnt} 位一代主战者`, () => { S.classicSel = was; renderClassic(); saveClassic(); });
  });
  // 「位置调整」分页（2026-12-08）
  $('#classicSeg').addEventListener('click', (e) => {
    const b = e.target.closest('[data-cpage]');
    if (!b) return;
    if (b.dataset.cpage !== 'adj') classicAdjFlush();
    setClassicPage(b.dataset.cpage);
  });
  $('#classicAdjPick').addEventListener('change', (e) => {
    const v = e.target.value;
    e.target.blur();
    if (v === '__more') {
      e.target.value = S.classicAdjId || '';
      const g = $('#classicAdjSearch');
      if (g && g.scrollIntoView) g.scrollIntoView({ block: 'center', behavior: 'smooth' });
      if (g) g.focus({ preventScroll: true });
      return;
    }
    if (v && v !== S.classicAdjId) { classicAdjSelect(v); renderClassicAdjGrid(); }
  });
  $('#classicAdjSearch').addEventListener('input', renderClassicAdjGrid);
  $('#classicAdjUsed').addEventListener('change', renderClassicAdjGrid);
  $('#classicAdjGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.home-tile');
    if (!t) return;
    classicAdjSelect(t.dataset.id);
    renderClassicAdjGrid();
    const panel = document.querySelector('.classic-adj-panel');
    if (panel && panel.scrollIntoView && window.innerWidth <= 720) panel.scrollIntoView({ block: 'start', behavior: 'smooth' });
  });
  $('#classicAdjCards').addEventListener('input', (e) => {
    const el = e.target.closest('input[data-f]');
    const card = el && el.closest('.adj-card');
    if (!card || !S.classicAdjVal) return;
    const kind = card.dataset.kind, f = el.dataset.f;
    let x = parseFloat(el.value);
    if (!isFinite(x)) return;                       // 数字框正在输入（比如只打了个负号）
    x = Math.min(+el.max, Math.max(+el.min, x));
    S.classicAdjVal[kind][f] = Math.round(x * 1000) / 1000;
    classicAdjChanged(kind);
  });
  $('#classicAdjCards').addEventListener('change', (e) => {
    // 数字框填完（回车 / 离开）：超出范围的已经夹到边界，这里把框里的字也改成夹过的值；没填数字的恢复成当前值
    const el = e.target.closest('input[type="number"][data-f]');
    const card = el && el.closest('.adj-card');
    if (!card || !S.classicAdjVal) return;
    el.value = adjFmt(S.classicAdjVal[card.dataset.kind][el.dataset.f]);
  });
  adjBindStage($('#classicAdjCards'));          // 预览图上拖动 / 滚轮 / 双指缩放（2026-12-14）
  $('#classicAdjCards').addEventListener('click', (e) => {
    const b = e.target.closest('[data-adj-reset]');
    const card = b && b.closest('.adj-card');
    if (!card || !S.classicAdjVal) return;
    S.classicAdjVal[card.dataset.kind] = { x: 0, y: 0, s: 1 };
    classicAdjChanged(card.dataset.kind);
  });
  $('#classicSearch').addEventListener('input', renderClassic);
  $('#classicWantFrame').addEventListener('change', (e) => {
    const pk = S.classicPick;
    pk.frame = e.target.checked;
    const fr = S.classicFrame || new Set();
    if (pk.frame && pk.a && !fr.has(pk.a)) {
      toast('info', '一代主战者', `${wbName(pk.a)} 放不了一代边框，请从左边列出的能带边框的皮肤里重选。`);
      pk.a = '';
    }
    if (pk.frame && !pk.a) { pk.slot = 'a'; $('#classicSearch').value = ''; }
    renderClassic();
  });
  $('#classicClass').addEventListener('change', () => { S.classicPick.slot = 'b'; renderClassic(); });
  $('#classicSlotA').addEventListener('click', () => { S.classicPick.slot = 'a'; $('#classicSearch').value = ''; renderClassic(); });
  $('#classicSlotB').addEventListener('click', () => { S.classicPick.slot = 'b'; $('#classicSearch').value = ''; renderClassic(); });
  $('#classicAdd').addEventListener('click', () => {
    const { a, b } = S.classicPick;
    if (!a || !b) return;
    S.classicSel = S.classicSel.filter((p) => p.target !== a).concat([{ target: a, source: b, frame: !!S.classicPick.frame, evo1: false }]);
    S.classicPick = { a: '', b: '', slot: 'a' };
    renderClassic();
    saveClassic();
  });
  $('#classicPairs').addEventListener('click', (e) => {
    const f = e.target.closest('[data-fr]');
    if (f) {
      const p = S.classicSel[Number(f.dataset.fr)];
      if (p) { p.frame = !p.frame; renderClassic(); saveClassic(); }
      return;
    }
    const ev = e.target.closest('[data-ev]');
    if (ev) {
      const p = S.classicSel[Number(ev.dataset.ev)];
      if (p) { p.evo1 = p.evo1 !== true; renderClassic(); saveClassic(); }
      return;
    }
    const b = e.target.closest('[data-del]');
    if (!b) return;
    S.classicSel.splice(Number(b.dataset.del), 1);
    renderClassic();
    saveClassic();
  });
  $('#classicGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.home-tile');
    if (!t || t.disabled) return;
    const pk = S.classicPick;
    if (pk.slot === 'a') { pk.a = t.dataset.id; pk.slot = pk.b ? 'a' : 'b'; $('#classicSearch').value = ''; }
    else {
      pk.b = t.dataset.id;
      // 有专属边框的一代主战者默认带边框；左边已选的皮肤放不了边框就默认不带（可以再勾上，会让你重选皮肤）
      const L = (S.classicById || {})[pk.b];
      const own = !!L && (L.frame === 'own' || L.frame === 'group');
      pk.frame = own && (!pk.a || (S.classicFrame || new Set()).has(pk.a));
    }
    const top = $('#classicGrid').scrollTop;
    renderClassic();
    if (pk.slot === 'b' && !pk.b) $('#classicGrid').scrollTop = 0; else $('#classicGrid').scrollTop = top;
  });
  $('#faceClear').addEventListener('click', () => {
    const was = [...S.faceSel];
    const cnt = Array.isArray(was) ? was.length : Object.keys(was).length;
    if (!cnt) return;
    S.faceSel = []; renderFacePick(); saveFaces();
    undoToast('已全部清空', `${cnt} 张卡面互换`, () => { S.faceSel = was; renderFacePick(); saveFaces(); });
  });
  $('#faceSearch').addEventListener('input', renderFaceGrid);
  $('#faceClass').addEventListener('change', renderFaceGrid);
  $('#faceToken').addEventListener('change', renderFaceGrid);
  $('#ccSearch').addEventListener('input', renderCustomCardGrid);
  $('#ccClass').addEventListener('change', renderCustomCardGrid);
  $('#ccToken').addEventListener('change', renderCustomCardGrid);
  $('#ccOnlySet').addEventListener('change', renderCustomCardGrid);
  $('#ccGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.face-tile');
    if (!t) return;
    S.ccCid = Number(t.dataset.id);
    renderCustomCardGrid();
    renderCustomCardPairs();
    renderCustomCardEditor();
  });
  $('#ccPairs').addEventListener('click', async (e) => {
    const del = e.target.closest('[data-cc-del]');
    if (del) {
      e.stopPropagation();
      try {
        onState(await api('/api/custom_cards', { action: 'remove', cid: Number(del.dataset.ccDel) }));
        renderCustomCardGrid();
      } catch (err) { fail(err); }
      return;
    }
    const p = e.target.closest('[data-cc-pick]');
    if (p) {
      S.ccCid = Number(p.dataset.ccPick);
      renderCustomCardGrid();
      renderCustomCardPairs();
      renderCustomCardEditor();
    }
  });
  bindStages();
  bindTitle();
  $('#btnUsePlayed').addEventListener('click', async () => {
    const p = S.state && S.state.playedDir;
    if (!p) return;
    try {
      onState(await api('/api/dir', { path: p }));
      toast('ok', '已换成游戏实际在用的目录', '点「一键替换」把方案写进这一份游戏。');
    } catch (err) { fail(err); }
  });
  $('#ccPickNorm').addEventListener('click', () => $('#ccFileNorm').click());
  $('#ccPickEvo').addEventListener('click', () => $('#ccFileEvo').click());
  $('#ccFileNorm').addEventListener('change', async (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    await uploadCustomCardImage(f, 'normal');
  });
  $('#ccFileEvo').addEventListener('change', async (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    await uploadCustomCardImage(f, 'evo');
  });
  $('#ccFit').addEventListener('change', async () => {
    if (!S.ccCid || !((S.state && S.state.customCards || {})[String(S.ccCid)])) { renderCustomCardEditor(); return; }
    try {
      onState(await api('/api/custom_cards', { action: 'update', cid: S.ccCid, fit: $('#ccFit').value }));
      renderCustomCardEditor();
    } catch (err) { fail(err); }
  });
  $('#ccEvoSame').addEventListener('change', async () => {
    if (!S.ccCid || !((S.state && S.state.customCards || {})[String(S.ccCid)])) { renderCustomCardEditor(); return; }
    try {
      onState(await api('/api/custom_cards', { action: 'update', cid: S.ccCid, evoSame: $('#ccEvoSame').checked }));
      renderCustomCardEditor();
    } catch (err) { fail(err); }
  });
  $('#ccClearEvo').addEventListener('click', async () => {
    if (!S.ccCid) return;
    try {
      onState(await api('/api/custom_cards', { action: 'update', cid: S.ccCid, clearSlot: 'evo' }));
      renderCustomCardEditor();
    } catch (err) { fail(err); }
  });
  $('#ccRemoveCard').addEventListener('click', async () => {
    if (!S.ccCid) return;
    try {
      onState(await api('/api/custom_cards', { action: 'remove', cid: S.ccCid }));
      renderCustomCardGrid();
      renderCustomCardEditor();
    } catch (err) { fail(err); }
  });
  $('#ccClearAll').addEventListener('click', async () => {
    const nCc = Object.keys((S.state && S.state.customCards) || {}).length;
    if (!nCc || !confirm(`清空 ${nCc} 张自定义卡面？\n自己上传的图片没存进配置的话，之后找不回来。`)) return;
    try {
      onState(await api('/api/custom_cards', { action: 'clear' }));
      renderCustomCardGrid();
      renderCustomCardEditor();
    } catch (err) { fail(err); }
  });
  if (IN_APP && $('#modImportDir')) $('#modImportDir').hidden = true;
  $('#modImportDir').addEventListener('click', () => importThirdMod({ mode: 'folder' }));
  $('#modImportFile').addEventListener('click', () => {
    if (window.SvApp) $('#modFileUp').click();
    else importThirdMod({ mode: 'file' });
  });
  $('#modFileUp').addEventListener('change', async (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    if (!f) return;
    importThirdMod({ file: f });
  });
  $('#modSlotA').addEventListener('click', () => { S.modPick.slot = 'a'; renderModsPane(); });
  $('#modSlotB').addEventListener('click', () => { S.modPick.slot = 'b'; renderModsPane(); });
  $('#modTargetSearch').addEventListener('input', renderModsPane);
  $('#modLib').addEventListener('click', async (e) => {
    const ren = e.target.closest('[data-mod-ren]');
    if (ren) {
      e.stopPropagation();
      const id = ren.dataset.modRen;
      const cur = ((S.state && S.state.mods) || []).find((x) => x.id === id);
      const nn = prompt('给这个第三方 Mod 起个新名字：', cur ? cur.name : '');
      if (nn && nn.trim()) {
        try { onState(await api('/api/mods/act', { action: 'rename', modId: id, name: nn.trim() })); } catch (err) { fail(err); }
      }
      return;
    }
    const rm = e.target.closest('[data-mod-rm]');
    if (rm) {
      e.stopPropagation();
      const id = rm.dataset.modRm;
      if (!confirm('删除这个已导入的第三方 Mod？')) return;
      try {
        if (S.modPick && S.modPick.b === id) S.modPick.b = '';
        onState(await api('/api/mods/act', { action: 'delete', modId: id }));
      } catch (err) { fail(err); }
      return;
    }
    const card = e.target.closest('.mod-card');
    if (card) {
      const m = ((S.state && S.state.mods) || []).find((x) => x.id === card.dataset.modId);
      if (m && m.kind === 'sleeve') { toast('info', '这是卡背 Mod', '到「卡背」页，把它选在「换成」'); return; }
      S.modPick.b = card.dataset.modId; renderModsPane();
    }
  });
  $('#modTargetGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.face-tile');
    if (!t) return;
    S.modPick.a = t.dataset.id;
    renderModsPane();
  });
  $('#modAdd').addEventListener('click', async () => {
    const pk = S.modPick || {};
    if (!pk.a || !pk.b) return;
    const plan = ((S.state && S.state.modPlan) || []).filter((p) => p.target !== pk.a).concat([{ target: pk.a, modId: pk.b, parts: null }]);
    try {
      onState(await api('/api/mods/plan', { items: plan }));
      toast('ok', '已加入方案', '点「一键替换」即可写入游戏。');
    } catch (err) { fail(err); }
  });
  $('#modPairs').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-md-del]');
    if (!b) return;
    const plan = ((S.state && S.state.modPlan) || []).slice();
    plan.splice(Number(b.dataset.mdDel), 1);
    try { onState(await api('/api/mods/plan', { items: plan })); } catch (err) { fail(err); }
  });
  $('#modClearPlan').addEventListener('click', async () => {
    try { onState(await api('/api/mods/plan', { items: [] })); } catch (err) { fail(err); }
  });
  $('#faceBoth').addEventListener('change', renderFacePick);
  $('#faceSlotA').addEventListener('click', () => { S.facePick.slot = 'a'; renderFacePick(); });
  $('#faceSlotB').addEventListener('click', () => { S.facePick.slot = 'b'; renderFacePick(); });
  $('#faceAdd').addEventListener('click', () => {
    const { a, b } = S.facePick;
    if (!a || !b || a === b) return;
    const voice = $('#faceVoice').checked, foil = $('#faceFoil').checked, name = $('#faceNameChk').checked;
    const add = [{ target: a, source: b, voice, foil: foil && faceHasFoil(b), name }];
    if ($('#faceBoth').checked) add.push({ target: b, source: a, voice, foil: foil && faceHasFoil(a), name });
    const ts = new Set(add.map((p) => p.target));
    S.faceSel = S.faceSel.filter((p) => !ts.has(p.target)).concat(add);
    S.facePick = { a: 0, b: 0, slot: 'a' };
    renderFacePick();
    saveFaces();
  });
  $('#facePairs').addEventListener('click', (e) => {
    const v = e.target.closest('[data-vo]'), d = e.target.closest('[data-del]'), f = e.target.closest('[data-foil]');
    const nm = e.target.closest('[data-nm]');
    if (f) S.faceSel[Number(f.dataset.foil)].foil = !S.faceSel[Number(f.dataset.foil)].foil;
    else if (nm) S.faceSel[Number(nm.dataset.nm)].name = !S.faceSel[Number(nm.dataset.nm)].name;
    else if (v) S.faceSel[Number(v.dataset.vo)].voice = !S.faceSel[Number(v.dataset.vo)].voice;
    else if (d) S.faceSel.splice(Number(d.dataset.del), 1);
    else return;
    renderFacePick();
    saveFaces();
  });
  $('#faceGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.face-tile');
    if (!t || t.disabled) return;
    const pk = S.facePick;
    pk[pk.slot] = Number(t.dataset.id);
    if (pk.slot === 'a') pk.slot = 'b';
    renderFacePick();
  });
  $('#styleClear').addEventListener('click', () => {
    const was = { ...S.styleSel };
    const cnt = Array.isArray(was) ? was.length : Object.keys(was).length;
    if (!cnt) return;
    const keep = new Set(S.styleKeep); S.styleSel = {}; renderStyles(); saveStyles();
    undoToast('已全部清空', `${cnt} 张卡恢复原版风格`, () => { S.styleSel = was; S.styleKeep = keep; renderStyles(); saveStyles(); });
  });
  $('#styleSearch').addEventListener('input', renderStyles);
  // 2026-12-11：职业、卡包、带语音、有暗金框、已选/未选筛选，批量，紧凑模式
  ['#stylePack', '#styleSelFilter', '#styleHasVoice', '#styleHasGold'].forEach((sel) => $(sel).addEventListener('change', renderStyles));
  $('#styleClassBar').addEventListener('click', (e) => {
    const b = e.target.closest('.cchip');
    if (!b) return;
    const v = b.dataset.cls;
    S.styleCls = v === 'all' ? 'all' : Number(v);
    renderStyles();
  });
  $('#styleCompact').addEventListener('change', (e) => {
    try { localStorage.setItem(STYLE_COMPACT_STORE, e.target.checked ? '1' : '0'); } catch (ex) { /* 忽略 */ }
    S.styleOpen = null;
    renderStyles();
  });
  $('#styleBatchFirst').addEventListener('click', () => styleBatch('first'));
  $('#styleBatchOrig').addEventListener('click', () => styleBatch('orig'));
  $('#styleVoiceAll').addEventListener('change', () => { const t = $('#styleList').scrollTop; renderStyles(); $('#styleList').scrollTop = t; saveStyles(); });
  $('#nameSearch').addEventListener('input', renderNames);
  $('#nameList').addEventListener('change', (e) => {
    const inp = e.target.closest('input.name-input');
    if (!inp) return;
    const id = inp.dataset.id, v = inp.value.trim();
    if (v) S.names[id] = v; else delete S.names[id];
    queueSaveNames();
    renderNameDot({ names: S.names, namesApplied: (S.state && S.state.namesApplied) || {} });
  });
  $('#nameList').addEventListener('input', (e) => {
    const inp = e.target.closest('input.name-input');
    if (inp) inp.classList.toggle('changed', inp.value.trim() !== inp.placeholder);
  });
  $('#nameClear').addEventListener('click', () => {
    const was = { ...S.names };
    const cnt = Object.keys(was).length;
    if (!cnt) return;
    S.names = {}; renderNames(); saveNames();
    undoToast('已全部清空', `${cnt} 张卡恢复原名`, () => { S.names = was; renderNames(); saveNames(); });
  });
  $('#styleList').addEventListener('click', (e) => {
    // 紧凑模式：点小卡片就地展开成完整一行（同一时间只展开一张），「收起」收回
    const mini = e.target.closest('.style-mini');
    const fold = e.target.closest('.fold-btn');
    if (mini || fold) {
      const id = mini ? mini.dataset.open : null;
      const top = $('#styleList').scrollTop;
      S.styleOpen = id;
      renderStyles();
      $('#styleList').scrollTop = top;
      const el = id && $(`#styleList .style-card[data-card-id="${id}"]`);
      if (el) el.scrollIntoView({ block: 'nearest' });
      return;
    }
    const xb = e.target.closest('.setfx-btn');
    if (xb) {
      if (xb.disabled) return;
      const id = Number(xb.dataset.setfx);
      if (S.setfxSel.has(id)) S.setfxSel.delete(id); else S.setfxSel.add(id);
      const top = $('#styleList').scrollTop;
      renderStyles();
      $('#styleList').scrollTop = top;
      saveSetfx();
      return;
    }
    const g = e.target.closest('.gold-btn');
    if (g) {
      if (g.disabled) return;
      const id = g.dataset.gold;
      if (S.goldSel.has(id)) S.goldSel.delete(id); else S.goldSel.add(id);
      const top = $('#styleList').scrollTop;
      renderStyles();
      $('#styleList').scrollTop = top;
      saveStyles();
      return;
    }
    const v = e.target.closest('.voice-btn');
    if (v) {
      const id = v.dataset.voice;
      if (S.styleKeep.has(id)) S.styleKeep.delete(id); else S.styleKeep.add(id);
      const keep = S.styleKeep.has(id);
      v.classList.toggle('off', keep);
      v.textContent = `语音：${keep ? '原版' : '风格版'}`;
      saveStyles();
      return;
    }
    const b = e.target.closest('.style-opt');
    if (!b || b.disabled) return;
    const card = b.dataset.card, sid = Number(b.dataset.sid);
    if (sid) S.styleSel[card] = sid; else delete S.styleSel[card];
    const top = $('#styleList').scrollTop;
    renderStyles();                                  // 语音按钮跟着选中的风格出现/消失
    $('#styleList').scrollTop = top;
    saveStyles();
  });
  $('#cardClear').addEventListener('click', () => {
    const was = [new Set(S.cardSel), new Set(S.cardQuiet), new Set(S.setfxSel || [])];
    if (!was[0].size && !was[2].size) return;
    S.cardSel = new Set(); renderCards(); saveCards();
    if (was[2].size) { S.setfxSel = new Set(); renderCards(); saveSetfx(); }
    undoToast('已全部取消', `异画 ${was[0].size} 张、入场特效 ${was[2].size} 张`, () => {
      [S.cardSel, S.cardQuiet] = was; renderCards(); saveCards();
      if (was[2].size) { S.setfxSel = was[2]; renderCards(); saveSetfx(); }
    });
  });
  $('#foilEnable').addEventListener('change', (e) => {
    if (e.target.checked) {
      const sc = S.foilLast && S.foilLast.length ? S.foilLast : ['battle'];
      saveFoilScenes(sc);
    } else {
      const cur = $$('#foilScenesWrap input[name="foilScene"]:checked').map((cb) => cb.value);
      if (cur.length) S.foilLast = cur;
      saveFoilScenes([]);
    }
  });
  $('#foilScenesWrap').addEventListener('change', () => {
    const cur = $$('#foilScenesWrap input[name="foilScene"]:checked').map((cb) => cb.value);
    if (cur.length) S.foilLast = cur;
    saveFoilScenes(cur);
  });
  $('#cardSearch').addEventListener('input', renderCards);
  $('#cardList').addEventListener('click', (e) => {
    // 兑换券入场特效的开关按钮（2026-12-17/18）：合并在异画网格卡片下面
    const fb = e.target.closest('.fx-btn');
    if (fb) {
      e.preventDefault();
      const box = fb.closest('.art-tile').querySelector('input[data-fx]');
      if (box) {
        if (!box.disabled) { box.checked = !box.checked; box.dispatchEvent(new Event('change', { bubbles: true })); }
        return;
      }
      const fid = Number(fb.dataset.fxbtn);
      if (!fid || fb.disabled) return;
      if (S.setfxSel.has(fid)) S.setfxSel.delete(fid); else S.setfxSel.add(fid);
      const on = S.setfxSel.has(fid);
      fb.classList.toggle('off', !on);
      fb.textContent = `入场特效：${on ? '开' : '关'}`;
      updateCardCount();
      saveSetfx();
      return;
    }
    const pk = e.target.closest('.art-peek');
    if (pk) { e.preventDefault(); e.stopPropagation(); openArtPeek(Number(pk.dataset.peek)); return; }
    const b = e.target.closest('.quiet-btn');
    if (!b) return;
    e.preventDefault();
    const id = Number(b.dataset.quiet);
    if (S.cardQuiet.has(id)) S.cardQuiet.delete(id); else S.cardQuiet.add(id);
    const q = S.cardQuiet.has(id);
    b.classList.toggle('off', q);
    b.textContent = `入场立绘：${q ? '关' : '开'}`;
    saveCards();
  });
  $('#artPeekClose').addEventListener('click', () => { $('#artPeekOverlay').hidden = true; });
  $('#artPeekOverlay').addEventListener('click', (e) => { if (e.target.id === 'artPeekOverlay') e.target.hidden = true; });
  $('#cardList').addEventListener('change', (e) => {
    const fxId = Number(e.target.dataset.fx);
    if (fxId) {
      if (e.target.checked) S.setfxSel.add(fxId); else S.setfxSel.delete(fxId);
      e.target.closest('.art-tile').classList.toggle('on', e.target.checked);
      const fb = e.target.closest('.art-tile').querySelector('.fx-btn');
      if (fb) { fb.classList.toggle('off', !e.target.checked); fb.textContent = `入场特效：${e.target.checked ? '开' : '关'}`; }
      updateCardCount();
      saveSetfx();
      return;
    }
    const id = Number(e.target.dataset.id);
    if (!id) return;
    if (e.target.checked) S.cardSel.add(id); else S.cardSel.delete(id);
    e.target.closest('.art-tile').classList.toggle('on', e.target.checked);
    updateCardCount();
    saveCards();
  });
  $('#btnCheck').addEventListener('click', doCheck);
  $('#btnLaunch').addEventListener('click', doLaunch);
  $('#verChip').addEventListener('click', onVersionClick);
  $('#fps120').addEventListener('change', onFpsToggle);
  $('#btnIntlKey').addEventListener('click', openIntl);
  $('#intlNo').addEventListener('click', closeIntl);
  $('#xpackBtn').addEventListener('click', downloadXPack);
  $('#xpackBanBtn').addEventListener('click', xpackBannerGo);
  $('#bannerXpackX').addEventListener('click', () => {
    banSetOff('xpack', $('#bannerXpack').dataset.text || '');
    if (S.state) renderXPackBanner(S.state);
  });
  $('#intlYes').addEventListener('click', doIntlKey);
  $('#autoRescan').addEventListener('change', async (e) => {
    const on = e.target.checked;
    try {
      onState(await api('/api/options', { autoRescan: on }));
      toast('ok', on ? '已开启：启动时自动重新扫描' : '已关闭自动重新扫描', on ? '以后每次打开工具，发现游戏更新覆盖了替换或有新资源时会自动重新替换。' : '');
    } catch (err) { e.target.checked = !on; fail(err); }
  });
  $('#btnLog').addEventListener('click', () => toggleLog());
  $('#logClose').addEventListener('click', () => toggleLog(false));
  $('#showDebug').addEventListener('change', renderLogs);
  $('#btnLogExport').addEventListener('click', exportRecentLogs);
  $('#btnCheckup').addEventListener('click', () => { setTab('checkup'); window.scrollTo(0, 0); });
  $('#checkupBanBtn').addEventListener('click', () => { setTab('checkup'); window.scrollTo(0, 0); });
  $('#bannerCheckupX').addEventListener('click', ckMarkSeen);
  $('#ckBack').addEventListener('click', () => setTab(S.prevTab || 'settings'));
  $('#ckRerun').addEventListener('click', runCheckup);
  $('#ckExport').addEventListener('click', exportCheckup);
  $('#ckDiagOff').addEventListener('click', ckDiagOff);
  $('#ckRevert').addEventListener('click', openConfirm);
  $('#dirChip').addEventListener('click', () => openDir(false));
  $('#dirCancel').addEventListener('click', closeDir);
  $('#dirUse').addEventListener('click', () => useDir($('#dirInput').value));
  $('#dirInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') useDir(e.target.value); });
  $('#dirBrowse').addEventListener('click', browseDir);
  $('#dirDiag').addEventListener('click', openDiag);
  $('#dirPatch').addEventListener('click', () => $('#patchFile').click());
  $('#detected').addEventListener('click', (e) => {
    const b = e.target.closest('.detected-item');
    if (b) useDir(b.dataset.dir);
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (!$('#newsOverlay').hidden) closeWhatsNew();
      else if (!$('#updOverlay').hidden) closeUpdate();
      else if (!$('#confirmOverlay').hidden) closeConfirm();
      else if (!$('#waitOverlay').hidden) closeWait();
      else if (!$('#pickOverlay').hidden) closePick();
      else if (!$('#mexOverlay').hidden) closeMex();
      else if (!$('#artPeekOverlay').hidden) $('#artPeekClose').click();
      else if (!$('#diagOverlay').hidden) $('#diagClose').click();
      else if (!$('#helpOverlay').hidden) $('#helpOverlay').hidden = true;
      else if (!$('#dirOverlay').hidden) closeDir();
      else if (!$('#logDrawer').hidden) toggleLog(false);
      return;
    }
    const typing = /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
    if ((e.ctrlKey && e.key.toLowerCase() === 'f') || (!typing && e.key === '/')) {
      // 找当前这一页的搜索框；以前在卡牌各页按也会跑到换皮页那个看不见的搜索框里
      const box = S.tab === 'skin' ? $('#search') : $$('.pane:not([hidden]) input').find((x) => /Search$/.test(x.id) && x.offsetParent);
      if (!box) return;
      e.preventDefault();
      box.focus();
      box.select();
      return;
    }
    if (S.tab === 'skin' && !typing && !e.ctrlKey && !e.altKey && /^[0-8]$/.test(e.key) && $('#dirOverlay').hidden && $('#confirmOverlay').hidden) {
      const chips = [...document.querySelectorAll('.cchip')];
      const c = chips[Number(e.key)];
      if (c) c.click();
    }
  });
  // sendBeacon 带不了 X-SVWB 头，改用 keepalive 的 fetch（页面关掉后照样发出去）
  window.addEventListener('pagehide', () => {
    try { fetch('/api/bye', { method: 'POST', keepalive: true, headers: { 'X-SVWB': '1' } }).catch(() => {}); } catch (e) { /* 忽略 */ }
  });
}

/* ------------------------------------------------------------------ 启动 */
loadPrefs();
mountPanes();
initIntros();
initLookFold();
phoneLayout();
bind();
$('#app').dataset.mstep = 'pick';
try {
  if (isPhone() && !localStorage.getItem('svHelpSeen')) $('#helpOverlay').hidden = false;   // 手机上第一次打开：先看说明
} catch (e) { /* 忽略 */ }
setActive('a');
renderSkeleton();
poll();

/* ================= 乐园小人（3D 小人部件模型替换） ================= */
const AVATAR = { slots: [], costumes: [], list: [], thumbs: {}, pickSrc: '', pickDst: '', pickCol: '0', tops: [], emotes: [], dedicated: [], intl: false };
const avatarCostume = (id) => AVATAR.costumes.find((c) => c.id === String(id));
const avatarName = (id) => { const c = avatarCostume(id); return c ? c.name : String(id); };
// 卡片和列表里只显示角色名：「变身套装（阿尔贝尔）」→「阿尔贝尔」；未上架的显示模型名
const avatarShort = (id) => {
  const c = avatarCostume(id);
  if (!c) return String(id);
  if (c.hidden) return c.model;
  return c.name.replace(/^变身套装[（【]?/, '').replace(/[）】]$/, '') || c.name;
};
function avatarRender() {
  const box = $('#avatarList');
  if (!box) return;
  const lab = (slot) => ({ costume: '变身套装', morph: '无变身套装替换', emote: '专属动作' })[slot]
    || ((AVATAR.slots.find((x) => x.slot === slot) || {}).label || slot);
  const nm = (slot, v, isDst) => {
    if (slot === 'costume') return esc(avatarShort(v));
    if (slot === 'morph' && !isDst) return `穿「${esc(morphTopName(v))}」时`;
    if (slot === 'morph') { const [c, col] = String(v).split(':'); return `${esc(avatarShort(c))}（第 ${esc(col || '1')} 种配色）`; }
    if (slot === 'emote' && !isDst) return esc(emoteName(v));
    if (slot === 'emote') return esc(dedicatedName(v));
    return esc(v);
  };
  const colOf = (src) => (AVATAR.list.find(([s, x]) => s === 'costcolor' && x === src) || [])[2];
  const rows = AVATAR.list.map((x, i) => [x, i]).filter(([x]) => x[0] !== 'costcolor');
  box.innerHTML = rows.length ? rows.map(([[slot, src, dst], i]) => {
    const col = slot === 'costume' ? colOf(src) : '';
    const pic = col ? `<span class="avatar-pair-pic">${costumeColorImg(dst, col)}</span>` : '';
    return `<div class="home-pair"><span>${lab(slot)}：<b>${nm(slot, src)}</b></span><svg class="ico home-arrow"><use href="#i-arrow"/></svg><span>${pic}<b>${nm(slot, dst, true)}</b>${col ? `（第 ${esc(col)} 种配色）` : ''}</span><button type="button" class="btn btn-ghost btn-sm" data-i="${i}">删除</button></div>`;
  }).join('')
    : '<p class="dialog-sub">还没有替换。选好两套后点「加入方案」。</p>';
  box.querySelectorAll('button[data-i]').forEach((b) => b.addEventListener('click', async () => {
    const [slot, src] = AVATAR.list[+b.dataset.i] || [];
    AVATAR.list.splice(+b.dataset.i, 1);
    if (slot === 'costume') AVATAR.list = AVATAR.list.filter(([s, x]) => !(s === 'costcolor' && x === src));
    avatarRender();
    try { onState(await api('/api/avatar', { list: AVATAR.list })); } catch (e) { fail(e); }
  }));
  morphRender();
}
// 无变身套装替换：子页面里的「已设置的」列表 + 乐园小人页入口按钮上的摘要（都带缩略图）
const morphIcon = (id) => `/api/avatar_icon?kind=tops&id=${encodeURIComponent(id)}`;
const MORPH_NOIMG = `onerror="this.outerHTML='<div class=&quot;avatar-noimg&quot;>无图</div>'"`;
function morphTopImg(id) {
  const t = AVATAR.tops.find((x) => x.id === String(id));
  return t && t.icon ? `<img src="${morphIcon(id)}" alt="" loading="lazy" ${MORPH_NOIMG}>` : '<div class="avatar-noimg">无图</div>';
}
// 套装某种配色的图：游戏衣柜里的配色图标（icon_<套装>_00N），没有就用套装缩略图
function costumeColorImg(cid, col) {
  const c = avatarCostume(cid);
  const fb = c && c.thumb ? `<img src="${c.thumb}" alt="" loading="lazy">` : '<div class="avatar-noimg">无预览</div>';
  if (!c || !col || !(c.colorIcons || []).includes(+col)) return fb;
  return `<img src="/api/avatar_icon?kind=costume&id=${encodeURIComponent(`${c.id}_${+col}`)}" alt="" loading="lazy">`;
}
function morphCosImg(v) {
  const [c, col] = String(v).split(':');
  return costumeColorImg(c, col || 1);
}
// 配色选择格子：follow=true 时第一格是「跟着我穿的配色」（data-col=0）
function colorTiles(cid, cur, follow) {
  const c = avatarCostume(cid);
  if (!c) return '';
  const cols = c.colorList && c.colorList.length ? c.colorList : [1];
  const tile = (col, img, label, tip) => `<div class="avatar-thumb color-thumb${String(col) === String(cur) ? ' on' : ''}" data-col="${col}" title="${esc(tip)}">${img}<span>${esc(label)}</span></div>`;
  return (follow ? tile(0, '<div class="avatar-noimg color-follow">跟着穿的</div>', '跟着我穿的', '穿哪种配色就显示成对应编号的配色（对方没有这种时自动用默认配色）') : '')
    + cols.map((col) => tile(col, costumeColorImg(c.id, col), `配色 ${col}${+col === +c.defColor ? ' · 默认' : ''}`, `第 ${col} 种配色`)).join('');
}
function morphRender() {
  const items = AVATAR.list.map((x, i) => [x, i]).filter(([x]) => x[0] === 'morph');
  const box = $('#morphList');
  if (box) {
    box.innerHTML = items.length ? items.map(([[, top, v], i]) => {
      const [c, col] = String(v).split(':');
      return `<div class="morph-item"><div class="morph-item-pic">${morphTopImg(top)}</div>`
        + `<div class="morph-item-t"><small>穿着</small><b>${esc(morphTopName(top))}</b></div>`
        + '<svg class="ico home-arrow"><use href="#i-arrow"/></svg>'
        + `<div class="morph-item-pic">${morphCosImg(v)}</div>`
        + `<div class="morph-item-t"><small>显示成</small><b>${esc(avatarShort(c))}</b><small>第 ${esc(col || '1')} 种配色</small></div>`
        + `<button type="button" class="btn btn-ghost btn-sm" data-i="${i}">删除</button></div>`;
    }).join('') : '<p class="dialog-sub">还没有设置。先点一件上衣，再点要变成的套装，然后点「加入方案」。</p>';
    box.querySelectorAll('button[data-i]').forEach((b) => b.addEventListener('click', async () => {
      AVATAR.list.splice(+b.dataset.i, 1);
      avatarRender();
      try { onState(await api('/api/avatar', { list: AVATAR.list })); } catch (e) { fail(e); }
    }));
  }
  const sub = $('#morphEntrySub'), th = $('#morphEntryThumbs');
  if (sub) sub.textContent = items.length ? `已设置 ${items.length} 件上衣，点这里查看和修改`
    : '没有变身套装也能显示成套装样式：穿着指定上衣时变身';
  if (th) th.innerHTML = items.slice(0, 4).map(([[, top, v]]) => `<span class="morph-entry-pair">${morphTopImg(top)}${morphCosImg(v)}</span>`).join('')
    + (items.length > 4 ? `<span class="morph-entry-more">+${items.length - 4}</span>` : '');
}
const morphTopName = (id) => { const t = AVATAR.tops.find((x) => x.id === String(id)); return t ? t.name : String(id); };
const emoteName = (id) => { const e = AVATAR.emotes.find((x) => x.id === String(id)); return e ? e.name : `动作 ${id}`; };
const dedicatedName = (id) => {
  const e = AVATAR.dedicated.find((x) => x.id === String(id));
  if (!e) return `专属动作 ${id}`;
  const who = e.costume ? e.costume.replace(/^变身套装[（【]?/, '').replace(/[）】]$/, '') : '';
  return who && !e.name.includes(who) ? `${e.name}（${who}）` : e.name;
};
function avatarThumb(c, on) {
  const img = c.thumb ? `<img src="${c.thumb}" alt="" loading="lazy">` : '<div class="avatar-noimg">无预览</div>';
  const short = avatarShort(c.id);
  return `<div class="avatar-thumb${on ? ' on' : ''}${c.hidden ? ' hidden-costume' : ''}" data-id="${c.id}" title="${esc(c.name)}（${esc(c.model)}，${c.colors} 种配色）">${img}<span>${esc(short)}</span>${c.hidden ? '<i>未上架</i>' : ''}</div>`;
}
async function avatarInit() {
  const sel = $('#avatarSlot'), src = $('#avatarSrc'), dst = $('#avatarDst');
  if (!sel || !src || !dst) return;
  try {
    const d = await api('/api/avatar');
    AVATAR.slots = d.slots || [];
    AVATAR.costumes = d.costumes || [];
    AVATAR.thumbs = d.thumbs || {};
    AVATAR.list = (d.list || []).map((x) => [x[0], x[1], x[2]]);
    AVATAR.tops = d.tops || [];
    AVATAR.emotes = d.emotes || [];
    AVATAR.dedicated = d.dedicated || [];
    AVATAR.intl = !!d.intl;
  } catch (e) { fail(e); return; }
  const paintGrids = () => {
    const cs = AVATAR.costumes;
    if (!cs.length) {
      $('#avatarSrcGrid').innerHTML = '<p class="dialog-sub">读不到变身套装（游戏目录没找到或主数据读取失败）。</p>';
      $('#avatarDstGrid').innerHTML = '';
      return;
    }
    if (!avatarCostume(AVATAR.pickSrc)) AVATAR.pickSrc = cs[0].id;
    if (!avatarCostume(AVATAR.pickDst)) AVATAR.pickDst = (cs[1] || cs[0]).id;
    // 未上架的套装（游戏数据里有、还没开放）默认收起：没有预览图、名字只是内部编号，新人看不懂（2026-12-14）。
    // 已经选中或在方案里的照常显示
    const used = new Set(AVATAR.list.flatMap((x) => [String(x[1]), String(x[2])]).concat([AVATAR.pickSrc, AVATAR.pickDst].map(String)));
    const nHidden = cs.filter((c) => c.hidden).length;
    const vis = cs.filter((c) => !c.hidden || AVATAR.showHidden || used.has(String(c.id)));
    const more = nHidden ? `<button type="button" class="avatar-thumb avatar-more" data-more="1" title="游戏数据里有、但还没开放获取的套装；没有预览图，名字是游戏内部编号">${AVATAR.showHidden ? '收起未上架的套装' : `显示 ${nHidden} 个未上架的套装`}</button>` : '';
    $('#avatarSrcGrid').innerHTML = vis.map((c) => avatarThumb(c, c.id === AVATAR.pickSrc)).join('') + more;
    $('#avatarDstGrid').innerHTML = vis.map((c) => avatarThumb(c, c.id === AVATAR.pickDst)).join('') + more;
    document.querySelectorAll('#avatarSrcGrid .avatar-more, #avatarDstGrid .avatar-more').forEach((el) => el.addEventListener('click', () => {
      AVATAR.showHidden = !AVATAR.showHidden; paintGrids();
    }));
    $('#avatarSrcGrid').querySelectorAll('.avatar-thumb:not(.avatar-more)').forEach((el) => el.addEventListener('click', () => {
      AVATAR.pickSrc = el.dataset.id; paintGrids();
    }));
    $('#avatarDstGrid').querySelectorAll('.avatar-thumb:not(.avatar-more)').forEach((el) => el.addEventListener('click', () => {
      if (AVATAR.pickDst !== el.dataset.id) AVATAR.pickCol = '0';
      AVATAR.pickDst = el.dataset.id; paintGrids();
    }));
    const cA = avatarCostume(AVATAR.pickSrc), cB = avatarCostume(AVATAR.pickDst);
    // 目标套装有多种配色：可以选固定显示成哪一种（改游戏代码，国际服不支持）
    const multi = cB && (cB.colorList || []).length > 1 && !AVATAR.intl;
    $('#avatarColorRow').hidden = !multi;
    if (!multi) AVATAR.pickCol = '0';
    else {
      $('#avatarColorGrid').innerHTML = colorTiles(cB.id, AVATAR.pickCol, true);
      $('#avatarColorGrid').querySelectorAll('[data-col]').forEach((el) => el.addEventListener('click', () => {
        AVATAR.pickCol = el.dataset.col; paintGrids();
      }));
    }
    const fixed = AVATAR.pickCol !== '0';
    const fewer = !fixed && cA && cB && cB.colors < cA.colors
      ? (AVATAR.intl
        ? `<br><span class="warn-text">注意：原来的有 ${cA.colors} 种配色，要显示成的只有 ${cB.colors} 种。游戏里穿第 ${cB.colors + 1} 种及以后的配色时找不到贴图，小人会全白，请在乐园衣柜里换成前 ${cB.colors} 种配色。</span>`
        : `<br><span class="dialog-sub">原来的有 ${cA.colors} 种配色，要显示成的只有 ${cB.colors} 种：穿第 ${cB.colors + 1} 种及以后的配色时自动改用默认配色。</span>`) : '';
    $('#avatarPickText').innerHTML = `<b>${esc(avatarShort(AVATAR.pickSrc))}</b> 显示成 <b>${esc(avatarShort(AVATAR.pickDst))}</b>`
      + (fixed ? `（固定第 ${esc(AVATAR.pickCol)} 种配色）` : '') + fewer;
  };
  paintGrids();
  // 其它部位（按模型名换，和以前一样）
  sel.innerHTML = AVATAR.slots.map((s) => `<option value="${s.slot}">${s.label}（${s.models.length}）</option>`).join('');
  const cur = () => (AVATAR.slots.find((x) => x.slot === sel.value) || {});
  const fill = () => {
    const s = cur();
    const opt = (m) => `<option value="${esc(m)}">${esc(m)}</option>`;
    src.innerHTML = (s.models || []).map(opt).join('');
    dst.innerHTML = (s.models || []).map(opt).join('');
    if (dst.options.length > 1) dst.selectedIndex = 1;
  };
  fill();
  sel.addEventListener('change', fill);
  const add = async (slot, a, b) => {
    if (!slot || !a || !b) return;
    if (a === b) { toast('warn', '乐园小人', '原来的和要显示成的不能一样。'); return; }
    // 同一部位同一个原来的只保留最新的一条
    AVATAR.list = AVATAR.list.filter(([s, x]) => !(s === slot && x === a));
    AVATAR.list.push([slot, a, b]);
    avatarRender();
    try { onState(await api('/api/avatar', { list: AVATAR.list })); toast('ok', '乐园小人', '已加入，点「一键替换」或乐园小人页的「只替换乐园小人」生效。'); } catch (e) { fail(e); }
  };
  $('#avatarAdd').addEventListener('click', () => {
    const a = AVATAR.pickSrc, b = AVATAR.pickDst;
    if (!a || !b || a === b) { add('costume', a, b); return; }
    // 同一套原来的只留一条指定配色；选「跟着我穿的」就不记
    AVATAR.list = AVATAR.list.filter(([s, x]) => !(s === 'costcolor' && x === a));
    if (AVATAR.pickCol !== '0') AVATAR.list.push(['costcolor', a, AVATAR.pickCol]);
    add('costume', a, b);
  });
  // 没有套装也变身：穿指定上衣时显示成套装（改游戏代码）；专属动作：普通动作播成专属动作（改动作表）
  const MP = { top: '', cos: '', col: '1', emo: '', ded: '' };
  const topGrid = $('#morphTopGrid');
  if (topGrid) {
    const icon = (kind, id) => `/api/avatar_icon?kind=${kind}&id=${encodeURIComponent(id)}`;
    const noimg = MORPH_NOIMG;
    const dupName = {};
    AVATAR.tops.forEach((t) => { dupName[t.name] = (dupName[t.name] || 0) + 1; });
    const topLabel = (t) => t.name + (dupName[t.name] > 1 ? ` · ${t.id.slice(-3)}` : '');
    const pick = (grid, key, render) => grid.querySelectorAll('[data-id]').forEach((el) => el.addEventListener('click', () => {
      MP[key] = el.dataset.id; render();
    }));
    const paintTops = () => {
      const q = ($('#morphTopSearch').value || '').trim().toLowerCase();
      const list = AVATAR.tops.filter((t) => !q || t.name.toLowerCase().includes(q) || t.model.toLowerCase().includes(q) || t.id.includes(q));
      topGrid.innerHTML = list.length ? list.map((t) => `<div class="avatar-thumb${t.id === MP.top ? ' on' : ''}" data-id="${esc(t.id)}" title="${esc(t.name)}（${esc(t.model)}）">`
        + (t.icon ? `<img src="${icon('tops', t.id)}" alt="" loading="lazy" ${noimg}>` : '<div class="avatar-noimg">无图</div>')
        + `<span>${esc(topLabel(t))}</span>${t.hidden ? '<i>未上架</i>' : ''}</div>`).join('')
        : `<p class="dialog-sub">${AVATAR.tops.length ? '没有搜到这件上衣。' : '读不到上衣（游戏目录没找到或主数据读取失败）。'}</p>`;
      pick(topGrid, 'top', () => { paintTops(); paintText(); });
    };
    const paintCos = () => {
      const g = $('#morphCosGrid');
      g.innerHTML = AVATAR.costumes.map((c) => avatarThumb(c, c.id === MP.cos)).join('');
      g.querySelectorAll('.avatar-thumb').forEach((el) => el.addEventListener('click', () => {
        MP.cos = el.dataset.id;
        const c = avatarCostume(MP.cos);
        MP.col = String(c && c.defColor ? c.defColor : 1);
        paintCol();
        // 选了套装，专属动作也默认选这套的
        if (c && c.dedicated && AVATAR.dedicated.some((x) => x.id === String(c.dedicated))) { MP.ded = String(c.dedicated); paintDed(); }
        paintCos(); paintText();
      }));
    };
    const paintCol = () => {
      const c = avatarCostume(MP.cos);
      $('#morphColorRow').hidden = !c;
      if (!c) return;
      $('#morphColorGrid').innerHTML = colorTiles(c.id, MP.col, false);
      $('#morphColorGrid').querySelectorAll('[data-col]').forEach((el) => el.addEventListener('click', () => {
        MP.col = el.dataset.col; paintCol(); paintText();
      }));
    };
    const paintText = () => {
      const t = AVATAR.tops.find((x) => x.id === MP.top);
      $('#morphPickText').innerHTML = t && MP.cos ? `穿「<b>${esc(topLabel(t))}</b>」时显示成 <b>${esc(avatarShort(MP.cos))}</b>（配色 ${esc(MP.col)}）`
        : '先点一件上衣，再点要变成的套装';
      $('#morphAdd').disabled = !(t && MP.cos);
      const e = AVATAR.emotes.find((x) => x.id === MP.emo);
      $('#emotePickText').innerHTML = e && MP.ded ? `「<b>${esc(e.name)}</b>」播成 <b>${esc(dedicatedName(MP.ded))}</b>`
        : '先点一个普通动作，再点要播的专属动作';
      $('#emoteAdd').disabled = !(e && MP.ded);
    };
    const paintEmo = () => {
      const g = $('#emoteSrcGrid');
      g.innerHTML = AVATAR.emotes.length ? AVATAR.emotes.map((e) => `<button type="button" class="emote-chip${e.id === MP.emo ? ' on' : ''}" data-id="${esc(e.id)}" title="${esc(e.name)}">`
        + (e.icon ? `<img src="${icon('emote', e.id)}" alt="" loading="lazy" onerror="this.remove()">` : '')
        + `<span>${esc(e.name)}</span></button>`).join('') : '<p class="dialog-sub">读不到动作。</p>';
      pick(g, 'emo', () => { paintEmo(); paintText(); });
    };
    const paintDed = () => {
      const g = $('#emoteDstGrid');
      g.innerHTML = AVATAR.dedicated.map((e) => {
        const c = avatarCostume(e.costumeId);
        const img = c && c.thumb ? `<img src="${c.thumb}" alt="" loading="lazy">` : '<div class="avatar-noimg">无预览</div>';
        return `<div class="avatar-thumb${e.id === MP.ded ? ' on' : ''}" data-id="${esc(e.id)}" title="${esc(dedicatedName(e.id))}">${img}<span>${esc(e.name)}</span></div>`;
      }).join('') || '<p class="dialog-sub">读不到专属动作。</p>';
      pick(g, 'ded', () => { paintDed(); paintText(); });
    };
    $('#morphTopSearch').addEventListener('input', paintTops);
    paintTops(); paintCos(); paintEmo(); paintDed(); paintText();
    $('#morphAdd').addEventListener('click', () => {
      if (!MP.top || !MP.cos) return;
      add('morph', MP.top, `${MP.cos}:${MP.col || 1}`);
    });
    $('#emoteAdd').addEventListener('click', () => {
      if (!MP.emo || !MP.ded) return;
      add('emote', MP.emo, MP.ded);
    });
  }
  $('#avatarPartAdd').addEventListener('click', () => add(sel.value, src.value, dst.value));
  $('#morphOpen').addEventListener('click', () => setTab('morph'));
  $('#morphBack').addEventListener('click', () => setTab('avatar'));
  // 只重新替换乐园小人这一组，其它替换保持游戏里现在的样子
  $('#avatarApplyOnly').addEventListener('click', async () => {
    try {
      const d = await api('/api/groups');
      if (!(d.groups || []).some((g) => g.key === 'avatar')) { toast('info', '乐园小人', '还没有乐园小人的替换，也没有要取消的。'); return; }
      await runOrWait('apply', { groups: ['avatar'] });
    } catch (e) { fail(e); }
  });
  $('#avatarClear').addEventListener('click', async () => {
    const was = AVATAR.list;
    if (!was.length) return;
    const put = async (list) => { AVATAR.list = list; avatarRender(); try { onState(await api('/api/avatar', { list })); } catch (e) { fail(e); } };
    await put([]);
    undoToast('已全部清空', `${was.length} 处乐园小人`, () => put(was));
  });
  avatarRender();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', avatarInit); else avatarInit();
