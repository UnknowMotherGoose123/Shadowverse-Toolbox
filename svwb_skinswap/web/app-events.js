'use strict';
/* app-events.js：事件绑定和启动。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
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
      const at = S.state.plan.findIndex((x) => x.target === t), gone = S.state.plan[at];
      if (!gone) return;
      const live = S.state.applied.some((x) => x.target === t);
      savePlan((plan) => plan.filter((x) => x.target !== t)).then((saved) => saved
        && undoToast('已从方案中移除', wbName(t) + (live ? '（点「一键替换」后生效）' : ''), () => savePlan((plan) => putBack(plan, gone, at))));
      return;
    }
    const dc = e.target.closest('[data-del-c]');
    if (dc) {
      const at = Number(dc.dataset.delC), t = (classicPlan(S.state)[at] || {}).target;
      let gone;
      rpClassicEdit((pairs) => { const i = pairs.findIndex((x) => x.target === t); if (i >= 0) gone = pairs.splice(i, 1)[0]; })
        .then((saved) => saved && gone && undoToast('已从方案中移除', `${wbName(gone.target)} → 一代 ${classicName(gone.source)}`,
          () => rpClassicEdit((pairs) => pairs.splice(0, pairs.length, ...putBack(pairs, gone, at)))));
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
      const t = (classicPlan(S.state)[Number(ev.dataset.evC)] || {}).target, on = ev.checked;
      rpClassicEdit((pairs) => pairs.forEach((x) => { if (x.target === t) x.evo1 = on; }));
      return;
    }
    const f = e.target.closest('[data-fr-c]');
    if (!f) return;
    const t = (classicPlan(S.state)[Number(f.dataset.frC)] || {}).target, on = f.checked;
    rpClassicEdit((pairs) => pairs.forEach((x) => { if (x.target === t) x.frame = on; }));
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
      savePlan((plan) => plan.filter((x) => x.target !== row.dataset.t), ['已从方案中移除', `${wbName(row.dataset.t)}（点「一键替换」后生效）`]);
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
  $('#trkPermNo').addEventListener('click', () => { $('#trkPermOverlay').hidden = true; });
  $('#trkPermYes').addEventListener('click', () => {
    $('#trkPermOverlay').hidden = true;
    try { window.SvApp.trackerPerm(); } catch (e) { toast('err', '打不开系统设置', '请自己到系统设置 → 应用 → 影之诗工具箱里允许悬浮窗'); }
  });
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
    if (b.dataset.tab === 'tracker') { if (isPhone()) setMSheet(false); openTracker(); return; }      // 记牌器不是页面：点一下直接弹出小窗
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
  bindSleeveFx();
  $('#sleeveAnimOnly').addEventListener('change', renderSleeves);
  $('#sleeveGen').addEventListener('change', renderSleeves);
  const finishSleeveMod = async (r) => {
    if (r && r.state) onState(r.state);
    if (!r || r.cancelled || !r.imported) return;
    S.sleeves = (await listApi('/api/sleeve_list')).sleeves;
    if (r.kind === 'sleeve') {
      S.sleevePick.b = 'mod:' + r.imported;
      if (S.sleevePick.a.length) S.sleevePick.slot = 'b';
      $('#sleeveGen').value = '';
      toast('ok', '卡背 Mod 已导入', '已经选在「换成」，再点「我装备的」卡背、点「加入方案」');
    } else {
      toast('info', '这是主战者 Mod', '已导入，到「第三方 Mod」页里用');
    }
    renderSleeves();
  };
  $('#sleeveModImport').addEventListener('click', async () => {
    const btn = $('#sleeveModImport');
    if (window.SvApp) {
      const inp = document.createElement('input');
      inp.type = 'file';
      inp.accept = '.zip';                     // 手机上没有 7-Zip，解不开 rar / 7z
      inp.onchange = async () => {
        const f = inp.files && inp.files[0];
        if (!f) return;
        btn.disabled = true;
        try { await finishSleeveMod(await uploadThirdMod(f)); } catch (e) { fail(e); } finally { btn.disabled = false; }
      };
      inp.click();
      return;
    }
    btn.disabled = true;
    try { await finishSleeveMod(await api('/api/mods/import', { mode: 'file' })); } catch (e) { fail(e); } finally { btn.disabled = false; }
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
    const b = e.target.closest('[data-del]'), fx = e.target.closest('[data-fx]');
    if (!b) { if (fx) { S.sfxId = fx.dataset.fx; renderSleeveFx(); } return; }
    S.sleeveSel.splice(Number(b.dataset.del), 1);
    renderSleeves();
    saveSleeves();
  });
  $('#sleeveGrid').addEventListener('click', (e) => {
    const t = e.target.closest('.home-tile');
    if (!t || t.disabled) return;
    const pk = S.sleevePick, id = t.dataset.id;
    if (sfxCan(id)) S.sfxId = id;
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
  bindCard1();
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
  const importCards = $('#ccModImport');
  importCards.addEventListener('click', () => $('#ccModFile').click());
  $('#ccModFile').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    e.target.value = '';
    if (!file) return;
    if (file.size > 256 * 1024 * 1024) return toast('warn', '卡图包太大', '请选择 256 MB 以内的压缩包。');
    importCards.disabled = true;
    importCards.textContent = '正在识别卡图…';
    try {
      const r = await uploadThirdMod(file, '/api/custom_cards/upload');
      onState(r.state);
      renderCustomCardGrid();
      renderCustomCardEditor();
      toast(r.added ? 'ok' : 'warn', r.added ? '卡图已保存，点「一键替换」生效' : '没有新增卡面', r.message);
    } catch (err) { fail(err); }
    finally {
      importCards.disabled = false;
      importCards.textContent = '导入卡图 Mod';
    }
  });
  $('#ccClearAll').addEventListener('click', async () => {
    const nCc = Object.keys(ccPart(S.state && S.state.customCards, false)).length;
    if (!nCc || !confirm(`清空 ${nCc} 张自定义卡面？\n自己上传的图片没存进配置的话，之后找不回来。`)) return;
    try {
      onState(await api('/api/custom_cards', { action: 'clear', kind: 'own' }));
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
        try { onState(await api('/api/mods/act', { action: 'rename', modId: id, name: nn.trim() })); S.sleeves = null; } catch (err) { fail(err); }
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
        S.sleeves = null;                       // 卡背页的列表里也有它，下次打开重新读
        if (S.sleevePick && S.sleevePick.b === 'mod:' + id) S.sleevePick.b = '';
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
    const item = { target: pk.a, modId: pk.b, parts: null };
    if (await saveModPlan((plan) => plan.filter((p) => p.target !== item.target).concat([item]))) toast('ok', '已加入方案', '点「一键替换」即可写入游戏。');
  });
  $('#modPairs').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-md-del]');
    if (!b) return;
    saveModPlan((plan) => plan.filter((p) => p.target !== b.dataset.mdDel));
  });
  $('#modClearPlan').addEventListener('click', () => saveModPlan(() => []));
  $('#faceBoth').addEventListener('change', renderFacePick);
  $('#faceSlotA').addEventListener('click', () => { S.facePick.slot = 'a'; renderFacePick(); });
  $('#faceSlotB').addEventListener('click', () => { S.facePick.slot = 'b'; renderFacePick(); });
  $('#faceAdd').addEventListener('click', () => {
    const { a, b } = S.facePick;
    if (!a || !b || a === b) return;
    const artNo = !!(S.state && S.state.game && S.state.game.cardArtOk === false);
    const voice = $('#faceVoice').checked, foil = !artNo && $('#faceFoil').checked, name = $('#faceNameChk').checked;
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
    const keep = new Set(S.styleKeep), rename = S.styleRename;
    S.styleSel = {}; S.styleRename = {}; renderStyles(); saveStyles();
    undoToast('已全部清空', `${cnt} 张卡恢复原版风格`, () => {
      S.styleSel = was; S.styleKeep = keep; S.styleRename = rename; renderStyles(); saveStyles();
    });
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
    renderNameCount();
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
    const rename = e.target.closest('.rename-btn');
    if (rename) {
      const id = rename.dataset.rename;
      const on = rename.getAttribute('aria-pressed') !== 'true';
      if (on === (rename.dataset.default === 'true')) delete S.styleRename[id];
      else S.styleRename[id] = on;
      rename.setAttribute('aria-pressed', String(on));
      rename.classList.toggle('off', !on);
      rename.textContent = `改名：${on ? '开' : '关'}`;
      rename.nextElementSibling.hidden = !on;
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
    if (sid) S.styleSel[card] = sid;
    else { delete S.styleSel[card]; delete S.styleRename[card]; }
    const top = $('#styleList').scrollTop;
    renderStyles();                                  // 语音按钮跟着选中的风格出现/消失
    $('#styleList').scrollTop = top;
    saveStyles();
  });
  $('#styleList').addEventListener('change', (e) => {
    const s = e.target.closest('.voice-src');
    if (!s) return;
    const id = s.dataset.voiceSrc;
    S.styleFace[s.value === 'face' ? 'add' : 'delete'](id);
    if (s.value === 'orig') S.styleKeep.add(id); else if (s.value === 'style') S.styleKeep.delete(id);
    saveStyles();
  });
  $('#cardAll').addEventListener('click', selectAllCards);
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
  $('#btnResources').addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    S.openingResources = btn.disabled = true;
    try {
      await api('/api/resources/open', {});
    } catch (e) { fail(e); }
    finally {
      setTimeout(() => { S.openingResources = false; btn.disabled = !!S.state?.task; }, 1500);
    }
  });
  $('#verChip').addEventListener('click', onVersionClick);
  $('#fps120').addEventListener('change', onFpsToggle);
  if ($('#fpsSeg')) $('#fpsSeg').addEventListener('click', onFpsSegClick);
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
  $('#btnCacheClear').addEventListener('click', clearCache);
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
  $('#guideOk').addEventListener('click', closeGuide);
  $('#guideRerun').addEventListener('click', loadGuide);
  $('#guideDir').addEventListener('click', guideDir);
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
      else if (!$('#intlOverlay').hidden) closeIntl();
      else if (!$('#trkPermOverlay').hidden) $('#trkPermOverlay').hidden = true;
      else if (!$('#pickOverlay').hidden) closePick();
      else if (!$('#mexOverlay').hidden) closeMex();
      else if (!$('#artPeekOverlay').hidden) $('#artPeekClose').click();
      else if (!$('#diagOverlay').hidden) $('#diagClose').click();
      else if (!$('#helpOverlay').hidden) $('#helpOverlay').hidden = true;
      else if (!$('#dirOverlay').hidden) closeDir();
      else if (!$('#guideOverlay').hidden) closeGuide();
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
