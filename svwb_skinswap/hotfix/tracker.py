"""游戏代码补丁：记牌器（只用 Debug.Log 把自己这边的卡组和出牌写进本机的游戏日志）。

2026-12-21 从 hotfix.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import struct


# ------------------------------------------------------------------ 记牌器（测试，2026-12-18）
# 记牌器：开局读出自己的完整卡组，实时记下打出的牌，能导出卡组。
# 这里只记自己这边的；对手那边公开的内容在 oppo.py（2026-12-29）。游戏日志里原本没有这些，所以在 View.bytes 里写两种日志（工具读 Player.log，见 cardtracker.py）：
# ① 卡组：进对战以后服务器只给牌库剩余张数，卡组内容要在选好卡组的界面上读。这些界面的方法第一个参数就是完整的 DeckInfo，
#    方法开头加 try { if (deck != null) Debug.LogError(PortalDeckUrlUtility.GetUrlFromDeck(deck)); } catch {}，
#    日志里就是一行官网卡组链接（…/deck/detail/?hash=赛制.职业.每张卡的 HashId）。出错吞掉，不影响匹配。
# ② 打出的牌：BattleLogPagePlayCardContents.Apply(清单, isAlly) 是对战里「已打出的牌」页面的数据，服务器每次回应后都会刷新
#    （BattleView.ImmediateUpdate）。我方且张数变了才写：PlayCard, CardId = 10124110, CardId = …（整份清单，按打出顺序）。
# ③ 算牌库剩余用的状态：BattleViewServerData.Update(战斗状态) 每次更新都会走到，开头写一行我方的
#    Hand <牌库张数> <回合> <先手 1/0> <换牌结束 1/0> <编号>/<卡号> … Field <编号>/<卡号> …（手牌在 Field 前，场上在后）。
#    服务器只告诉牌库还剩几张；每张牌有自己的编号，靠它分清新出现的牌是抽上来的还是效果生成的（cardtracker.Live）。
# 写日志用 Debug.Log，不能用 LogError（2026-12-18 用记牌器的时候游戏有卡顿）：游戏里的网易崩溃组件
#    （Hunter4CSWizard2.HandleLog）收到报错级别的日志就当场算 MD5、调 CrashHunter_PostScriptDump 生成一份错误报告交给
#    上报组件，每次出牌、对手每动一下都卡，还会把这几行当错误报上去。普通级别（Log、LogWarning）它不管。
#    ③ 同一份状态会连着刷新好几次：和界面手里那份（_players）是同一个对象就不写。
# 加不了新字符串和新的局部变量表，用的都是游戏代码里现成的。和诊断补丁放在同一块尾部记录里，还原走同一套。国际服不支持。
TRK_MARK, TRK_SEP = 'PlayCard', ', CardId = '
TRK_HAND, TRK_FIELD, TRK_SP, TRK_SL = 'Hand', 'Field', ' ', '/'
TRK_STATE = ('Wizard2.View', 'BattleViewServerData', 'Update')
TRK_APPLY = ('Wizard2.View', 'BattleLogPagePlayCardContents', 'Apply')
TRK_URL = ('PortalDeckUrlUtility', 'GetUrlFromDeck')
_V, _QP = 'Wizard2.View', 'Wizard2.View.Metaverse.BattleSummary.QuickPlay'
TRK_DECKS = ((_V, 'RandomMatchView', 'UpdateViewOnDeckData', True),          # 匹配界面：打开、换模式、换卡组
             (_V, 'NtShadowbrawlView', 'UpdateViewOnDeckData', False),
             (_V, 'BattleResultLastPage', 'OnClickMatchingButton', False),   # 结算页直接再匹配
             (_V, 'PracticeBattle', 'SetDeckForUser', False),                # 练习
             (_V, 'TwoPickCardSelectView', 'UpdateDeckInfo', False),         # 2Pick 选牌
             # 2026-12-20 记牌器在广场赛中没有正常读取牌组。乐园里的对战、大奖赛走各自的界面
             (_QP, 'RankMatchView', 'UpdateSelectedMyDeck', False),          # 乐园里的快速对战
             (_QP, 'StarterMatchView', 'UpdateSelectedMyDeck', False),
             ('Wizard2.View.Metaverse', 'UIFestivalRepresentativeMatchMenuView', 'SetSelectedDeck', False),
             (_V, 'TwoPickLobbyView', 'InitializeDeck', False),
             (_V, 'GrandprixLobbyView', 'InitializeDeck', False))
# ④ 2026-12-20 用能把手牌洗回牌堆的牌之后被洗回牌堆的牌没有正确显示，还有手牌超出上限后爆掉的牌也没被移除。
#    只看状态推断不出爆掉的是哪张，洗回几张又抽几张（张数没变）也看不出来。服务器其实会发明细，游戏拿来播动画
#    （BattleResponseRunner.Run → BattleView 的这几个方法），开头各写一行自己这边的：
#    Card <进手牌张数> <编号>/<卡号> …  抽牌，爆掉的排在进手牌的后面（游戏自己的对战记录也是这么认的）
#    CardBack <编号>/<卡号> …           手牌回牌库
#    DeckList <编号>/<卡号>             效果塞进牌库（一张一行）
#    DeckSelect <编号>/<卡号> …         从牌库直接上场
#    场上的牌回牌库（BounceIntoDeck）没加：要改写原代码，而牌从场上不见、牌库同时变多，推断就够准。
TRK_DRAW, TRK_BACK, TRK_PUSH, TRK_PUT = 'Card', 'CardBack', 'DeckList', 'DeckSelect'


def _heap_table(a, tb):
    """0x0B～0x1B 号元数据表：(起点, 行数)。_Asm 只算到 MemberRef，后面这些补丁很少用到，用的时候再算。"""
    r = a.raw
    t = a.md + a.streams['#~']
    valid = struct.unpack_from('<Q', r, t + 8)[0]
    rows, q = [0] * 64, t + 24
    for i in range(64):
        if valid >> i & 1:
            rows[i] = struct.unpack_from('<I', r, q)[0]
            q += 4
    b, s = a.bidx, a.sidx

    def simple(x):
        return 2 if rows[x] < 0x10000 else 4

    def coded(bits, tbs):
        return 2 if max(rows[x] for x in tbs) < (1 << (16 - bits)) else 4
    mdor = coded(1, (0x06, 0x0A))
    sizes = {0x0B: 2 + coded(2, (0x04, 0x08, 0x17)) + b,
             0x0C: coded(5, (0x06, 0x04, 0x01, 0x02, 0x08, 0x09, 0x0A, 0x00, 0x0E, 0x17, 0x14, 0x11, 0x1A, 0x1B, 0x20,
                             0x23, 0x26, 0x27, 0x28, 0x2A, 0x2C, 0x2B)) + coded(3, (0x06, 0x0A)) + b,
             0x0D: coded(1, (0x04, 0x08)) + b, 0x0E: 2 + coded(2, (0x02, 0x06, 0x20)) + b,
             0x0F: 6 + simple(0x02), 0x10: 4 + simple(0x04), 0x11: b, 0x12: simple(0x02) + simple(0x14), 0x13: simple(0x14),
             0x14: 2 + s + coded(2, (0x02, 0x01, 0x1B)), 0x15: simple(0x02) + simple(0x17), 0x16: simple(0x17), 0x17: 2 + s + b,
             0x18: 2 + simple(0x06) + coded(1, (0x14, 0x17)), 0x19: simple(0x02) + 2 * mdor, 0x1A: s}
    at = a.mr[0] + a.mr[1] * a.mr[2]
    for x in range(0x0B, tb):
        at += rows[x] * sizes[x]
    return at, rows[tb]


def _sig_blob(a, tb, i):
    """StandAloneSig（0x11）/ TypeSpec（0x1B）第 i 行（从 1 起）的签名。"""
    at, n = _heap_table(a, tb)
    if not 1 <= i <= n:
        return b''
    b = a.bidx
    return a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + (i - 1) * b)[0])


def _local_sig_tok(a, blobs):
    """StandAloneSig（0x11）里内容等于 blobs 之一的局部变量表：(令牌, blob)；没有返回 None。"""
    at, n = _heap_table(a, 0x11)
    b = a.bidx
    for i in range(n):
        blob = a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + i * b)[0])
        if blob in blobs:
            return 0x11000001 + i, blob
    return None


def _generic_tok(a, generic, arg, name):
    """泛型实例 generic<arg> 上名为 name 的成员引用令牌（如 IReadOnlyList`1<BattleHandCardMpo>.get_Item）；没有返回 None。"""
    def enc(tn):
        out = []
        for row in range(1, a.tr[2] + 1):
            if a.typeref(row)[1] == tn:
                v = row << 2 | 1
                out.append(bytes([v]) if v < 0x80 else struct.pack('>H', v | 0x8000) if v < 0x4000 else struct.pack('>I', v | 0xC0000000))
        return out
    want = {b'\x15\x12' + g + b'\x01\x12' + x for g in enc(generic) for x in enc(arg)}
    at, n = _heap_table(a, 0x1B)
    b = a.bidx
    specs = {i + 1 for i in range(n) if a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + i * b)[0]) in want}
    st, sz, cnt, csz = a.mr
    for i in range(cnt):
        q = st + i * sz
        cls = struct.unpack_from('<H' if csz == 2 else '<I', a.raw, q)[0]
        if cls & 7 == 4 and cls >> 3 in specs \
                and a.string(struct.unpack_from('<H' if a.sidx == 2 else '<I', a.raw, q + csz)[0]) == name:
            return 0x0A000001 + i
    return None


def _method_sig(a, row):
    q = a.m_start + (row - 1) * a.m_size + 8 + a.sidx
    return a.blob(struct.unpack_from('<H' if a.bidx == 2 else '<I', a.raw, q)[0])


def _tracker_decks(a):
    """要插「写卡组链接」的方法 [(MethodDef 行, RVA)] 和 GetUrlFromDeck 的令牌。第一个参数必须就是 DeckInfo。"""
    url = [r for r, (nm, rva) in a.methods_of('Wizard2.View', TRK_URL[0]).items() if nm == TRK_URL[1] and rva]
    if len(url) != 1:
        raise HotfixError('找不到卡组转链接的代码 GetUrlFromDeck（游戏代码可能更新了）')
    us = _method_sig(a, url[0])                   # 00 01 0e <DeckInfo>：静态、1 个参数、返回 string
    if us[:3] != b'\x00\x01\x0e' or us[3:4] != b'\x12':
        raise HotfixError('GetUrlFromDeck 的参数和预期不一样（游戏代码可能更新了）')
    out = []
    for ns, tn, mn, must in TRK_DECKS:
        hit = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items()
               if nm == mn and rva and _method_sig(a, r)[:1] == b'\x20' and _method_sig(a, r)[3:].startswith(us[3:])]
        if len(hit) == 1:
            out.append(hit[0])
        elif must:
            raise HotfixError(f'找不到匹配界面显示卡组的代码 {tn}.{mn}（游戏代码可能更新了）')
    return out, 0x06000000 | url[0]


def _tracker_apply_row(a):
    hit = [(r, rva) for r, (nm, rva) in a.methods_of(*TRK_APPLY[:2]).items() if nm == TRK_APPLY[2] and rva]
    return hit[0] if len(hit) == 1 else None


def _guarded(a, rva, body, exc, extra_lsig=0, stack=4, code=None):
    """在方法最前面加一段 try { body } catch (Exception) { }，原方法体整段跟在后面（分支都是相对的，不用改）。
    body 里跳到自己末尾就是结束。code：原方法体的等价写法，不用局部变量，所以局部变量表可以随便换。"""
    m = _parse_method_blob(a, rva)
    if code is not None:
        m['code'] = code
    elif extra_lsig and m['lsig']:
        # 只能换成前面几项和原来完全一样、后面多出几个的表（原代码用的序号不变）
        old, new = _sig_blob(a, 0x11, m['lsig'] & 0xFFFFFF), _sig_blob(a, 0x11, extra_lsig & 0xFFFFFF)
        if not (len(old) > 2 and old[0] == new[0] == 7 and new[2:].startswith(old[2:])):
            raise HotfixError('方法原来的局部变量和要换的表对不上')
    t = len(body) + 2                              # try：body; leave.s 原代码
    pre = body + b'\xde\x03' + b'\x26\xde\x00'     # catch：pop; leave.s 原代码
    eh = [(0, 0, t, t, 3, exc)] + [(fl, to + len(pre), tl, ho + len(pre), hl, ft + len(pre) if fl == 1 else ft)
                                   for fl, to, tl, ho, hl, ft in m['eh']]
    return _pack_method_blob(max(m['maxs'], stack), extra_lsig or m['lsig'], pre + m['code'], eh, m.get('init_locals', True))


def _tracker_state_row(a):
    hit = [(r, rva) for r, (nm, rva) in a.methods_of(*TRK_STATE[:2]).items()
           if nm == TRK_STATE[2] and rva and _method_sig(a, r)[:4] == b'\x20\x01\x01\x12']
    return hit[0] if len(hit) == 1 else None


def _tracker_state_body(a, exc, i4, log, concat, tostr):
    """③ 那一行状态的新方法体 (行, RVA, 方法体)。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    hit = _tracker_state_row(a)
    strs = _us_tokens(a, (TRK_HAND, TRK_FIELD, TRK_SP, TRK_SL))
    P, H, F = 'BattleStatePlayerMpo', 'BattleHandCardMpo', 'BattleFieldCardMpo'
    tok = {k: _any_method_tok(a, t, k) for t, ks in ((P, ('get_DeckCount', 'get_Turn', 'get_IsFirstSide', 'get_IsEndMulligan',
                                                          'get_HandCards', 'get_FieldCards')), ('BattleRootMpo', ('Players',)))
           for k in ks}
    lists = []
    for getter, t in (('get_HandCards', H), ('get_FieldCards', F)):
        lists.append((tok[getter], _generic_tok(a, 'IReadOnlyCollection`1', t, 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', t, 'get_Item'),
                      _any_method_tok(a, t, 'get_UniqueId'), _any_method_tok(a, t, 'get_CardId')))
    box = {}
    for row in range(1, a.tr[2] + 1):
        if a.typeref(row)[1] in ('CardId', 'BattleCardUniqueId'):
            box.setdefault(a.typeref(row)[1], 0x01000000 | row)
    loc = _local_sig_tok(a, (b'\x07\x02\x08\x0e',))                          # 0 = int，1 = string
    if not (hit and loc and len(strs) == 4 and len(box) == 2 and all(tok.values()) and all(all(x) for x in lists)):
        raise HotfixError('找不到对战状态的代码或它用到的类型（游戏代码可能更新了）')
    row, rva = hit
    # 原代码第一句：this._players = root.Players（ldarg.0; ldarg.1; ldfld Players; stfld _players）
    ins = [x[1] for x in _decode_il(_parse_method_blob(a, rva)['code'])[:4]]
    held = struct.unpack_from('<I', ins[3], 1)[0] if ([x[:1] for x in ins] == [b'\x02', b'\x03', b'\x7b', b'\x7d']
                                                      and ins[2][1:] == T(tok['Players'])) else 0
    if held >> 24 != 0x04:
        raise HotfixError('对战状态更新的代码和预期不一样（游戏代码可能更新了）')
    code, fix, lab = bytearray(), [], {}

    def br(op, label):                                                        # 一律用长跳转
        code.extend(bytes([op]) + b'\0\0\0\0')
        fix.append((len(code), label))
    me = b'\x03\x7b' + T(tok['Players']) + b'\x16\x9a'                         # root.Players[0]：自己
    cat = b'\x6f' + T(tostr) + b'\x28' + T(concat) + b'\x0b'                     # .ToString(); Concat(3); stloc.1

    def add(sep, value, boxtok):                                              # s = s + sep + value
        code.extend(b'\x07\x72' + T(strs[sep]) + value + b'\x8c' + T(boxtok) + cat)
    code += b'\x03'; br(0x39, 'end')
    code += b'\x03\x7b' + T(tok['Players']); br(0x39, 'end')
    code += b'\x02\x7b' + T(held) + b'\x03\x7b' + T(tok['Players']); br(0x3B, 'end')      # this._players == root.Players
    code += b'\x72' + T(strs[TRK_HAND]) + b'\x0b'
    for g in ('get_DeckCount', 'get_Turn', 'get_IsFirstSide', 'get_IsEndMulligan'):
        add(TRK_SP, me + b'\x6f' + T(tok[g]), i4)
    for k, (lst, cnt, item, uid, cid) in enumerate(lists):
        if k:
            code += b'\x07\x72' + T(strs[TRK_SP]) + b'\x72' + T(strs[TRK_FIELD]) + b'\x28' + T(concat) + b'\x0b'
        code += me + b'\x6f' + T(lst); br(0x39, f'done{k}')                   # 没有这个清单就跳过
        code += b'\x16\x0a'; br(0x38, f'cond{k}')
        lab[f'loop{k}'] = len(code)
        one = me + b'\x6f' + T(lst) + b'\x06\x6f' + T(item)
        add(TRK_SP, one + b'\x6f' + T(uid), box['BattleCardUniqueId'])
        add(TRK_SL, one + b'\x6f' + T(cid), box['CardId'])
        code += b'\x06\x17\x58\x0a'
        lab[f'cond{k}'] = len(code)
        code += b'\x06' + me + b'\x6f' + T(lst) + b'\x6f' + T(cnt); br(0x3F, f'loop{k}')
        lab[f'done{k}'] = len(code)
    code += b'\x07\x28' + T(log)
    for more in (_boost_hand, _oppo_hand):                                    # 手牌的增幅次数、对手的手牌张数；认不出就不写
        try:
            code += more(a, _Refs(a), b'\x03\x7b' + T(tok['Players']), tok['get_HandCards'])
        except HotfixError:
            pass
    lab['end'] = len(code)
    for at, label in fix:
        struct.pack_into('<i', code, at - 4, lab[label] - at)
    return row, rva, _guarded(a, rva, bytes(code), exc, extra_lsig=loc[0], stack=6)


