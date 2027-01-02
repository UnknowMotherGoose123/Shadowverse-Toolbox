"""网页界面自测：迷你游戏目录（见 test_minigame.py）+ 看不见窗口的 Edge 或 Chrome，像用户一样点一遍，不需要装游戏。

测试页和工具界面同源，把界面嵌在 iframe 里操作，结果发回本进程。新界面、经典界面、手机宽度各跑一遍。
电脑上没有这两个浏览器就跳过（算通过）；在 GitHub 上没有则算没通过。

用法：python tools/test_web.py        （全部通过退出码 0）
"""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings

warnings.filterwarnings('ignore', module='UnityPy')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import build_classic_cards  # noqa: E402
import test_minigame as mini  # noqa: E402
from test_minigame import CARD, FAILS, TMP_ROOT, check, make_game, tree  # noqa: E402

# 插在 index.html 最前面：界面脚本运行前就开始记报错
HOOK = b"""window.__errs=[];addEventListener('error',e=>__errs.push(e.message?`${e.message} @ ${e.filename}:${e.lineno}`:''));
addEventListener('unhandledrejection',e=>__errs.push('Promise: '+(e.reason&&e.reason.message||e.reason)));
addEventListener('securitypolicyviolation',e=>__errs.push(`CSP ${e.violatedDirective} ${e.blockedURI} @ ${e.sourceFile}:${e.lineNumber}`));"""

# 记牌器小窗：安装包接口和对局内容都由测试页给
TRACKER_HOOK = b"""if(parent.__sv)window.SvWin=parent.__sv;
{const f=window.fetch;window.fetch=(u,o)=>u==='/api/tracker'&&parent.__trk?Promise.resolve(new Response(JSON.stringify(parent.__trk))):f(u,o);}"""

