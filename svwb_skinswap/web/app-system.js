'use strict';
/* app-system.js：工具更新和更新包、确认还原、目录、日志、体检。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
/* ------------------------------------------------------------------ 工具新版本 */
/* 同版本号重新发布的写成「修正版」，不然会显示成从 v2.7.4 更新到 v2.7.4 */
const newVer = (u) => `v${u.latest}${u.rebuilt ? ' 修正版' : ''}`;
function renderVersion(st) {
  const u = st.appUpdate || {};
  const cur = `v${st.app.version}`;
  const chip = $('#verChip');
  let text = cur, cls = '', title = '点一下：检查 GitHub 上有没有新版本';
  if (u.checking) { text = `${cur} · 检查中…`; cls = 'checking'; }
  else if (u.error) { text = `${cur} · 检查失败`; cls = 'err'; title = `检查新版本失败：${u.error}\n点一下重试`; }
  else if (u.newer) {
    text = `新版本 ${newVer(u)}`; cls = 'new';
    title = `当前 ${cur}，${u.sourceName || 'GitHub'} 上已有 ${newVer(u)}。点一下更新${u.notes ? '\n\n' + u.notes.slice(0, 300) : ''}`;
  } else if (u.latest) { text = `${cur} · 已是最新`; cls = 'ok'; title = `${u.sourceName || 'GitHub'} 上是 v${u.latest}。点一下重新检查`; }
  chip.className = 'ver-chip' + (cls ? ' ' + cls : '');
  $('#verText').textContent = text;
  chip.title = title;
  const up = $('#btnUpdatePhoneText');
  if (up) up.textContent = u.newer ? `更新到 ${newVer(u)}` : u.checking ? '检查更新中…' : `检查更新（v${st.app.version}）`;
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
    // 每个新版本弹一次窗口，写明要不要重新下载安装包；安装文件还没传上去的先不弹。弹过的只在角上提示
    const verKey = u.rebuilt ? `${u.latest}-${u.build}` : u.latest;
    let popped = null;
    try { popped = localStorage.getItem('svAutoUpd'); } catch (e) { /* 忽略 */ }
    S.updPop = u.newer && u.installerNeed && (manual || popped !== verKey) ? verKey : '';
    if (S.updPop) { /* 见 popUpdate */ }
    else if (u.newer) toast('warn', `发现新版本 ${newVer(u)}`, u.canInstall ? `${where}即可自动更新${u.mode === 'patch' ? '（只需下载几 MB 的更新包）' : ''}。` : `${where}打开下载页。`, 8000);
    else if (manual && u.error) toast('err', '检查新版本失败', u.error, 6500);
    else if (manual && !u.newer) toast('ok', '已是最新版本', `当前 ${cur}，${u.sourceName || 'GitHub'} 上是 v${u.latest}。`);
  }
  popUpdate(u);
}
/* 发现新版本时弹出更新窗口。正在执行任务、开着别的窗口时先不打断，状态每秒刷新，空下来再弹 */
function popUpdate(u) {
  if (!S.updPop || !u.newer || S.updating || (S.state && (S.state.task || S.state.guide || S.state.whatsNew)) || $$('.overlay').some((x) => !x.hidden)) return;
  try { localStorage.setItem('svAutoUpd', S.updPop); } catch (e) { /* 忽略 */ }
  S.updPop = '';
  openUpdate(u);
}

