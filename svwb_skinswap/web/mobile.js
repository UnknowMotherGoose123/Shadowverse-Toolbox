/* 手机端易用性重构脚本（U1 分步直选 + U2 网格/列表切换 + U3 实底操作栏 + 部位抽屉 + 子页横滑子标签）
   与 cinema.js 同样的无侵入增强模式：仅在 <= 720px 下激活，桌面端零影响；
   完全复用现有状态 S、imgSrc/thumbSrc、renderPicker/renderGrid/addToPlan/svBack。 */
(() => {
  const VIEW_KEY = 'svwb.mview';
  const GROUPS = [
    ['leaders', '主战者', ['skin', 'classic', 'avatar', 'mods']],
    ['cards', '卡牌定制', ['art', 'face', 'card1', 'customcard', 'style', 'name', 'sleeve']],
    ['scenes', '场景扩展', ['home', 'stage', 'title', 'pet', 'tracker', 'record']],
    ['system', '系统设置', ['plan', 'checkup', 'settings']],
  ];
  const LABEL = {
    skin: '二代换皮', classic: '一代怀旧', avatar: '乐园小人', mods: '第三方 Mod',
    art: '卡面异画', face: '卡面互换', customcard: '自定义卡面', card1: '一代卡面', style: '卡牌风格', name: '卡牌改名', sleeve: '卡背',
    home: '主页插画', stage: '战场背景', title: '登录界面', pet: '伙伴显示', tracker: '记牌器', record: '战绩',
    plan: '替换方案', checkup: '系统体检', settings: '设置',
  };

  const q = (s, r) => (r || document).querySelector(s);
  const qa = (s, r) => Array.from((r || document).querySelectorAll(s));
  const isMob = () => innerWidth <= 720;
  const el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstChild; };
  const app = q('#app');
  if (!app) return;

  const getPref = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const putPref = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* 忽略 */ } };

  // ---------------------------------------------------------------- 注入手机专用 DOM
  // 1) 非 skin 子页横滑子标签条
  const subBar = el('<nav class="m-subtabs m-only-v2" id="mSubTabs" aria-label="同组功能切换"></nav>');
  const topbar = q('.topbar');
  if (topbar) topbar.after(subBar);

  // 2) U1 显式 ①→② 分步选择卡
  const stepPair = el(`
    <section class="m-step-pair m-only-v2" id="mStepPair" aria-label="分步选择主战者">
      <div class="m-sp-hint">
        <span id="mHintText">点选下方皮肤填入高亮框</span>
        <button type="button" class="m-look" id="mLook" hidden>看立绘对比 ›</button>
        <em id="mStepHint">正在选第 ① 步</em>
      </div>
      <div class="m-sp-slots">
        <button type="button" class="m-slot src" id="mSlotA">
          <span class="m-slot-av"><img id="mSlotImgA" alt="" hidden><span id="mSlotPhA">①</span></span>
          <span class="m-slot-tx">
            <span class="m-step-tag">① 我装备</span>
            <b id="mSlotNameA">点下面皮肤</b>
            <small id="mSlotMetaA">游戏里正在用</small>
          </span>
        </button>
        <span class="m-sp-arrow" aria-hidden="true">→</span>
        <button type="button" class="m-slot dst" id="mSlotB">
          <span class="m-slot-av"><img id="mSlotImgB" alt="" hidden><span id="mSlotPhB">②</span></span>
          <span class="m-slot-tx">
            <span class="m-step-tag">② 换成</span>
            <b id="mSlotNameB">未选择</b>
            <small id="mSlotMetaB">目标外观</small>
          </span>
        </button>
      </div>
    </section>
  `);
  const browser = q('.browser');
  const bHead = q('.browser-head');
  if (browser && bHead) browser.insertBefore(stepPair, bHead);

  // 3) 把搜索框包成「搜索 + 网格/列表切换」一行（保留原 #search 节点不破坏事件绑定）
  const searchBox = q('.browser-head .search');
  let viewBtn = null;
  if (searchBox && searchBox.parentNode) {
    const row = el('<div class="m-search-row"></div>');
    searchBox.parentNode.insertBefore(row, searchBox);
    row.appendChild(searchBox);
    viewBtn = el('<button type="button" class="m-view-btn m-only-v2" id="btnMobileView" title="切换网格 / 列表视图">列表</button>');
    row.appendChild(viewBtn);
  }

  // 4) 实底底部操作栏（skin 首页：部位 + 加入方案 + 一键替换）
  const dock = el(`
    <div class="m-action-dock m-only-v2" id="mActionDock">
      <button type="button" class="m-dock-plan" id="mDockPlan" aria-label="查看替换方案">
        <b>方案</b><span id="mDockState"></span><span class="m-dock-list" id="mDockList"></span><i aria-hidden="true">›</i>
      </button>
      <button type="button" class="m-ab" id="mBtnParts">部位 ▾</button>
      <button type="button" class="m-ab add" id="mBtnAdd" disabled>＋ 加入方案</button>
      <button type="button" class="m-ab go" id="mBtnGo">一键替换</button>
    </div>
  `);
  const mnav = q('#mnav');
  if (mnav) mnav.before(dock);

  // 5) 原生「部位设置」底部抽屉（同步真实 S.preview / S.off / S.previewNotes）
  const partsMask = el(`
    <div class="mparts-mask" id="mPartsMask" hidden>
      <section class="mparts-sheet" role="dialog" aria-modal="true" aria-label="立绘对比与替换部位">
        <div class="msheet-grab" aria-hidden="true"></div>
        <div class="mparts-head">
          <div>
            <b>立绘对比与替换部位</b>
            <small id="mPartsSub">选好两边皮肤后可在这里开关各个部位</small>
          </div>
          <div class="mparts-head-acts">
            <button type="button" class="mparts-all" id="mPartsAll" hidden>全选</button>
            <button type="button" class="mparts-close" id="mPartsClose" aria-label="关闭">×</button>
          </div>
        </div>
        <div class="mparts-arts" id="mPartsArts" hidden>
          <figure class="src"><img id="mArtA" alt=""><figcaption>① 我装备</figcaption></figure>
          <span class="m-sp-arrow" aria-hidden="true">→</span>
          <figure class="dst"><img id="mArtB" alt=""><figcaption>② 换成</figcaption></figure>
        </div>
        <div class="mparts-warn" id="mPartsWarn" hidden></div>
        <div class="mparts-list" id="mPartsList"></div>
        <button type="button" class="mparts-done" id="mPartsDone">完成并返回选人</button>
      </section>
    </div>
  `);
  app.appendChild(partsMask);

  // 6) 异画页说明两行对齐（手机端插一个隐藏换行锚点，不改原 HTML）
  const fxTag = q('#pane-art .art-hint .art-dyn-fx');
  if (fxTag && fxTag.parentNode && !q('.m-br', fxTag.parentNode)) {
    fxTag.parentNode.insertBefore(el('<span class="m-br m-only-v2" aria-hidden="true"></span>'), fxTag);
  }

  // ---------------------------------------------------------------- 状态与同步
  let listMode = getPref(VIEW_KEY) === 'list';
  function applyViewMode() {
    app.classList.toggle('m-list-mode', isMob() && listMode);
    if (viewBtn) viewBtn.textContent = listMode ? '网格' : '列表';
  }

  // 左侧菜单里藏起来的（手机用不了的登录界面、伙伴显示，国际服的记牌器）二级标签里也不列
  const usable = (k) => { const el = k === 'tracker' ? q('#tabTracker') : q(`#tabs .tab[data-tab="${k}"]`); return !(el && el.hidden); };
  let subKeys = '';
  function renderSubTabs() {
    const t = S.tab || 'skin';
    const g = GROUPS.find((x) => x[2].includes(t));
    if (!g) { subBar.innerHTML = ''; return; }
    const keys = g[2].filter(usable);
    subKeys = keys.join();
    subBar.innerHTML = keys.map((k) => {
      const cnt = k === 'plan' && S.state ? S.state.plan.length : 0;
      const badge = cnt ? `<span class="m-sub-n">${cnt}</span>` : '';
      return `<button type="button" class="m-subtab${k === t ? ' on' : ''}" data-mt="${k}">${LABEL[k] || k}${badge}</button>`;
    }).join('');
    qa('.m-subtab', subBar).forEach((b) => {
      b.addEventListener('click', () => {
        if (b.dataset.mt === 'tracker') { openTracker(); return; }      // 不是页面，是小窗
        setTab(b.dataset.mt); window.scrollTo(0, 0);
      });
    });
    const active = q('.m-subtab.on', subBar);
    if (active && isMob()) active.scrollIntoView({ inline: 'center', block: 'nearest' });
  }

  function syncStepPair() {
    for (const k of ['a', 'b']) {
      const K = k.toUpperCase();
      const id = S[k];
      const s = id && S.byId.get(id);
      const slot = q('#mSlot' + K);
      const img = q('#mSlotImg' + K);
      const ph = q('#mSlotPh' + K);
      slot.classList.toggle('active', S.active === k);
      if (s) {
        const url = imgSrc('icon', id);
        if (img.getAttribute('src') !== url) {
          img.onerror = () => { img.hidden = true; ph.hidden = false; };
          img.src = url;
        }
        img.hidden = false;
        ph.hidden = true;
        q('#mSlotName' + K).textContent = s.name;
        q('#mSlotMeta' + K).textContent = [s.deluxe ? '豪华版' : s.clsName, '#' + s.id].filter(Boolean).join(' · ');
      } else {
        img.hidden = true;
        img.removeAttribute('src');
        ph.hidden = false;
        q('#mSlotName' + K).textContent = k === 'a' ? '点下面皮肤' : '未选择';
        q('#mSlotMeta' + K).textContent = k === 'a' ? '游戏里正在用' : '目标外观';
      }
    }
    const both = !!(S.a && S.b);
    q('#mHintText').hidden = both;
    q('#mLook').hidden = !both;
    q('#mStepHint').textContent = S.active === 'a' ? '正在选第 ① 步（原皮）' : '正在选第 ② 步（目标）';
  }

  // 部位抽屉顶上的两张大立绘：抽屉打开时才加载，平时不占流量和内存
  function syncArts() {
    const box = q('#mPartsArts');
    box.hidden = !(S.a && S.b);
    for (const k of ['a', 'b']) {
      const img = q('#mArt' + k.toUpperCase());
      const id = S[k];
      if (!id) { img.removeAttribute('src'); continue; }
      const url = imgSrc('art', id);
      if (img.getAttribute('src') === url) continue;
      img.hidden = false;
      img.onerror = () => { img.hidden = true; };
      img.src = url;
    }
  }

  // 底部操作栏上面那行：方案里有什么、有没有生效（和其它页底栏同一份文字），点开去替换方案页
  function syncDockPlan() {
    q('#mDockState').innerHTML = q('#mbarState')?.innerHTML || '';
    q('#mDockList').textContent = q('#mbarPlan')?.textContent || '';
  }

  // 往下翻时 ①→② 卡停在顶栏下面并缩成一行；缩掉的高度补成下边距，列表不会跳
  function syncStuck() {
    if (!isMob() || S.tab !== 'skin') return;
    const stuck = window.scrollY > 30;
    if (stepPair.classList.contains('stuck') === stuck) return;
    const full = stepPair.offsetHeight;
    stepPair.classList.toggle('stuck', stuck);
    stepPair.style.marginBottom = stuck ? `${Math.max(0, full - stepPair.offsetHeight)}px` : '';
  }

  function syncPartsUI() {
    const btnParts = q('#mBtnParts');
    const btnAdd = q('#mBtnAdd');
    const p = S.preview && S.previewKey === `${S.a}>${S.b}` ? S.preview : null;
    const origAdd = q('#pAdd');
    if (btnAdd && origAdd) {
      btnAdd.disabled = origAdd.disabled;
      btnAdd.textContent = q('#pAddText')?.textContent || '＋ 加入方案';
    }
    if (!p) {
      btnParts.textContent = S.a && S.b ? '分析中…' : '部位 ▾';
      btnParts.disabled = true;
      q('#mPartsSub').textContent = S.a && S.b ? '正在分析可替换的资源…' : '选好两边皮肤后可开关各个部位';
      q('#mPartsWarn').hidden = true;
      q('#mPartsAll').hidden = true;
      q('#mPartsList').innerHTML = '';
      return;
    }
    const cats = p.categories || [];
    const on = cats.filter((c) => !S.off.has(c.key));
    btnParts.disabled = !cats.length;
    btnParts.textContent = `部位 ${on.length}/${cats.length} ▾`;

    const sA = S.byId.get(S.a), sB = S.byId.get(S.b);
    q('#mPartsSub').textContent = `${sA ? sA.name : S.a} → ${sB ? sB.name : S.b}（已开 ${on.length} / ${cats.length} 项）`;

    const pn = S.previewNotes || { notes: [], hi: 0 };
    const warnEl = q('#mPartsWarn');
    if (pn.notes && pn.notes.length) {
      const hi = pn.notes.slice(0, pn.hi).map((t) => `<div><b>重要提示</b>${esc(t)}</div>`).join('');
      const rest = pn.notes.slice(pn.hi).map((t) => `<div class="note-i">${esc(t)}</div>`).join('');
      warnEl.innerHTML = hi + rest;
      warnEl.hidden = false;
    } else {
      warnEl.hidden = true;
    }

    const allBtn = q('#mPartsAll');
    allBtn.hidden = !cats.length || on.length === cats.length;

    q('#mPartsList').innerHTML = cats.map((c) => {
      const checked = !S.off.has(c.key);
      return `<button type="button" class="mpart-row${checked ? ' on' : ''}" data-key="${esc(c.key)}">
        <div><b>${esc(c.label)}</b><small>${c.count ? `${c.count} 项资源` : '同步替换'}</small></div>
        <span class="mpart-sw" aria-hidden="true"></span>
      </button>`;
    }).join('');
    qa('.mpart-row', q('#mPartsList')).forEach((row) => {
      row.addEventListener('click', () => {
        const key = row.dataset.key;
        togglePart(key, S.off.has(key));        // 和电脑版一样：边框和进化点插图这类有关联的一起开关
        renderPreview();
        syncPartsUI();
      });
    });
  }

  function decorateListButtons() {
    if (!isMob()) return;
    qa('#grid .skin').forEach((card) => {
      if (q('.m-row-cta', card)) return;
      const id = card.dataset.id;
      const hasPlanTag = !!q('.tag-plan', card);
      if (hasPlanTag) {
        const sub = q('.sub', card);
        if (sub && !q('.m-plan-pill', sub)) sub.appendChild(el('<span class="m-plan-pill">方案中</span>'));
      }
      const lbl = S.a === id ? '当前原皮' : S.b === id ? '目标 ✓' : (S.active === 'a' ? '选为原皮' : '选为目标');
      card.appendChild(el(`<span class="m-row-cta">${lbl}</span>`));
    });
  }

  function syncDockApply() {
    const origGo = q('#btnApply');
    const go = q('#mBtnGo');
    if (!origGo || !go) return;
    go.disabled = origGo.disabled;
    const t = q('#mbarApplyText')?.textContent || '一键替换';
    go.textContent = t;
    syncDockPlan();
  }

  function openPartsSheet(open) {
    partsMask.hidden = !open;
    if (open) { syncArts(); syncPartsUI(); q('.mparts-sheet', partsMask).scrollTop = 0; }
  }

  // ---------------------------------------------------------------- 事件绑定
  q('#mSlotA').addEventListener('click', () => setActive('a'));
  q('#mSlotB').addEventListener('click', () => setActive('b'));
  if (viewBtn) viewBtn.addEventListener('click', () => {
    listMode = !listMode;
    putPref(VIEW_KEY, listMode ? 'list' : 'grid');
    applyViewMode();
    decorateListButtons();
  });
  q('#mBtnParts').addEventListener('click', () => openPartsSheet(true));
  q('#mLook').addEventListener('click', () => openPartsSheet(true));
  q('#mDockPlan').addEventListener('click', () => { setTab('plan'); window.scrollTo(0, 0); });
  window.addEventListener('scroll', syncStuck, { passive: true });
  q('#mPartsClose').addEventListener('click', () => openPartsSheet(false));
  q('#mPartsDone').addEventListener('click', () => openPartsSheet(false));
  partsMask.addEventListener('click', (e) => { if (e.target === partsMask) openPartsSheet(false); });
  q('#mPartsAll').addEventListener('click', () => {
    S.off.clear();
    renderPicker();
    syncPartsUI();
  });
  q('#mBtnAdd').addEventListener('click', () => { const b = q('#pAdd'); if (b && !b.disabled) b.click(); });
  q('#mBtnGo').addEventListener('click', () => { const b = q('#btnApply'); if (b && !b.disabled) b.click(); });

  // ---------------------------------------------------------------- 无侵入钩子包装
  const wrap = (name, afterFn) => {
    const orig = window[name];
    if (typeof orig !== 'function') return;
    window[name] = function (...args) {
      const r = orig.apply(this, args);
      if (isMob()) afterFn(...args);
      return r;
    };
  };

  wrap('renderPicker', () => { syncStepPair(); syncPartsUI(); });
  wrap('renderGrid', decorateListButtons);
  wrap('renderActions', syncDockApply);
  wrap('renderMbar', () => { syncDockPlan(); syncDockApply(); });        // 主按钮的字在 renderMbar 里才更新
  wrap('renderRightPanel', () => {                                       // 哪些页用得了要读到状态才知道
    const g = GROUPS.find((x) => x[2].includes(S.tab || 'skin'));
    if (g && g[2].filter(usable).join() !== subKeys) renderSubTabs();
  });
  wrap('setActive', () => { syncStepPair(); decorateListButtons(); });
  wrap('setTab', () => { renderSubTabs(); syncDockApply(); syncStuck(); });

  // 修正手机端 scrollToEl：给粘性顶栏留出安全高度，防止 ①→② 分步框被顶栏截住
  const origScrollToEl = window.scrollToEl;
  if (typeof origScrollToEl === 'function') {
    window.scrollToEl = function (target) {
      if (!isMob()) return origScrollToEl.apply(this, arguments);
      setTimeout(() => {
        if (!target) return;
        const barH = (q('.topbar')?.offsetHeight || 54) + 10;
        const y = Math.max(0, window.scrollY + target.getBoundingClientRect().top - barH);
        window.scrollTo({ top: y, behavior: 'auto' });
      }, 30);
    };
  }

  // 手机端留在统一的 ①→② 界面，不再跳去隐藏的旧 review 页
  const origSetMStep = window.setMStep;
  if (typeof origSetMStep === 'function') {
    window.setMStep = function (step) {
      if (isMob() && step === 'review') {
        syncStepPair();
        syncPartsUI();
        return origSetMStep.call(this, 'pick');
      }
      return origSetMStep.apply(this, arguments);
    };
  }

  // 接管安卓返回键：优先关闭部位抽屉
  const origBack = window.svBack;
  if (typeof origBack === 'function') {
    window.svBack = function () {
      if (!partsMask.hidden) { openPartsSheet(false); return true; }
      return origBack.apply(this, arguments);
    };
  }

  // 窗口在 720px 上下切换时刷新状态
  matchMedia('(max-width: 720px)').addEventListener('change', () => {
    applyViewMode();
    if (isMob()) {
      syncStepPair();
      syncPartsUI();
      decorateListButtons();
      renderSubTabs();
      syncDockApply();
    } else {
      openPartsSheet(false);
    }
  });

  // ---------------------------------------------------------------- 初始化
  applyViewMode();
  if (isMob()) {
    syncStepPair();
    syncPartsUI();
    decorateListButtons();
    renderSubTabs();
    syncDockApply();
  }
})();
