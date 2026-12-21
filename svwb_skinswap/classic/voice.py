"""一代主战者：语音包改写（事件映射、双形态进化语音、降采样放进原文件）。

2026-12-21 从 classic.py 拆出来（纯搬家，函数体没改）。几个子模块互相调用，彼此的名字在文件末尾导入，
见 __init__.py 的说明。"""
import io
import json
import os
import re
import zipfile

from ._base import (_PKG_DIR)


# ------------------------------------------------------------------ 语音
# 二代对战语音包 dx_btl_<id> 的事件（Play_dx_btl_<id>_NN_k）→ 一代台词表的表情编号（emotion_id），按顺序取第一个有语音的。
# 一代：1 打招呼 2 感谢 3 道歉 4 称赞 5 惊讶 6 困惑 8 挑衅 12~14 对战中台词 15 败北 16 投降 17~19 进化 20~24 受伤 25~27 其它
VOICE_MAP = {
    '01_1': [20], '01_2': [21, 20], '01_3': [22, 20], '01_4': [23, 21], '01_5': [24, 22],
    '02_1': [15], '02_2': [16, 15],
    # 称赞（05）↔ 一代 3 号「謝罪」、道歉（06）↔ 一代 4 号「賞賛」：照游戏官方的怀旧皮肤（100001 烈焰·琉璃、100002 叮当天使、
    # 100003 路西法、100012 巴巴洛丝都是一代原声），它们的 05_1/06_1 语音时长分别等于一代 3、4 号，ET_good/ET_sorry 字幕也是一代 3、4 号
    # 的台词。以前按名字对成 05→4、06→3，放在怀旧皮肤上时字幕和官方对调；游戏主数据被换回官方时字幕和语音也对不上
    # （2026-12-08 用户：「巴巴洛丝主战者语音字幕不对」）。动作（anim_source）也按这里取，三样一起换
    '03_1': [1], '04_1': [2], '05_1': [3], '06_1': [4], '07_1': [5], '08_1': [6], '09_1': [8],
    '10_1': [17], '10_2': [18, 17], '10_3': [19, 17],
    # 胜利（11_result_win）：一代的胜利台词没写进台词表（没有文字），是 14 号语音（用户确认巴巴洛丝的胜利台词是「真不愧是我」；
    # 圣辉女剑士 3917 的写法「普通:进化」里 14 号和败北/投降一样两种形态都有，12、13 号只有普通形态 → 14 号是进化后也会说的胜利）。
    # 以前对到 25（待机闲聊）/ 4（称赞对手）都不对。没有 14 号退到第三句进化台词。2026-12-01
    '11_1': [14, 19, 8], '12_1': [12], '13_1': [13], '14_1': [14],
}

# 双形态语音（2026-12-08 用户：「圣辉的女剑士应该是双形态语音，切换立绘后是使用另一个版本的语音」）。
# 一代台词表里把语音写成「普通:进化」两种形态的（voice_id = 3917_000_001:3917_000_001_evo），全部 281 位里只有 3917 圣辉女剑士：
# 打招呼、感谢、道歉、称赞、惊讶、困惑、挑衅、14 号胜利、败北、投降败北这 10 句有进化形态（进化 1～3 本来就只有进化形态）。
# 数据包当时只收了普通形态，进化形态的 10 段 acb 放在随工具分发的 data/classic_evo_voice.zip
# （tools/build_classic_pack.py --evo-voice 从一代导出包里取，index.json 记着每段对应的一代 voice_id，和台词表对得上才用）。
# 游戏怎么播语音（反编译 View.bytes / Application.bytes，只读）：LeaderSkinSpineObject.OnAnimationEvent 取 Spine 事件名按 '/'
# 分开的最后一段、去掉 _jpn/_eng，PlayVoice 拼成 "Play_" + 名字 → BattleSoundHelper.Play → Wizard2AudioManager.Play 里
# AudioManager.GetIDFromString(名字) 算出 Wwise ID 直接播（语音组 2 不走任何名单，也不按编号重拼）。
# 所以：语音包银行里加新事件 Play_dx_btl_<ID>_NN_k_evol（复制出新的动作和声音对象，声音挂在原声音同一个混音器下，媒体换成进化形态），
# 进化后版本动作（*_evol，见 add_evolved_variants）里的语音事件改名成 1_JP/dx_btl_<ID>_NN_k_evol_jpn（inject_wb_events）。
# 字幕：BattleEmoteNotification.GetEmoteText 按表情类型拼 ET_<类型>_<皮肤ID> 查文字，和进化与否无关。hotfix 的 OnEmote 补丁
# 进化后把皮肤 ID 加上 ZEVO_LABEL_OFFSET 再查，core._classic_evo_labels 写那组标签（进化形态文字用 evo_texts）。
EVO_VOICE_ZIP = 'classic_evo_voice.zip'
_EVO_VOICE_INDEX = None


def _classic_evo_voice_zip():
    """随工具分发的 data/classic_evo_voice.zip（双形态语音的进化形态）；没有时返回 None。"""
    import os
    import sys
    here = _PKG_DIR
    cands = [os.path.join(here, 'data', EVO_VOICE_ZIP)]
    if getattr(sys, '_MEIPASS', None):
        cands.append(os.path.join(sys._MEIPASS, 'svwb_skinswap', 'data', EVO_VOICE_ZIP))
    return next((p for p in cands if os.path.isfile(p)), None)


