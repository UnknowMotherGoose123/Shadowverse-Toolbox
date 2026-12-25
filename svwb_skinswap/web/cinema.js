/* 新版「舞台」界面：只在电脑宽度下生效，旧界面完全不动。
   做法：<html data-ui="cinema"> 打开 cinema.css；这里只负责多出来的几块（立绘舞台、顶部四组、二级标签、展开网格），
   现有页面、按钮、接口都沿用 app.js 的。切回旧界面就是去掉 data-ui、把搬过位置的两个按钮放回原处。 */
(() => {
  const STORE = 'svwb.uiver', EXP = 'svwb.filmExpanded';
  const GROUPS = [
    ['leaders', '主战者', ['skin', 'classic', 'avatar', 'mods']],
    ['cards', '卡牌定制', ['art', 'face', 'card1', 'customcard', 'style', 'name', 'sleeve']],
    ['scenes', '场景扩展', ['home', 'stage', 'title', 'pet', 'tracker']],
    ['system', '系统设置', ['plan', 'checkup', 'settings']],
  ];
  const LABEL = { skin: '二代换皮', classic: '一代怀旧', avatar: '乐园小人', mods: '第三方 Mod', art: '卡面异画', face: '卡面互换', customcard: '自定义卡面', card1: '一代卡面',
    style: '卡牌风格', name: '卡牌改名', sleeve: '卡背', home: '主页插画', stage: '战场背景', title: '登录界面', pet: '伙伴显示', tracker: '记牌器', plan: '替换方案', checkup: '系统体检', settings: '设置' };
  const root = document.documentElement;
  const q = (s, r) => (r || document).querySelector(s);
  const get = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const put = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* 忽略 */ } };
  const on = () => root.dataset.ui === 'cinema' && innerWidth > 720;      // 手机、窄窗口照旧用原来的布局
  const el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstChild; };
  const ico = (id) => `<svg class="ico"><use href="#${id}"/></svg>`;

  // ---------------------------------------------------------------- 多出来的几块
  const app = q('#app'), topbar = q('.topbar');
  app.prepend(el(`<div class="cine" id="cine" aria-hidden="true">
    <div class="cine-grad"></div><div class="cine-grid"></div><div class="cine-diag"></div>
    <div class="cine-word" id="cineWord"></div>
    <img class="cine-a" id="cineA" alt="" hidden><img class="cine-b" id="cineB" alt="" hidden>
    <div class="cine-vig"></div></div>`));
  const nav = el('<nav class="gnav cine-only" id="groupNav" aria-label="功能分组"></nav>');
  topbar.insertBefore(nav, q('#serverSeg'));
  const tail = el('<div class="top-tail cine-only" id="topTail"></div>');
  topbar.appendChild(tail);
  const sub = el('<nav class="subtabs cine-only" id="subTabs" aria-label="页面"></nav>');
  topbar.after(sub);
  q('.brand-text').appendChild(el('<div class="brand-en cine-only">SHADOWVERSE STUDIO</div>'));
  // 顶栏右边只留常用的：区服、启动游戏、记牌器、版本号、导入更新包；其余收进「⋯」。菜单里点的还是原来那些按钮
  const trk = el(`<button class="btn btn-ghost cine-only" id="cineTracker" type="button" title="打开记牌器小窗：看牌库还剩哪些牌、打出过哪些牌">${ico('i-deck')}记牌器</button>`);
  q('.top-actions').append(trk);
  trk.addEventListener('click', () => openTracker());
  const more = el(`<div class="cine-more cine-only" id="cineMore"><button class="btn btn-ghost" id="cineMoreBtn" type="button" aria-haspopup="true" aria-expanded="false" title="更多">${ico('i-dots')}<b hidden></b></button>
    <div class="cine-menu" id="cineMenu" hidden></div></div>`);
  const menu = q('#cineMenu', more), mbtn = q('#cineMoreBtn', more);
  function openMenu(v) {
    if (v) q('.main > .stage').classList.remove('rp-open');
    if (v) {
      const n = q('#logBadge'), light = root.dataset.theme === 'light';
      menu.innerHTML = [['dir', 'i-folder', '游戏目录', `<small>${esc(q('#dirText').textContent)}</small>`], ['check', 'i-refresh', '检查替换是否还有效', ''],
        ['log', 'i-list', '运行日志', n.hidden ? '' : `<b>${esc(n.textContent)}</b>`], ['theme', light ? 'i-moon' : 'i-sun', light ? '换成夜间' : '换成日间', ''],
        ['help', 'i-help', '使用说明', ''], ['set', 'i-sliders', '设置', '']]
        .map(([k, i, t, x]) => `<button type="button" data-k="${k}"${k === 'check' && q('#btnCheck').disabled ? ' disabled' : ''}>${ico(i)}<span>${t}</span>${x}</button>`).join('');
    }
    menu.hidden = !v;
    mbtn.setAttribute('aria-expanded', String(!!v));
  }
  mbtn.addEventListener('click', (e) => { e.stopPropagation(); openMenu(menu.hidden); });
  document.addEventListener('click', (e) => { if (!menu.contains(e.target)) openMenu(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') openMenu(false); });
  menu.addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    e.stopPropagation(); openMenu(false);
    const k = b.dataset.k;
    if (k === 'theme') saveUI({ theme: root.dataset.theme === 'light' ? 'dark' : 'light' });
    else if (k === 'set') setTab('settings');
    else q({ dir: '#dirChip', check: '#btnCheck', log: '#btnLog', help: '#btnHelpDesk' }[k]).click();
  });
  const badge = () => { const n = q('#logBadge'), b = q('b', mbtn); b.hidden = n.hidden; b.textContent = n.textContent; };
  new MutationObserver(badge).observe(q('#logBadge'), { attributes: true, childList: true, characterData: true, subtree: true });
  badge();
  // 舞台左侧：小标题、「切换原皮肤」
  const kick = el('<div class="kicker cine-only" id="cineKick"><i></i><span></span></div>');
  q('#pickCard').prepend(kick);
  const swap = el('<button class="btn-swap-src cine-only" id="cineSwap" type="button">切换原皮肤</button>');
  q('#pickCard').append(swap);
  swap.addEventListener('click', () => { setActive(S.active === 'a' ? 'b' : 'a'); if (S.active === 'a' && pref()) setExpand(true, false); });
  // 胶片：展开按钮；展开后的标题
  const expand = el(`<button class="film-expand cine-only" id="filmExpand" type="button">${ico('i-all')}<span></span></button>`);
  q('.browser').insertBefore(expand, q('#gridWrap'));
  const ghead = el(`<div class="grid-head cine-only" id="gridHead"><div><b>全部二代主战者皮肤</b><span id="gridHeadN"></span></div></div>`);
  q('.browser').insertBefore(ghead, q('.browser-head'));
  // 右下角替换队列：最近两组 + 概要；点数量弹出完整清单（就是经典界面右栏那份，带每组的开关）
  const ef = el(`<div class="ef cine-only" id="efCard"><div class="ef-head"><b>替换队列</b><button class="ef-cnt" id="efCnt" type="button"></button></div>
    <div class="ef-items" id="efItems"></div><div class="ef-meta"><span id="efMeta"></span><button type="button" id="efPlan">展开管理 →</button></div></div>`);
  const stage = q('.main > .stage');
  stage.insertBefore(ef, q('.stage-actions'));
  q('#efPlan').addEventListener('click', () => setTab('plan'));
  q('#efCnt').addEventListener('click', (e) => { e.stopPropagation(); openMenu(false); stage.classList.toggle('rp-open'); });
  document.addEventListener('click', (e) => { if (!stage.contains(e.target)) stage.classList.remove('rp-open'); });
  q('#efItems').addEventListener('click', (e) => { const b = e.target.closest('[data-a]'); if (b) { S.a = b.dataset.a; S.b = b.dataset.b; setTab('skin'); setActive('b'); renderSlots(); loadPreview(); } });
  // 方案总览页顶部的数字
  const tiles = el('<div class="stat-tiles cine-only" id="statTiles"></div>');
  q('#pane-plan .plan-head').after(tiles);
  const prof = el(`<button class="btn btn-sm cine-only" id="planProf" type="button">${ico('i-save')}导入 / 导出配置</button>`);
  q('#pane-plan .plan-head').append(prof);
  prof.addEventListener('click', () => { setTab('settings'); q('.set-profiles').scrollIntoView({ block: 'start' }); });
  const uiRow = el(`<div class="set-row" id="uiVerRow"><div class="set-text"><b>界面样式</b><small>新版是全屏立绘舞台；经典版就是原来的左侧菜单界面。两种功能完全一样，随时能换</small></div>
    <div class="seg" id="uiVerSeg" role="group" aria-label="界面样式"><button type="button" data-v="new">${ico('i-image')}新版舞台</button><button type="button" data-v="old">${ico('i-list')}经典</button></div></div>`);
  q('#lookBody').prepend(uiRow);
  uiRow.addEventListener('click', (e) => { const b = e.target.closest('button[data-v]'); if (b) saveUI({ ver: b.dataset.v }); });      // 存进配置；applyUI 里切换

  // ---------------------------------------------------------------- 顶部四组 + 二级标签
  const side = (t) => q(`#tabs .tab[data-tab="${t}"]`);
  function renderNav() {
    if (!on()) return;
    const cur = S.tab === 'morph' ? 'avatar' : (S.tab || 'skin');
    const grp = GROUPS.find((g) => g[2].includes(cur)) || GROUPS[0];
    const wait = (t) => { const b = side(t); const n = b && q('.tab-n', b), d = b && q('.tab-dot', b); return !!((n && !n.hidden && n.classList.contains('wait')) || (d && !d.hidden)); };
    nav.innerHTML = GROUPS.map((g) => `<button type="button" data-g="${g[0]}" class="${g === grp ? 'on' : ''}">${g[1]}${g !== grp && g[2].some(wait) ? '<i></i>' : ''}</button>`).join('');
    sub.innerHTML = grp[2].map((t) => {
      const b = side(t), label = LABEL[t];
      const n = b && q('.tab-n', b), has = n && !n.hidden && n.textContent;
      return `<button type="button" data-t="${t}" class="${t === cur ? 'on' : ''}"${b ? ` title="${esc(b.title)}"` : ''}>${label}${has ? `<b class="${n.classList.contains('wait') ? 'wait' : ''}">${esc(n.textContent)}</b>` : wait(t) ? '<b class="wait dot"></b>' : ''}${t === 'tracker' ? '<svg class="ico out" viewBox="0 0 24 24"><path d="M14 5h5v5M19 5l-8 8M17 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h4"/></svg>' : ''}</button>`;
    }).join('');
  }
  nav.addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    const g = GROUPS.find((x) => x[0] === b.dataset.g);
    if (!g[2].includes(S.tab)) setTab(g[2][0]);
  });
  sub.addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.t === 'tracker') openTracker(); else setTab(b.dataset.t);
  });
  new MutationObserver(renderNav).observe(q('#tabs'), { subtree: true, attributes: true, childList: true, characterData: true, attributeFilter: ['hidden', 'class'] });

  // ---------------------------------------------------------------- 舞台立绘
  function art(im, s) {
    if (!s) { im.hidden = true; im.removeAttribute('src'); im.dataset.u = ''; return; }
    const u = imgSrc('art', s.id);
    if (im.dataset.u === u) return;
    im.dataset.u = u;
    im.classList.add('swap');
    im.onload = () => { if (im.dataset.u === u) { im.hidden = false; requestAnimationFrame(() => im.classList.remove('swap')); } };
    im.onerror = () => { im.hidden = true; };
    im.src = u;
  }
  function renderStage() {
    if (!on() || !S.byId) return;
    const a = S.a && S.byId.get(S.a), b = S.b && S.byId.get(S.b);
    const c = q('#cine');
    c.classList.toggle('has-b', !!b);
    c.classList.toggle('only-a', !!a && !b);
    let idle = null;
    if (!a && !b) {       // 什么都没选：用方案里的第一组（没有就用第一套下载好的）淡淡垫在后面，别让舞台空着
      const p = S.state && (S.state.plan || []).find((x) => S.byId.get(String(x.source)));
      idle = (p && S.byId.get(String(p.source))) || S.skins.find((x) => x.downloaded && x.deluxe) || S.skins.find((x) => x.downloaded);
    }
    c.classList.toggle('idle', !!idle);
    art(q('#cineA'), a || null);
    art(q('#cineB'), b || idle);
    const m = b || a || idle;
    c.style.setProperty('--cc', m ? (CLS_COLOR[m.cls] || 'var(--c0)') : 'transparent');
    q('#cineWord').textContent = m ? (m.nameJp || m.name) : '';
    q('#pickCard').dataset.st = a && b ? 'ab' : a ? 'a' : b ? 'b' : '';
    q('span', kick).textContent = a && b ? `${b.clsName} · ${b.deluxe ? '豪华版换皮' : '换皮'}` : a ? '第 2 步 · 选想换成的皮肤' : '第 1 步 · 选你装备的皮肤';
    q('#pnameA').textContent = a ? a.name : b ? '先选你装备的皮肤' : '点下面的皮肤开始';
    q('#pmetaA').textContent = a ? `(#${a.id})` : '';
    if (!b) q('#pnameB').textContent = a ? '换成谁？' : '选择主战者';
    q('#pnameB').classList.toggle('long', !!b && b.name.length > 7);
    const meta = q('#pmetaB');
    if (b) meta.innerHTML = [`<i class="dotc" style="background:${CLS_COLOR[b.cls] || 'var(--c0)'}"></i>${esc(b.clsName)}`, `#${b.id}`,
      b.deluxe || b.hasEvolve ? `<u class="gold">${[b.deluxe ? '豪华版' : '', b.hasEvolve ? '专属进化' : ''].filter(Boolean).join(' · ')}</u>` : '', b.hasVoice ? '<u>有语音</u>' : ''].filter(Boolean).join(' ');
    else meta.textContent = a ? '在底部点一套，或点「展开全部」慢慢挑' : '在底部点你游戏里正在用的那套皮肤';
    swap.classList.toggle('active', S.active === 'a');
    swap.textContent = S.active === 'a' ? '正在选原皮肤…' : '切换原皮肤';
    swap.hidden = !(a && b);
  }

  // ---------------------------------------------------------------- 胶片 / 展开网格
  const pref = () => get(EXP) === '1';      // 用户习惯在网格里挑：选皮肤时自动展开，两边都选好就回到舞台看效果
  const film = () => on() && S.tab === 'skin' && !app.classList.contains('film-open') && innerWidth > 720;
  function setExpand(v, save = true) {
    app.classList.toggle('film-open', !!v);
    q('span', expand).textContent = v ? '收起，回到舞台' : `展开全部 ${S.skins && S.skins.length || ''} 套皮肤`;
    expand.title = v ? '收起成底部一排，露出立绘' : '把全部皮肤铺成网格来挑，工具会记住这个选择';
    q('#gridHeadN').textContent = `${document.querySelectorAll('#grid .skin').length} 套 · ${q('#pickingText').textContent}`;
    if (save) put(EXP, v ? '1' : '');
    if (!v) requestAnimationFrame(() => reveal(false));
  }
  expand.addEventListener('click', () => setExpand(!app.classList.contains('film-open')));
  function reveal(smooth) {
    if (!film()) return;
    const w = q('#gridWrap'), t = q('#grid .sel-b') || q('#grid .sel-a');
    if (!t) return;
    w.scrollTo({ left: t.offsetLeft - (w.clientWidth - t.offsetWidth) / 2, behavior: smooth ? 'smooth' : 'auto' });
  }
  q('#gridWrap').addEventListener('wheel', (e) => {
    if (!film() || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
    e.preventDefault();
    q('#gridWrap').scrollLeft += e.deltaY;
  }, { passive: false });

  // ---------------------------------------------------------------- 接到 app.js 现有的几个函数后面
  const after = (name, fn) => { const o = window[name]; window[name] = function (...a) { const r = o.apply(this, a); fn(...a); return r; }; };
  const put2 = (e, h) => { if (e._h !== h) { e._h = h; e.innerHTML = h; } };      // 每秒都会来一次，内容没变就不重画
  after('renderPicker', renderStage);
  after('pick', () => {
    if (!on() || S.tab !== 'skin') return;
    if (S.a && S.b && S.active === 'b') setExpand(false, false); else if (pref()) setExpand(true, false);
  });
  after('newPair', () => { q('#gridWrap').scrollLeft = 0; if (on() && pref()) setExpand(true, false); });
  after('setClass', () => { if (film()) q('#gridWrap').scrollTo({ left: 0, behavior: 'instant' }); });      // 换了职业从头看起
  after('setActive', () => { const n = q('#gridHeadN'); if (n) setExpand(app.classList.contains('film-open'), false); });
  after('renderRightPanel', (st) => {
    if (!on() || !st) return;
    const has = !q('#rpStat').hidden, todo = !q('#rpStat').classList.contains('ok');
    const bt = q('#rpBadge').textContent, n = /未应用/.test(bt) ? parseInt(bt, 10) : 0;
    const c = q('#efCnt');
    c.textContent = has ? bt.replace('未应用', '待写入') : '还是空的';
    c.title = '点一下看完整清单，里面能改每组的开关';
    c.classList.toggle('ok', has && !todo);
    const sig = (x) => `${x.target}>${x.source}>${JSON.stringify(x.parts || null)}`, done = new Set(st.applied.map(sig));
    const failed = (x) => (st.failed || {})[`skin:${x.target}`] || '';
    const rows = st.plan.slice(-2).reverse().map((x) => ({ a: x.target, b: x.source, an: wbName(x.target), bn: wbName(x.source), ok: done.has(sig(x)), bad: failed(x), img: imgSrc('icon', x.target) }));
    classicPlan(st).slice(0, Math.max(0, 2 - rows.length)).forEach((p) => rows.push({ an: wbName(p.target), bn: '一代 ' + classicName(p.source), img: imgSrc('icon', p.target), ok: classicApplied(st).some((y) => y.target === p.target && y.source === p.source), bad: failed(p) }));
    put2(q('#efItems'), rows.map((x) => `<button type="button"${x.b ? ` data-a="${x.a}" data-b="${x.b}"` : ''}><img src="${x.img}" alt="" onerror="this.style.visibility='hidden'"><span>${esc(x.an)} → ${esc(x.bn)}</span><em class="${x.ok && !x.bad ? '' : 'dirty'}"${x.ok && x.bad ? ` title="${esc(x.bad)}"` : ''}>${!x.ok ? '待写入' : x.bad ? '没换成' : '已生效'}</em></button>`).join('') || '<p>选好两边的皮肤后点「加入方案」</p>');
    const rest = planSumParts(st).filter((t) => !t.startsWith('换皮'));
    q('#efMeta').textContent = rest.length ? '另含：' + rest.map((t) => t.replace(/ (张|组|个)$/, '')).join(' · ') : '卡牌、卡背等在上面几组里设置';
    q('#efMeta').title = rest.join('\n');
    const num = (x) => (Array.isArray(x) ? x.length : Object.keys(x || {}).length);
    put2(tiles, [['总替换条目', planCounts(st).plan], ['待写入改动', n, 1], ['动态异画', num(st.cardArt)], ['卡牌风格', num(st.cardStyle)], ['一代主战者', classicPlan(st).length]]
      .map(([t, v, g]) => `<div class="${g && v ? 'gold' : ''}"><small>${t}</small><b>${v}</b></div>`).join(''));
  });
  after('renderVersion', () => { const v = q('#sideVerText'); if (on() && v) { v.textContent = v.textContent.replace(/ · 已是最新版本$/, ''); } });
  after('applyUI', (ui) => {
    if ((ui.ver === 'old' || ui.ver === 'new') && ui.ver !== ver) setUI(ui.ver);
     });
  after('setTab', (t) => {
    if (t === 'checkup' || t === 'plan') q('#app').dataset.sub = t; else delete q('#app').dataset.sub;
    stage.classList.remove('rp-open');
    if (t === 'skin' && pref() && !(S.a && S.b)) app.classList.add('film-open');
    renderNav(); renderStage(); setExpand(app.classList.contains('film-open'), false);
  });
  const og = window.renderGrid;
  window.renderGrid = function (...a) {
    const w = q('#gridWrap'), left = w.scrollLeft, r = og.apply(this, a);
    if (film()) { w.scrollLeft = left; reveal(true); }
    setExpand(app.classList.contains('film-open'), false);
    return r;
  };
  after('renderSwatches', () => {      // 记录里的「暗金」= 默认色；新界面的默认色是青绿，名字跟着改
    const b = q('#accentSwatches .swatch[data-accent="#e9b949"]');
    if (b && on()) { b.title = '青绿（默认）'; b.style.background = 'var(--violet)'; b.style.setProperty('--sw', 'var(--violet)'); }
  });
  const oSum = window.renderLookSum;
  window.renderLookSum = function () { oSum(); const s = q('#lookSum'); if (s) s.textContent = `${on() ? '新版舞台' : '经典界面'} · ` + (on() ? s.textContent.replace('暗金', '青绿') : s.textContent); };
  after('loadPreview', () => { if (on() && innerHeight >= 820 && S.a && S.b) { S.ppOpen = true; renderPicker(); } });

  // ---------------------------------------------------------------- 新旧切换
  let ver = '';
  function setUI(v) {
    const old = v === 'old';
    ver = v;
    put(STORE, v);
    if (old) delete root.dataset.ui; else root.dataset.ui = 'cinema';
    const vb = q('#sideVer'), pat = q('#btnPatchFile');
    if (old) { q('.side').append(vb, pat); } else { tail.append(vb, pat, more); q('.side-patch-text', pat).textContent = '导入更新包'; }
    if (old) q('.side-patch-text', pat).textContent = '从文件安装更新包…';
    document.querySelectorAll('#uiVerSeg button').forEach((b) => b.classList.toggle('on', b.dataset.v === (old ? 'old' : 'new')));
    // 背景图的三个透明度滑块在新界面里管的地方不同，说明跟着换
    const T = { glassSideRow: ['菜单透明度', '左侧菜单和顶栏透出背景图片：数值越大越透明，0% 就是不透明', '顶栏透明度', '顶部的分组、按钮透出背景图片：数值越大越透明，0% 就是不透明'],
      glassPickRow: ['选择卡透明度', '页面上方「① 我装备的 → ② 换成」那一块', '页面透明度', '各功能页的大面板，以及舞台上「替换部位」那一块'],
      glassRpRow: ['右栏透明度', '右边「替换方案」和「一键替换」那一栏', '队列透明度', '右下角「替换队列」和「一键替换」那一块'] };
    for (const [id, t] of Object.entries(T)) { q(`#${id} b`).textContent = t[old ? 0 : 2]; q(`#${id} small`).textContent = t[old ? 1 : 3]; }
    renderNav();
    if (S.state) { renderVersion(S.state); S.rpHtml = null; renderRightPanel(S.state); }
    if (S.skins && S.skins.length) { renderPicker(); renderGrid(); }
    if (S.ui) applyUI(S.ui);
  }
  if (get(EXP) === '1') app.classList.add('film-open');
  setUI(get(STORE) === 'old' ? 'old' : 'new');
  window.cinemaExpand = setExpand;
  // 窗口在 720 宽上下来回拖：两种布局写的文字不一样，重画一遍
  matchMedia('(max-width: 720px)').addEventListener('change', () => setUI(ver));
})();