PAGE = b'<!doctype html><meta charset="utf-8"><body style="margin:0"><script src="/__test.js"></script>'
PAGE_JS = r"""
const SKIN_A = '%A%', SKIN_B = '%B%';
const TABS = ['skin', 'classic', 'avatar', 'mods', 'art', 'face', 'card1', 'customcard', 'style', 'name', 'sleeve', 'home', 'stage', 'title', 'pet', 'record', 'plan', 'checkup', 'settings'];
const out = [];
const ok = (v, what) => out.push([!!v, what]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what, ms = 20000) {
  const end = performance.now() + ms;
  while (performance.now() < end) { try { const v = fn(); if (v) return v; } catch (e) { /* 还没载入完 */ } await sleep(50); }
  throw new Error('等不到：' + what);
}
async function open(ui, w, h) {
  localStorage.clear();
  localStorage.setItem('svwb.uiver', ui);
  const f = document.createElement('iframe');
  f.style.cssText = `border:0;width:${w}px;height:${h}px`;
  f.src = '/';
  document.body.replaceChildren(f);
  const win = await until(() => f.contentWindow.eval('typeof S !== "undefined" && S.state && S.skins && S.skins.length') && f.contentWindow, '界面载入');
  return { win, d: win.document, ev: (x) => win.eval(x), $: (s) => win.document.querySelector(s) };
}
const shown = (e) => !!e && e.getClientRects().length > 0;
const errs = (p) => p.win.__errs.filter(Boolean);
const toasts = (p) => [...p.d.querySelectorAll('#toasts .toast')].map((t) => [t.className, t.textContent]);

async function styleRename(p, name) {
  // 迷你游戏没有带独立名字的风格，补一张预览卡，点击和保存走正式接口。
  p.ev(`S.styleCards = [{id:10001120, name:'叮当天使·莉亚', origTex:1, styles:[
    {sid:1000100, tex:2, name:'风格 1', cardName:'', downloaded:true},
    {sid:1030900, tex:3, name:'春乌菈菈', cardName:'春乌菈菈', voice:true, downloaded:true}]}];
    setTab('style');`);
  const expand = () => p.ev("$('#styleCompact').checked = false; renderStyles()");
  expand();
  const btn = () => p.$('#styleList .rename-btn');
  ok(!btn(), name + '：原版没有改名开关');
  p.$('#styleList [data-sid="1030900"]').click();
  await until(() => p.ev('S.state.cardStyle[10001120] === 1030900'), '保存卡牌风格');
  ok(shown(btn()) && btn().getAttribute('aria-pressed') === 'false', name + '：风格改名默认关闭');
  btn().click();
  await until(() => p.ev('S.state.cardStyleRename[10001120] === true'), '保存风格改名');
  await p.ev('openStyles()');
  expand();
  const preview = p.$('#styleList .rename-preview');
  ok(btn().getAttribute('aria-pressed') === 'true' && shown(preview) && preview.textContent.includes('春乌菈菈'),
    name + '：重新打开仍显示风格名预览');
  btn().click();
  await until(() => p.ev('!S.state.cardStyleRename[10001120]'), '关闭风格改名');
  ok(!shown(p.$('#styleList .rename-preview')) && p.ev('S.state.cardStyle[10001120] === 1030900'), name + '：关闭改名保留已选风格');
  p.$('#styleList [data-sid="0"]').click();
  await until(() => p.ev('!S.state.cardStyle[10001120]'), '恢复原版');
  ok(!btn(), name + '：恢复原版移除开关');
}

async function artAll(p, name) {
  p.ev("setTab('art')");
  await until(() => p.ev('S.cards && S.setfxSel'), '异画列表');
  await sleep(200);
  p.ev(`window.__cards = [S.cards, S.setfx];
    S.cards = [{id:101, name:'甲一', downloaded:true}, {id:102, name:'甲二', downloaded:true}, {id:103, name:'乙', downloaded:true}, {id:104, name:'丙', downloaded:false}];
    S.setfx = [{id:102, name:'甲二', downloaded:true}, {id:105, name:'丁', downloaded:true}, {id:106, name:'戊', downloaded:false}];
    S.cardSel = new Set([103]); S.cardQuiet = new Set([103]); S.setfxSel = new Set(); renderCards();`);
  const saved = (art, fx) => until(() => p.ev('JSON.stringify([S.state.cardArt, S.state.cardSetfx])') === JSON.stringify([art, fx]), `保存 ${art} / ${fx}`);
  const find = (q) => { p.$('#cardSearch').value = q; p.ev('renderCards()'); };
  find('甲');
  p.$('#cardAll').click();
  await saved([101, 102, 103], [102]);
  ok(shown(p.$('#cardAll')), name + '：搜索后全选只加搜到的，原来选的还在');
  find('');
  p.$('#cardAll').click();
  await saved([101, 102, 103], [102, 105]);
  ok(p.ev('S.state.cardQuiet').join() === '103' && !p.$('#cardList [data-id="104"]').checked, name + '：全选跳过没下载的，入场立绘开关不变');
  [...p.d.querySelectorAll('.toast-undo')].pop().click();
  await saved([101, 102, 103], [102]);
  ok(true, name + '：全选可以撤销');
  p.$('#cardClear').click();
  await saved([], []);
  p.$('#toasts').replaceChildren();
  p.ev('[S.cards, S.setfx] = window.__cards; renderCards()');
}

async function recordPage(p, name) {
  p.ev("setTab('record')");
  await until(() => p.ev('S.record'), '战绩');
  ok(shown(p.$('#pane-record')) && shown(p.$('#recInstall')) && p.$('#recList').textContent.includes('还没有记录') && p.$('#recClear').disabled, name + '：战绩页没装记牌器时说明怎么装');
  const now = Math.floor(Date.now() / 1000), old = now - 10 * 86400;
  // view() 返回的对局是从新到旧：games[0] 是最新局（1690 -> 1675），games[2] 是最早局（1650 -> 1672）
  p.ev(`S.recAt = Date.now() + 1e6; S.record = {stage: 'ready', decks: [{name: '<b>快攻</b>', cls: 1, clsName: '精灵', code: '1.1.abcd'}, {name: '双选', cls: 3, clsName: '巫师', pick: true, code: ''}],
    games: [[${now}, 0, 0, 102, 0, 7, 1690, 1675, 2], [${now}, 0, 1, 102, 0, 6, 1672, 1690, 2], [${now}, 0, 1, 102, 1, 5, 1650, 1672, 2], [${old}, 1, 1, 11, 1, 5, 0, 0, 0], [${now}, 1, 0, 1002, 1, 5, 0, 0, 0]]}; renderRecord()`);
  const rows = () => [...p.d.querySelectorAll('#recList .rec-row')].map((x) => x.textContent.replace(/\s+/g, ' '));
  ok(!shown(p.$('#recNote')) && rows().length === 2 && rows()[0].includes('<b>快攻</b>') && rows()[0].includes('66.7%') && rows()[0].includes('2 胜 1 负') && rows()[0].includes('先手 100%') && rows()[0].includes('后手 50%')
    && p.$('#recSum').textContent === '共 4 局 · 3 胜 1 负 · 胜率 75%', name + '：战绩按卡组算胜率，默认不算人机');
  ok(!!p.$('.rec-cr-svg') && p.$('.rec-cr-card').textContent.includes('1675') && p.$('.rec-cr-card').textContent.includes('+25 CR'), name + '：同秒多局 CR 走势图按从旧到新排列');
  const row = p.$('#recList .rec-row').getBoundingClientRect();
  ok([...p.d.querySelectorAll('#recList .rec-row *')].every((x) => x.getBoundingClientRect().right <= row.right + 1), name + '：战绩每一行没有超出去');
  p.$('[data-rec-kind="all"]').click();
  const all = rows().length === 2 && p.$('#recSum').textContent.includes('共 5 局');
  p.$('[data-rec-kind="天梯"]').click();
  const rank = rows().length === 1;
  p.$('[data-rec-kind="all"]').click();
  p.$('[data-rec-range="week"]').click();
  ok(all && rank && p.$('#recSum').textContent.includes('共 4 局'), name + '：战绩能按对战类型、时间筛选');
  p.$('[data-rec-view="B"]').click();
  ok(!!p.$('.rec-b-grid') && !!p.$('.rec-cr-svg'), name + '：切到双栏战报视图正常');
  p.$('[data-rec-view="C"]').click();
  ok(!!p.$('.rec-c-grid') && !!p.$('.rec-cr-svg'), name + '：切到卡组画廊视图正常');
  p.$('[data-rec-view="A"]').click();
  p.$('[data-rec-range="all"]').click();
  p.$('[data-rec-kind="pvp"]').click();
  p.ev("S.record = null; S.recAt = 0");
}

async function pages(name, ui, w, h) {
  const p = await open(ui, w, h);
  if (ui === 'new') {
    const notice = p.ev('S.state.whatsNew');
    ok(notice && shown(p.$('#newsOverlay')) && p.$('#newsList').textContent.includes('v' + notice.to), name + '：显示当前版本内置公告');
    p.$('#newsOk').click();
    await until(() => !p.ev('S.state.whatsNew') && !shown(p.$('#newsOverlay')), '确认公告');
  }
  p.ev('window.__u = (o) => ({...S.state, task: null, appUpdate: {latest: "9.9.9", newer: true, canInstall: true, mode: "patch", patch: {size: 5242880}, ...o}})');
  p.$('#helpOverlay').hidden = true;           // 手机宽度第一次打开时会先出帮助
  const upd = p.$('#updOverlay'), kind = () => p.$('#updKind').dataset.need + '|' + p.$('#updKind').textContent;
  p.ev('S.verSeen = 0; localStorage.removeItem("svAutoUpd"); $("#confirmOverlay").hidden = false; renderVersion(__u({time: 2, installerNeed: "no"}))');
  ok(!shown(upd), name + '：开着别的窗口时先不弹新版本');
  p.ev('$("#confirmOverlay").hidden = true; renderVersion(__u({time: 2, installerNeed: "no"}))');
  ok(shown(upd) && p.$('#updTitle').textContent.includes('9.9.9') && kind().startsWith('no|不用重新下载安装包') && kind().includes('5.0 MB'), name + '：发现新版本弹窗，写明不用重新下载安装包 ' + kind());
  const box = p.$('#updOverlay .dialog').getBoundingClientRect();
  ok(box.left >= 0 && box.right <= w + 1 && box.top >= 0 && box.bottom <= h + 1, name + '：更新窗口没有超出屏幕');
  p.$('#updLater').click();
  p.ev('renderVersion(__u({time: 3, installerNeed: "no"}))');
  ok(!shown(upd), name + '：同一个版本只弹一次');
  p.ev('S.verManual = true; renderVersion(__u({time: 4, installerNeed: "advise", installerWhy: "<b>某项</b>"}))');
  ok(shown(upd) && kind().includes('建议重新下载安装包（exe）') && kind().includes('<b>某项</b>') && p.$('#updGo').textContent === '只装更新包', name + '：建议重新下载时写明原因');
  p.$('#updLater').click();
  p.ev('S.verManual = true; renderVersion(__u({time: 5, installerNeed: "must", phone: true, canInstall: false, mode: "full"}))');
  ok(shown(upd) && kind().includes('需要重新下载安装包（APK）') && !shown(p.$('#updGo')), name + '：装不了更新包时让去下载 APK');
  p.$('#updLater').click();
  p.ev('S.verManual = false; renderVersion(__u({time: 6, latest: "9.9.10", installerNeed: ""}))');
  ok(!shown(upd), name + '：安装文件还没传上去时不弹');
  p.ev('S.verManual = true; renderVersion({...S.state, appUpdate: {latest: S.state.app.version, rebuilt: true, newer: true, time: 1}})');
  const alerts = toasts(p).map(t => t[1]);
  ok(alerts.some(t => t.includes('修正版')) && !alerts.some(t => t.includes('已是最新')), name + '：修正版提示不与已是最新同时出现');
  p.ev('renderVersion(S.state)');
  const resource = p.$('#btnResources');
  const renderKind = (kind, phone) => p.ev(`renderServer({...S.state, app: {demo:false}, server: {kind:${JSON.stringify(kind)}},
    game: {resourceDownloader:true, phone:${phone}, intl:false}, intl:{encrypted:false}})`);
  renderKind('intl', false);
  ok(!shown(resource), name + '：国际服隐藏更新资源');
  renderKind('cn', true);
  ok(!shown(resource), name + '：手机端隐藏更新资源');
  renderKind(null, false);
  ok(!shown(resource), name + '：区服未识别时隐藏更新资源');
  renderKind('cn', false);
  ok(shown(resource) === (w > 720), name + '：切回电脑版国服恢复更新资源');
  p.ev('renderServer(S.state)');
  const bad = [];
  for (const t of TABS) {
    p.ev(`setTab(${JSON.stringify(t)})`);
    await sleep(120);
    if (!shown(t === 'skin' ? p.$('#grid') : p.$('#pane-' + t))) bad.push(t);
  }
  ok(!bad.length, `${name}：16 个页面都打得开${bad.length ? '，没显示的：' + bad : ''}`);
  await artAll(p, name);
  await recordPage(p, name);
  await styleRename(p, name);
  await sleep(300);
  ok(!errs(p).length, `${name}：没有脚本报错${errs(p).length ? '：' + errs(p).slice(0, 3).join(' | ') : ''}`);
  if (w < 720) ok(p.d.documentElement.scrollWidth <= w + 1, `${name}：没有左右滚动条`);
}

async function reach() {
  const p = await open('old', 390, 844);
  p.$('#helpOverlay').hidden = true;
  // 每一页都把列表塞满、把平时收起来的面板打开，看有没有东西被外层裁掉、怎么滑都够不到
  const cut = [];
  for (const t of TABS.filter((x) => x !== 'skin')) {
    p.ev(`setTab('${t}')`);
    await sleep(150);
    const root = p.$('#pane-' + t), opened = [...root.querySelectorAll('[hidden]')].filter((e) => !e.matches('input, img, option')), tiles = [];
    opened.forEach((e) => { e.hidden = false; });
    for (const g of root.querySelectorAll('.home-grid, .card-list, .style-list, .face-grid, .mod-lib, .avatar-thumbs, .emote-grid, .classic-grid')) {
      for (let i = 0; i < 40; i++) {
        const b = p.d.createElement('button');
        b.className = 'home-tile';
        b.style.minHeight = '100px';
        g.append(b);
        tiles.push(b);
      }
    }
    for (const e of root.querySelectorAll('button, input, select, canvas')) {
      let box = e.getBoundingClientRect();
      if (!shown(e) || box.height < 4) continue;
      for (let up = e.parentElement; up && up !== p.d.body; up = up.parentElement) {
        const how = p.win.getComputedStyle(up).overflowY, r = up.getBoundingClientRect();
        if (how === 'auto' || how === 'scroll') box = r;
        else if (how !== 'visible' && box.bottom > r.bottom + 4) { cut.push(`${t}:${e.id || (e.parentElement.id || e.className)}`); break; }
      }
    }
    tiles.forEach((b) => b.remove());
    opened.forEach((e) => { e.hidden = true; });
  }
  ok(!cut.length, `手机上每一页的内容都滑得到${cut.length ? '，够不到的：' + [...new Set(cut)].slice(0, 8) : ''}`);
}

async function flow() {
  const p = await open('old', 1280, 860);
  p.ev("setTab('skin')");
  const cards = () => [...p.d.querySelectorAll('#grid .skin')];
  await until(() => cards().length > 5, '皮肤列表');
  const total = cards().length;
  const box = p.$('#search');
  box.value = '不会有皮肤叫这个名字'; box.dispatchEvent(new p.win.Event('input', { bubbles: true }));
  await until(() => cards().length === 0, '搜索过滤');
  box.value = ''; box.dispatchEvent(new p.win.Event('input', { bubbles: true }));
  await until(() => cards().length === total, '清空搜索');
  ok(true, `搜索能过滤，清空后 ${total} 个皮肤都回来`);

  ok(p.$('#pAdd').disabled || !shown(p.$('#pAdd')), '没选皮肤时点不了「加入方案」');
  const card = (id) => p.$(`#grid [data-id="${id}"]`);
  card(SKIN_A).click();
  await until(() => p.ev('S.a'), '选中要换掉的皮肤');
  (await until(() => p.$('#classBar [data-cls="all"]'), '职业栏的「全部」')).click();        // 选完第一步会自动只列同职业的
  (await until(() => card(SKIN_B), '第二步的皮肤列表')).click();
  await until(() => p.ev('S.b'), '选中换成的皮肤');
  await until(() => p.ev('S.preview') && shown(p.$('#pAdd')) && !p.$('#pAdd').disabled, '「加入方案」可以点');
  p.$('#pAdd').click();
  await until(() => p.ev('S.state.plan.length') === 1, '方案里有一组');
  ok(p.ev('S.state.plan[0].target') === SKIN_A && p.ev('S.state.plan[0].source') === SKIN_B, '点两个皮肤、加入方案');
  p.$('#btnApply').click();
  await until(() => p.ev('S.state.task') || p.ev('S.state.applied.length'), '开始替换');
  await until(() => toasts(p).some(([c, t]) => c.includes('ok') && t.includes('替换完成')), '替换完成的提示', 60000);
  ok(p.ev('S.state.applied.length') === 1, '一键替换，弹出「替换完成」');

  // 自定义卡面的图片文件不见了：不能弹绿色的完成，也不能显示「已生效」
  p.$('#toasts').replaceChildren();
  await fetch('/__break', { method: 'POST', headers: { 'X-SVWB': '1' }, body: '' });
  await until(() => Object.keys(p.ev('S.state.customCards')).length === 1, '界面读到新设的自定义卡面');
  p.$('#btnApply').click();
  const t = await until(() => toasts(p).find(([, x]) => x.includes('替换完成')), '第二次替换的提示', 60000);
  ok(t[0].includes('warn') && t[1].includes('没换成') && t[1].includes('图片文件不见了'), `有失败时弹黄色提示，写明原因：${t[1].slice(0, 70)}`);
  p.$('#btnPick').click();
  const row = await until(() => [...p.d.querySelectorAll('#pickList .pick-item')].find((x) => x.textContent.includes('没换成')), '列表里的「没换成」');
  ok(row.textContent.includes('图片文件不见了') && p.$('#pickList').textContent.includes('已生效'), '选择列表里：坏的标「没换成」和原因，好的仍是「已生效」');
  p.ev('closePick()');
  ok(p.$('#rpStat').textContent.includes('1 项需要处理') && p.$('#applyText').textContent.includes('1 项没换成'), `右侧面板和主按钮也不说「全部已生效」：${p.$('#rpStat').textContent} / ${p.$('#applyText').textContent}`);
  p.ev("setTab('customcard')");
  await until(() => p.$('#customCardSum').textContent.includes('1 张没换成'), '自定义卡面页写明没换成');

  // 特效亮度：网页预览和写进游戏（sleeve1.shade）算法一样；没有一代动态卡背时这一栏不出现
  const sh = (c, r, lv, b) => p.ev(`JSON.stringify(sfxShade({color:${JSON.stringify(c)},render:${r},blink:${!!b}},${lv}))`);
  ok(sh([0.5, 0.4, 0.3, 0.8], 3, 50) === '[0.5,0.4,0.3,0.4]' && sh([0.5, 0.4, 0.3, 0.8], 3, 200) === '[1,0.8,0.6,0.8]' && sh([0.5, 0.25, 0, 1], 1, 50) === '[0.25,0.125,0,1]'
    && sh([0.5, 0.5, 0.5, 1], 3, 0, true) === '[0.5,0.5,0.5,1]', '卡背特效亮度：预览和写进游戏的算法一样');
  p.ev("setTab('sleeve')");
  await until(() => p.ev('S.sleeves') && !p.$('#sleeveGrid .spinner'), '卡背列表');
  ok(!shown(p.$('#sleeveFx')), '没有一代动态卡背时不出现亮度栏');
  ok(p.ev(`JSON.stringify([...sleeveNamesOf([{ id: '1', name: '甲' }, { id: '2', name: '乙' }, { id: '3', name: '乙' },
    { id: 'c1_4', name: '丙' }, { id: 'c1_5', name: '丙', anim: true }]).values()])`) === JSON.stringify(['甲', '乙（2）', '乙（3）', '丙', '丙（动态）']),
  '同名的卡背标出动态或编号，不同名的不标');

  // 伙伴显示：资源没下载的不能选；选中的标出来
  p.ev("setTab('pet')");
  await until(() => p.ev('S.pets'), '伙伴列表');
  ok(p.d.querySelectorAll('#petGrid [data-pet]').length > 1 && [...p.d.querySelectorAll('#petGrid [data-pet]')].slice(1).every((x) => x.disabled), '伙伴显示：游戏里没下载资源时都不能选，「不显示」可以选');
  p.ev(`S.petsWhy = ''; S.pets = [{ id: 1000100, name: '甲', downloaded: true }, { id: 1000200, name: '乙', downloaded: false }];
    window.__st = S.state; S.state = Object.assign({}, S.state, { petShow: { ok: true, id: 1000100, applied: 0, pending: true } }); renderPets()`);
  const tiles = [...p.d.querySelectorAll('#petGrid [data-pet]')];
  ok(tiles.length === 3 && tiles[1].classList.contains('is-b') && tiles[2].disabled && p.$('#petSum').textContent.includes('已选「甲」')
    && p.ev('planCounts(S.state).plan - planCounts(window.__st).plan') === 1, '伙伴显示：选中的标出来，没下载的不能选，算进替换方案');
  p.ev('S.state = window.__st; S.pets = null; S.petsWhy = ""');

  // 一代卡面页：默认只有二代卡；勾「显示一代卡面」右边列出全部一代，先挑一代、再点二代就换上
  await fetch('/__pack', { method: 'POST', headers: { 'X-SVWB': '1' }, body: '' });
  await until(() => p.ev('S.state.cards1'), '导入一代卡面数据包');
  p.ev("setTab('card1')");
  await until(() => p.ev('S.cards1 && S.faces') && p.$('#c1WbGrid .face-tile'), '一代卡面页的二代列表');
  const n2 = p.$('#c1WbGrid').children.length, tiles1 = () => [...p.d.querySelectorAll('#c1AllGrid .face-tile')];
  const off = !shown(p.$('#c1All'));
  p.$('#c1ShowAll').click();
  await until(() => shown(p.$('#c1All')) && tiles1().length, '右边的一代卡面');
  ok(off && tiles1().length === p.ev('S.state.cards1.count') && p.$('#c1WbGrid').children.length === n2, `一代卡面页：默认只有二代卡，勾上右边多出全部 ${tiles1().length} 张一代卡面，二代那边不变`);
  tiles1()[1].click();
  await until(() => p.$('#c1Empty').textContent.includes('再点左边一张二代卡'), '挑了一代卡面的提示');
  const cid = p.$('#c1WbGrid .face-tile').dataset.id;
  p.$('#c1WbGrid .face-tile').click();
  await until(() => (p.ev('S.state.customCards')[cid] || {}).normalSrc, '换上');
  ok(p.ev('S.state.customCards')[cid].normalSrc === tiles1()[1].dataset.key && !p.ev('S.c1Slot') && !p.ev('S.c1From'), '先挑一代卡面，再点二代卡：直接换上，不再弹挑选页');
  p.$('#c1ShowAll').click();
  ok(!shown(p.$('#c1All')), '取消勾选，一代卡面收起来');

  p.ev("setTab('settings')");
  await until(() => p.$('#cacheSize').textContent.includes('现在占'), '显示缓存大小');
  p.$('#btnCacheClear').click();
  await until(() => toasts(p).some(([, x]) => x.includes('清理缓存完成')), '清理缓存的提示');
  ok(true, '设置页显示缓存大小，点「清理缓存」有结果');
  ok(!errs(p).length, `整个过程没有脚本报错${errs(p).length ? '：' + errs(p).slice(0, 3).join(' | ') : ''}`);
}

// 换游戏目录（切国服 / 国际服）：开着的那一页和其它页的列表都要按新目录重新读
async function switchGame() {
  const p = await open('new', 1280, 860);
  const LISTS = { art: 'cards', name: 'nameCards', style: 'styleCards', face: 'faces', customcard: 'faces', card1: 'faces', home: 'homes', sleeve: 'sleeves', stage: 'stageList' };
  await until(() => p.ev('AVATAR.costumes'), '乐园小人载入');
  let bad = [];
  for (const [tab, key] of Object.entries(LISTS)) {
    p.ev(`setTab('${tab}')`);
    await until(() => p.ev(`S.${key}`), `${tab} 页的列表`);
    p.ev(`S.${key}.old = 1; S.homes && (S.homes.old = 1); AVATAR.slots.old = 1`);
    const dir = p.ev('S.state.game.dir');
    await fetch('/__swap', { method: 'POST', headers: { 'X-SVWB': '1' }, body: '' });
    await until(() => p.ev('S.state.game.ok && S.state.game.dir') !== dir, '换了目录');
    try {
      await until(() => p.ev(`S.${key} && !S.${key}.old && !(S.homes && S.homes.old) && !AVATAR.slots.old`), tab, 6000);
    } catch (e) { bad.push(tab); }
  }
  ok(!bad.length, `换游戏目录后，${Object.keys(LISTS).length} 个页面都重新读列表${bad.length ? '，没重读的：' + bad : ''}`);
  // 后面的测试要在第一份上做：换了单数次就再换一次
  if (Object.keys(LISTS).length % 2) {
    const dir = p.ev('S.state.game.dir');
    await fetch('/__swap', { method: 'POST', headers: { 'X-SVWB': '1' }, body: '' });
    await until(() => p.ev('S.state.game.dir') !== dir, '换回第一份');
  }
  p.ev("setTab('avatar')");
  let n = 0;
  const real = p.win.fetch;
  p.win.fetch = (u, o) => { if (String(u).includes('/api/groups')) n += 1; return real.call(p.win, u, o); };
  p.$('#avatarApplyOnly').click();
  await sleep(500);
  p.win.fetch = real;
  ok(n === 1, `重新初始化好几次后，乐园小人页的按钮点一下还是只算一下（${n}）`);
  ok(!errs(p).length, `换目录没有脚本报错${errs(p).length ? '：' + errs(p).slice(0, 3).join(' | ') : ''}`);
}

// 2026-12-25 审查复现过的：慢一点、存不进去、换目录时会出错的地方
async function audit() {
  let p = await open('new', 1280, 860);
  const real = p.win.fetch;
  const plan = () => fetch('/api/state').then((r) => r.json()).then((s) => s.plan.map((x) => x.target).join());
  const hook = (fn) => { p.win.fetch = async (u, o) => { const r = await fn(String(u), o); return r || real.call(p.win, u, o); }; };
  const bad = () => new Response('{"error":"存不进去"}', { status: 500 });
  const ids = p.ev('S.skins.slice(0, 3).map((x) => x.id)');
  const set = () => p.ev(`savePlan(() => [['${ids[0]}','${ids[1]}'],['${ids[1]}','${ids[2]}'],['${ids[2]}','${ids[0]}']].map(([target, source]) => ({ target, source })))`);
  p.ev("setTab('skin')");
  await set();
  await until(() => p.d.querySelectorAll('#rpBody [data-del-skin]').length === 3, '方案里三组');
  hook(async (u) => { if (u === '/api/plan') await sleep(250); });
  p.$(`#rpBody [data-del-skin="${ids[0]}"]`).click();
  await sleep(100);
  p.$(`#rpBody [data-del-skin="${ids[1]}"]`).click();
  await sleep(900);
  ok(await plan() === ids[2] && p.ev('S.state.plan.length') === 1, '上一次还没存完就删下一组：两组都删掉了');
  [...p.d.querySelectorAll('.toast-undo')].pop().click();
  await sleep(500);
  ok((await plan()).split(',').length === 2, '撤销只放回那一组');
  p.$('#toasts').replaceChildren(); p.ev('S.toastSeen = {}');
  hook(async (u) => (u === '/api/plan' ? bad() : null));
  p.$(`#rpBody [data-del-skin="${ids[2]}"]`).click();
  await until(() => toasts(p).some(([c]) => c.includes('err')), '存不进去的提示');
  await sleep(200);
  ok(!toasts(p).some(([, t]) => t.includes('已从方案中移除')), '没存进去时不说「已移除」');
  let held = false;
  hook(async (u) => { if (u !== '/api/state' || held) return null; const r = await real.call(p.win, u); held = true; await sleep(900); return r; });
  await until(() => held, '一次状态查询');
  await p.ev('savePlan(() => [])');
  let back = 0;
  for (let i = 0; i < 24; i++) { await sleep(50); back += p.ev('S.state.plan.length') > 0; }
  ok(!back, '存之前发出去的状态查询回来晚了：不会把界面盖回旧的');

  p.win.fetch = real;
  p.ev("S.modPick = { a: '', b: '', slot: 'a' }; setTab('mods')");
  const el = await until(() => p.$('#modTargetGrid .face-tile'), '第三方 Mod 页的主战者');
  await sleep(2300);
  ok(el.isConnected, '状态刷新时不重建第三方 Mod 页的格子');
  p.ev("setTab('stage')");
  await until(() => p.ev('S.stageList && S.stSwapList'), '场地列表');
  p.ev("S.stageList = [{ id: 11, downloaded: true }, { id: 12, downloaded: true }]; S.stSid = 11; renderStageGrid()");
  const tile = p.$('#stGrid [data-st="12"]');
  tile.focus();
  await sleep(2300);
  ok(tile.isConnected && p.d.activeElement === tile, '状态刷新时不重建场地的格子，焦点还在');
  let sent = null;
  hook(async (u, o) => { if (u !== '/api/stages') return null; sent = JSON.parse(o.body); return bad(); });
  p.ev("stUpload(new File([new Uint8Array(8e6)], 'x.png', { type: 'image/png' })); S.stSid = 12");
  await until(() => sent, '上传场地图片');
  ok(sent.sid === 11, '选图后马上点别的场地：图还是存给选图时的那个');
  let logs = 0;
  hook(async (u) => { if (u.startsWith('/api/log')) { logs += 1; await sleep(400); } });
  p.ev('loadLogs(); loadLogs()');
  ok(logs === 1, '日志还没拉回来时不重复拉');
  let saves = 0;
  hook(async (u) => { if (u !== '/api/profiles') return null; saves += 1; await sleep(150); return bad(); });
  p.ev('saveThenRevert(); saveThenRevert()');
  await sleep(400);
  ok(saves === 1 && !p.$('#confirmSave').disabled, '「存成配置再还原」连点两下只算一次');
  p.win.fetch = real;

  const adj = (x) => `S.state.classic = Object.assign({}, S.state.classic, { adjust: { 9: { class: { x: ${x}, y: 0, s: 2 } } } });`;
  ok(p.ev(`${adj(0.1)} classicAdjSelect('9'); ${adj(0.9)} setClassicPage('adj'); S.classicAdjVal.class.x`) === 0.9, '载入别的配置后，位置调整页用新的数值');
  ok(p.ev(`S.classicAdjVal.class.x = 0.3; S.classicAdjPending = {}; setClassicPage('adj'); const v = S.classicAdjVal.class.x; S.classicAdjPending = null; S.classicAdjId = ''; setClassicPage('pick'); v`) === 0.3, '还没存的调整不会被冲掉');
  p.ev(`window.__one = [{ target: '${ids[0]}', source: '${ids[1]}' }]; window.__st = Object.assign({}, S.state, { plan: __one, applied: __one, cardFaces: [{ target: 1, source: 2 }], cardFacesEff: [{ target: 1, source: 2 }], cardFacesApplied: [{ target: 1, source: 2 }],
    failed: { ['skin:${ids[0]}']: '放不下', cards: '来源没下载' } }); renderFaceBar(__st); renderRightPanel(__st)`);
  ok(p.$('#efItems').textContent.includes('没换成') && !p.$('#efItems').textContent.includes('已生效'), '替换队列：没换成的不写「已生效」');
  ok(p.$('#faceSum').textContent.includes('没换成') && !p.$('#rpBody [data-go="face"]').textContent.includes('已生效') && p.$('#rpBody [data-go="face"]').classList.contains('warn'), '卡面互换没换成时写明');
  p.ev(`window.__st2 = Object.assign({}, S.state, { cardFaces: [{ target: 1, source: 2 }, { target: 3, source: 4 }], cardFacesEff: [{ target: 1, source: 2 }], cardFacesApplied: [{ target: 1, source: 2 }], failed: {} }); renderFaceBar(__st2); renderRightPanel(__st2)`);
  ok(p.$('#dotFace').hidden && p.$('#faceSum').textContent.includes('1 张已生效') && p.$('#faceSum').textContent.includes('以异画/风格为准'), 'Bug1：卡面互换被覆盖时不显示未应用');
  const queue = (more) => p.ev(`window.__q = Object.assign({}, window.__st, { failed: {} }, ${more}); renderRightPanel(__q); $('#efItems').textContent + '|' + $('#rpBadge').textContent`);
  ok(queue('{}').includes('已生效'), '（前提）没改动时队列写「已生效」');
  const evo = queue(`{ swapEvo1: ['${ids[0]}'], evoApplied: [], classic: Object.assign({}, S.state.classic, { evoSupported: true }) }`);
  ok(evo.includes('待写入') && !evo.includes('已生效') && evo.includes('未应用'), '只改进化动画：队列和右栏都说还没写入 ' + evo);
  p.ev(`window.__rs = S.state; S.record = { games: [], decks: [], stage: 'install' }; S.state = Object.assign({}, S.state, { task: null, game: Object.assign({}, S.state.game, { pending: { kind: 'apply' } }) }); renderRecord()`);
  ok(p.$('#recInstall').disabled, '等游戏退出时，战绩页的安装按钮不能再点');
  p.ev('S.state = window.__rs; renderRecord()');
  const fxSent = [];
  hook(async (u, o) => { if (u !== '/api/sleeve_fx') return null; fxSent.push(JSON.parse(o.body)); return bad(); });
  p.ev(`window.__sl = S.sleeves; S.sleeves = [{ id: 'c1_1', name: '甲', classic: true, anim: true }, { id: 'c1_2', name: '乙', classic: true, anim: true }];
    S.sleeveSel = S.sleeveSel || []; S.sfxId = 'c1_1'; renderSleeveFx(); $('#sfxRange').value = 40; $('#sfxRange').dispatchEvent(new Event('input')); S.sfxId = 'c1_2'; renderSleeveFx()`);
  await sleep(900);
  ok(fxSent.length === 1 && fxSent[0].id === 'c1_1' && fxSent[0].level === 40, '调完亮度马上换一张卡背：存的是刚才那张 ' + JSON.stringify(fxSent));
  p.ev('S.sleeves = window.__sl; S.sfxId = null');
  p.win.fetch = real;
  p.$('#intlOverlay').hidden = false;
  p.d.dispatchEvent(new p.win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  ok(p.$('#intlOverlay').hidden, 'Esc 能关掉「自动获取口令」');
  p.ev("$('#updOverlay').hidden = false; $('#updActions').hidden = true; S.updating = { from: S.state.app.version, t: Date.now() - 61000 }");
  await until(() => !p.ev('S.updating'), '更新后起来的还是旧程序');
  ok(!p.$('#updActions').hidden, '更新后起来的还是旧程序：提示手动重开，关得掉');
  ok(!errs(p).length, `这些操作没有脚本报错${errs(p).length ? '：' + errs(p).slice(0, 3).join(' | ') : ''}`);

  // 换目录：预览、体检、晚到的旧列表
  p = await open('new', 1280, 860);
  const go = p.win.fetch, swap = async () => {
    const dir = p.ev('S.state.game.dir');
    await fetch('/__swap', { method: 'POST', headers: { 'X-SVWB': '1' }, body: '' });
    await until(() => p.ev('S.state.game.ok && S.state.game.dir') !== dir, '换了目录');
  };
  p.ev(`S.a = '${ids[0]}'; S.b = '${ids[1]}'; loadPreview()`);
  await until(() => p.ev('S.preview'), '预览');
  p.ev('S.preview.old = 1');
  let first = true, cks = 0;
  p.win.fetch = async (u, o) => {
    if (String(u) === '/api/checkup') cks += 1;
    if (String(u) !== '/api/homes' || !first) return go.call(p.win, u, o);
    first = false;
    await sleep(4000);
    return new Response('{"homes":[{"id":"旧","name":"旧"}]}');
  };
  p.ev("setTab('home')");
  await swap();
  await until(() => p.ev('S.preview && !S.preview.old'), '按新的游戏重新预览');
  ok(true, '换目录后预览重新读');
  await sleep(4200);
  ok(p.ev("!!S.homes && !S.homes.some((x) => x.id === '旧')"), '换目录前发出去的列表回来晚了：不用它');
  p.ev("setTab('checkup')");
  await until(() => cks === 1 && !p.ev('S.ckBusy'), '第一次体检');
  await swap();
  await until(() => cks === 2, '换目录后再查一次');
  ok(true, '停在体检页换目录：重新检查');
  p.win.fetch = go;

  // 手机
  p = await open('old', 390, 844);
  p.$('#helpOverlay').hidden = true;
  p.ev(`S.a = '${ids[0]}'; S.b = '${ids[1]}'; loadPreview()`);
  await until(() => p.ev('S.preview'), '手机上的预览');
  const linked = p.ev("S.preview.evolve = Object.assign({}, S.preview.evolve, { frameLink: true }); S.preview.categories = S.preview.categories.concat(FRAME_KEYS.map((key) => Object.assign({}, S.preview.categories[0], { key, label: key }))); S.off.clear(); renderPicker(); FRAME_KEYS.find((k) => $(`#mPartsList [data-key=\"${k}\"]`))");
  p.$(`#mPartsList [data-key="${linked}"]`).click();
  ok(p.ev('FRAME_KEYS.every((k) => S.off.has(k))'), '手机上关一个边框部位，有关联的一起关（和电脑一样）');
  p.ev("setTab('stage')");
  p.ev('const st = Object.assign({}, S.state, { game: Object.assign({}, S.state.game, { phone: true }) }); onState(st)');
  const names = [...p.d.querySelectorAll('#mSubTabs button')].map((b) => b.textContent);
  ok(names.length && !names.some((x) => /登录|伙伴/.test(x)), `手机的二级标签不列用不了的页：${names}`);
  ok(p.$('#mBtnGo').textContent.includes(p.$('#mbarApplyText').textContent.trim()), '手机底栏主按钮的字是最新的');
  const post = p.win.fetch;
  let acked = 0;
  p.win.fetch = (u, o) => { if (String(u).includes('/api/guide/done')) acked++; return post(u, o); };
  p.$('#newsOverlay').hidden = true;
  p.ev('S.newsShown = false; S.guideOpen = S.guideDone = false; window.__g = (x) => Object.assign({}, S.state, { guide: true, game: Object.assign({}, S.state.game, x) }); renderGuide(__g({ ok: false }))');
  ok(!shown(p.$('#guideOverlay')), '没选好游戏目录前不出现向导');
  p.ev('renderGuide(__g({ ok: true })); renderWhatsNew(Object.assign(__g({}), { whatsNew: { to: "9", notes: [] } }))');
  ok(shown(p.$('#guideOverlay')) && !shown(p.$('#newsOverlay')), '第一次使用先出向导，公告等它走完');
  await until(() => p.d.querySelectorAll('#guideList .ck-row').length >= 4, '向导检查结果');
  ok(/可以开始使用|需要先处理/.test(p.$('#guideSub').textContent) && p.$('#guideList').textContent.includes('可用空间'), '向导显示游戏、资源和空间的检查结果');
  const asked = [];
  const reply = (x) => Promise.resolve(new p.win.Response(JSON.stringify(x), { headers: { 'Content-Type': 'application/json' } }));
  const pass = p.win.fetch;
  p.win.fetch = (u, o) => {
    if (String(u).includes('/api/dir')) { asked.push(JSON.parse(o.body).path); return reply(p.ev('S.state')); }
    if (String(u).includes('/api/guide')) return reply({ ready: !!asked.length, items: [asked.length ? { label: '目录', status: 'ok' } : { label: '目录', status: 'bad', use: 'D:/other' }] });
    return pass(u, o);
  };
  p.ev('loadGuide()');
  await until(() => p.$('#guideList .guide-use'), '向导里的直接操作按钮');
  ok(p.$('#guideOk').textContent === '先进入工具箱' && p.$('#guideSub').textContent.includes('目录'), '向导先说明待处理的项目');
  p.$('#guideList .guide-use').click();
  await until(() => p.$('#guideSub').textContent.includes('可以开始使用'), '换目录后重新检查');
  ok(asked.join() === 'D:/other' && !p.$('#guideList .guide-use'), '目录不一致时能直接改用游戏实际运行的目录');
  p.win.fetch = pass;
  p.$('#guideDir').click();
  ok(shown(p.$('#dirOverlay')) && !shown(p.$('#guideOverlay')), '向导里能更换目录');
  p.ev('S.state.guide = true; closeDir()');
  ok(shown(p.$('#guideOverlay')), '取消更换目录后回到向导');
  p.$('#guideOk').click();
  await until(() => acked === 1 && !shown(p.$('#guideOverlay')), '完成向导');
  p.ev('renderGuide(__g({ ok: true }))');
  ok(!shown(p.$('#guideOverlay')), '完成后不再出现');
  p.win.fetch = post;
  p.ev('openDir(true); dirScan++; S.detected = []; renderDetected({mode:"shell",found:0,hint:"无可用目录"})');
  ok(shown(p.$('#dirSteps')) && p.$('#dirCompat').textContent.includes('调试权限'), '新用户能看到首次使用步骤和文件服务状态');
  ok(p.$('#detected').textContent.includes('重新扫描') && p.$('#dirOverlay .dialog-sub').textContent.includes('Shizuku'), '手机首次选目录提示权限与扫描');
  p.ev('renderDetected({mode:"unknown",found:0,hint:"请重新授权"})');
  ok(p.$('#detected').textContent.includes('恢复文件服务'), '权限未知时引导恢复服务，不让用户重复下载');
  p.ev('S.detected = [{dir:"/storage/example",kind:"intl",persist:"/storage/example"}]; renderDetected()');
  ok(p.$('#detected').textContent.includes('国际服 · 已找到资源目录'), '已识别的资源显示区服和目录状态');
  p.ev('closeDir()');
  ok(!errs(p).length, `手机上没有脚本报错${errs(p).length ? '：' + errs(p).slice(0, 3).join(' | ') : ''}`);
}

// 手机记牌器小窗：假的安装包接口 + 编的对局，几种大小都看一遍；电脑上的小窗不能受影响
async function tracker() {
  const cards = [...Array(14)].map((_, i) => ({ id: 10000010 + i * 10, name: '名字比较长的随从·第' + i + '张', cost: i % 9 + 1, type: 1, rarity: i % 4 + 1, n: 3, left: i % 4 }));
  const base = { win: { top: true, alpha: 92 }, running: true, version: 'x', task: null, waiting: false, wanted: true, phone: true };
  const ready = { ...base, stage: 'ready', partial: false, memError: '', battle: { turn: 12, first: false, mulligan: false }, count: 31, exact: true, unseen: 0, cards, total: 40,
    plays: [{ ...cards[2], token: false }], deck: { code: 'CODE', url: 'x', cls: '精灵', unknown: 0 } };
  const load = async (st, w, h, phone) => {
    window.__trk = st; window.__calls = [];
    const call = (n) => (...a) => { __calls.push([n, ...a]); return n === 'alpha' ? (a[0] || 92) : true; };
    window.__sv = phone ? Object.fromEntries(['small', 'close', 'size', 'alpha', 'copy'].map((n) => [n, call(n)])) : undefined;
    const f = document.createElement('iframe');
    f.style.cssText = `border:0;width:${w}px;height:${h}px`;
    f.src = '/tracker.html?win=1';
    document.body.replaceChildren(f);
    await until(() => f.contentWindow.eval('st'), '小窗载入');
    await sleep(60);
    return { win: f.contentWindow, d: f.contentDocument, $: (s) => f.contentDocument.querySelector(s) };
  };
  const whole = (p) => { const m = p.$('main').getBoundingClientRect(); return [...p.d.querySelectorAll('.row')].filter((r) => { const b = r.getBoundingClientRect(); return b.height && b.top >= m.top - 1 && b.bottom <= m.bottom + 1; }).length; };
  for (const [w, h, n] of [[150, 210, 5], [176, 260, 7], [210, 330, 10]]) {
    const p = await load(ready, w, h, true);
    const wide = [...p.d.querySelectorAll('header *, .tabs *, footer *')].some((e) => shown(e) && e.getBoundingClientRect().right > w + 1);
    const cut = p.$('#line1').scrollWidth > p.$('#line1').clientWidth;
    ok(whole(p) >= n && !wide && !cut && !errs(p).length, `手机小窗 ${w}×${h}：看得到 ${whole(p)} 行，回合数「${p.$('#line1').textContent}」没被截断，没有东西超出边框`);
  }
  let p = await load(ready, 176, 260, true);
  p.$('#more').click();
  const box = p.$('#menu').getBoundingClientRect();
  ok(shown(p.$('#mClose')) && shown(p.$('#mCopy')) && !shown(p.$('#site')) && !shown(p.$('#pin')) && box.bottom <= 260 && ![...p.d.querySelectorAll('#menu *')].some((e) => shown(e) && e.getBoundingClientRect().right > 176), '手机小窗的设置：有大小、复制、关闭，没有置顶和官网');
  p.$('#mCopy').click(); p.$('[data-z="210,330"]').click(); p.$('#mSmall').click(); p.$('#mClose').click();
  const a = p.$('#alpha'); a.value = 60; a.dispatchEvent(new p.win.Event('input'));
  ok(JSON.stringify(__calls.filter((c) => c[1] !== 0)) === '[["copy","CODE"],["size",210,330],["small"],["close"],["alpha",60]]', `按钮都交给安装包：${JSON.stringify(__calls)}`);
  p = await load(ready, 46, 46, true);
  ok(shown(p.$('#dot')) && p.$('#dot').textContent === '31' && !shown(p.$('header')), '收成圆点：只显示剩余张数');
  p = await load({ ...base, stage: 'install' }, 176, 260, true);
  ok(p.$('#go').getBoundingClientRect().bottom <= 260 && p.$('main').textContent.includes('系统日志'), '没装时：说明写进系统日志，「装上记牌器」不用滚动就看得到');
  p = await load({ ...base, stage: 'unsupported', why: '要装新版 APK' }, 176, 260, true);
  ok(p.$('main').textContent.includes('要装新版 APK'), '用不了时写明原因');
  p = await load({ ...ready, battle: null, deck: null, cards: [], plays: [], total: 0, count: 0, memError: '读不到游戏日志：Shizuku 停了' }, 176, 260, true);
  ok(p.$('main').textContent.includes('Shizuku 停了'), '读不到日志时写明原因');
  p = await load({ ...ready, phone: undefined }, 372, 760, false);
  ok(shown(p.$('#pin')) && shown(p.$('#copy')) && shown(p.$('#site')) && !shown(p.$('#mSmall')) && !shown(p.$('#dot')) && p.$('#line1').textContent === '第 12 回合' && !p.d.documentElement.classList.contains('mini'), '电脑上的小窗和以前一样');
  const foe = { cards: [{ id: 90031110, name: '名字比较长的衍生法术', cost: 1, type: 4, rarity: 1, n: 2, sure: true }, { id: 90032110, name: '另一种', cost: 2, type: 4, rarity: 2, n: 1, sure: false }], hidden: 0, late: false };
  ok(!shown(p.$('#oppo')), '对手手里没有衍生法术时不占地方');
  for (const [w, h, phone] of [[372, 760, false], [150, 210, true], [210, 330, true]]) {
    p = await load({ ...ready, oppo: foe }, w, h, phone);
    const rows = [...p.d.querySelectorAll('#oppo .row')];
    const fit = rows.every((r) => { const n = r.querySelector('.n').getBoundingClientRect(); return n.right <= w && n.width >= 17; });
    ok(shown(p.$('#oppo')) && rows.length === 2 && rows[0].querySelector('.nm').textContent === '名字比较长的衍生法术' && rows[0].querySelector('.n').textContent === '2' && rows[1].querySelector('.n').textContent === '1?' && fit && whole(p) >= 2 && !errs(p).length, `对手手里的衍生法术 ${w}×${h}：卡名、张数，不确定的带问号，牌库还看得到 ${whole(p)} 行`);
  }
  p = await load({ ...ready, oppo: { cards: [], hidden: 2, late: true } }, 372, 760, false);
  ok(p.$('#oppo').textContent.includes('最多 2 张没公开') && p.$('#oppo').textContent.includes('中途'), '没公开种类的只说张数');
  const amp = { n: 12, least: false, cards: [{ id: 10131320, name: '名字比较长的增幅牌', cost: 3, type: 4, rarity: 1, n: 12, copies: 2 }, { id: 10132120, name: '另一张', cost: 5, type: 1, rarity: 2, n: 0, copies: 1 }] };
  for (const [w, h, phone] of [[372, 760, false], [150, 210, true], [210, 330, true]]) {
    p = await load({ ...ready, boost: amp, oppo: foe }, w, h, phone);
    const rows = [...p.d.querySelectorAll('#boost .row')], sides = p.$('#sides').getBoundingClientRect();
    ok(p.$('#boostN').textContent === '12 次' && rows.map((r) => r.querySelector('.n').textContent).join() === '12,0' && rows[0].querySelector('.tag').textContent === '2 张'
      && rows.every((r) => r.querySelector('.n').getBoundingClientRect().right <= w) && sides.height <= h * .43 && shown(p.$('#oppo')) && whole(p) >= 2 && !errs(p).length, `魔力增幅 ${w}×${h}：总次数、每张几次，和对手的一起最多占四成高，牌库还看得到 ${whole(p)} 行`);
  }
  p = await load({ ...ready, boost: { n: 3, least: true, cards: [] } }, 372, 760, false);
  ok(p.$('#boostN').textContent === '至少 3 次' && !p.$('#boostList').children.length && !shown(p.$('#oppo')), '可能有漏的写「至少」，手上没有增幅牌时只有总次数');
  p = await load(ready, 372, 760, false);
  ok(!shown(p.$('#sides')), '没有增幅时不占地方');
  const two = { ...ready, total: 30, count: 26, cards: cards.map((c, i) => ({ ...c, n: i < 2 ? 5 : 2, left: 2 })).slice(0, 12), deck: { ...ready.deck, cls: '巫师', pick: true } };
  p = await load(two, 176, 260, true);
  p.$('#more').click(); p.$('#mCopy').click();
  const text = (__calls.find((c) => c[0] === 'copy') || [])[1] || '';
  ok(text.startsWith('巫师 双选 30 张\n5× 名字比较长的随从·第0张（1 费）\n') && text.split('\n').length === 13 && p.$('#mCopy').textContent === '复制卡表', '双选：复制的是卡名和张数，不是官网不认的卡组码');
  p = await load(two, 372, 760, false);
  ok(!shown(p.$('#site')) && shown(p.$('#copy')) && p.$('#line2').textContent.includes('巫师双选'), '双选：不给打不开的「官网查看」');
  p = await load({ ...two, battle: null, total: 12, count: 12 }, 372, 760, false);
  ok(p.$('#line1').textContent === '巫师双选' && p.$('#line2').textContent === '选牌中 12 / 30', '双选选牌时写选了几张');
  const their = { n: 14, known: true, late: true, cards: [{ id: 90031110, name: '名字比较长的衍生法术', cost: 1, type: 4, rarity: 1, n: 12, token: true }, { id: 10000010, name: '随从', cost: 3, type: 1, rarity: 2, n: 2, token: false }] };
  for (const [w, h, phone] of [[372, 760, false], [150, 210, true]]) {
    p = await load({ ...ready, foe: their }, w, h, phone);
    const before = p.$('main').textContent, tabs = [...p.d.querySelectorAll('#tabs button')];
    p.$('[data-t="foe"]').click();
    const rows = [...p.d.querySelectorAll('main .row')];
    ok(!before.includes('衍生法术') && rows.map((r) => r.querySelector('.n').textContent).join() === '12,2' && rows[0].querySelector('.tag').textContent === '衍生' && !rows[1].querySelector('.tag')
      && p.$('.foehint').textContent.includes('可能不全') && p.$('#fn').textContent === '14' && tabs.every((b) => b.scrollWidth <= b.clientWidth + 1 && b.getBoundingClientRect().right <= w && b.getBoundingClientRect().height < 34), `对手打出过的牌 ${w}×${h}：点「对手」才显示，三个标签放得下`);
  }
  p = await load({ ...ready, partial: true, foe: { n: 0, known: false, late: false, cards: [] } }, 372, 760, false);
  p.$('[data-t="foe"]').click();
  ok(p.$('main').textContent.includes('重新替换'), '旧补丁记不到对手的牌：说明要重新替换，不说成对手没出牌');
  p = await load({ ...ready, partial: true }, 372, 760, false);
  ok(p.$('#note').textContent.includes('重新替换') && !shown(p.$('#oppo')), '还是旧补丁时提示重新替换');
  window.__trk = null;

  // 主界面里的入口：旧安装包、没有权限、打开
  p = await open('old', 390, 844);
  p.$('#helpOverlay').hidden = true;                  // 第一次打开时的使用说明
  p.win.SvApp = {}; p.ev('S.state.game.phone = true');
  p.ev('openTrackerPhone()');
  ok(toasts(p).some(([, t]) => t.includes('新版安装包')), '旧安装包点「记牌器」：提示装新版');
  let perm = 0;
  p.win.SvApp = { tracker: () => 'perm', trackerPerm: () => { perm += 1; } };
  p.ev('openTrackerPhone()');
  ok(shown(p.$('#trkPermOverlay')) && p.win.svBack() && !shown(p.$('#trkPermOverlay')), `没有悬浮窗权限：先说明，返回键能关掉`);
  p.ev('openTrackerPhone()'); p.$('#trkPermYes').click();
  ok(perm === 1 && !shown(p.$('#trkPermOverlay')), '点「去系统设置」才打开系统页面');
  p.ev("setTab('home')");
  ok([...p.d.querySelectorAll('#mSubTabs button')].some((b) => b.textContent === '记牌器'), '手机的「场景扩展」里有记牌器');
}

(async () => {
  for (const job of [() => pages('新界面', 'new', 1280, 860), () => pages('经典界面', 'old', 1280, 860), () => pages('手机宽度', 'old', 390, 844), reach, tracker, switchGame, audit, flow]) {
    try { await job(); } catch (e) {
      const d = document.querySelector('iframe').contentDocument;
      const tip = [...d.querySelectorAll('#toasts .toast')].map((t) => t.textContent).join(' | ');
      ok(false, `中断：${e.stack || e}\n页面上的提示：${tip || '没有'}`);
    }
  }
  await fetch('/__result', { method: 'POST', headers: { 'X-SVWB': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(out) });
})();
"""


