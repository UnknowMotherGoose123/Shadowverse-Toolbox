'use strict';
/* app-record.js：场景扩展 →「战绩」：按卡组看胜率（2026-12-31，后台 server_record.py）。记录只存在本机，由记牌器的补丁提供。 */
const REC_KINDS = { 11: '双选竞技场', 21: '大奖赛', 31: '官方赛事', 32: '官方赛事', 102: '天梯', 103: '新手对战', 201: '房间对战', 202: '淘汰赛', 203: '训练赛', 204: '广场赛',
  205: '庆典对战', 206: '庆典对战', 207: '乐园对战', 208: '公会对战', 209: '乐园对战' };
const REC_DAYS = { today: 0, week: 6, month: 29 };
/* 人机：剧情、练习、教学、解谜、探索等（游戏的 BattleType 里 1001～1009 和两种试用） */
function recPve(kind) { return (kind >= 1001 && kind <= 1009) || kind === 9996 || kind === 9997; }
function recKind(kind) { return recPve(kind) ? '练习、剧情' : REC_KINDS[kind] || '其它对战'; }
function recRate(w, n) { return n ? `${(w / n * 100).toFixed(1).replace(/\.0$/, '')}%` : '—'; }

/* 按卡组汇总：[{deck, n, w, fn, fw, sn, sw, last}]，局数多的在前。kind：'pvp' 真人对战 / 'all' / 某一种；from：从哪一刻开始 */
function recSum(data, kind, from) {
  const by = new Map();
  for (const [t, d, win, type, first] of data.games) {
    if (t < from || (kind === 'pvp' ? recPve(type) : kind !== 'all' && recKind(type) !== kind)) continue;
    const r = by.get(d) || { deck: data.decks[d], n: 0, w: 0, fn: 0, fw: 0, sn: 0, sw: 0, last: 0 };
    r.n += 1; r.w += win;
    if (first) { r.fn += 1; r.fw += win; } else { r.sn += 1; r.sw += win; }
    r.last = Math.max(r.last, t);
    by.set(d, r);
  }
  return [...by.values()].sort((a, b) => b.n - a.n || b.last - a.last);
}
function recFrom(range) {
  if (!(range in REC_DAYS)) return 0;
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - REC_DAYS[range]);
  return d / 1000;
}
function recNote(r) {
  const how = '关掉游戏后在这里点一下，工具会重新替换一次。';
  if (r.stage === 'nogame') return ['先选好游戏目录。', ''];
  if (r.stage === 'intl') return ['国际服暂时记不了战绩，下面是以前在国服记下的。', ''];
  if (r.stage === 'install') return [`战绩靠记牌器来记，记牌器还没装进游戏。${how}装好以后打的对局才会记。`, '装上记牌器'];
  if (r.stage === 'partial') return [`游戏里装的是旧版记牌器，还记不到输赢。${how}更新以后打的对局才会记。`, '更新记牌器'];
  return [r.phone ? '手机上只在记牌器小窗开着时记录。' : '', ''];
}
function renderRecord() {
  const r = S.record;
  if (!r) return;
  const [note, btn] = recNote(r);
  $('#recNote').hidden = !note; $('#recNoteText').textContent = note;
  $('#recInstall').hidden = !btn; $('#recInstall').textContent = btn;
  $('#recInstall').disabled = !!(S.state && (S.state.task || S.state.pending));
  const sel = $('#recKind'), kinds = [...new Set(r.games.map((g) => recKind(g[3])))].sort(), was = sel.value || 'pvp';
  sel.innerHTML = '<option value="pvp">真人对战</option><option value="all">全部</option>' + kinds.map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join('');
  sel.value = was;
  if (!sel.value) sel.value = 'pvp';
  const rows = recSum(r, sel.value, recFrom($('#recRange').value));
  const n = rows.reduce((x, y) => x + y.n, 0), w = rows.reduce((x, y) => x + y.w, 0);
  $('#recSum').textContent = n ? `共 ${n} 局 · ${w} 胜 ${n - w} 负 · 胜率 ${recRate(w, n)}` : '';
  $('#recClear').disabled = !r.games.length;
  $('#recList').innerHTML = rows.length ? rows.map((x) => {
    const d = x.deck, name = d.name || (d.cls ? '没起名的卡组' : '没读到卡组的对局'), day = new Date(x.last * 1000);
    return `<div class="rec-row" style="--cc:${CLS_COLOR[d.cls] || 'var(--c0)'}">
      <div class="rec-name"><b title="${esc(name)}">${esc(name)}</b><small>${d.clsName ? `${esc(d.clsName)} · ` : ''}最近 ${day.getMonth() + 1} 月 ${day.getDate()} 日${d.code && !r.phone ? ` · <button type="button" data-code="${esc(d.code)}" title="在浏览器里打开官方网站的卡组页">看卡组</button>` : ''}</small></div>
      <div class="rec-rate"><b>${recRate(x.w, x.n)}</b><i aria-hidden="true"><u style="width:${x.w / x.n * 100}%"></u></i></div>
      <div class="rec-n">${x.w} 胜 ${x.n - x.w} 负<small>共 ${x.n} 局</small></div>
      <div class="rec-n">先手 ${recRate(x.fw, x.fn)}<small>后手 ${recRate(x.sw, x.sn)}</small></div>
    </div>`;
  }).join('') : `<div class="plan-empty">${r.games.length ? '这个范围里没有对局，换个对战类型或时间看看' : '还没有记录。打完一局，这里就会出现用的卡组和胜率'}</div>`;
}
async function openRecord() {
  S.recAt = Date.now();
  try { S.record = await api('/api/tracker/record'); } catch (e) { fail(e); return; }
  renderRecord();
}
/* 停在这一页时隔十几秒重读一次：刚打完的那局会自己出现 */
function recTick() { if (S.tab === 'record' && Date.now() - (S.recAt || 0) > 12000) openRecord(); }

$('#recKind').addEventListener('change', renderRecord);
$('#recRange').addEventListener('change', renderRecord);
$('#recInstall').addEventListener('click', async () => {
  $('#recInstall').disabled = true;
  try { await api('/api/tracker/install', { on: true }); } catch (e) { fail(e); }
  openRecord();
});
$('#recList').addEventListener('click', (e) => {
  const b = e.target.closest('[data-code]');
  if (b) api('/api/open', { what: 'deck', code: b.dataset.code }).catch(fail);
});
$('#recClear').addEventListener('click', async () => {
  if (!confirm(`清空全部 ${S.record.games.length} 局战绩？\n清空后找不回来。`)) return;
  try { S.record = await api('/api/tracker/record/clear', {}); renderRecord(); } catch (e) { fail(e); }
});
