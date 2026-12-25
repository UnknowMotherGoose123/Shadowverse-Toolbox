'use strict';
/* app-pet.js：场景扩展 →「伙伴显示」：没带伙伴时，对战里自己这边显示选定的伙伴（2026-12-23，后台 petpatch.py）。只有电脑国服能用。 */
function petCfg(st) { return (st && st.petShow) || {}; }
function petName(id) { const x = (S.pets || []).find((p) => p.id === id); return x ? x.name : ''; }
function renderPetBar(st) {
  const c = petCfg(st);
  $('#dotPet').hidden = !(st.game.ok && c.ok && c.pending);
  const tab = document.querySelector('#tabs .tab[data-tab="pet"]');
  if (tab) tab.hidden = !!st.game.phone;
  if (S.tab === 'pet') renderPets();
}
function renderPets() {
  const st = S.state, c = petCfg(st), game = st && st.game && st.game.ok;
  const note = !game ? '先选好游戏目录' : !c.ok ? (c.why || '这个游戏用不了伙伴显示') : S.petsWhy || '';
  $('#petNote').hidden = !note; $('#petNote').textContent = note;
  $('#petBody').hidden = !!note;
  if (note || !S.pets) return;
  $('#petSum').innerHTML = c.pending ? `<span class="on">${c.id ? `已选「${esc(petName(c.id))}」` : '已关闭'}</span> · 点「一键替换」生效`
    : c.id ? `「${esc(petName(c.id))}」已写进游戏` : '没有打开，游戏里保持原样';
  const tile = (id, name, img, off) => `<button type="button" class="home-tile pet-tile${c.id === id ? ' is-b' : ''}" data-pet="${id}" aria-pressed="${c.id === id}"${off ? ' disabled title="游戏里还没下载这个伙伴的资源"' : ''}>${img}${c.id === id ? '<i class="cc-badge">已选</i>' : ''}<span>${esc(name)}</span></button>`;
  setTiles($('#petGrid'), S.pets, [tile(0, '不显示（原版）', '<em class="pet-off" aria-hidden="true">关</em>', false)].concat(
    S.pets.map((p) => tile(p.id, p.name, `<img src="/api/avatar_icon?kind=pet&id=${p.id}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`, !p.downloaded))), '');
}
async function openPets() {
  renderPets();
  if (S.pets && S.petsDir === S.state.game.dir) return;        // 换了游戏目录要重新读
  if (!petCfg(S.state).ok) return;
  try {
    const dir = S.state.game.dir, r = await api('/api/pets');
    S.pets = r.pets; S.petsWhy = r.why; S.petsDir = dir;
  } catch (e) { fail(e); return; }
  renderPets();
}
$('#petGrid').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-pet]');
  if (!b || b.disabled) return;
  const id = Number(b.dataset.pet);
  if (id === petCfg(S.state).id) return;
  try { onState(await api('/api/pet', { id })); } catch (err) { fail(err); }
  renderPets();
});