def _sig_locals(blob):
    """局部变量表里每一项的类型字节；碰到没见过的写法返回 None。"""
    def num(i):
        x = blob[i]
        return (x, i + 1) if x < 0x80 else ((x & 0x3F) << 8 | blob[i + 1], i + 2) if x < 0xC0 else (0, i + 4)

    def skip(i):
        x = blob[i]
        if 1 <= x <= 0x0E or x in (0x18, 0x19, 0x1C):
            return i + 1
        if x in (0x11, 0x12, 0x13, 0x1E):
            return num(i + 1)[1]
        if x in (0x0F, 0x10, 0x1D, 0x45):
            return skip(i + 1)
        if x == 0x15:
            i = skip(i + 1)
            n, i = num(i)
            for _ in range(n):
                i = skip(i)
            return i
        raise ValueError(hex(x))
    try:
        if blob[0] != 7:
            return None
        n, i = num(1)
        out = []
        for _ in range(n):
            j = skip(i)
            out.append(bytes(blob[i:j]))
            i = j
        return out
    except (ValueError, IndexError):
        return None


def _tracker_extra(a, build=True):
    """记牌器在 2026-12-20 加的几处 [(MethodDef 行, 原 RVA, 新方法体或 None, 必须有)]：
    广场赛的卡组、抽牌、回牌库、塞进牌库、从牌库上场。每处单独认，认不出就不加（只是少一项记录，不影响别的）。
    build=False 只认位置和要用的引用，不看方法体：已经打过补丁的代码也能用，查装没装全。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    one = lambda t, n, ns='UnityEngine', sig=None: (a.memberref_toks(ns, t, n, sig) or [0])[0]         # noqa: E731
    exc, i4 = a.typeref_tok('System', 'Exception'), a.typeref_tok('System', 'Int32')
    log, concat, tostr = one('Debug', 'Log', sig=DIAG_LOGERROR_SIG), one('String', 'Concat', 'System', b'\x00\x03\x0e\x0e\x0e\x0e'), one('Object', 'ToString', 'System', b'\x20\x00\x0e')
    strs = _us_tokens(a, (TRK_DRAW, TRK_BACK, TRK_PUSH, TRK_PUT, TRK_SP, TRK_SL))
    loc2 = _local_sig_tok(a, (b'\x07\x02\x08\x0e',))                          # 0 = int，1 = string
    box = ('CardId', 'BattleCardUniqueId')
    if not (exc and i4 and log and concat and tostr and loc2):
        return []
    url = [r for r, (nm, rva) in a.methods_of('Wizard2.View', TRK_URL[0]).items() if nm == TRK_URL[1] and rva]
    if len(url) != 1:
        return []
    say = b'\x28' + T(0x06000000 | url[0]) + b'\x28' + T(log)                    # Debug.Log(GetUrlFromDeck(栈顶的卡组))
    cat = b'\x6f' + T(tostr) + b'\x28' + T(concat)                              # .ToString(); Concat(3)
    di = _method_sig(a, url[0])[3:]                                            # DeckInfo 的类型字节（12 xx）
    out = []

    def find(ns, tn, mn, head):
        hit = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items() if nm == mn and rva and _method_sig(a, r).startswith(head)]
        return hit[0] if len(hit) == 1 else None

    def add(hit, make, must=True):
        """make(行) 返回 (方法开头的代码, 局部变量表或 0)；抛异常 = 认不出。"""
        if not hit:
            return
        row, rva = hit
        try:
            code, lsig = make(row)
            body = _guarded(a, rva, code, exc, extra_lsig=lsig, stack=6) if build else None
        except (HotfixError, TypeError, IndexError, struct.error):
            return
        out.append((row, rva, body, must))

    def boxed(tok):
        """取出来的值装箱用的类型：按成员引用写明的返回值认（有的卡号是 int，有的是 CardId）。"""
        q = a.mr[0] + ((tok & 0xFFFFFF) - 1) * a.mr[1] + a.mr[3] + a.sidx
        sg = a.blob(struct.unpack_from('<H' if a.bidx == 2 else '<I', a.raw, q)[0])
        rt = sg[1:] if sg[:1] == b'\x06' else sg[2:]         # 字段 06 <类型>；方法 20 00 <类型>
        if rt[:1] == b'\x08':
            return T(i4)
        ref = rt[1:] + b'\0\0\0'
        v = ref[0] if ref[0] < 0x80 else (ref[0] & 0x3F) << 8 | ref[1]
        if rt[:1] != b'\x11' or v & 3 != 1 or a.typeref(v >> 2)[1] not in box:
            raise HotfixError('编号或卡号的类型和预期不一样')
        return T(0x01000000 | v >> 2)

    def need(*toks):
        if not all(toks):
            raise HotfixError('缺少引用')
        return toks[0] if len(toks) == 1 else toks

    # ---- 广场赛（报名页）：UpdateDecks 里按登记的编号找卡组的那个小函数，找到的就是登记的
    def entry(row):
        m = _parse_method_blob(a, a.method(row)[1])
        c = m['code'][-15:]                        # ldarg1; ldfld DeckId; ldarg0; ldfld selectedDeckId; ceq; ret
        if not (c[0] == 0x03 and c[1] == 0x7B and c[6] == 0x02 and c[7] == 0x7B and c[12:] == b'\xfe\x01\x2a'):
            raise HotfixError('和预期不一样')
        tail = b'\x03' + say
        return b'\x03\x2c' + bytes([14 + len(tail)]) + c[:12] + b'\x33' + bytes([len(tail)]) + tail, 0
    hits = [(r, rva) for i, (_ns, tn, ml) in enumerate(a.types) if tn.startswith('<>c__DisplayClass')
            for r in range(ml, a.types[i + 1][2] if i + 1 < len(a.types) else a.n_methods + 1)
            for nm, rva in (a.method(r),) if rva and nm == '<UpdateDecks>b__0' and _method_sig(a, r) == b'\x20\x01\x02' + di]
    add(hits[0] if len(hits) == 1 else None, entry)
    # ---- 私人广场赛：UpdateDeckSlot(第几格, 卡组, 要几副)
    add(find('Wizard2.View.Metaverse', 'PrivateLobbyTournamentMainPage', 'UpdateDeckSlot', b'\x20\x03\x01\x08' + di + b'\x08'),
        lambda row: (b'\x04\x2c' + bytes([1 + len(say)]) + b'\x04' + say, 0))

    # ---- 广场赛打到一半：每轮之间的进度页带着自己登记的卡组
    def progress(row):
        cnt, item = need(_generic_tok(a, 'IReadOnlyCollection`1', 'DeckInfo', 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', 'DeckInfo', 'get_Item'))
        sig = _method_sig(a, row)
        want = sig.find(di)                        # 第 8 个参数 IReadOnlyList<DeckInfo>
        if want < 0 or sig[1] != 13:
            raise HotfixError('和预期不一样')
        code, at = b'', b'\x0e\x08'
        for k in (2, 1, 0):                        # 从后往前拼：张数不够就跳到末尾
            n = bytes([0x16 + k])
            code = at + b'\x6f' + T(cnt) + n + b'\x31' + bytes([len(at) + 6 + len(say) + len(code)]) + at + n + b'\x6f' + T(item) + say + code
        return at + b'\x2c' + bytes([len(code)]) + code, 0
    add(find('Wizard2.View', 'TournamentProgressViewData', '.ctor', b'\x20'), progress)

    # ---- 一行写整份清单：s = 开头 [+ 张数]; for (i…) s += " " + 编号 + "/" + 卡号
    def line(mark, lst, only, num, cnt, item, uid, cid):
        need(cnt, item, uid, cid, strs.get(mark), strs.get(TRK_SP), strs.get(TRK_SL))
        one_ = lst + b'\x06\x6f' + T(item)
        head = b'\x72' + T(strs[mark]) + b'\x0b'
        if num:
            head += b'\x07\x72' + T(strs[TRK_SP]) + num + b'\x8c' + T(i4) + cat + b'\x0b'
        loop = (b'\x07\x72' + T(strs[TRK_SP]) + one_ + b'\x6f' + T(uid) + b'\x8c' + boxed(uid) + cat
                + b'\x72' + T(strs[TRK_SL]) + one_ + b'\x6f' + T(cid))
        # 上面栈里是 s+" "+编号 和 "/"，再拼卡号
        loop += b'\x8c' + boxed(cid) + cat + b'\x0b' + b'\x06\x17\x58\x0a'
        cond = b'\x06' + lst + b'\x6f' + T(cnt)
        code = head + b'\x16\x0a' + b'\x38' + struct.pack('<i', len(loop)) + loop + cond + b'\x3f' + struct.pack('<i', -(len(loop) + len(cond) + 5)) + b'\x07\x28' + T(log)
        pre = only and only + b'\x39' + struct.pack('<i', len(lst) + 5 + len(code))
        return (pre or b'') + lst + b'\x39' + struct.pack('<i', len(code)) + code, loc2[0]
    H, F = 'BattleHandCardMpo', 'BattleFieldCardMpo'
    hand = lambda: (_generic_tok(a, 'IReadOnlyCollection`1', H, 'get_Count'), _generic_tok(a, 'IReadOnlyList`1', H, 'get_Item'),   # noqa: E731
                    _any_method_tok(a, H, 'get_UniqueId'), _any_method_tok(a, H, 'get_CardId'))
    add(find('Wizard2.View', 'BattleView', 'DrawCardOpen', b'\x20\x04\x01\x15'), lambda row: line(TRK_DRAW, b'\x03', None, b'\x04', *hand()))
    add(find('Wizard2.View', 'BattleView', 'DrawShakdow', b'\x20\x05\x01\x02\x15'), lambda row: line(TRK_DRAW, b'\x04', b'\x03', b'\x05', *hand()))
    add(find('Wizard2.View', 'BattleView', 'PutCardFromDeck', b'\x20\x07\x01\x15'), lambda row: line(
        TRK_PUT, b'\x03', b'\x04', None, _generic_tok(a, 'List`1', F, 'get_Count'), _generic_tok(a, 'List`1', F, 'get_Item'),
        _any_method_tok(a, F, 'get_UniqueId'), _any_method_tok(a, F, 'get_CardId')))

    def target(row):
        """第一个参数 List<Target> 的 (类型字节, Target 的类型字节, 清单的成员, Target 的成员)。同名的 Target 有几十个，按引用编号认。"""
        sig = _method_sig(a, row)
        el = (_sig_locals(b'\x07\x01' + sig[3:]) or [b''])[0]
        at = el.find(b'\x01\x12')
        if el[:2] != b'\x15\x12' or at < 0:
            raise HotfixError('和预期不一样')
        return el, el[at + 1:], _members_of(a, spec=el), _members_of(a, ref=el[at + 2:])

    def back(row):
        _el, _t, lm, tm = target(row)
        return line(TRK_BACK, b'\x03', b'\x04', None, lm.get('get_Count'), lm.get('get_Item'), tm.get('get_UniqueId'), tm.get('get_CardId'))
    add(find('Wizard2.View', 'BattleView', 'ReturnDeck', b'\x20\x02\x01\x15'), back)

    # ---- 一张一行：这个清单在游戏代码里只有枚举器的引用，借现成的带枚举器的局部变量表（原方法没有局部变量）
    def push(row):
        _el, t, lm, tm = target(row)
        tail, hit = b'\x01' + t, None
        for i in range(1, _heap_table(a, 0x11)[1] + 1):
            blob = _sig_blob(a, 0x11, i)
            ls = _sig_locals(blob) or [] if tail in blob else []
            hit = next(((i, k, x) for k, x in enumerate(ls) if x[:2] == b'\x15\x11' and x.endswith(tail)), None)
            if hit:
                break
        if not hit:
            raise HotfixError('没有能用的局部变量表')
        em = _members_of(a, spec=hit[2])
        uid, cid = need(tm.get('get_UniqueId'), tm.get('CardId'))
        need(lm.get('GetEnumerator'), em.get('get_Current'), em.get('MoveNext'), strs.get(TRK_PUSH), strs.get(TRK_SP), strs.get(TRK_SL))
        cur = b'\x12' + bytes([hit[1]])
        val = cur + b'\x28' + T(em['get_Current'])
        loop = (b'\x72' + T(strs[TRK_PUSH]) + b'\x72' + T(strs[TRK_SP]) + val + b'\x6f' + T(uid) + b'\x8c' + boxed(uid) + cat
                + b'\x72' + T(strs[TRK_SL]) + val + b'\x7b' + T(cid) + b'\x8c' + boxed(cid) + cat + b'\x28' + T(log))
        cond = cur + b'\x28' + T(em['MoveNext'])
        code = (b'\x03\x6f' + T(lm['GetEnumerator']) + b'\x13' + bytes([hit[1]]) + b'\x38' + struct.pack('<i', len(loop)) + loop
                + cond + b'\x3a' + struct.pack('<i', -(len(loop) + len(cond) + 5)))
        return (b'\x04\x39' + struct.pack('<i', 6 + len(code)) + b'\x03\x39' + struct.pack('<i', len(code)) + code), 0x11000000 | hit[0]
    add(find('Wizard2.View', 'BattleView', 'PushDeckQueue', b'\x20\x04\x01\x15'), push, must=False)
    return out + _tracker_all_star(a, build) + _boost_bodies(a, build) + _oppo_bodies(a, build) + _result_bodies(a, build)


# 2026-12-30 乐园里的全明星双选：匹配页、活动页、私人广场赛的报名页，参数里带着自己的双选卡组（data.Deck）。
# 竞技场、大奖赛的双选大厅在 TRK_DECKS 里。没有统一挂在显示卡组的按钮（UIDeckButton.SetLookDeck）上：排行榜显示别人的卡组也用它。
_BS = 'Wizard2.View.Metaverse.BattleSummary'
TRK_ALL_STAR = ((_BS + '.QuickPlay', 'AllStarTwoPickLobbyMatchView', 'SetViewData', 'AllStarTwoPickLobbyMatchViewData'),
                (_BS + '.Campaign', 'AllStarTwoPickCampaignLobbyMatchView', 'SetViewData', 'AllStarTwoPickLobbyMatchViewData'),
                ('Wizard2.View.Metaverse', 'PrivateLobbyAllStarTwoPickTournamentEntryPage', 'UpdateDeck', 'PrivateLobbyTwoPickDeckData'))


def _tracker_all_star(a, build=True):
    """[(MethodDef 行, 原 RVA, 新方法体或 None, 必须有)]：if (data != null && data.Deck != null) Debug.Log(GetUrlFromDeck(data.Deck))。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    exc = a.typeref_tok('System', 'Exception')
    log = a.memberref_toks('UnityEngine', 'Debug', 'Log', DIAG_LOGERROR_SIG)
    url = [r for r, (nm, rva) in a.methods_of('Wizard2.View', TRK_URL[0]).items() if nm == TRK_URL[1] and rva]
    out = []
    for ns, tn, mn, data in TRK_ALL_STAR:
        hit = [(r, rva) for r, (nm, rva) in a.methods_of(ns, tn).items() if nm == mn and rva and _method_sig(a, r)[:4] == b'\x20\x01\x01\x12']
        deck = _any_method_tok(a, data, 'get_Deck')
        if not (exc and log and len(url) == 1 and len(hit) == 1 and deck):
            continue
        get = b'\x03\x6f' + T(deck)
        say = get + b'\x28' + T(0x06000000 | url[0]) + b'\x28' + T(log[0])
        code = b'\x03\x2c' + bytes([len(get) + 2 + len(say)]) + get + b'\x2c' + bytes([len(say)]) + say
        out.append((*hit[0], _guarded(a, hit[0][1], code, exc) if build else None, True))
    return out