def _evo_voice_index():
    """classic_evo_voice.zip 里的 index.json：{一代主战者 ID: {'voices': {表情编号: {'voice_id', 'file'}}, 'text': {...}}}。"""
    global _EVO_VOICE_INDEX
    if _EVO_VOICE_INDEX is None:
        idx = {}
        zp = _classic_evo_voice_zip()
        if zp:
            import zipfile
            try:
                with zipfile.ZipFile(zp) as z:
                    idx = json.loads(z.read('index.json').decode('utf-8'))
            except Exception:
                idx = {}
        _EVO_VOICE_INDEX = idx
    return _EVO_VOICE_INDEX


def _evo_voice_bytes(name):
    import zipfile
    with zipfile.ZipFile(_classic_evo_voice_zip()) as z:
        return z.read(name)


def evo_voices(leader):
    """{表情编号(str): zip 里的文件名}：这位一代主战者有进化形态、而且和台词表（「普通:进化」写法的进化那半）对得上的语音。
    台词表里没有「普通:进化」写法的（除 3917 外全部）直接返回空 dict，生成结果和以前一样。
    普通形态用的是玩家自己的音频（Mod 制作器，不是 .acb）的那句不算，免得进化后把玩家换的台词换回一代原声。"""
    dual = {}
    for e in leader.get('emote') or []:
        v = str(e.get('voice_id') or '')
        if ':' in v:
            dual[str(e.get('emotion_id'))] = v.split(':', 1)[1].strip()
    if not dual:
        return {}
    ent = (_evo_voice_index().get(str(leader.get('id'))) or {}).get('voices') or {}
    have = leader.get('voices') or {}
    return {eid: x['file'] for eid, x in ent.items()
            if dual.get(eid) and x.get('voice_id') == dual[eid] and str(have.get(eid) or '').lower().endswith('.acb')}


def evo_texts(leader):
    """{表情编号(str): {chs, cht, jpn, …}}：evo_voices 里那几句的进化形态台词文字（进化后字幕，core._classic_evo_labels 用）。"""
    ev = evo_voices(leader)
    if not ev:
        return {}
    tx = (_evo_voice_index().get(str(leader.get('id'))) or {}).get('text') or {}
    return {e: tx[e] for e in ev if tx.get(e)}


def evo_voice_keys(leader):
    """{二代语音编号 'NN_k': 表情编号(str)}：进化后要改播进化形态的（rewrite_voice_pck 加新事件、inject_wb_events 改事件名，
    两边用同一份，对得上）。按 rewrite_voice_pck 选普通台词的规则取 VOICE_MAP 里第一个有语音的表情编号，它有进化形态才算；
    进化 10_x 不算（进化台词本来就只有进化形态）。"""
    evo = evo_voices(leader)
    if not evo:
        return {}
    keep = bool(leader.get('voice_keep'))
    out = {}
    for key, cands in VOICE_MAP.items():
        if key.startswith('10_'):
            continue
        e = next((e for e in cands[:1 if keep else None] if str(e) in leader['voices']), None)
        if e is not None and str(e) in evo:
            out[key] = str(e)
    return out
# 语音写成 Wwise 的 ADPCM（PTADPCM，fmt 标记 0x8311，插件 0x20001，放在银行内存里），照抄游戏里现成的 ADPCM 音频：
# 每帧 36 字节 = 两个 16 位历史采样 + 1 字节表序号 + 31 字节（62 个 4 位码，低 4 位先），一帧 64 个采样；
# 新采样 = 表[序号][码].步长 + 2×前一个 − 前两个。表和解码流程见 vgmstream 的 ptadpcm_decoder.c，已用游戏原生音频验证。
# 为什么不用 PCM：PCM 比原来的 Vorbis 大 4 倍，语音包放不进原文件大小；游戏按索引里登记的大小读文件，变大的语音包整包无声。
ADPCM_PLUGIN = 0x00020001
PT_FRAME = 36
PT_SAMPLES = 2 + (PT_FRAME - 5) * 2                    # 64
_PT_TABLE = [
    [(-14, 2), (-10, 2), (-7, 1), (-5, 1), (-3, 0), (-2, 0), (-1, 0), (0, 0), (0, 0), (1, 0), (2, 0), (3, 0), (5, 1), (7, 1), (10, 2), (14, 2)],
    [(-28, 3), (-20, 3), (-14, 2), (-10, 2), (-7, 1), (-5, 1), (-3, 1), (-1, 0), (1, 0), (3, 1), (5, 1), (7, 1), (10, 2), (14, 2), (20, 3), (28, 3)],
    [(-56, 4), (-40, 4), (-28, 3), (-20, 3), (-14, 2), (-10, 2), (-6, 2), (-2, 1), (2, 1), (6, 2), (10, 2), (14, 2), (20, 3), (28, 3), (40, 4), (56, 4)],
    [(-112, 5), (-80, 5), (-56, 4), (-40, 4), (-28, 3), (-20, 3), (-12, 3), (-4, 2), (4, 2), (12, 3), (20, 3), (28, 3), (40, 4), (56, 4), (80, 5), (112, 5)],
    [(-224, 6), (-160, 6), (-112, 5), (-80, 5), (-56, 4), (-40, 4), (-24, 4), (-8, 3), (8, 3), (24, 4), (40, 4), (56, 4), (80, 5), (112, 5), (160, 6), (224, 6)],
    [(-448, 7), (-320, 7), (-224, 6), (-160, 6), (-112, 5), (-80, 5), (-48, 5), (-16, 4), (16, 4), (48, 5), (80, 5), (112, 5), (160, 6), (224, 6), (320, 7), (448, 7)],
    [(-896, 8), (-640, 8), (-448, 7), (-320, 7), (-224, 6), (-160, 6), (-96, 6), (-32, 5), (32, 5), (96, 6), (160, 6), (224, 6), (320, 7), (448, 7), (640, 8), (896, 8)],
    [(-1792, 9), (-1280, 9), (-896, 8), (-640, 8), (-448, 7), (-320, 7), (-192, 7), (-64, 6), (64, 6), (192, 7), (320, 7), (448, 7), (640, 8), (896, 8), (1280, 9), (1792, 9)],
    [(-3584, 10), (-2560, 10), (-1792, 9), (-1280, 9), (-896, 8), (-640, 8), (-384, 8), (-128, 7), (128, 7), (384, 8), (640, 8), (896, 8), (1280, 9), (1792, 9), (2560, 10), (3584, 10)],
    [(-7168, 11), (-5120, 11), (-3584, 10), (-2560, 10), (-1792, 9), (-1280, 9), (-768, 9), (-256, 8), (256, 8), (768, 9), (1280, 9), (1792, 9), (2560, 10), (3584, 10), (5120, 11), (7168, 11)],
    [(-14336, 11), (-10240, 11), (-7168, 11), (-5120, 11), (-3584, 10), (-2560, 10), (-1536, 10), (-512, 9), (512, 9), (1536, 10), (2560, 10), (3584, 10), (5120, 11), (7168, 11), (10240, 11), (14336, 11)],
    [(-28672, 11), (-20480, 11), (-14336, 11), (-10240, 11), (-7168, 11), (-5120, 11), (-3072, 11), (-1024, 10), (1024, 10), (3072, 11), (5120, 11), (7168, 11), (10240, 11), (14336, 11), (20480, 11), (28672, 11)],
]
_PT_STEPS = [[s for s, _ in row] for row in _PT_TABLE]     # 每行的步长按码值升序