def wait_idle(b):
    for _ in range(600):
        if not b.task and not b.loading:
            return True
        time.sleep(0.1)
    return False


def close_browser(p, tmp):
    """关掉自己开的这个浏览器。Edge 会另起进程，光关第一个不够：命令行里带着这次临时目录的才是自己的。"""
    if os.name == 'nt':
        subprocess.run(['powershell', '-NoProfile', '-Command',
                        f"Get-CimInstance Win32_Process | Where-Object {{ $_.Name -in 'msedge.exe','chrome.exe' -and $_.CommandLine -like '*{os.path.basename(tmp)}*' }}"
                        ' | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p.kill()
    p.wait(20)


def main_test(tmp, browser):
    from svwb_skinswap import server, updates
    game, data = os.path.join(tmp, 'game'), os.path.join(tmp, 'data')
    os.makedirs(data)
    make_game(game)
    other = os.path.join(tmp, 'game2')
    shutil.copytree(game, other)
    origin = tree(game)
    updates._request = mini.no_network
    server.game_running = lambda: None
    done, got = threading.Event(), []

    class Handler(server.Handler):
        CSP = server.Handler.CSP.replace("script-src 'self'", "script-src 'self' 'unsafe-eval'")       # 测试要用 eval 读页面里的变量

        def do_GET(self):
            if self.path == '/__test':
                return self._send(200, PAGE, 'text/html; charset=utf-8')
            js = {'/__test.js': PAGE_JS.replace('%A%', mini.SKIN_A).replace('%B%', mini.SKIN_B).encode(),
                  '/__hook.js': HOOK, '/__tracker_hook.js': TRACKER_HOOK}.get(self.path)
            if js is not None:
                return self._send(200, js, 'text/javascript; charset=utf-8')
            return super().do_GET()

        def do_POST(self):
            if self.path == '/__result':
                got.extend(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self._json({})
                return done.set()
            if self.path == '/__swap':         # 在两份一样的假游戏之间换；最后换回第一份
                wait_idle(b)
                b.choose_dir(other if b.cfg['game_dir'] == os.path.normpath(game) else game)
                return self._json({})
            if self.path == '/__pack':         # 导入一份只有两张卡的一代卡面数据包
                src, meta, pack = (os.path.join(tmp, n) for n in ('c1img', 'c1.json', 'c1.svcards'))
                os.makedirs(src)
                ids = ('100011010', '100012010')
                for i in ids:
                    mini.Image.new('RGB', (848, 1024), (0, 90, 200)).save(os.path.join(src, i + '0.webp'), 'WEBP')
                with open(meta, 'w', encoding='utf-8') as fp:
                    json.dump([{'id': i, 'name': '一代' + i, 'jp': '', 'cls': 0, 'set': '基础卡', 'type': 2, 'rar': 1, 'cost': 1, 'token': False} for i in ids], fp)
                build_classic_cards.main(src, meta, pack)
                b._import_cards1_file(pack)
                return self._json({})
            if self.path == '/__break':        # 设一张自定义卡面，再把存好的图片删掉
                b.set_custom_cards({'cid': CARD, 'fit': 'cover', 'data': base64.b64encode(png).decode()})
                for f in os.listdir(b._custom_cards_dir()):
                    os.remove(os.path.join(b._custom_cards_dir(), f))
                return self._json({})
            return super().do_POST()

        def _static(self, path):
            if path not in ('', '/', '/index.html', '/tracker.html'):
                return super()._static(path)
            with open(os.path.join(self.web_dir, os.path.basename(path) or 'index.html'), 'rb') as fp:
                hook = b'<script src="/__hook.js"></script>' + (b'<script src="/__tracker_hook.js"></script>' if path == '/tracker.html' else b'')
                return self._send(200, fp.read().replace(b'<head>', b'<head>' + hook, 1), 'text/html; charset=utf-8')

    buf = io.BytesIO()
    mini.Image.new('RGB', (300, 400), (200, 40, 40)).save(buf, 'PNG')
    png = buf.getvalue()
    # 和 test_backend 一样：演示模式建后台（不联网、不扫硬盘），再当成普通模式用
    b = server.Backend(data, demo=True)
    b.cfg['last_version'] = server.VERSION
    b._init_whats_new()
    b.quit_event.set()
    time.sleep(0.2)
    b.demo, b.quit_event = False, threading.Event()
    b._found_dirs = lambda *a, **k: {}
    Handler.backend, Handler.web_dir = b, os.path.join(ROOT, 'svwb_skinswap', 'web')
    httpd = server.Server(('127.0.0.1', 0), Handler)
    b.httpd, b.port = httpd, httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    b.choose_dir(game)
    wait_idle(b)
    p = subprocess.Popen([browser, '--headless=new', f'--user-data-dir={os.path.join(tmp, "browser")}', '--no-first-run',
                          '--no-default-browser-check', '--disable-gpu', '--disable-sync', '--disable-extensions', '--mute-audio',
                          '--disable-background-networking', '--disable-features=msImplicitSignin,Translate',
                          '--window-size=1400,900', f'http://127.0.0.1:{b.port}/__test'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        print('[界面]')
        if not done.wait(240):
            check(False, '4 分钟内没有跑完')
        for ok, what in got:
            check(ok, what)
        check(b.cfg['game_dir'] == os.path.normpath(game), '在第一份假游戏上测的')
        check(b.revert() and wait_idle(b) and tree(game) == origin, '全部还原后，游戏目录和一开始一样')
        check(len(got) >= 60, f'每一项都跑到了（{len(got)} 项）')
    finally:
        close_browser(p, tmp)
        if getattr(b, '_c1pack', None):
            b._c1pack.close()              # 不关的话 Windows 删不掉临时目录
        b.quit_event.set()
        httpd.shutdown()


if __name__ == '__main__':
    from svwb_skinswap import server_base
    exe = server_base.find_browser()
    if not exe:
        print('电脑上没有 Edge 或 Chrome，跳过网页界面自测')
        sys.exit(1 if os.environ.get('GITHUB_ACTIONS') else 0)
    os.makedirs(TMP_ROOT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='svwb_web_', dir=TMP_ROOT)
    for k in ('APPDATA', 'USERPROFILE', 'HOME'):
        os.environ[k] = tmp
    os.environ['SVWB_KNOWN_DIRS'] = os.path.join(tmp, 'known_dirs.json')
    try:
        main_test(tmp, exe)
    finally:
        for _ in range(20):        # 浏览器刚关，文件可能还占着一会儿
            shutil.rmtree(tmp, ignore_errors=True)
            if not os.path.isdir(tmp):
                break
            time.sleep(0.5)
    print()
    print('全部通过' if not FAILS else f'{len(FAILS)} 项没通过')
    sys.stdout.flush()
    os._exit(1 if FAILS else 0)