def _members_of(a, spec=None, ref=None):
    """泛型实例（类型字节）或被引用类型（引用编号的压缩写法）上现成的成员引用 {名字: 令牌}。"""
    st, sz, cnt, csz = a.mr
    if spec is not None:
        at, n = _heap_table(a, 0x1B)
        b = a.bidx
        own = {i + 1 << 3 | 4 for i in range(n) if a.blob(struct.unpack_from('<H' if b == 2 else '<I', a.raw, at + i * b)[0]) == spec}
    else:
        v = ref[0] if ref[0] < 0x80 else (ref[0] & 0x3F) << 8 | ref[1] if ref[0] < 0xC0 else struct.unpack('>I', ref[:4])[0] & 0x1FFFFFFF
        if v & 3 != 1:
            return {}
        own = {v >> 2 << 3 | 1}
    out = {}
    for i in range(cnt):
        q = st + i * sz
        if struct.unpack_from('<H' if csz == 2 else '<I', a.raw, q)[0] in own:
            out.setdefault(a.string(struct.unpack_from('<H' if a.sidx == 2 else '<I', a.raw, q + csz)[0]), 0x0A000001 + i)
    return out


def _tracker_bodies(a):
    """记牌器的新方法体：[(MethodDef 行, 原 RVA, 新方法体)]。认不出代码抛 HotfixError。"""
    T = lambda t: struct.pack('<I', t)                                       # noqa: E731
    exc = a.typeref_tok('System', 'Exception')
    i4 = a.typeref_tok('System', 'Int32')
    logs = a.memberref_toks('UnityEngine', 'Debug', 'Log', DIAG_LOGERROR_SIG)
    concat = a.memberref_toks('System', 'String', 'Concat', b'\x00\x03\x0e\x0e\x0e\x0e')
    tostr = a.memberref_toks('System', 'Object', 'ToString', b'\x20\x00\x0e')
    strs = _us_tokens(a, (TRK_MARK, TRK_SEP))
    if not (exc and i4 and logs and concat and tostr) or len(strs) != 2:
        raise HotfixError('游戏代码里缺少记牌器要用的方法或字符串（游戏代码可能更新了）')
    out = []
    decks, url = _tracker_decks(a)
    for row, rva in decks:
        # ldarg.1; brfalse.s 末尾; ldarg.1; call GetUrlFromDeck; call LogError
        out.append((row, rva, _guarded(a, rva, b'\x03\x2c\x0b\x03\x28' + T(url) + b'\x28' + T(logs[0]), exc)))
    ap = _tracker_apply_row(a)
    if not ap:
        raise HotfixError('找不到「已打出的牌」的代码（游戏代码可能更新了）')
    row, rva = ap
    m = _parse_method_blob(a, rva)
    ins = _decode_il(m['code'])
    # 原代码：if (isAlly) this.Ally = list; else this.Oppo = list;
    if ([x[1][:1] for x in ins] != [b'\x04', b'\x2c', b'\x02', b'\x03', b'\x7d', b'\x2a', b'\x02', b'\x03', b'\x7d', b'\x2a']
            or a.field(struct.unpack_from('<I', ins[4][1], 1)[0] & 0xFFFFFF)[0] != 'CardIdAndStyleIdsAlly'):
        raise HotfixError('「已打出的牌」的代码和预期不一样（游戏代码可能更新了，或已经打过补丁）')
    fld = ins[4][1][1:]
    # 清单元素类型 ValueTuple<int,int> 和它的 Item1：从按费用排列表的 UpdateCards 里取
    elem = item1 = None
    for r, (nm, rv) in a.methods_of('Wizard2.View', 'BattleLogHistoryItemListByCost').items():
        if nm != 'UpdateCards' or not rv:
            continue
        ui = _decode_il(_parse_method_blob(a, rv)['code'])
        for k, x in enumerate(ui):
            if x[1][:1] == b'\xa3' and elem is None:
                elem = x[1][1:]
                item1 = next((y[1][1:] for y in ui[k:k + 14] if y[1][:1] == b'\x7b' and y[1][4] == 0x0A), None)
    loc = _local_sig_tok(a, (b'\x07\x02\x0e\x08', b'\x07\x02\x08\x0e'))
    if not (elem and item1 and loc):
        raise HotfixError('认不出「已打出的牌」清单的格式（游戏代码可能更新了）')
    sv, iv = (0, 1) if loc[1][2] == 0x0E else (1, 0)
    ld, st = lambda i: bytes([0x06 + i]), lambda i: bytes([0x0A + i])        # noqa: E731
    code, fix = bytearray(), []

    def br(op, label):
        code.extend(bytes([op]) + b'\0')
        fix.append((len(code), label))
    lab = {}
    n_list = b'\x03\x8e\x69'                                                # ldarg.1; ldlen; conv.i4
    code += b'\x04'; br(0x2C, 'end')                                         # 对手的不写
    code += b'\x03'; br(0x2C, 'end')
    code += b'\x02\x7b' + fld; br(0x2C, 'log')                               # 第一次（新的一局）
    code += b'\x02\x7b' + fld + b'\x8e\x69' + n_list; br(0x2E, 'end')        # 张数没变
    lab['log'] = len(code)
    code += b'\x72' + T(strs[TRK_MARK]) + st(sv) + b'\x16' + st(iv); br(0x2B, 'cond')
    lab['loop'] = len(code)
    code += (ld(sv) + b'\x72' + T(strs[TRK_SEP]) + b'\x03' + ld(iv) + b'\xa3' + elem + b'\x7b' + item1 + b'\x8c' + T(i4)
             + b'\x6f' + T(tostr[0]) + b'\x28' + T(concat[0]) + st(sv) + ld(iv) + b'\x17\x58' + st(iv))
    lab['cond'] = len(code)
    code += ld(iv) + n_list; br(0x32, 'loop')
    code += ld(sv) + b'\x28' + T(logs[0])
    lab['end'] = len(code)
    for at, label in fix:
        struct.pack_into('<b', code, at - 1, lab[label] - at)
    out.append((row, rva, _guarded(a, rva, bytes(code), exc, extra_lsig=loc[0], stack=6)))
    out.append(_tracker_state_body(a, exc, i4, logs[0], concat[0], tostr[0]))
    out += [x[:3] for x in _tracker_extra(a)]
    return out