def pt_encode(x):
    """int16 单声道采样 → PTADPCM 数据，结果按采样内容缓存（纯 Python 逐采样编码，一代 5 位要 3 秒多；2026-12-10 提速）。"""
    import hashlib
    import numpy as np
    from .. import texfit
    key = hashlib.sha1(b'pt-1|' + np.asarray(x, np.int16).tobytes()).hexdigest()
    data = texfit.cache_get(key, '.pta')
    if data is None:
        data = _pt_encode(x)
        texfit.cache_put(key, '.pta', data)
    return data


def _pt_encode(x):
    """int16 单声道采样（list 或 ndarray）→ PTADPCM 数据（36 字节一帧）。每个采样挑预测误差最小的码（步长升序，二分找）。"""
    import bisect
    import struct
    x = [int(v) for v in x]
    n = len(x)
    frames = max(1, -(-n // PT_SAMPLES))
    x += [0] * (frames * PT_SAMPLES - n)
    out = bytearray()
    idx = 0
    for f in range(frames):
        base = f * PT_SAMPLES
        h2, h1 = x[base], x[base + 1]
        frame = bytearray(struct.pack('<hhB', h2, h1, idx))
        nib = []
        for k in range(base + 2, base + PT_SAMPLES):
            pred = 2 * h1 - h2
            steps = _PT_STEPS[idx]
            want = x[k] - pred
            j = bisect.bisect_left(steps, want)
            if j == 16 or (j > 0 and want - steps[j - 1] <= steps[j] - want):
                j -= 1
            # 算上解码端的截断（clamp16），可能要换邻近的码
            best, be = j, None
            for c in (j - 1, j, j + 1):
                if 0 <= c < 16:
                    v = steps[c] + pred
                    v = -32768 if v < -32768 else 32767 if v > 32767 else v
                    e = abs(x[k] - v)
                    if be is None or e < be:
                        best, be = c, e
            v = steps[best] + pred
            v = -32768 if v < -32768 else 32767 if v > 32767 else v
            idx = _PT_TABLE[idx][best][1]
            h2, h1 = h1, v
            nib.append(best)
        for i in range(0, len(nib), 2):
            frame.append(nib[i] | (nib[i + 1] << 4))
        out += frame
    return bytes(out)


def pt_decode(data):
    """PTADPCM → int16 列表（自检/测试用，流程同 vgmstream）。"""
    import struct
    out = []
    for b in range(0, len(data) - PT_FRAME + 1, PT_FRAME):
        h2, h1 = struct.unpack_from('<hh', data, b)
        idx = min(data[b + 4], 11)
        out += [h2, h1]
        for i in range((PT_FRAME - 5) * 2):
            byte = data[b + 5 + i // 2]
            st, idx = _PT_TABLE[idx][(byte >> 4) if i & 1 else (byte & 15)]
            v = st + 2 * h1 - h2
            v = -32768 if v < -32768 else 32767 if v > 32767 else v
            h2, h1 = h1, v
            out.append(v)
    return out


def make_wem(x, sr):
    """int16 单声道采样 → Wwise ADPCM 的 wem（块布局照抄游戏原生的：fmt 28 字节、hash、data 从第 80 字节开始）。
    返回 (wem, 缓存 ID)：缓存 ID 是 hash 块的前 4 字节，声音对象里要填同一个值。"""
    import hashlib
    import struct
    data = pt_encode(x)
    n = len(x)
    fmt = struct.pack('<HHIIHHHHII', 0x8311, 1, sr, sr * PT_FRAME // PT_SAMPLES, PT_FRAME, 4, 10, 0, 0x4101, n)
    h = hashlib.md5(data).digest()
    body = (b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'hash' + struct.pack('<I', 16) + h
            + b'data' + struct.pack('<I', len(data)) + data)
    return b'RIFF' + struct.pack('<I', len(body)) + body, struct.unpack('<I', h[:4])[0]


def _resample(y, sr, rate):
    """float 单声道 → 新采样率（频域截断/补零，带限，不依赖 scipy）。两头补零减少首尾的环绕失真。"""
    import numpy as np
    if rate == sr:
        return y
    pad = 256
    z = np.concatenate([np.zeros(pad), y, np.zeros(pad)])
    n2 = max(1, int(round(len(z) * rate / sr)))
    Y = np.fft.rfft(z)
    m = n2 // 2 + 1
    Y2 = np.zeros(m, complex)
    k = min(m, len(Y))
    Y2[:k] = Y[:k]
    out = np.fft.irfft(Y2, n2) * (n2 / len(z))
    p2 = int(round(pad * rate / sr))
    return out[p2:len(out) - p2]


EVO_SE_GAIN = 1.4


def evo_voice_delay(leader, pack):
    """{二代进化语音编号 k: 一代进化动作里台词开口的时间（秒）}。专属进化音效从进化一开始就播（和一代一样），
    台词要在语音包里往后挪这么多（骨骼里的进化语音事件挪到了动作开头，见 inject_wb_events 的 zero_evo）。"""
    try:
        sv1 = json.loads(pack.read(leader['files']['skel']).decode('utf-8-sig'))
    except Exception:
        return {}
    have = set(sv1.get('animations', {}))
    out = {}
    for k in (1, 2, 3):
        a = (leader.get('anim_map') or {}).get(f'10_extra_a{k}')
        if a not in have:
            a = anim_source(f'10_extra_a{k}', have, leader.get('emote'))
        evs = (sv1['animations'].get(a) or {}).get('events') or [] if a else []
        ts = [float(e.get('time', 0)) for e in evs]
        out[str(k)] = min(ts) if ts else 0.0
    return out


def shrink_voice_pck(data, limit, log=None):
    """普通换皮的语音包（来源换成目标名字后的 .pck）比原文件大时：把里面流式的 Wwise Vorbis 语音解码，
    按原文件大小从高往低挑采样率，重编成 ADPCM 放进银行内存（和一代语音同一套写法），一句不删。
    返回 (新的 pck, 采样率) 或 None（解不了码、或最低档也放不下）。"""
    import struct
    import numpy as np
    from .. import wwise, wwvorbis
    pk = wwise.Pck(data)
    streamed = {s['id']: s['payload'] for s in pk.sounds}
    refs = []                                    # [(银行序号, {声音对象: 媒体 ID})]
    for bi, bk in enumerate(pk.banks):
        hirc = next((b for t, b in wwise.bnk_sections(bk['payload']) if t == b'HIRC'), None)
        if hirc is None:
            continue
        m = {}
        for t, iid, raw in wwise.hirc_items(hirc):
            if t == 2:
                st, mid = struct.unpack_from('<BI', raw, 13)
                if st != 0 and mid in streamed:
                    m[iid] = mid
        if m:
            refs.append((bi, m))
    pcm = {}
    for mid in sorted({mid for _, m in refs for mid in m.values()}):
        try:
            sr, x = wwvorbis.decode(streamed[mid])
        except Exception:
            continue
        # 去掉首尾静音（各留 20 毫秒，和一代语音一样），腾出空间给更高的采样率
        pcm[mid] = (np.asarray(_voice_samples(x, sr), np.float64), sr)
    if not pcm:
        return None
    refs = [(bi, {s: mid for s, mid in m.items() if mid in pcm}) for bi, m in refs]
    done = set(pcm)
    top = max(sr for _, sr in pcm.values())
    rates = [r for r in VOICE_RATES if r <= top] or [VOICE_RATES[-1]]
    base = len(data) - sum(len(streamed[mid]) for mid in done)
    cache = {}

    def wem(mid, rate):
        if (mid, rate) not in cache:
            y, sr = pcm[mid]
            z = _resample(y, sr, rate)
            cache[(mid, rate)] = make_wem(np.clip(np.round(z * 32767), -32768, 32767).astype(np.int32).tolist(), rate)
        return cache[(mid, rate)]

    def build(rate):
        p2 = wwise.Pck(data)
        for bi, m in refs:
            if not m:
                continue
            media = {mid: wem(mid, rate) for mid in set(m.values())}
            p2.banks[bi]['payload'] = _bank_rebuild(p2.banks[bi]['payload'], m, media)
        p2.sounds = [s for s in p2.sounds if s['id'] not in done]
        return p2.build()

    for rate in rates:
        need = sum(-(-int(round(len(y) * rate / sr)) // PT_SAMPLES) * PT_FRAME + 112 for y, sr in pcm.values())
        if base + need > limit:
            continue
        out = build(rate)
        if len(out) <= limit:
            if log:
                log(f'{len(pcm)} 段语音重编成 ADPCM {rate} Hz')
            return out, rate
    return None


def _mix(a, b):
    """两段单声道 float 叠在一起（从头对齐，长度取长的），太响就整体压一点。"""
    import numpy as np
    n = max(len(a), len(b))
    y = np.zeros(n, np.float64)
    y[:len(a)] += a
    y[:len(b)] += b
    peak = float(np.abs(y).max()) if n else 0.0
    return y * (0.98 / peak) if peak > 0.98 else y


def decode_audio(raw):
    """普通音频文件（wav / mp3 / ogg / flac / m4a …）→ (采样率, float 数组 (n,) 或 (n, 声道))。先用 PyAV，没有再按 PCM wav 读。"""
    import numpy as np
    try:
        import av
    except ImportError:
        av = None
    if av is not None:
        with av.open(io.BytesIO(raw)) as ctn:
            st = next((x for x in ctn.streams if x.type == 'audio'), None)
            if st is None:
                raise ValueError('文件里没有音频')
            sr = int(st.codec_context.sample_rate or 44100)
            rs = av.AudioResampler(format='fltp', layout='mono', rate=sr)
            chunks = []
            for fr in ctn.decode(st):
                for f2 in rs.resample(fr):
                    chunks.append(f2.to_ndarray().reshape(-1))
            for f2 in rs.resample(None):
                chunks.append(f2.to_ndarray().reshape(-1))
        if not chunks:
            raise ValueError('音频是空的')
        return sr, np.concatenate(chunks).astype(np.float64)
    import wave
    with wave.open(io.BytesIO(raw), 'rb') as wf:
        ch, sw, sr = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
        data = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError('只支持 16 位 wav（或装上 PyAV）')
    a = np.frombuffer(data, '<i2').astype(np.float64) / 32768.0
    return sr, a.reshape(-1, ch)


def _voice_samples(pcm, sr):
    """解码出来的一代语音（float (n, ch)）→ 单声道、去掉首尾静音（各留 20 毫秒）。"""
    import numpy as np
    y = pcm.mean(axis=1) if pcm.ndim == 2 else pcm
    loud = np.nonzero(np.abs(y) > 0.004)[0]
    if len(loud):
        keep = int(sr * 0.02)
        y = y[max(0, loud[0] - keep):loud[-1] + keep]
    return y


def _bank_rebuild(bnk, sound_patch, media):
    """sound_patch：{声音对象 ID: 新的媒体 ID}（改成内存中的 ADPCM）；media：{媒体 ID: (wem, 缓存 ID)}。
    返回新银行：加上 DIDX/DATA 段（在 BKHD 之后），声音对象改编码/存放方式/缓存 ID/大小。"""
    import struct
    from .. import wwise
    secs = wwise.bnk_sections(bnk)
    didx, data = bytearray(), bytearray()
    for mid, (w, _) in sorted(media.items()):          # Wwise 按媒体 ID 二分查找，必须升序
        data += b'\x00' * (-len(data) % 16)
        didx += struct.pack('<III', mid, len(data), len(w))
        data += w
    out = bytearray()
    for tag, body in secs:
        if tag in (b'DIDX', b'DATA'):
            continue                          # 原来的（若有）不要了，下面重写（语音包本来都是流式的，没有这两段）
        if tag == b'HIRC':
            items = wwise.hirc_items(bytes(body))
            parts = []
            for t, iid, raw in items:
                raw = bytearray(raw)
                if t == 2 and iid in sound_patch:
                    mid = sound_patch[iid]
                    w, cache = media[mid]
                    # 类型(1) 长度(4) ID(4) | 插件(4) 存放方式(1) 媒体ID(4) 缓存ID(4) 内存大小(4) 标志(1)
                    struct.pack_into('<IBIII', raw, 9, ADPCM_PLUGIN, 0, mid, cache, len(w))
                parts.append(bytes(raw))
            body = struct.pack('<I', len(items)) + b''.join(parts)
        if tag == b'BKHD' and media:
            # 原生银行会在 BKHD 末尾补零，让 DATA 段的数据从 16 字节边界开始
            pad = (-(len(out) + 8 + len(body) + 8 + len(didx) + 8)) % 16
            body = bytes(body) + b'\x00' * pad
        out += tag + struct.pack('<I', len(body)) + body
        if tag == b'BKHD' and media:
            out += b'DIDX' + struct.pack('<I', len(didx)) + didx
            out += b'DATA' + struct.pack('<I', len(data)) + data
    return bytes(out)


def _hirc_children(raw):
    """混音器（HIRC 类型 7）条目末尾的子对象列表 → (在 raw 里的位置, [子对象 ID])；认不出返回 None。
    二代全部 132 个日语语音包里，声音对象的父对象都是混音器、子列表都在条目最末（2026-12-08 扫描）。"""
    import struct
    for n in range(1, 1024):
        p = len(raw) - 4 * n - 4
        if p < 9:
            return None
        if struct.unpack_from('<I', raw, p)[0] == n:
            return p, list(struct.unpack_from(f'<{n}I', raw, p + 4))
    return None


def _bank_add_evol(bnk, adds):
    """双形态语音（2026-12-08）：给银行加「进化后」新事件。adds：[(原事件 ID, 新事件 ID, 复制声音?)]。
    复制声音：原事件的每个动作复制一份（新 ID），播放目标是声音对象的也复制一份（新 ID，参数照抄，之后 _bank_rebuild 换成
    进化形态的媒体），新声音登记进原声音所在混音器的子列表（Wwise 加载银行时由父对象按子列表把声音挂进层级，不登记的话
    混音器上的音量/总线设置跟不上）。找不到父混音器、或不复制声音（放不下）时，新事件直接用原事件的动作（播普通形态，不会没声音）。
    新对象按 Wwise 的加载顺序放：声音放在原有声音后面（混音器之前），动作、事件放在最后（事件加载时要找得到动作）。
    返回 (新银行, {新事件 ID: [新声音 ID]})。"""
    import struct
    from .. import wwise
    secs = wwise.bnk_sections(bnk)
    hirc = next((b for t, b in secs if t == b'HIRC'), None)
    if hirc is None or not adds:
        return bnk, {}
    items = [list(x) for x in wwise.hirc_items(bytes(hirc))]
    by_id = {iid: (t, raw) for t, iid, raw in items}
    used = set(by_id)

    def new_id(seed):
        v = wwise.fnv1(seed)
        while v in used or v == 0:
            v = (v + 1) & 0xFFFFFFFF
        used.add(v)
        return v
    parent_of = {}
    for t, iid, raw in items:
        if t == 7:
            c = _hirc_children(raw)
            for x in (c[1] if c else ()):
                parent_of.setdefault(x, iid)
    new_sounds, new_tail, child_add, made_all = [], [], {}, {}
    for ev, nev, clone in adds:
        if by_id.get(ev, (0,))[0] != 4 or nev in used:
            continue
        used.add(nev)
        raw = by_id[ev][1]
        n, p = wwise._varint(raw, 9)
        acts = list(struct.unpack_from(f'<{n}I', raw, p))
        made, new_acts = [], []
        if clone and acts and all(by_id.get(a, (0,))[0] == 3 for a in acts):
            tgt = {a: struct.unpack_from('<I', by_id[a][1], 11)[0] for a in acts}    # 动作：类型(2) 目标(4)
            if all(by_id.get(s, (0,))[0] != 2 or s in parent_of for s in tgt.values()):
                smap, nacts = {}, []
                for i, a in enumerate(acts):
                    s = tgt[a]
                    if by_id.get(s, (0,))[0] == 2:
                        if s not in smap:
                            ns = new_id(f'{nev}#sound{len(smap)}')
                            r2 = bytearray(by_id[s][1])
                            struct.pack_into('<I', r2, 5, ns)
                            new_sounds.append([2, ns, bytes(r2)])
                            child_add.setdefault(parent_of[s], []).append(ns)
                            smap[s] = ns
                        s = smap[s]
                    na = new_id(f'{nev}#action{i}')
                    r2 = bytearray(by_id[a][1])
                    struct.pack_into('<I', r2, 5, na)
                    struct.pack_into('<I', r2, 11, s)
                    new_acts.append([3, na, bytes(r2)])
                    nacts.append(na)
                acts, made = nacts, list(smap.values())
        evr = bytearray(raw)
        struct.pack_into('<I', evr, 5, nev)
        struct.pack_into(f'<{len(acts)}I', evr, p, *acts)
        new_tail += new_acts + [[4, nev, bytes(evr)]]
        made_all[nev] = made
    if not made_all:
        return bnk, {}
    for it in items:
        if it[1] in child_add:
            pos, kids = _hirc_children(it[2])
            kids = sorted(kids + child_add[it[1]])
            r2 = it[2][:pos] + struct.pack(f'<I{len(kids)}I', len(kids), *kids)
            it[2] = r2[:1] + struct.pack('<I', len(r2) - 5) + r2[5:]
    last_sound = max((i for i, it in enumerate(items) if it[0] == 2), default=-1)
    items = items[:last_sound + 1] + new_sounds + items[last_sound + 1:] + new_tail
    body = struct.pack('<I', len(items)) + b''.join(it[2] for it in items)
    out = bytearray()
    for tag, b in secs:
        out += tag + struct.pack('<I', len(body if tag == b'HIRC' else b)) + (body if tag == b'HIRC' else b)
    return bytes(out), made_all


# 采样率按原文件大小从高往低挑（一句都不删，放不下只降采样率）
# 每 1000 Hz 一档（Wwise ADPCM 任意采样率都行，引擎自己重采样）：挑放得下的最高一档，不在 32k/24k 之间整档往下跳
VOICE_RATES = tuple(sorted({48000, 44100, 22050, 11025} | set(range(47000, 7999, -1000)), reverse=True))


def _voice_plan(data_a, a_id):
    """读出语音包里每个银行认得出的 Play 事件：([(银行序号, 事件 ID, 'NN_k', [声音对象 ID], {声音对象 ID: 媒体 ID})],
    没认出来的事件还在用的流式音频 ID 集合)。"""
    import struct
    from .. import wwise
    pk = wwise.Pck(data_a)
    plan, handled, all_media = [], set(), set()
    for bi, bk in enumerate(pk.banks):
        hirc = next((b for t, b in wwise.bnk_sections(bk['payload']) if t == b'HIRC'), None)
        if hirc is None:
            continue
        actions, events, sounds = {}, {}, {}
        for t, iid, raw in wwise.hirc_items(hirc):
            body = raw[9:]
            if t == 2:
                sounds[iid] = struct.unpack_from('<IBI', body, 0)[2]
            elif t == 3:
                actions[iid] = struct.unpack_from('<HI', body, 0)[1]
            elif t == 4:
                n, p = wwise._varint(body, 0)
                events[iid] = list(struct.unpack_from(f'<{n}I', body, p))
        all_media.update(sounds.values())
        names = wwise.resolve_events(f'dx_btl_{a_id}', str(a_id), list(events))
        for ev, tpl in names.items():
            if not tpl.startswith('Play_'):
                continue
            m = re.search(r'_(\d+_\d+)$', tpl)
            snds = [actions[x] for x in events[ev] if x in actions and actions[x] in sounds]
            plan.append((bi, ev, m.group(1) if m else '', snds, sounds))
            handled.update(sounds[x] for x in snds)
    return plan, all_media - handled


def rewrite_voice_pck(data_a, a_id, leader, pack, log=None, limit=None):
    """二代对战语音包（dx_btl_<A>.pck）：每个事件播放一代对应台词（解码后编成 ADPCM、放进银行内存）；一代没有的台词静音。
    limit：原文件大小（游戏按索引里登记的大小读文件，写进去不能比它大）。一句都不删，按大小从高往低选采样率；
    最低档也放不下返回 None（保留二代原语音）。"""
    import numpy as np
    from .. import hca, wwise
    keep_missing = bool(leader.get('voice_keep'))      # Mod 制作器「只换其中几句」：没给的台词保留原皮肤的
    plan, other_media = _voice_plan(data_a, a_id)
    voices, encoded = {}, {}

    evo_se = (leader.get('files') or {}).get('evo_se')
    delays = {}

    def voice(eid):
        """eid：表情编号；('evo', 表情编号或 None) = 进化台词混上专属进化音效（没有台词就只有音效）。"""
        if eid not in voices:
            if isinstance(eid, tuple):
                if 'se' not in voices:
                    sr, pcm = hca.decode_acb(pack.read(evo_se), hca.SHADOWVERSE_KEY)
                    voices['se'] = (_voice_samples(pcm, sr), sr)
                se, se_sr = voices['se']
                if eid[1] is None:
                    voices[eid] = (se, se_sr)
                else:
                    y, sr = voice(eid[1])
                    # 音效从进化开头播，台词按一代开口的时间往后挪
                    lag = int(round(delays.get(eid[2], 0.0) * sr)) if len(eid) > 2 else 0
                    y = np.concatenate([np.zeros(lag), y]) if lag > 0 else y
                    # 音效在一代是单独的音效声道，混进台词里容易被盖住：音量提一点（_mix 太响会整体压回去）
                    voices[eid] = (_mix(y, (_resample(se, se_sr, sr) if se_sr != sr else se) * EVO_SE_GAIN), sr)
            elif isinstance(eid, str) and eid.startswith('evo:'):
                # 双形态语音的进化形态（'evo:<表情编号>'，随工具分发的 classic_evo_voice.zip，2026-12-08）
                sr, pcm = hca.decode_acb(_evo_voice_bytes(evo_files[eid[4:]]), hca.SHADOWVERSE_KEY)
                voices[eid] = (_voice_samples(pcm, sr), sr)
            else:
                vp = leader['voices'][str(eid)]
                if str(vp).lower().endswith(('.acb', '.awb')):
                    sr, pcm = hca.decode_acb(pack.read(vp), hca.SHADOWVERSE_KEY)
                else:
                    sr, pcm = decode_audio(pack.read(vp))      # Mod 制作器：玩家自己的 wav / mp3 …
                voices[eid] = (_voice_samples(pcm, sr), sr)
        return voices[eid]

    def wem(eid, rate):
        if (eid, rate) not in encoded:
            y, sr = voice(eid)
            z = _resample(y, sr, rate)
            encoded[(eid, rate)] = make_wem(np.clip(np.round(z * 32767), -32768, 32767).astype(np.int32).tolist(), rate)
        return encoded[(eid, rate)]

    # 每个事件用哪句一代语音（{(银行, 事件): 表情编号 或 None}）
    choice = {(bi, ev): next((e for e in (VOICE_MAP.get(key) or [])[:1 if keep_missing else None]
                              if str(e) in leader['voices']), None) if snds else None
              for bi, ev, key, snds, _ in plan}
    if evo_se:
        # 一代进化时，进化台词和这位主战者专属的进化音效一起播（豪华皮肤、联动等 29 位有）。二代按 BaseSkinId 加载进化音效库，
        # 一代主战者借的是普通皮肤（不能指向特殊皮肤，见 core），只能把音效混进进化台词里一起放
        delays = evo_voice_delay(leader, pack)
        for bi, ev, key, snds, _ in plan:
            if snds and key.startswith('10_'):
                choice[(bi, ev)] = ('evo', choice[(bi, ev)], key.split('_', 1)[1])
    eids = sorted({e for e in choice.values() if e is not None}, key=repr)
    # 双形态语音（2026-12-08，见 EVO_VOICE_ZIP 的说明）：{(银行, 原事件): (新事件 Play_dx_btl_<ID>_NN_k_evol 的 ID, 'evo:<表情编号>',
    # 新媒体 ID)}。没有进化形态语音的主战者这里是空的，下面的生成和以前逐字节一样
    evo_files = evo_voices(leader)
    evo_keys = evo_voice_keys(leader)
    evol = {}
    if evo_keys:
        taken = {m for *_, sounds in plan for m in sounds.values()} | {s['id'] for s in wwise.Pck(data_a).sounds}
        vmid = {}                         # 同一句进化形态台词只存一份媒体（胜利 11_1 和 14_1 都是 14 号）
        for bi, ev, key, snds, _ in plan:
            if (snds and key in evo_keys and choice.get((bi, ev)) is not None
                    and ev == wwise.fnv1(f'Play_dx_btl_{a_id}_{key}')):
                name = f'Play_dx_btl_{a_id}_{key}{EVOLVED_SUFFIX}'
                veid = 'evo:' + evo_keys[key]
                if (bi, veid) not in vmid:
                    mid = wwise.fnv1(name + '#media')
                    while mid in taken or mid == 0:
                        mid = (mid + 1) & 0xFFFFFFFF
                    taken.add(mid)
                    vmid[(bi, veid)] = mid
                evol[(bi, ev)] = (wwise.fnv1(name), veid, vmid[(bi, veid)])
    evo_e = sorted({v for _, v, _ in evol.values()})

    def build(rate, silent=False, evo=True):
        pk = wwise.Pck(data_a)
        per_bank = {}
        for bi, ev, key, snds, sounds in plan:
            per_bank.setdefault(bi, ([], sounds))[0].append((ev, snds, None if silent else choice[(bi, ev)]))
        for bi, (evs, sounds) in per_bank.items():
            sound_patch, media, silence, canon = {}, {}, {}, {}
            for ev, snds, eid in evs:
                if eid is None:
                    if not keep_missing:
                        silence[ev] = None
                    continue
                if eid not in canon:                  # 同一句一代语音只存一份，用到它的事件共用
                    canon[eid] = sounds[snds[0]]
                    media[canon[eid]] = wem(eid, rate)
                for sid in snds:
                    sound_patch[sid] = canon[eid]
            bk = pk.banks[bi]
            payload = bk['payload']
            adds = [(ev, nev, evo and not silent) for (b2, ev), (nev, _, _) in evol.items() if b2 == bi]
            if adds:
                # 进化后的新事件：复制出的声音换成进化形态（放不下时 evo=False：新事件照播普通形态，骨骼里改了名的事件也有声音）
                payload, made = _bank_add_evol(payload, adds)
                for (b2, ev), (nev, veid, mid) in evol.items():
                    if b2 != bi:
                        continue
                    if made.get(nev):
                        media[mid] = wem(veid, rate)
                        for sid in made[nev]:
                            sound_patch[sid] = mid
                    if ev in silence:
                        silence[nev] = None
            bnk = _bank_rebuild(payload, sound_patch, media)
            if silence:
                bnk = wwise.retarget_events(bnk, silence)
            bk['payload'] = bnk
        # 认出来的事件原来的流式音频都用不上了（换成了内存里的 ADPCM，或静音）；
        # keep_missing 时没给新台词的事件照旧播原来的，它们的音频要留着
        handled = {sounds[x] for bi, ev, key, snds, sounds in plan for x in snds
                   if not keep_missing or choice[(bi, ev)] is not None}
        if keep_missing:
            handled -= {sounds[x] for bi, ev, key, snds, sounds in plan for x in snds if choice[(bi, ev)] is None}
        pk.sounds = [s for s in pk.sounds if s['id'] not in handled or s['id'] in other_media]
        return pk.build()

    top = max([voice(e)[1] for e in eids] or [44100])
    rates = [r for r in VOICE_RATES if r <= top] or [VOICE_RATES[-1]]
    n_ev = sum(1 for v in choice.values() if v is not None)
    n_sil = len(choice) - n_ev

    def note(rate):
        if log:
            msg = f'语音：{n_ev} 个事件换成一代台词（{len(eids)} 句，ADPCM {rate} Hz）'
            if n_sil:
                msg += f'，{n_sil} 个事件一代没有对应台词（{"保留原声" if keep_missing else "静音"}）'
            if any(isinstance(e, tuple) for e in eids):
                msg += '；进化时混入了专属进化音效'
            if evo_e:
                msg += (f'；进化后另用 {len(evo_e)} 句进化形态台词' if evo_on
                        else '；进化形态台词放不进这个语音包，进化后仍用普通形态')
            log(msg)

    evo_on = bool(evo_e)
    if limit is None:
        note(rates[0])
        return build(rates[0])
    base = len(build(rates[0], silent=True))
    # 有进化形态台词时先连它们一起放，所有采样率都放不下再不带它们试一遍（新事件改成播普通形态）
    for evo_on in ((True, False) if evo_e else (False,)):
        use = eids + (evo_e if evo_on else [])
        for rate in rates:
            need = sum(-(-int(round(len(voice(e)[0]) * rate / voice(e)[1])) // PT_SAMPLES) * PT_FRAME + 96 for e in use)
            if base + need > limit:
                continue
            out = build(rate, evo=evo_on)
            if len(out) <= limit:
                note(rate)
                return out
    if log:
        secs = sum(len(voice(e)[0]) / voice(e)[1] for e in eids)
        log(f'语音：这个皮肤的语音包只有 {limit // 1024} KB，一代台词共 {secs:.0f} 秒，降到 {rates[-1]} Hz 也放不下，'
            f'保留了二代原语音（换一个语音包大一些的皮肤当目标就能放下）')
    return None


# 别的子模块的名字放在最后导入：几个子模块互相调用，到这里本模块的函数都已经定义好，循环导入不会出错
from .convert import (EVOLVED_SUFFIX, anim_source)  # noqa: E402
