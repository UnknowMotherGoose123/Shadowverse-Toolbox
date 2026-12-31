'use strict';
/* app-flow.js：120 帧、国际服口令、游戏开着时替换、导出成 Mod、只替换选中的。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 帧率（60 / 90 / 120） */
function renderFps(st) {
  const f = st.fps, box = $('#fpsSwitch'), inp = $('#fps120'), seg = $('#fpsSeg');
  $('#fpsRow').hidden = !f;
  if (!f) { box.hidden = true; if (seg) seg.hidden = true; return; }
  const intl = !!f.intl, phone = !!f.phone, useSeg = !intl && !!seg;
  box.hidden = useSeg;
  if (seg) seg.hidden = !useSeg;
  const title = $('#fpsTitle');
  if (title) title.textContent = intl ? '120 帧' : '高帧率（90 / 120 帧）';
  const b90 = seg && seg.querySelector('[data-fps="90"]');
  if (b90) b90.textContent = phone ? '90 帧 · 省电' : '90 帧';
  if (phone) {
    $('#fpsNote').textContent = intl
      ? '手机版国际服暂不支持高帧率：国际服的帧率代码直接编译在游戏安装包内（libil2cpp.so），免 Root 下 Shizuku 无法修改安装包签名与原生代码。'
      : '推荐手机优先选「90 帧 · 省电」，发热比 120 帧低很多且更稳不掉帧。开启 90/120 帧时会自动附带无损降发热：整屏封顶 894、3D 场景相机分辨率 70%（卡面与文字保持满清晰度）、Spine 贴图 1024、关闭高帧物理同步。'
        + '游戏提示有版本更新时，请先切回「原版 60」，更新完成后再开启。';
  } else {
    $('#fpsNote').textContent = intl
      ? '开启后：游戏设置里选「60」那一档实际跑 120 帧（国际服的档位文字改不了，界面仍显示 60 / 30）。游戏提示有版本更新时，请先关闭本开关，更新完成后再开启。'
      : '开启后游戏设置里的「帧率」选项变成 90 / 60 或 120 / 60（原版是 60 / 30）。游戏提示有版本更新时，请先切回「原版 60」，更新完成后再开启。';
  }
  if (S.fpsBusy) return;
  const cur = f.state === '120' ? 120 : (f.state === '90' ? 90 : 60);
  const running = !!st.game.running;
  const locked = running || !!st.task || f.state === 'unknown';
  if (useSeg) {
    seg.querySelectorAll('button[data-fps]').forEach((b) => {
      const v = Number(b.dataset.fps);
      b.classList.toggle('on', f.state !== 'unknown' && v === cur);
      b.disabled = locked || (v === 60 && !f.canOff && cur === 60);
    });
  } else {
    const on = cur === 120;
    inp.checked = on;
    inp.disabled = running || !!st.task || !(on ? f.canOff : f.canOn);
    box.classList.toggle('is-disabled', inp.disabled);
  }
  const tip = [];
  if (f.state === 'unknown') tip.push(intl && phone
    ? (f.error || '手机版国际服暂不支持高帧率')
    : intl
      ? `这一版国际服的 GameAssembly.dll 认不出来，暂时开不了 120 帧（${f.error || '游戏可能更新了'}）`
      : `这一版游戏代码认不出来，暂时开不了高帧率（${f.error || '游戏可能更新了'}）`);
  else if (cur > 60) tip.push(intl
    ? '已开启 120 帧：游戏设置里选「60」那一档实际跑 120 帧（国际服的档位文字改不了，界面仍显示 60 / 30）'
    : `已开启 ${cur} 帧：在游戏设置里把「帧率」选成 ${cur} 即可`,
    '游戏提示有版本更新时，请先切回原版 60，更新完成后再开启。');
  else tip.push(intl
    ? '开启后：游戏设置里选「60」那一档实际跑 120 帧（国际服的档位文字改不了，界面仍显示 60 / 30）'
    : '开启后游戏设置里的「帧率」选项变成 90 / 60 或 120 / 60（原版是 60 / 30）');
  if (phone && f.state !== 'unknown') tip.push('手机版已内置无损降发热：整屏封顶 894、3D 相机 70%（卡面文字不变）、Spine 贴图 1024、关闭高帧物理同步');
  if (f.want && cur === 60 && f.state !== 'unknown') tip.push('游戏更新把高帧率补丁覆盖了，重新选择档位即可开启');
  if (running) tip.push('游戏正在运行，退出游戏后才能切换');
  if (f.hz && f.hz < cur) tip.push(`注意：显示器现在是 ${f.hz}Hz，要更高刷新率才看得出区别`);
  if (f.version) tip.push(`游戏代码版本 ${f.version}`);
  (useSeg ? seg : box).title = tip.join('\n');
}

async function applyFpsTarget(target) {
  S.fpsBusy = true;
  const seg = $('#fpsSeg'), inp = $('#fps120');
  if (seg) seg.querySelectorAll('button').forEach((b) => { b.disabled = true; });
  if (inp) inp.disabled = true;
  let st = null;
  try {
    st = await api('/api/fps', { fps: target, on: target > 60 });
  } catch (err) {
    fail(err);
  }
  S.fpsBusy = false;
  if (st) {
    onState(st);
    const hz = st.fps && st.fps.hz;
    if (target > 60) toast('ok', `已开启 ${target} 帧`, `重新打开游戏，在游戏设置里把「帧率」选成 ${target}。`
      + (hz && hz < target ? `你的显示器现在是 ${hz}Hz，要 ${target}Hz 以上才看得出区别。` : '')
      + ' 注意：游戏提示有版本更新时，请先切回原版 60，更新完成后再开启。', 12000);
    else toast('ok', '已恢复原版 60 帧', '重新打开游戏生效，帧率选项回到 60 / 30。', 5000);
  } else if (S.state) renderFps(S.state);
}

async function onFpsToggle(e) {
  await applyFpsTarget(e.target.checked ? 120 : 60);
}

async function onFpsSegClick(e) {
  const b = e.target.closest('button[data-fps]');
  if (!b || b.disabled || b.classList.contains('on') || S.fpsBusy) return;
  await applyFpsTarget(Number(b.dataset.fps));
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
const PICK_ST = { done: '已生效', failed: '没换成', new: '待应用', changed: '有改动', remove: '待取消' };
const PICK_KIND = { stage: '战场背景', stageswap: '场景互换', skin: '换皮', classic: '一代主战者', home: '主页插画', cards: '卡面', sleeve: '卡背', customcard: '自定义 / 一代卡面', mod: '第三方 Mod', avatar: '乐园小人' };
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
          ${g.why ? `<div class="pick-was" title="${esc(g.why)}">原因：${esc(g.why)}</div>` : ''}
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