/* ------------------------------------------------------------------ 没有系统标题栏的窗口（webwin.py）
   页面开在自己的窗口里时（有 chrome.webview），顶栏就是标题栏：空白处按住拖动、双击最大化、右键出窗口菜单，
   右上角是最小化 / 最大化 / 关闭。两种界面都一样；在 Edge 里打开时没有这些，什么都不做 */
(() => {
  const host = window.chrome && window.chrome.webview;
  if (!host) return;
  const root = document.documentElement, send = (t) => host.postMessage(t);
  const btn = (k, t, d) => `<button type="button" data-w="${k}" title="${t}" aria-label="${t}"><svg viewBox="0 0 12 12">${d}</svg></button>`;
  const box = document.createElement('div');
  box.className = 'winbtns';
  box.innerHTML = btn('min', '最小化', '<path d="M1.5 6h9"/>')
    + btn('max', '最大化', '<rect class="w-norm" x="1.5" y="1.5" width="9" height="9" rx="1.2"/><path class="w-max" d="M3.5 3.3V2.6A1.1 1.1 0 0 1 4.6 1.5h4.8a1.1 1.1 0 0 1 1.1 1.1v4.8a1.1 1.1 0 0 1-1.1 1.1h-.7"/><rect class="w-max" x="1.5" y="3.5" width="7" height="7" rx="1.1"/>')
    + btn('close', '关闭', '<path d="M2 2l8 8M10 2l-8 8"/>');
  const edge = document.createElement('div');
  edge.className = 'winedge';
  document.body.append(edge, box);
  root.classList.add('own-win');
  box.addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) send(b.dataset.w); });
  const bar = document.querySelector('.topbar');
  const size = () => root.style.setProperty('--winbar', `${bar.offsetHeight}px`);
  size();
  new ResizeObserver(size).observe(bar);
  const free = (e) => e.clientY < bar.offsetHeight && !e.target.closest('button, a, input, select, textarea, label, .winbtns, .cine-menu, .dialog, .task-box, .toasts, .logdrawer, .rp');
  document.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target === edge) { e.preventDefault(); send('top'); return; }
    if (!free(e)) return;
    e.preventDefault();
    document.body.click();                       // 松手的消息被系统收走了，点空白处该收起的菜单这里先收
    send(e.detail === 2 ? 'max' : 'drag');
  });
  document.addEventListener('contextmenu', (e) => { if (free(e)) { e.preventDefault(); send('menu'); } });
  host.addEventListener('message', (e) => {
    const mx = e.data === 'max';
    root.classList.toggle('win-max', mx);
    box.querySelector('[data-w="max"]').title = mx ? '还原' : '最大化';
  });
  const o = window.applyUI;
  let last = '';
  const theme = () => { const t = root.dataset.theme === 'light' ? 'light' : 'dark'; if (t !== last) { last = t; send(`theme:${t}`); } };
  window.applyUI = function (...a) { const r = o.apply(this, a); theme(); return r; };
  theme();
  send('hello');
})();