async function onVersionClick() {
  const u = (S.state && S.state.appUpdate) || {};
  // 2026-12-11：手机上点更新没反应。检查还没结束时以前直接忽略这次点击，连 GitHub 慢的人就像按钮坏了
  if (u.checking) { S.verManual = true; toast('info', '正在检查新版本…', '连 GitHub 比较慢时要等十几秒，查完会提示结果。'); return; }
  if (S.state && S.state.task && S.state.task.kind === 'update') { S.taskBg = false; renderTask(S.state.task); return; }
  try {
    if (u.newer) { openUpdate(); return; }
    S.verManual = true;
    onState(await api('/api/app_update', {}));
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ 工具自动更新 */
/* 要不要重新下载安装包：[标题, 说明]，结论由后台给（server_system.installer_need） */
function installerNote(u, mb) {
  const pack = u.phone ? '安装包（APK）' : '安装包（exe）';
  const how = u.phone ? '下载 APK 后直接覆盖安装，不要先卸载' : '下载 exe 后关掉工具，替换现在这个文件';
  if (u.installerNeed === 'no') return ['不用重新下载安装包', `在工具里更新即可${mb}。`];
  if (u.installerNeed === 'advise') {
    return [`建议重新下载${pack}`, `只装更新包也能用，但这项改动只在新安装包里：${u.installerWhy}。点「打开更新页面」，${how}，替换方案和设置都会保留。`];
  }
  if (u.installerNeed === 'must' && u.canInstall) return [`这次要换新的${pack}`, '点「立即更新」，工具会自动下载并换好，不用自己去下载。'];
  if (u.installerNeed === 'must') return [`需要重新下载${pack}`, `这次不能只装更新包。点「打开更新页面」，${how}，替换方案和设置都会保留。`];
  return null;
}
function openUpdate(u = (S.state && S.state.appUpdate) || {}) {
  S.updPop = '';
  $('#updTitle').textContent = `发现新版本 ${newVer(u)}`;
  const patch = u.mode === 'patch';
  const sz = patch ? (u.patch && u.patch.size) : u.size;
  const mb = sz ? `（约 ${(sz / 1048576).toFixed(patch ? 1 : 0)} MB）` : '';
  const reopen = u.phone ? '自动重启 App' : '自动重新打开工具';
  const note = installerNote(u, mb);
  $('#updKind').hidden = !note;
  $('#updKind').dataset.need = u.installerNeed || '';
  if (note) { $('#updKindTitle').textContent = note[0]; $('#updKindText').textContent = note[1]; }
  $('#updGo').textContent = u.installerNeed === 'advise' ? '只装更新包' : '立即更新';
  $('#updText').textContent = !u.canInstall
    ? `当前 v${u.current}。${u.installWhy || '没法自动更新'}，请打开更新页面手动下载。`
    : patch
      ? `当前 v${u.current}。只需从 ${u.sourceName || 'GitHub'} 下载更新包${mb}，校验通过后${reopen}，替换方案和设置都会保留。`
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
   2026-12-08 更新包可以直接从文件夹拖进工具窗口，拖进来就加载。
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
  // 设置页里单独一个（2026-12-08 手机版拖不进来，所以在设置里单独放一个导入按钮）
  $('#btnPatchFileSet').addEventListener('click', pick);
  $('#patchFile').addEventListener('change', (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    if (f) installPatchFile(f);
  });
}
function renderWhatsNew(st) {
  const w = st.whatsNew;
  if (!w || S.newsShown || S.updating || st.guide) return;       // 首次使用向导走完再弹公告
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
  const pics = n(ccPart(st.customCards, false)) || n(st.stages);
  $('#confirmNote').textContent = `选好的方案也会清空${kept.length ? `（${kept.join('、')}的选择会留着）` : ''}${pics ? '，自己上传的卡面、战场图片不存配置就找不回来' : ''}。以后还想用，先存一份配置。`;
  $('#confirmOverlay').hidden = false;
  $('#confirmNo').focus();
}
async function saveThenRevert() {
  const btn = $('#confirmSave');
  if (btn.disabled) return;
  btn.disabled = true;
  try { await saveThenRevert1(); } finally { btn.disabled = false; }
}
async function saveThenRevert1() {
  const d = new Date(), z = (x) => String(x).padStart(2, '0');
  const name = `还原前 ${z(d.getMonth() + 1)}-${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}`;
  try { await profileAct('save', name); } catch (e) { fail(e); return; }       // 没存成就不还原
  toast('ok', '已存成配置', `「${name}」，在「设置 → 配置方案」里能载入回来。`, 8000);
  await doRevert();
}
function closeConfirm() { $('#confirmOverlay').hidden = true; }
async function doRevert() {
  closeConfirm();
  await runOrWait('revert', { clearPlan: true });
}

/* ------------------------------------------------------------------ 目录 */
function openDir(firstRun = false) {
  S.dirOpen = true;
  const st = S.state;
  $('#dirOverlay').hidden = false;
  $('#dirCancel').hidden = !(st && st.game.ok);
  $('#dirDiag').hidden = !(st && st.game.phone);
  $('#dirPatch').hidden = !(st && !st.game.ok && st.game.phone);
  $('#dirError').hidden = !(st && st.game.error && !st.game.ok);
  if (st && st.game.error && !st.game.ok) $('#dirError').textContent = st.game.error;
  $('#dirInput').value = (st && st.game.dir) || '';
  const phone = st && st.game.phone;
  $('#dirSteps').hidden = !firstRun;
  $('#dirTitle').textContent = firstRun ? '选择影之诗游戏目录' : '更换影之诗的安装目录';
  if (phone) {
    $('#dirOverlay .dialog-sub').textContent = '先在游戏里下载资源，再授权 Shizuku。工具会检查共享存储中的游戏目录。';
    $('#dirInput').placeholder = '粘贴含 meta 和 dat 的目录路径';
  }
  refreshDetected();
}
let dirScan = 0;
async function refreshDetected() {
  const scan = ++dirScan;
  S.detected = null;
  $('#dirCompat').hidden = true;
  renderDetected();
  try {
    const d = await api('/api/detect');
    if (scan !== dirScan || !S.dirOpen) return;
    S.detected = d.dirs || [];
    if (d.compatibility && d.compatibility.found && d.compatibility.mode !== 'unknown') $('#dirError').hidden = true;
    renderDetected(d.compatibility);
  } catch (e) {
    if (scan !== dirScan || !S.dirOpen) return;
    S.detected = [];
    renderDetected();
    showDirError(e.message || '目录检查失败，请重新扫描。');
  }
}
function closeDir() {
  if (!(S.state && S.state.game.ok)) return;
  S.dirOpen = false;
  $('#dirOverlay').hidden = true;
  renderGuide(S.state);
}
function renderDetected(status) {
  const compat = $('#dirCompat');
  compat.hidden = !status;
  if (status) {
    const mode = { shell: '调试权限', root: 'Root 权限', unknown: '权限未确认' }[status.mode];
    const heading = document.createElement('strong');
    heading.textContent = `Shizuku · ${mode} · 找到 ${status.found} 个资源目录`;
    compat.replaceChildren(heading, document.createTextNode(status.hint));
  }
  const box = $('#detected');
  if (!S.detected) { box.innerHTML = '<div class="detected-loading"><div class="spinner"></div>正在自动查找…</div>'; return; }
  if (!S.detected.length) {
    box.innerHTML = '<div class="detected-none"></div>';
    box.firstChild.textContent = status && status.mode === 'unknown'
      ? '请先恢复文件服务，再重新扫描。无需重装游戏。'
      : S.state && S.state.game.phone
      ? '未发现可用资源。下载完成后点「重新扫描」，仍找不到请点「诊断」。'
      : '没有自动找到。点「浏览」选择游戏安装目录，或粘贴路径。';
    return;
  }
  const cur = (S.state && S.state.game.ok && S.state.game.dir || '').toLowerCase();
  box.innerHTML = S.detected.map((d) => {
    const isCur = d.dir.toLowerCase() === cur;
    return `<button type="button" class="detected-item${isCur ? ' current' : ''}" data-dir="${esc(d.dir)}">
      <svg class="ico"><use href="#i-folder"/></svg>
      <span class="p">${esc(d.dir)}<span class="s" style="display:block">${d.kind === 'cn' ? '国服 · ' : d.kind === 'intl' ? '国际服 · ' : ''}${d.persist ? '已找到资源目录' : '未找到资源，请先在游戏内下载'}</span></span>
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
    renderGuide(st);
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
      renderGuide(r.state);
      toast('ok', '已载入游戏目录', r.path);
    }
  } catch (e) {
    showDirError(e.message);
    if (S.state && S.state.game.phone) await refreshDetected();
  } finally { btn.disabled = false; }
}

/* ------------------------------------------------------------------ 日志 */
async function loadLogs() {
  if (S.logBusy) return;                 // 上一次还没拉回来：再拉会拿到同样的几行。下次刷新状态时会接着拉
  S.logBusy = true;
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
  } catch (e) { /* 下次再拉 */ } finally { S.logBusy = false; }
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

async function loadCacheSize() {
  try {
    const r = await api('/api/cache');
    $('#cacheSize').textContent = `。现在占 ${r.bytes >= 104857600 ? `${(r.bytes / 1073741824).toFixed(1)} GB` : `${Math.round(r.bytes / 1048576)} MB`}`;
  } catch (e) { $('#cacheSize').textContent = ''; }
}
async function clearCache() {
  try { onState(await api('/api/cache/clear', {})); } catch (e) { fail(e); }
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
  const key = S.gameKey;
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
  if (key !== S.gameKey && S.tab === 'checkup') runCheckup();        // 查的时候换了游戏目录：刚才那份是上一个游戏的
}
function ckRow(it) {
  return `<div class="ck-row" data-st="${esc(it.status)}">
        <svg class="ico ck-ico"><use href="#${CK_ICON[it.status] || 'i-info'}"/></svg>
        <div class="ck-main">
          <div class="ck-line"><span class="ck-label">${esc(it.label)}</span><span class="ck-val">${esc(it.value || '')}</span></div>
          ${it.hint ? `<small class="ck-hint">${esc(it.hint)}</small>` : ''}
          ${it.list && it.list.length ? `<ul class="ck-list">${it.list.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        </div>
      </div>`;
}
/* 首次使用向导：选好目录（或自动检测到）以后给出检查结果，点「开始使用」后不再出现 */
function renderGuide(st) {
  if (!st || !st.guide || !st.game.ok || S.dirOpen || S.guideOpen || S.guideDone) return;
  S.guideOpen = true;
  $('#helpOverlay').hidden = true;
  $('#guideOverlay').hidden = false;
  loadGuide();
}
let guideScan = 0;
async function loadGuide() {
  const scan = ++guideScan;
  const btn = $('#guideRerun');
  btn.disabled = true;
  $('#guideOk').textContent = '跳过检查';
  $('#guideSub').textContent = '正在检查…';
  $('#guideList').innerHTML = '';
  try {
    const r = await api('/api/guide');
    if (scan !== guideScan || !S.guideOpen) return;
    const rank = it => it.status === 'bad' ? 0 : it.status === 'warn' ? 1 : 2;
    const items = [...r.items].sort((a, b) => rank(a) - rank(b));
    const first = items.find(it => rank(it) < 2);
    const ready = r.ready && !first;
    $('#guideOk').textContent = ready ? '开始使用' : '先进入工具箱';
    $('#guideSub').textContent = ready ? '检查完成，可以开始使用。'
      : `有需要先处理的问题：${first ? first.label : '游戏目录'}。处理后点「重新检查」。`;
    $('#guideList').innerHTML = items.map(ckRow).join('');
    items.forEach((it, i) => {
      if (!it.use) return;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-violet btn-sm guide-use';
      b.textContent = '使用这个目录';
      b.addEventListener('click', () => guideUse(it.use, b));
      $('#guideList').children[i].append(b);
    });
  } catch (e) {
    if (scan === guideScan) $('#guideSub').textContent = `检查没有完成：${e.message || e}，请重新检查。`;
  } finally { if (scan === guideScan) btn.disabled = false; }
}
async function guideUse(path, btn) {
  btn.disabled = true;
  try {
    const st = await api('/api/dir', { path });
    S.skinsVer = -1;
    S.a = S.b = null;
    renderSlots();
    loadPreview();
    onState(st);
    await loadGuide();
  } catch (e) { btn.disabled = false; fail(e); }
}
async function closeGuide() {
  S.guideDone = true;
  S.guideOpen = false;
  $('#guideOverlay').hidden = true;
  try { onState(await api('/api/guide/done', {})); } catch (e) { /* 下次打开再出现一次 */ }
}
function guideDir() {
  S.guideOpen = false;
  $('#guideOverlay').hidden = true;
  openDir(false);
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
      ${(sec.items || []).map(ckRow).join('')}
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
    toast('ok', '已导出体检报告', `文件名：${fname}（体检结果、工具日志、最近几份游戏日志），用户名、玩家编号和昵称已经遮掉，发给作者即可`, 7000);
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
