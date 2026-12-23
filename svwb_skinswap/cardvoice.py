"""把一代卡牌语音写进二代卡牌的语音包（dx_<编号>.pck），2026-12-22。

二代随从的语音事件按编号分：1 出场、2 攻击、3 进化（3_sp 超进化）、4 破坏、5 能力、10 起动，7/8/9/11 是和特定卡的互动出场台词；
一代的语音文件也是这套编号（vo_<卡号>_1～5），所以按编号对上就行。一代没有的那句静音，不留二代原来的声音（和一代主战者一样）。
音频写法同一代主战者：解码后编成 Wwise ADPCM 放进银行内存（classic/voice.py）。
"""
import io
import json
import re
import struct
import zipfile

from . import classic, wwise

VER = 'cardvoice-1'
STANDARD = ('1', '2', '2_evo', '3', '3_sp', '4', '4_evo', '5', '5_evo', '10')


def pack_lines(lines):
    """{'1': mp3 字节, …} → 一个小 zip（内容一样字节就一样，好按哈希去重）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as z:
        for k in sorted(lines):
            z.writestr(zipfile.ZipInfo(f'{k}.mp3', (2026, 1, 1, 0, 0, 0)), lines[k])
    return buf.getvalue()


def read_lines(path):
    with zipfile.ZipFile(path) as z:
        return {n[:-4]: z.read(n) for n in z.namelist() if n.endswith('.mp3')}


def line_for(suffix, have):
    """二代事件编号（'1_mode1'、'3_sp'…）用哪句一代语音：有就返回那句的编号，一代没有返回 ''，认不出的事件返回 None。"""
    head, evo = suffix.split('_')[0], suffix.endswith('_evo')
    if head in ('1', '7', '8', '9', '11'):
        want = (['1_enh'] if '_enh' in suffix else []) + ['1']
    elif head in ('2', '4'):
        want = ([head + '_evo'] if evo else []) + [head]
    elif head == '3':
        want = ['3']
    elif head in ('5', '6', '10'):
        want = (['5_evo'] if evo else []) + ['5', '6']
    else:
        return None
    return next((k for k in want if k in have), '')


def event_names(bank, texts):
    """这个语音包里可能有的事件 {事件 ID: 编号}。texts：主数据语音列里写的事件名（逗号隔开）。"""
    pre = f'Play_{bank}_'
    names = {pre + s for s in STANDARD}
    for t in texts:
        names.update(x for x in re.split(r'\s*,\s*', t) if x.startswith(pre))
    return {wwise.fnv1(n): n[len(pre):] for n in names}


def _bank_events(payload):
    """银行里的 {事件 ID: [声音对象 ID]} 和 {声音对象 ID: 媒体 ID}。"""
    hirc = next((b for t, b in wwise.bnk_sections(payload) if t == b'HIRC'), None)
    actions, events, sounds = {}, {}, {}
    for t, iid, raw in wwise.hirc_items(bytes(hirc)) if hirc else ():
        body = raw[9:]
        if t == 2:
            sounds[iid] = struct.unpack_from('<IBI', body, 0)[2]
        elif t == 3:
            actions[iid] = struct.unpack_from('<HI', body, 0)[1]
        elif t == 4:
            n, p = wwise._varint(body, 0)
            events[iid] = struct.unpack_from(f'<{n}I', body, p)
    return {e: [actions[a] for a in acts if actions.get(a) in sounds] for e, acts in events.items()}, sounds


def _wem(mp3):
    import numpy as np
    sr, pcm = classic.decode_audio(mp3)
    y = classic._voice_samples(pcm, sr)
    return classic.make_wem(np.clip(np.round(y * 32767), -32768, 32767).astype(np.int32).tolist(), sr)


def rewrite(data, bank, texts, lines):
    """data：二代卡牌语音包明文；lines：{'1': mp3 …}。返回 (新包, 换了几个事件, 静音几个)；一个事件都没对上返回 (None, 0, 0)。"""
    pk = wwise.Pck(data)
    names = event_names(bank, texts)
    wems, n_new, n_mute = {}, 0, 0
    gone, kept = set(), set()                     # 换掉的 / 还在用的流式音频
    for bk in pk.banks:
        events, sounds = _bank_events(bk['payload'])
        patch, media, mute, home = {}, {}, {}, {}
        for ev, snds in events.items():
            key = line_for(names[ev], lines) if ev in names else None
            if key is None or not snds:
                kept.update(sounds[s] for s in snds)
                continue
            gone.update(sounds[s] for s in snds)
            if not key:
                mute[ev] = None
                n_mute += 1
                continue
            if key not in home:                   # 同一句只存一份，用到它的事件共用
                if key not in wems:
                    wems[key] = _wem(lines[key])
                home[key] = sounds[snds[0]]
                media[home[key]] = wems[key]
            for s in snds:
                patch[s] = home[key]
            n_new += 1
        if patch:
            bk['payload'] = classic._bank_rebuild(bk['payload'], patch, media)
        if mute:
            bk['payload'] = wwise.retarget_events(bk['payload'], mute)
    if not n_new:
        return None, 0, 0
    pk.sounds = [s for s in pk.sounds if s['id'] not in gone or s['id'] in kept]
    return pk.build(), n_new, n_mute


def sig(bank, texts):
    """事件对照的指纹（主数据里的事件名变了要重做）。"""
    return json.dumps([VER, bank, sorted(event_names(bank, texts).items())])
