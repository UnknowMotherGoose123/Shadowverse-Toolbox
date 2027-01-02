'use strict';
/* app-record.js：场景扩展 →「战绩」：三视图自由切换（仪表盘 / 双栏战报 / 卡组画廊）+ 国服天梯分职业 CR 分走势图。
   记录只存在本机，由记牌器的补丁提供（后台 server_record.py、battlestats.py）。 */
const REC_KINDS = {
  11: '双选竞技场', 21: '大奖赛', 31: '官方赛事', 32: '官方赛事', 102: '天梯', 103: '新手对战',
  201: '房间对战', 202: '淘汰赛', 203: '训练赛', 204: '广场赛',
  205: '庆典对战', 206: '庆典对战', 207: '乐园对战', 208: '公会对战', 209: '乐园对战',
};
const REC_DAYS = { today: 0, week: 6, month: 29 };
const REC_CLS = {
  1: { name: '精灵', color: 'var(--c1)', glyph: 'M12 3c4 3 6 7 6 11a6 6 0 1 1-12 0c0-4 2-8 6-11zm0 5v10' },
  2: { name: '皇家护卫', color: 'var(--c2)', glyph: 'M4 17l2-9 6 4 6-4 2 9H4zm2 3h12' },
  3: { name: '巫师', color: 'var(--c3)', glyph: 'M12 3l2.6 6.4L21 12l-6.4 2.6L12 21l-2.6-6.4L3 12l6.4-2.6L12 3z' },
  4: { name: '龙族', color: 'var(--c4)', glyph: 'M5 18c2-6 5-11 12-13-1 5-3 7-1 10-3 1-5 2-6 4l-5-1z' },
  5: { name: '梦魇', color: 'var(--c5)', glyph: 'M15 4a7 7 0 1 0 5 12 6 6 0 1 1-5-12z' },
  6: { name: '主教', color: 'var(--c6)', glyph: 'M12 3v18M6 9h12M8 19h8' },
  7: { name: '超越者', color: 'var(--c7)', glyph: 'M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zm0 4v10' },
  0: { name: '中立', color: 'var(--c0)', glyph: 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z' },
};

const REC_STATE = {
  view: 'A',
  kind: 'pvp',
  range: 'all',
  cls: 'all',
  sort: 'n',
  crCls: 0,
  openDeck: null,
  selDeck: null,
};
try {
  const saved = localStorage.getItem('svRecView');
  if (saved === 'A' || saved === 'B' || saved === 'C') REC_STATE.view = saved;
} catch (e) { /* 忽略本地存储不可用 */ }

let recCrCharts = {};

/* 人机：剧情、练习、教学、解谜、探索等（游戏的 BattleType 里 1001～1009 和两种试用） */
function recPve(kind) { return (kind >= 1001 && kind <= 1009) || kind === 9996 || kind === 9997; }
function recKind(kind) { return recPve(kind) ? '练习、剧情' : REC_KINDS[kind] || '其它对战'; }
function recRate(w, n) { return n ? `${(w / n * 100).toFixed(1).replace(/\.0$/, '')}%` : '—'; }
function recFrom(range) {
  if (!(range in REC_DAYS)) return 0;
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - REC_DAYS[range]);
  return d / 1000;
}
function recCrGrade(cr) {
  if (cr >= 2000) return { key: 'beyond', label: 'Beyond 超凡', short: 'Beyond' };
  if (cr >= 1800) return { key: 'ultimate', label: 'Ultimate 究极', short: 'Ultimate' };
  if (cr >= 1650) return { key: 'upperepic', label: 'UpperEpic 史诗+', short: 'Epic+' };
  return { key: 'epic', label: 'Epic 史诗', short: 'Epic' };
}
function recFmtTime(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const hh = String(d.getHours()).padStart(2, '0'), mm = String(d.getMinutes()).padStart(2, '0');
  if (d.toDateString() === now.toDateString()) return `今天 ${hh}:${mm}`;
  return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm}`;
}
function recFmtDateShort(ts) {
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}
function recRateColor(w, n) {
  if (!n) return 'var(--text3)';
  const r = w / n;
  return r >= 0.6 ? 'var(--ok)' : r >= 0.5 ? 'var(--rec-au-text)' : 'var(--rec-bad)';
}
function recClsInfo(cls) { return REC_CLS[cls] || REC_CLS[0]; }
function recClsSvg(cls, size) {
  const ci = recClsInfo(cls), sz = size || 18;
  return `<svg width="${sz}" height="${sz}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ci.glyph}"/></svg>`;
}
function recDeltaHtml(delta, suffix) {
  const sf = suffix || '';
  if (!delta) return `<span class="rec-delta flat rec-num">0${esc(sf)}</span>`;
  return `<span class="rec-delta ${delta > 0 ? 'up' : 'dn'} rec-num">${delta > 0 ? '+' : ''}${delta}${esc(sf)}</span>`;
}
function recDeckName(d) { return d && d.name ? d.name : (d && d.cls ? '没起名的卡组' : '没读到卡组的对局'); }
function recDeckKey(d) { return `${d && d.pick ? 'P' : 'N'}|${(d && d.cls) || 0}|${(d && (d.name || d.code)) || ''}`; }
function recRingSvg(w, n, size, stroke) {
  const sz = size || 76, st = stroke || 7, r = (sz - st) / 2, c = 2 * Math.PI * r;
  const pct = n ? w / n : 0, fs = sz >= 86 ? 20 : 15;
  return `<svg width="${sz}" height="${sz}" viewBox="0 0 ${sz} ${sz}" class="rec-ring" aria-hidden="true">
    <circle cx="${sz / 2}" cy="${sz / 2}" r="${r}" fill="none" stroke="var(--rec-surface-hi)" stroke-width="${st}"/>
    <circle cx="${sz / 2}" cy="${sz / 2}" r="${r}" fill="none" stroke="${recRateColor(w, n)}" stroke-width="${st}"
      stroke-linecap="round" stroke-dasharray="${(c * pct).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 ${sz / 2} ${sz / 2})"/>
    <text x="50%" y="50%" dy="0.35em" text-anchor="middle" fill="var(--text)" font-size="${fs}" font-weight="800" class="rec-num">${recRate(w, n)}</text>
  </svg>`;
}

function recNote(r) {
  const how = '关掉游戏后在这里点一下，工具会重新替换一次。';
  if (r.stage === 'nogame') return ['先选好游戏目录。', ''];
  if (r.stage === 'intl') return ['国际服暂时记不了战绩，下面是以前在国服记下的。', ''];
  if (r.stage === 'install') return [`战绩靠记牌器来记，记牌器还没装进游戏。${how}装好以后打的对局才会记。`, '装上记牌器'];
  if (r.stage === 'partial') return [`游戏里装的是旧版记牌器，还记不到输赢或 CR 分。${how}更新以后打的对局才会记。`, '更新记牌器'];
  return [r.phone ? '手机上只在记牌器小窗开着时记录。' : '', ''];
}

/* 聚合统计：兼容 6 元素（旧无 CR）与 9 元素（含 CR：cb, ca, cg） */
function recCompute(data) {
  const from = recFrom(REC_STATE.range);
  const filtered = [];
  const crByCls = new Map();
  const decks = data.decks || [];
  const allGames = data.games || [];
  const allKindsSet = new Set();
  const allClsSet = new Set();

  for (const d of decks) {
    if (d && d.cls) allClsSet.add(d.cls);
  }
  for (let idx = 0; idx < allGames.length; idx++) {
    const g = allGames[idx];
    const t = g[0], di = g[1], win = g[2], type = g[3], first = g[4], turn = g[5] || 0;
    const crB = g.length > 6 ? (g[6] || 0) : 0;
    const crA = g.length > 7 ? (g[7] || 0) : 0;
    const grade = g.length > 8 ? (g[8] || 0) : 0;
    allKindsSet.add(recKind(type));
    if (t < from) continue;
    const deck = decks[di] || { name: '', cls: 0, clsName: '', pick: false, code: '' };
    if (crA > 0 && deck.cls) {
      if (!crByCls.has(deck.cls)) crByCls.set(deck.cls, []);
      crByCls.get(deck.cls).push({ idx, t, di, deck, w: win, first, turn, crB, crA, delta: crB > 0 ? crA - crB : 0, grade });
    }
    if (REC_STATE.kind === 'pvp' ? recPve(type) : (REC_STATE.kind !== 'all' && recKind(type) !== REC_STATE.kind)) continue;
    if (REC_STATE.cls !== 'all' && String(deck.cls) !== String(REC_STATE.cls)) continue;
    filtered.push({ idx, t, di, w: win, type, first, turn, crB, crA, delta: (crA > 0 && crB > 0) ? (crA - crB) : null, grade, deck });
  }

  // 保证时间倒序用于展示，同秒/日志补记的多局按原始顺序（idx 小者更新）兜底；CR 折线翻为从旧到新
  filtered.sort((a, b) => b.t - a.t || a.idx - b.idx);
  for (const arr of crByCls.values()) arr.sort((a, b) => a.t - b.t || b.idx - a.idx);
  const crClasses = [...crByCls.entries()].sort((a, b) => b[1].length - a[1].length).map((e) => e[0]);
  if (REC_STATE.cls !== 'all' && crByCls.has(Number(REC_STATE.cls))) REC_STATE.crCls = Number(REC_STATE.cls);
  else if (crClasses.length && !crByCls.has(REC_STATE.crCls)) REC_STATE.crCls = crClasses[0];

  let n = filtered.length, w = 0, fn = 0, fw = 0, sn = 0, sw = 0, turnSum = 0;
  const byDeck = new Map(), byCls = new Map();
  for (const g of filtered) {
    w += g.w; turnSum += g.turn;
    if (g.first) { fn++; fw += g.w; } else { sn++; sw += g.w; }
    let dr = byDeck.get(g.di);
    if (!dr) {
      dr = { di: g.di, key: recDeckKey(g.deck), deck: g.deck, n: 0, w: 0, fn: 0, fw: 0, sn: 0, sw: 0, turnSum: 0, wTurn: 0, lTurn: 0, crDelta: 0, crGames: 0, last: 0, games: [] };
      byDeck.set(g.di, dr);
    }
    dr.n++; dr.w += g.w; dr.turnSum += g.turn;
    if (g.w) dr.wTurn += g.turn; else dr.lTurn += g.turn;
    if (g.first) { dr.fn++; dr.fw += g.w; } else { dr.sn++; dr.sw += g.w; }
    if (g.delta !== null) { dr.crDelta += g.delta; dr.crGames++; }
    dr.last = Math.max(dr.last, g.t);
    dr.games.push(g);
    const ck = g.deck.cls || 0;
    byCls.set(ck, (byCls.get(ck) || 0) + 1);
  }

  let curStreak = 0;
  const curWin = filtered.length ? !!filtered[0].w : true;
  for (const g of filtered) { if (!!g.w === curWin) curStreak++; else break; }
  let maxWinStreak = 0, run = 0;
  for (let i = filtered.length - 1; i >= 0; i--) {
    if (filtered[i].w) { run++; if (run > maxWinStreak) maxWinStreak = run; } else run = 0;
  }

  const rows = [...byDeck.values()];
  if (REC_STATE.sort === 'rate') rows.sort((a, b) => (b.w / b.n) - (a.w / a.n) || b.n - a.n);
  else if (REC_STATE.sort === 'cr') rows.sort((a, b) => (b.crGames > 0) - (a.crGames > 0) || b.crDelta - a.crDelta || b.n - a.n);
  else if (REC_STATE.sort === 'last') rows.sort((a, b) => b.last - a.last);
  else rows.sort((a, b) => b.n - a.n || b.last - a.last);

  return {
    data, filtered, rows, crByCls, crClasses,
    allKinds: [...allKindsSet].sort(),
    allCls: [...allClsSet].sort((a, b) => a - b),
    clsDist: [...byCls.entries()].sort((a, b) => b[1] - a[1]),
    n, w, l: n - w, fn, fw, sn, sw,
    avgTurn: n ? (turnSum / n).toFixed(1) : '—',
    curStreak, curWin, maxWinStreak,
  };
}

function recCrChartHtml(s, opts) {
  const o = opts || {};
  const activeCls = o.clsOverride !== undefined ? o.clsOverride : REC_STATE.crCls;
  const pts = s.crByCls.get(activeCls) || [];
  const titlePrefix = o.titlePrefix || '分职业 CR 分走势';
  if (!s.crClasses.length || !pts.length) {
    return `<div class="rec-card rec-cr-empty">
      <div class="rec-card-head">
        <span class="rec-kicker">${esc(titlePrefix)}</span>
        <span class="rec-chip-muted">等待天梯 CR 记录</span>
      </div>
      <div class="rec-cr-empty-box">
        <b>暂无 CR 分曲线数据</b>
        <span>达到大师段位解锁职业 CR 后，每次天梯结算会自动记录战前 / 战后 CR 分并绘制走势曲线。</span>
      </div>
    </div>`;
  }

  const ci = recClsInfo(activeCls);
  const latest = pts[pts.length - 1];
  const firstCr = pts[0].crB > 0 ? pts[0].crB : pts[0].crA;
  const netCr = latest.crA - firstCr;
  const maxCr = Math.max(firstCr, ...pts.map((p) => p.crA));
  const minCr = Math.min(firstCr, ...pts.map((p) => p.crA));
  const gr = recCrGrade(latest.crA);

  const series = [{ cr: firstCr, isStart: true, t: pts[0].t, deck: pts[0].deck }];
  pts.forEach((p, idx) => series.push(Object.assign({}, p, { cr: p.crA, isStart: false, seq: idx + 1 })));

  const W = o.compact ? 520 : 580, H = o.compact ? 152 : 172;
  const padL = 44, padR = 16, padT = 16, padB = 24;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const span = Math.max(40, maxCr - minCr);
  const yMin = Math.floor((minCr - span * 0.16) / 10) * 10;
  const yMax = Math.ceil((maxCr + span * 0.16) / 10) * 10;
  const ySpan = Math.max(20, yMax - yMin);

  const xy = series.map((p, i) => ({
    x: padL + (series.length === 1 ? plotW / 2 : (i / (series.length - 1)) * plotW),
    y: padT + (1 - (p.cr - yMin) / ySpan) * plotH,
    p,
  }));

  let linePath = `M ${xy[0].x.toFixed(1)} ${xy[0].y.toFixed(1)}`;
  for (let i = 1; i < xy.length; i++) {
    const p0 = xy[i - 1], p1 = xy[i], cx = ((p0.x + p1.x) / 2).toFixed(1);
    linePath += ` C ${cx} ${p0.y.toFixed(1)}, ${cx} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
  }
  const areaPath = `${linePath} L ${xy[xy.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)} L ${xy[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

  const yTicks = [yMin, Math.round((yMin + yMax) / 2), yMax];
  const gradeLines = [{ v: 1650, name: 'Epic+' }, { v: 1800, name: 'Ultimate' }, { v: 2000, name: 'Beyond' }]
    .filter((gl) => gl.v > yMin + 8 && gl.v < yMax - 8);

  const gradId = `recCrGrad_${activeCls}_${o.compact ? 'c' : 'f'}`;
  const chartId = `recCr_${activeCls}_${Object.keys(recCrCharts).length}`;
  recCrCharts[chartId] = { xy, W, H };

  const clsTabs = !o.clsOverride ? `<div class="rec-cr-tabs">${s.crClasses.map((c) => {
    const cinfo = recClsInfo(c), carr = s.crByCls.get(c), curV = carr[carr.length - 1].crA;
    return `<button type="button" class="rec-pill rec-pill-cls rec-pill-sm${c === activeCls ? ' on' : ''}" data-rec-cr-cls="${c}" style="--cc:${cinfo.color}"><i class="rec-cls-dot"></i><span>${esc(cinfo.name)}</span><b class="rec-num">${curV}</b></button>`;
  }).join('')}</div>` : '';

  const hiDeck = o.highlightDeckIdx !== undefined ? o.highlightDeckIdx : null;
  return `<div class="rec-card rec-cr-card" style="--cc:${ci.color}">
    <div class="rec-cr-glow" aria-hidden="true"></div>
    <div class="rec-cr-inner">
      <div class="rec-cr-top">
        <div class="rec-cr-main">
          <span class="rec-kicker">${esc(o.clsOverride ? `${ci.name} CR 走势` : titlePrefix)}</span>
          <b class="rec-cr-val rec-num">${latest.crA}</b>
          <span class="rec-grade rec-grade-${gr.key}">${esc(gr.label)}</span>
          ${recDeltaHtml(netCr, ' CR')}
        </div>
        <div class="rec-cr-meta rec-num">
          <span>最高 <b>${maxCr}</b></span>
          <span>区间 <b>${pts.length}</b> 局</span>
        </div>
      </div>
      ${clsTabs}
      <div class="rec-cr-wrap" data-rec-cr-chart="${esc(chartId)}">
        <svg viewBox="0 0 ${W} ${H}" class="rec-cr-svg">
          <defs>
            <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="${ci.color}" stop-opacity="0.34"/>
              <stop offset="100%" stop-color="${ci.color}" stop-opacity="0.01"/>
            </linearGradient>
          </defs>
          ${yTicks.map((v) => {
            const y = (padT + (1 - (v - yMin) / ySpan) * plotH).toFixed(1);
            return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--line)" stroke-width="1"/>
              <text x="${padL - 7}" y="${y}" dy="0.35em" text-anchor="end" fill="var(--text3)" font-size="11.5" class="rec-num">${v}</text>`;
          }).join('')}
          ${gradeLines.map((gl) => {
            const y = (padT + (1 - (gl.v - yMin) / ySpan) * plotH).toFixed(1);
            return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--rec-au)" stroke-opacity="0.45" stroke-dasharray="4 4" stroke-width="1"/>
              <text x="${W - padR}" y="${Number(y) - 4}" text-anchor="end" fill="var(--rec-au-text)" font-size="11.5" font-weight="700" opacity="0.9">${esc(gl.name)} ${gl.v}</text>`;
          }).join('')}
          <path d="${areaPath}" fill="url(#${gradId})"/>
          <path d="${linePath}" fill="none" stroke="${ci.color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
          <line class="rec-cr-cross" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" stroke="var(--text2)" stroke-dasharray="3 3" stroke-width="1" opacity="0"/>
          ${xy.map((pt, i) => {
            if (pt.p.isStart) return `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="3" fill="var(--text3)"/>`;
            const isHi = hiDeck !== null && pt.p.di === hiDeck;
            const fill = pt.p.w ? 'var(--ok)' : 'var(--rec-bad)';
            const rad = i === xy.length - 1 ? 4.8 : (isHi ? 4.2 : 3.2);
            return `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="${rad}" fill="${fill}" stroke="var(--bg0)" stroke-width="1.5"/>`;
          }).join('')}
          <text x="${padL}" y="${H - 4}" text-anchor="start" fill="var(--text3)" font-size="11.5" class="rec-num">${esc(recFmtDateShort(pts[0].t))}</text>
          <text x="${W - padR}" y="${H - 4}" text-anchor="end" fill="var(--text3)" font-size="11.5" class="rec-num">${esc(recFmtDateShort(latest.t))}（最新）</text>
        </svg>
        <div class="rec-cr-tip"></div>
      </div>
    </div>
  </div>`;
}

function recFilterBarHtml(s) {
  const kinds = [['pvp', '真人对战'], ['all', '全部模式']].concat(s.allKinds.filter((k) => k !== '练习、剧情').map((k) => [k, k]));
  const ranges = [['all', '全部时间'], ['today', '今天'], ['week', '近 7 天'], ['month', '近 30 天']];
  const sumText = s.n ? `共 ${s.n} 局 · ${s.w} 胜 ${s.l} 负 · 胜率 ${recRate(s.w, s.n)}` : '';
  return `<div class="rec-filters">
    <div class="rec-filter-grp">
      ${kinds.map(([v, t]) => `<button type="button" class="rec-pill${REC_STATE.kind === v ? ' on' : ''}" data-rec-kind="${esc(v)}">${esc(t)}</button>`).join('')}
      <span class="rec-sep" aria-hidden="true"></span>
      ${ranges.map(([v, t]) => `<button type="button" class="rec-pill rec-pill-gold${REC_STATE.range === v ? ' on' : ''}" data-rec-range="${esc(v)}">${esc(t)}</button>`).join('')}
    </div>
    <div class="rec-filter-grp">
      ${s.allCls.length > 1 ? `<button type="button" class="rec-pill${REC_STATE.cls === 'all' ? ' on' : ''}" data-rec-cls="all">全职业</button>`
        + s.allCls.map((c) => {
          const ci = recClsInfo(c);
          return `<button type="button" class="rec-pill rec-pill-cls${String(REC_STATE.cls) === String(c) ? ' on' : ''}" data-rec-cls="${c}" style="--cc:${ci.color}"><i class="rec-cls-dot"></i>${esc(ci.name)}</button>`;
        }).join('') : ''}
      <select id="recSort" class="rec-sort" aria-label="排序方式">
        <option value="n"${REC_STATE.sort === 'n' ? ' selected' : ''}>按场次排序</option>
        <option value="rate"${REC_STATE.sort === 'rate' ? ' selected' : ''}>按胜率排序</option>
        <option value="cr"${REC_STATE.sort === 'cr' ? ' selected' : ''}>按上分排序</option>
        <option value="last"${REC_STATE.sort === 'last' ? ' selected' : ''}>按最近使用</option>
      </select>
      <span class="rec-sum rec-num" id="recSum"${sumText ? '' : ' hidden'}>${esc(sumText)}</span>
    </div>
  </div>`;
}

function recWlDotsHtml(games, limit) {
  return `<div class="rec-wl-dots">${games.slice(0, limit).reverse().map((g) => `<span class="rec-wl-dot ${g.w ? 'w' : 'l'}">${g.w ? '胜' : '负'}</span>`).join('')}</div>`;
}

function recGameLogHtml(games, limit) {
  if (!games.length) return '<div class="rec-empty-sm">暂无单局记录</div>';
  return `<div class="rec-glog-grid">${games.slice(0, limit).map((g) => `<div class="rec-glog-item">
    <div class="rec-glog-l">
      <span class="rec-wl-tag ${g.w ? 'w' : 'l'}">${g.w ? '胜' : '负'}</span>
      <span class="rec-turn-tag">${g.first ? '先手' : '后手'}</span>
      <span class="rec-num">${g.turn}T</span>
      <span class="rec-glog-kind">${esc(recKind(g.type))}</span>
    </div>
    <div class="rec-glog-r">
      ${g.crA > 0 ? `<span class="rec-num rec-glog-cr">${g.crA}</span>${recDeltaHtml(g.delta)}` : ''}
      <span class="rec-num rec-glog-t">${esc(recFmtTime(g.t))}</span>
    </div>
  </div>`).join('')}</div>`;
}

function recEmptyHtml(s) {
  if (s.data.games.length) {
    return '<div class="rec-empty" id="recList"><b>这个范围里没有对局</b><span>换个对战类型、职业或时间范围看看</span></div>';
  }
  return `<div class="rec-empty" id="recList">
    <div class="rec-empty-ico" aria-hidden="true"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 19h16M7 16V9m5 7V5m5 11v-4"/></svg></div>
    <b>还没有记录</b>
    <span>战绩与天梯 CR 分由记牌器从本地游戏日志自动采集，不会上传。打完一局对战后，这里就会显示各副卡组的胜率与 CR 走势曲线。</span>
  </div>`;
}

function recClsDistHtml(s) {
  return `<div class="rec-card rec-kpi-col">
    <div class="rec-kpi-top"><span class="rec-kicker">职业出场分布</span><span class="rec-num rec-muted">${s.clsDist.length} 个职业</span></div>
    <div class="rec-dist-bar">${s.clsDist.map(([c, cnt]) => `<div style="width:${cnt / s.n * 100}%;background:${recClsInfo(c).color}" title="${esc(recClsInfo(c).name)}：${cnt} 局"></div>`).join('')}</div>
    <div class="rec-dist-leg">${s.clsDist.slice(0, 4).map(([c, cnt]) => {
      const ci = recClsInfo(c);
      return `<span style="--cc:${ci.color}"><i class="rec-cls-dot"></i>${esc(ci.name)} <b class="rec-num">${Math.round(cnt / s.n * 100)}%</b></span>`;
    }).join('')}</div>
  </div>`;
}

function recFsBarsHtml(fn, fw, sn, sw) {
  return `<div class="rec-fs-bars">
    <div><div class="rec-fs-line"><span>先手${fn ? ` (${fn})` : ''}</span><b class="rec-num rec-au">${recRate(fw, fn)}</b></div><div class="rec-bar"><i style="width:${fn ? fw / fn * 100 : 0}%;background:var(--rec-au)"></i></div></div>
    <div><div class="rec-fs-line"><span>后手${sn ? ` (${sn})` : ''}</span><b class="rec-num rec-acc">${recRate(sw, sn)}</b></div><div class="rec-bar"><i style="width:${sn ? sw / sn * 100 : 0}%;background:var(--violet)"></i></div></div>
  </div>`;
}

function recRenderViewA(s) {
  const net = s.w - s.l;
  const dash = s.n ? `<div class="rec-dash">
    <div class="rec-kpi-grid">
      <div class="rec-card rec-kpi-ring">
        ${recRingSvg(s.w, s.n, 74, 7)}
        <div class="rec-kpi-info">
          <span class="rec-kicker">综合胜率</span>
          <b class="rec-kpi-big rec-num">${s.w} 胜 ${s.l} 负</b>
          <span class="rec-kpi-sub rec-num ${net >= 0 ? 'up' : 'dn'}">共 ${s.n} 局 · 净胜 ${net >= 0 ? '+' + net : net}</span>
        </div>
      </div>
      <div class="rec-card rec-kpi-col">
        <div class="rec-kpi-top"><span class="rec-kicker">先手 / 后手</span><span class="rec-num rec-muted">先 ${s.fn} · 后 ${s.sn}</span></div>
        ${recFsBarsHtml(s.fn, s.fw, s.sn, s.sw)}
      </div>
      <div class="rec-card rec-kpi-col">
        <div class="rec-kpi-top"><span class="rec-kicker">近期状态</span><span class="rec-streak ${s.curWin ? 'w' : 'l'} rec-num">${s.curWin ? `${s.curStreak} 连胜` : `${s.curStreak} 连败`}</span></div>
        ${recWlDotsHtml(s.filtered, 9)}
        <div class="rec-kpi-foot rec-num"><span>最高连胜 <b>${s.maxWinStreak}</b></span><span>均 <b>${s.avgTurn}</b> 回合</span></div>
      </div>
      ${recClsDistHtml(s)}
    </div>
    ${recCrChartHtml(s, { compact: false })}
  </div>` : '';

  const list = !s.rows.length ? recEmptyHtml(s) : `<div class="rec-list" id="recList">${s.rows.map((x) => {
    const ci = recClsInfo(x.deck.cls), name = recDeckName(x.deck), isOpen = REC_STATE.openDeck === x.key;
    const pct = x.w / x.n * 100;
    const linkBtn = x.deck.code && !s.data.phone ? `<span>·</span><button type="button" class="rec-link" data-code="${esc(x.deck.code)}" title="在浏览器里打开官方网站的卡组页">看卡组 ↗</button>` : '';
    return `<div class="rec-row${isOpen ? ' open' : ''}" style="--cc:${ci.color}">
      <div class="rec-row-head" data-rec-toggle="${esc(x.key)}">
        <div class="rec-row-deck">
          <div class="rec-cls-badge">${recClsSvg(x.deck.cls, 18)}</div>
          <div class="rec-row-title">
            <div class="rec-row-nm-line">
              <b title="${esc(name)}">${esc(name)}</b>
              ${x.deck.pick ? '<span class="rec-pick-tag">双选</span>' : ''}
              ${x.crGames ? recDeltaHtml(x.crDelta, ' CR') : ''}
            </div>
            <div class="rec-row-sub"><span>${esc(x.deck.clsName || ci.name)}</span><span>·</span><span>最近 ${esc(recFmtDateShort(x.last))}</span><span>·</span><span class="rec-num">均 ${(x.turnSum / x.n).toFixed(1)} 回合</span>${linkBtn}</div>
          </div>
        </div>
        <div class="rec-row-rate">
          <b class="rec-num" style="color:${recRateColor(x.w, x.n)}">${recRate(x.w, x.n)}</b>
          <div class="rec-row-bar">
            <div class="rec-bar"><i style="width:${pct}%;background:linear-gradient(90deg,var(--cc),${recRateColor(x.w, x.n)})"></i></div>
            <span class="rec-num">${x.w} 胜 ${x.n - x.w} 负 <small>/ ${x.n} 局</small></span>
          </div>
        </div>
        <div class="rec-row-fs rec-hide-sm">
          <div><span>先手 </span><b class="rec-num rec-au">${recRate(x.fw, x.fn)} <small>(${x.fn})</small></b></div>
          <div><span>后手 </span><b class="rec-num rec-acc">${recRate(x.sw, x.sn)} <small>(${x.sn})</small></b></div>
        </div>
        <div class="rec-row-dots rec-hide-sm">
          <span class="rec-kicker">近期走势</span>
          ${recWlDotsHtml(x.games, 7)}
        </div>
        <div class="rec-row-chev">${isOpen ? '收起 ▲' : '明细 ▼'}</div>
      </div>
      ${isOpen ? `<div class="rec-row-body">
        <div class="rec-row-body-h">
          <span>最近对局记录${x.crGames ? '（含单局 CR 变化）' : ''}</span>
          <span class="rec-num">胜局均 ${x.w ? (x.wTurn / x.w).toFixed(1) : '—'} 回合 · 负局均 ${(x.n - x.w) ? (x.lTurn / (x.n - x.w)).toFixed(1) : '—'} 回合</span>
        </div>
        ${recGameLogHtml(x.games, 8)}
      </div>` : ''}
    </div>`;
  }).join('')}</div>`;
  return dash + recFilterBarHtml(s) + list;
}

function recRenderViewB(s) {
  if (!s.rows.length) return recFilterBarHtml(s) + recEmptyHtml(s);
  if (!s.rows.some((r) => r.key === REC_STATE.selDeck)) REC_STATE.selDeck = s.rows[0].key;
  const cur = s.rows.find((r) => r.key === REC_STATE.selDeck) || s.rows[0];
  const ci = recClsInfo(cur.deck.cls), curName = recDeckName(cur.deck);
  const strip = `<div class="rec-card rec-strip">
    <div class="rec-strip-l">
      <span>总胜率 <b class="rec-num rec-strip-hi" style="color:${recRateColor(s.w, s.n)}">${recRate(s.w, s.n)}</b></span>
      <span>总战绩 <b class="rec-num">${s.w} 胜 ${s.l} 负</b> <small>(${s.n} 局)</small></span>
      <span>先手 <b class="rec-num rec-au">${recRate(s.fw, s.fn)}</b></span>
      <span>后手 <b class="rec-num rec-acc">${recRate(s.sw, s.sn)}</b></span>
      <span>均回合 <b class="rec-num">${s.avgTurn}</b></span>
    </div>
    <span class="rec-streak ${s.curWin ? 'w' : 'l'} rec-num">${s.curWin ? `${s.curStreak} 连胜` : `${s.curStreak} 连败`} · 最高 ${s.maxWinStreak} 连胜</span>
  </div>`;

  const left = `<div class="rec-b-list" id="recList">${s.rows.map((x) => {
    const xci = recClsInfo(x.deck.cls), xname = recDeckName(x.deck);
    return `<button type="button" class="rec-row rec-b-item${x.key === cur.key ? ' on' : ''}" data-rec-sel="${esc(x.key)}" style="--cc:${xci.color}">
      <div class="rec-cls-badge">${recClsSvg(x.deck.cls, 17)}</div>
      <div class="rec-b-mid">
        <b>${esc(xname)}</b>
        <span class="rec-num">${esc(x.deck.clsName || xci.name)} · ${x.w}胜${x.n - x.w}负${x.crGames ? ` · <em class="${x.crDelta >= 0 ? 'up' : 'dn'}">${x.crDelta >= 0 ? '+' : ''}${x.crDelta} CR</em>` : ''}</span>
      </div>
      <div class="rec-b-r rec-num"><b style="color:${recRateColor(x.w, x.n)}">${recRate(x.w, x.n)}</b><small>均 ${(x.turnSum / x.n).toFixed(1)}T</small></div>
    </button>`;
  }).join('')}</div>`;

  const right = `<div class="rec-b-detail">
    <div class="rec-card rec-b-hero" style="--cc:${ci.color}">
      <div class="rec-b-hero-head">
        <div class="rec-b-hero-l">
          <div class="rec-cls-badge lg">${recClsSvg(cur.deck.cls, 22)}</div>
          <div>
            <div class="rec-row-nm-line"><h3>${esc(curName)}</h3><span class="rec-cls-pill">${esc(cur.deck.clsName || ci.name)}</span>${cur.crGames ? recDeltaHtml(cur.crDelta, ' CR 净贡献') : ''}</div>
            <div class="rec-row-sub">最近对战 ${esc(recFmtTime(cur.last))} · 共记录 ${cur.n} 局 · 均 ${(cur.turnSum / cur.n).toFixed(1)} 回合</div>
          </div>
        </div>
        ${cur.deck.code && !s.data.phone ? `<button type="button" class="rec-pill rec-pill-gold on" data-code="${esc(cur.deck.code)}">看卡组 ↗</button>` : ''}
      </div>
      <div class="rec-b-kpis">
        <div class="rec-mini-box rec-mini-ring">${recRingSvg(cur.w, cur.n, 70, 7)}<div><span class="rec-kicker">卡组胜率</span><b class="rec-num">${cur.w} 胜 ${cur.n - cur.w} 负</b><small class="rec-num">净胜 ${cur.w * 2 - cur.n >= 0 ? '+' : ''}${cur.w * 2 - cur.n}</small></div></div>
        <div class="rec-mini-box">${recFsBarsHtml(cur.fn, cur.fw, cur.sn, cur.sw)}</div>
        <div class="rec-mini-box rec-mini-col"><span class="rec-kicker">对局节奏与手感</span>${recWlDotsHtml(cur.games, 8)}<div class="rec-kpi-foot rec-num"><span>胜均 <b class="up">${cur.w ? (cur.wTurn / cur.w).toFixed(1) : '—'}T</b></span><span>负均 <b class="dn">${(cur.n - cur.w) ? (cur.lTurn / (cur.n - cur.w)).toFixed(1) : '—'}T</b></span></div></div>
      </div>
    </div>
    ${recCrChartHtml(s, { clsOverride: cur.deck.cls, highlightDeckIdx: cur.di, compact: true })}
    <div class="rec-card rec-glog-card">
      <div class="rec-row-body-h"><span>「${esc(curName)}」最近对局记录</span><span class="rec-muted">当前筛选区间</span></div>
      ${recGameLogHtml(cur.games, 8)}
    </div>
  </div>`;
  return strip + recFilterBarHtml(s) + `<div class="rec-b-grid">${left}${right}</div>`;
}

function recRenderViewC(s) {
  const hero = s.n ? `<div class="rec-dash">
    <div class="rec-card rec-c-hero">
      <div class="rec-c-hero-top">
        <div class="rec-c-hero-l">
          ${recRingSvg(s.w, s.n, 86, 8)}
          <div>
            <span class="rec-kicker rec-acc">当前区间综合表现</span>
            <b class="rec-c-big rec-num">${s.w} 胜 ${s.l} 负</b>
            <div class="rec-row-sub"><span>共 ${s.n} 局</span><span>·</span><span>均 ${s.avgTurn}T</span><span>·</span><b class="${s.curWin ? 'up' : 'dn'}">${s.curWin ? `${s.curStreak} 连胜` : `${s.curStreak} 连败`}</b></div>
          </div>
        </div>
        <div class="rec-c-hero-r"><span class="rec-kicker">最近 8 局手感</span>${recWlDotsHtml(s.filtered, 8)}</div>
      </div>
      <div class="rec-c-hero-bot">
        ${recFsBarsHtml(s.fn, s.fw, s.sn, s.sw)}
        <div class="rec-dist-bar">${s.clsDist.map(([c, cnt]) => `<div style="width:${cnt / s.n * 100}%;background:${recClsInfo(c).color}" title="${esc(recClsInfo(c).name)}：${cnt} 局"></div>`).join('')}</div>
      </div>
    </div>
    ${recCrChartHtml(s, { compact: false })}
  </div>` : '';

  if (!s.rows.length) return hero + recFilterBarHtml(s) + recEmptyHtml(s);
  if (!s.rows.some((r) => r.key === REC_STATE.selDeck)) REC_STATE.selDeck = s.rows[0].key;
  const sel = s.rows.find((r) => r.key === REC_STATE.selDeck) || s.rows[0];
  const cards = `<div class="rec-c-grid" id="recList">${s.rows.map((x) => {
    const ci = recClsInfo(x.deck.cls), name = recDeckName(x.deck), on = sel && sel.key === x.key;
    return `<div class="rec-row rec-c-card${on ? ' on' : ''}" data-rec-sel="${esc(x.key)}" style="--cc:${ci.color}">
      <div class="rec-c-glow" aria-hidden="true"></div>
      <div class="rec-c-top">
        <div class="rec-row-deck">
          <div class="rec-cls-badge">${recClsSvg(x.deck.cls, 18)}</div>
          <div class="rec-row-title"><b>${esc(name)}</b><div class="rec-row-sub"><span>${esc(x.deck.clsName || ci.name)} · ${esc(recFmtDateShort(x.last))}</span>${x.crGames ? recDeltaHtml(x.crDelta, ' CR') : ''}</div></div>
        </div>
        <div class="rec-c-rate rec-num"><b style="color:${recRateColor(x.w, x.n)}">${recRate(x.w, x.n)}</b><small>${x.w}胜 ${x.n - x.w}负</small></div>
      </div>
      <div class="rec-c-fs">${recFsBarsHtml(x.fn, x.fw, x.sn, x.sw)}</div>
      <div class="rec-c-foot">
        ${recWlDotsHtml(x.games, 6)}
        <div class="rec-c-foot-r">
          <span class="rec-num rec-muted">均 ${(x.turnSum / x.n).toFixed(1)}T</span>
          ${x.deck.code && !s.data.phone ? `<button type="button" class="rec-link" data-code="${esc(x.deck.code)}" title="在浏览器里打开官方网站的卡组页">看卡组 ↗</button>` : ''}
        </div>
      </div>
    </div>`;
  }).join('')}</div>`;
  const drawer = `<div class="rec-card rec-glog-card">
    <div class="rec-row-body-h"><span>「${esc(recDeckName(sel.deck))}」最近对局记录</span><span class="rec-num">胜局均 ${sel.w ? (sel.wTurn / sel.w).toFixed(1) : '—'} 回合 · 负局均 ${(sel.n - sel.w) ? (sel.lTurn / (sel.n - sel.w)).toFixed(1) : '—'} 回合</span></div>
    ${recGameLogHtml(sel.games, 6)}
  </div>`;
  return hero + recFilterBarHtml(s) + cards + drawer;
}

function recBindCrHover() {
  document.querySelectorAll('[data-rec-cr-chart]').forEach((wrap) => {
    const cfg = recCrCharts[wrap.dataset.recCrChart];
    if (!cfg) return;
    const svg = wrap.querySelector('svg'), tip = wrap.querySelector('.rec-cr-tip'), cross = wrap.querySelector('.rec-cr-cross');
    const showAt = (clientX) => {
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      const mx = ((clientX - rect.left) / rect.width) * cfg.W;
      let best = cfg.xy[0], bestDist = Infinity;
      for (const item of cfg.xy) {
        const dist = Math.abs(item.x - mx);
        if (dist < bestDist) { bestDist = dist; best = item; }
      }
      cross.setAttribute('x1', best.x.toFixed(1));
      cross.setAttribute('x2', best.x.toFixed(1));
      cross.setAttribute('opacity', '0.7');
      const p = best.p;
      if (p.isStart) {
        tip.innerHTML = `<div class="rec-tip-h"><b>区间起始 CR</b></div><div class="rec-num rec-tip-big">${p.cr}</div><div class="rec-muted">${esc(recFmtTime(p.t))} 之前</div>`;
      } else {
        tip.innerHTML = `<div class="rec-tip-h"><b>${esc(recDeckName(p.deck))}</b><span class="rec-wl-tag ${p.w ? 'w' : 'l'}">${p.w ? '胜' : '负'}</span></div>
          <div class="rec-tip-cr rec-num"><span>${p.crB || p.crA} →</span><b>${p.crA}</b>${recDeltaHtml(p.delta)}</div>
          <div class="rec-tip-f"><span>${p.first ? '先手' : '后手'} · ${p.turn} 回合</span><span class="rec-num">${esc(recFmtTime(p.t))}</span></div>`;
      }
      const px = (best.x / cfg.W) * rect.width, py = (best.y / cfg.H) * rect.height;
      const flipLeft = px > rect.width * 0.56;
      tip.style.left = flipLeft ? `${Math.max(4, px - 208)}px` : `${Math.min(Math.max(4, rect.width - 196), px + 14)}px`;
      tip.style.top = `${Math.max(4, Math.min(Math.max(4, rect.height - 82), py - 24))}px`;
      tip.classList.add('show');
    };
    wrap.addEventListener('mousemove', (e) => showAt(e.clientX));
    wrap.addEventListener('click', (e) => showAt(e.clientX));
    wrap.addEventListener('touchstart', (e) => { if (e.touches && e.touches[0]) showAt(e.touches[0].clientX); }, { passive: true });
    wrap.addEventListener('mouseleave', () => { cross.setAttribute('opacity', '0'); tip.classList.remove('show'); });
  });
}

function renderRecord() {
  const r = S.record;
  if (!r) return;
  const [note, btn] = recNote(r);
  $('#recNote').hidden = !note;
  $('#recNoteText').textContent = note;
  $('#recInstall').hidden = !btn;
  $('#recInstall').textContent = btn;
  $('#recInstall').disabled = !!(S.state && (S.state.task || S.state.game.pending));
  $('#recClear').disabled = !(r.games && r.games.length);
  const badge = $('#recBadge');
  if (badge) {
    badge.hidden = !(r.games && r.games.length);
    badge.textContent = r.games && r.games.length ? `本机共 ${r.games.length} 局` : '';
  }
  document.querySelectorAll('#recViewSeg [data-rec-view]').forEach((b) => {
    b.classList.toggle('on', b.dataset.recView === REC_STATE.view);
  });

  recCrCharts = {};
  const s = recCompute(r);
  const root = $('#recRoot');
  if (!root) return;
  root.innerHTML = REC_STATE.view === 'B' ? recRenderViewB(s) : REC_STATE.view === 'C' ? recRenderViewC(s) : recRenderViewA(s);
  recBindCrHover();
}

async function openRecord(silent) {
  S.recAt = Date.now();
  let data;
  try { data = await api('/api/tracker/record'); } catch (e) { if (!silent) fail(e); return; }
  const sig = JSON.stringify(data);
  if (silent && S.record && sig === S.recSig) return;
  S.record = data;
  S.recSig = sig;
  renderRecord();
}

/* 停在这一页时隔十几秒重读一次：数据有变化才重绘，避免打断下拉框和悬停提示 */
function recTick() { if (S.tab === 'record' && Date.now() - (S.recAt || 0) > 12000) openRecord(true); }

$('#recViewSeg').addEventListener('click', (e) => {
  const b = e.target.closest('[data-rec-view]');
  if (!b) return;
  REC_STATE.view = b.dataset.recView;
  try { localStorage.setItem('svRecView', REC_STATE.view); } catch (err) { /* 忽略 */ }
  renderRecord();
});
$('#recInstall').addEventListener('click', async () => {
  $('#recInstall').disabled = true;
  try { await api('/api/tracker/install', { on: true }); } catch (e) { fail(e); }
  openRecord();
});
$('#recRoot').addEventListener('click', (e) => {
  const code = e.target.closest('[data-code]');
  if (code) { e.stopPropagation(); api('/api/open', { what: 'deck', code: code.dataset.code }).catch(fail); return; }
  const cr = e.target.closest('[data-rec-cr-cls]');
  if (cr) { REC_STATE.crCls = Number(cr.dataset.recCrCls); renderRecord(); return; }
  const k = e.target.closest('[data-rec-kind]');
  if (k) { REC_STATE.kind = k.dataset.recKind; renderRecord(); return; }
  const rg = e.target.closest('[data-rec-range]');
  if (rg) { REC_STATE.range = rg.dataset.recRange; renderRecord(); return; }
  const c = e.target.closest('[data-rec-cls]');
  if (c) { REC_STATE.cls = c.dataset.recCls; renderRecord(); return; }
  const tg = e.target.closest('[data-rec-toggle]');
  if (tg) { const id = tg.dataset.recToggle; REC_STATE.openDeck = REC_STATE.openDeck === id ? null : id; renderRecord(); return; }
  const sl = e.target.closest('[data-rec-sel]');
  if (sl) { REC_STATE.selDeck = sl.dataset.recSel; renderRecord(); }
});
$('#recRoot').addEventListener('change', (e) => {
  if (e.target.id === 'recSort') { REC_STATE.sort = e.target.value; renderRecord(); }
});
$('#recClear').addEventListener('click', async () => {
  if (!S.record || !S.record.games.length) return;
  if (!confirm(`清空全部 ${S.record.games.length} 局战绩？\n清空后找不回来。`)) return;
  try { S.record = await api('/api/tracker/record/clear', {}); S.recSig = JSON.stringify(S.record); renderRecord(); } catch (e) { fail(e); }
});
