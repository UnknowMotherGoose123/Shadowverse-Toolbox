"""没有专属边框的皮肤带一代边框：小头像包的分配和主数据写入自测（不用游戏，用假的皮肤表）。

python tools/test_borrow_slots.py
全部通过最后打印 ALL_FRAME_HOSTS_TESTS_OK。
"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from svwb_skinswap import classic  # noqa: E402
from svwb_skinswap.core import SkinSwapper  # noqa: E402

FAILS = []


def check(name, ok, info=''):
    print(('OK   ' if ok else 'FAIL ') + name + (f'  {info}' if info else ''))
    if not ok:
        FAILS.append(name)


def skin(sid, typ=0, base=0, cls=None):
    return [sid, sid, f'皮肤{sid}', cls or sid % 10, cls or sid % 10, 1, typ, 0, False, base, 0]


# 普通 1001、1002、1003；底子是别人的 1316；豪华 1201、1203；剧情人物 9012～9016
LSM = {str(r[0]): r for r in [skin(100000, 2, cls=99), skin(100001, cls=99), skin(1001), skin(1002), skin(1003), skin(1316, 0, 1006),
                              skin(1201, 1), skin(1203, 1)] + [skin(9010 + i) for i in range(2, 7)]}
SIX = SkinSwapper.FRAME_SIX
HEADS = ['1001', '1002', '1003', '1201', '1203', '9011', '9012', '9013', '9014', '9015', '9016', '9031', '9032']
ROWS = {f'Card/Header/log_leader_{h}': {'h': h} for h in HEADS}
ROWS.update({x.format(f): {'h': x} for x in SIX for f in ('100000', '1203')})
ROWS.update({x.format('1201'): {'h': x} for x in SIX if 'mask' not in x})
MISSING = set()


class Pack:
    leaders = {str(c): {'id': str(c)} for c in range(9001, 9010)}


class Table:
    """假主数据：只有 LeaderSkinMaster。"""
    header = ('LeaderSkinMaster',)

    def __init__(self):
        self.rows = [list(r) for r in LSM.values()]

    def table(self, _n):
        return self.rows

    def set_table(self, _n, rows, high=False):
        self.rows = rows


def make(pairs, add, hosts=None, intl=False):
    sw = SkinSwapper.__new__(SkinSwapper)
    sw.classic_pack, sw.classic, sw.classic_frames = Pack(), [list(p) for p in pairs], True
    sw.classic_addframe, sw.classic_noframe = set(add), set()
    sw.state = {'classic_hosts': hosts or {}}
    sw._lsm = lambda rows=None: LSM
    sw._rows = lambda: ROWS
    sw._file_ok = lambda r: r['h'] not in MISSING
    sw.is_intl = lambda: intl
    return sw


def plan(sw, swaps=()):
    skip = {a for a, _b, p in swaps if not p or 'model' in p}
    return sw.classic_hosts_plan(ROWS, sw._classic_pairs(skip), list(swaps))


def main():
    classic._classic_frames_zip = lambda: True
    special = make([('1201', '9001'), ('1203', '9002'), ('1002', '9003')], [])
    special._asset_index = lambda rows: ({'1001': ['Battle/Timeline/ev_1001']}, {})
    models = {f'Prefabs/LeaderSkin/class_{sid}': {'h': sid} for sid in ('1001', '1002', '1003')}
    special._rows = lambda: models
    parts = special.CLASSIC_DONOR_PARTS
    check('底模排除自带进化演出的皮肤；同职业优先、没有时用最小编号',
          special._classic_donor_swaps() == [('1201', '1002', parts), ('1203', '1003', parts)])
    special._file_ok = lambda r: False
    check('底模都没下载时不借用', not special._classic_donor_swaps())
    one = [('1001', '9001')]
    check('没选带边框：不加', plan(make(one, [])) == {})
    got = plan(make(one, ['1001']))
    check('先用不在皮肤表里的剧情人物', got == {'1001': ['9011', '9031', '9032', '9012', '9013', '9014']}, got)
    sw = make([('1001', '9001'), ('1002', '9002'), ('1003', '9003')], ['1001', '1002', '1003'])
    got = plan(sw)
    n = [h for v in got.values() for h in v]
    check('一个包只放一张；不够六个的不加；方案里皮肤自己的包不用',
          len(got) == 1 and len(set(n)) == len(n) and not {'1001', '1002', '1003'} & set(n), got)
    keep = ['9016', '9015', '9014', '9013', '9012', '9011']
    check('上次用的接着用', plan(make(one, ['1001'], {'1001': keep})) == {'1001': keep})
    reused = make(one, ['1001'], {'1001': keep})
    checked = []
    reused._file_ok = lambda row: checked.append(row['h']) or True
    check('原来六张都可用，不检查其它头像包', plan(reused) == {'1001': keep}
          and [h for h in checked if h in HEADS] == keep, checked)
    recovered = plan(make(one, ['1001'], {'1001': ['9016'] * 6}))
    check('旧记录有重复编号，重新分配六个不同的头像包', len(set(recovered['1001'])) == 6)
    reused._lsm = lambda: {**LSM, '1204': skin(1204, 1, 1203)}
    check('只检查选中皮肤时也要排除其它皮肤共用的边框', not reused.classic_frame_targets(ROWS, only={'1203'}))
    got = plan(make(one, ['1001'], {'1001': keep}), [('9016', '1002', None)])
    check('上次用的包被换皮占了：换一组', '9016' not in got['1001'] and len(set(got['1001'])) == 6, got)
    check('这一位另设了战斗界面：不加', plan(make(one, ['1001']), [('1001', '1002', ('battle_ui',))]) == {})
    check('这一位整套换皮：一代让位，不加', plan(make(one, ['1001']), [('1001', '1002', None)]) == {})
    check('这一位只另设了语音：照加', set(plan(make(one, ['1001']), [('1001', '1002', ('voice',))])) == {'1001'})
    sw = make([(a, '9001') for a in ('1316', '1201', '100001')], ['1316', '1201', '100001'])
    check('底子是别人的、自己有专属边框的、默认皮肤不走这条路', plan(sw) == {})
    can = sw.classic_add_targets(ROWS)
    check('能加的名单', can == {'1001', '1002', '1003', '9012', '9013', '9014', '9015', '9016'}, can)
    check('底图选六张都齐的', sw._frame_template(ROWS) == '1203')
    MISSING.add('9011')
    check('没下载的包不用', '9011' not in plan(make(one, ['1001']))['1001'])
    MISSING.clear()
    sw = make(one, ['1001'], intl=True)
    check('国际服不加', plan(sw) == {} and sw.classic_addframe_effective() == [] and not sw.classic_add_targets(ROWS))

    sw = make([('1001', '9001'), ('1002', '9002'), ('1201', '9003')], ['1001'])
    slots = sw._classic_frame_slots(ROWS, (), [])
    check('自己有专属边框的照旧换自己的', slots == {'1201': '1201', '1001': '1001'}, slots)
    mm = Table()
    sw._classic_yield = {}
    sw._master_skin_types(mm, [], [('1001', '9001'), ('1002', '9002')], [], slots, ROWS)
    by = {str(r[0]): r for r in mm.rows}
    check('主数据只改自己那一行，底子还是自己',
          (by['1001'][6], by['1001'][9]) == (2, 0) and all(by[k] == LSM[k] for k in by if k != '1001'))

    prev = {'classic_hosts': {'1001': keep}, 'classic_addframe': ['1001']}
    sw = make(one, ['1001'], {'1001': keep})
    check('只替换选中的：包被占走的跟着重做', sw._hosts_moved([('9016', '1002', None)], {'skin:9016'}, prev) == {'skin:1001'})
    check('没被占的不重做', sw._hosts_moved([('1002', '1003', None)], {'skin:1002'}, prev) == set())
    pairs = [('1201', '9001'), ('1203', '9002')]
    partial = make(pairs, [])
    partial.state.update(classic=pairs, classic_noframe=['1203'])
    partial.classic_noframe = {'1201'}
    partial._pick_classic([], [], {'skin:1201'}, partial.state, pairs)
    check('专属边框只更新选中组，未选中的沿用旧设置', partial.classic_noframe == {'1201', '1203'})
    from svwb_skinswap import core_classic
    keep_hf = core_classic.hotfix
    try:
        for label, applied, now, want in (('打上过、现在没了：提醒重做', [1001], {'evo': 'orig'}, True), ('还在：不提醒', [1001], {'evo': 'patched', 'frames': {1001: ()}}, False),
                                          ('上次就没打上：不反复提醒', [], {'evo': 'orig'}, False), ('认不出新代码：不提醒', [1001], {'evo': 'unknown'}, False)):
            core_classic.hotfix = types.SimpleNamespace(status=lambda d, now=now: [{'path': 'p', **now}], _active_copy=lambda ps: ps[0])
            sw = make(one, ['1001'])
            sw.data_dir, sw.state = '', {'hotfix': {'p': [{'off': 1}, {'evo': [], 'frames': applied}]}}
            check('边框的代码补丁' + label, sw.frames_lost() is want)
    finally:
        core_classic.hotfix = keep_hf

    if FAILS:
        print(f'{len(FAILS)} 项没通过')
        return 1
    print('ALL_FRAME_HOSTS_TESTS_OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