def _tracker_in(a, info):
    return _tracker_state(a, info) == 'new'


def _tracker_state(a, info):
    """尾部记录里的记牌器：'' 没有 / 'new' / 'part' = 以前的版本装的，能用但缺几项记录（v2.6.5～2.6.7 没有抽牌、回牌库的明细，
    不认广场赛的卡组；v2.8.2 及以前没有对手的衍生牌；v2.8.3 及以前没有增幅次数、全明星双选的卡组；
    v2.8.6 及以前没有输赢和卡组名）/
    'old' = 用 LogError 写日志的旧补丁（v2.6.4），会让游戏卡顿、触发错误上报，要换掉。"""
    ap, sr = _tracker_apply_row(a), _tracker_state_row(a)
    if not (info and ap and sr):
        return ''
    rows = {row for row, _o, _n in info['entries']}
    try:
        decks = [r for r, _v in _tracker_decks(a)[0]]
        if not (ap[0] in rows and sr[0] in rows and any(r in rows for r in decks)):
            return ''
        err = {struct.pack('<I', t) for t in a.memberref_toks('UnityEngine', 'Debug', 'LogError', DIAG_LOGERROR_SIG)}
        if any(x[1][:1] == b'\x28' and x[1][1:] in err for x in _decode_il(_parse_method_blob(a, sr[1])['code'])):
            return 'old'
        res_row = next((r for r, _v, _b, _m in _result_bodies(a, build=False) if a.method(r)[0] == '.ctor'), 0)
        cr_ok = not res_row or _result_has_cr(a, a.method(res_row)[1])
        return 'new' if (cr_ok and all(r in rows for r in decks + [x[0] for x in _tracker_extra(a, build=False) if x[3]])) else 'part'
    except HotfixError:
        return ''


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .points import (HotfixError)  # noqa: E402
from .foil import (_decode_il, _pack_method_blob, _parse_method_blob)  # noqa: E402
from .evo import (_us_tokens)  # noqa: E402
from .diag import (DIAG_LOGERROR_SIG, _any_method_tok)  # noqa: E402
from .oppo import (_oppo_bodies, _oppo_hand, _Refs)  # noqa: E402
from .boost import (_boost_bodies, _boost_hand)  # noqa: E402
from .result import (_result_bodies, _result_has_cr)  # noqa: E402
