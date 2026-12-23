'use strict';
/* app-park.js：乐园小人。
   2026-12-21 从原来 6400 多行的 app.js 按原顺序拆出（纯搬家）。几个文件按 index.html 里的顺序加载，
   共用全局函数和变量（普通脚本，不是 ES 模块，cinema.js / mobile.js 照旧直接调用）。
   加载时就会执行的语句只能用到它前面（同一个或更早的文件里）定义的东西。 */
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
let avatarOn = null, avatarSeq = 0;       // 换游戏目录后会再初始化一次：先解绑上一次的按钮，不然点一下算两下
async function avatarInit() {
  const seq = ++avatarSeq;
  const sel = $('#avatarSlot'), src = $('#avatarSrc'), dst = $('#avatarDst');
  if (!sel || !src || !dst) return;
  try {
    const d = await api('/api/avatar');
    if (seq !== avatarSeq) return;         // 等的时候又换了目录：这份是旧的
    AVATAR.slots = d.slots || [];
    AVATAR.costumes = d.costumes || [];
    AVATAR.thumbs = d.thumbs || {};
    AVATAR.list = (d.list || []).map((x) => [x[0], x[1], x[2]]);
    AVATAR.tops = d.tops || [];
    AVATAR.emotes = d.emotes || [];
    AVATAR.dedicated = d.dedicated || [];
    AVATAR.intl = !!d.intl;
  } catch (e) { fail(e); return; }
  if (avatarOn) avatarOn.abort();
  avatarOn = new AbortController();
  const once = { signal: avatarOn.signal };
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
  sel.addEventListener('change', fill, once);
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
  }, once);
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
    $('#morphTopSearch').addEventListener('input', paintTops, once);
    paintTops(); paintCos(); paintEmo(); paintDed(); paintText();
    $('#morphAdd').addEventListener('click', () => {
      if (!MP.top || !MP.cos) return;
      add('morph', MP.top, `${MP.cos}:${MP.col || 1}`);
    }, once);
    $('#emoteAdd').addEventListener('click', () => {
      if (!MP.emo || !MP.ded) return;
      add('emote', MP.emo, MP.ded);
    }, once);
  }
  $('#avatarPartAdd').addEventListener('click', () => add(sel.value, src.value, dst.value), once);
  $('#morphOpen').addEventListener('click', () => setTab('morph'), once);
  $('#morphBack').addEventListener('click', () => setTab('avatar'), once);
  // 只重新替换乐园小人这一组，其它替换保持游戏里现在的样子
  $('#avatarApplyOnly').addEventListener('click', async () => {
    try {
      const d = await api('/api/groups');
      if (!(d.groups || []).some((g) => g.key === 'avatar')) { toast('info', '乐园小人', '还没有乐园小人的替换，也没有要取消的。'); return; }
      await runOrWait('apply', { groups: ['avatar'] });
    } catch (e) { fail(e); }
  }, once);
  $('#avatarClear').addEventListener('click', async () => {
    const was = AVATAR.list;
    if (!was.length) return;
    const put = async (list) => { AVATAR.list = list; avatarRender(); try { onState(await api('/api/avatar', { list })); } catch (e) { fail(e); } };
    await put([]);
    undoToast('已全部清空', `${was.length} 处乐园小人`, () => put(was));
  }, once);
  avatarRender();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', avatarInit); else avatarInit();
