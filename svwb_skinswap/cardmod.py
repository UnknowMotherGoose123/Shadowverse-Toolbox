"""卡图缓存包。只读成员，不使用压缩包中的路径写文件。"""
import hashlib
import io
import os
import re
import zipfile
import zlib

from .thirdmod import HASH_NAME_RE, _try_decrypt_with_row
from .unitypy import UnityPy

MAX_UPLOAD = 256 << 20
MAX_FILE = 8 << 20
RAR5 = b'Rar!\x1a\x07\x01\x00'


def _read(fp, size):
    data = fp.read(size)
    if len(data) != size:
        raise ValueError('卡图包不完整')
    return data


def _vint(fp):
    value = 0
    for shift in range(0, 64, 7):
        byte = _read(fp, 1)[0]
        value |= (byte & 127) << shift
        if byte < 128:
            return value
    raise ValueError('RAR 字段长度异常')


def _rar(fp):
    # RAR5 存储模式。手机端也可以直接读取，无需外部解压软件。
    for _ in range(4096):
        crc = int.from_bytes(_read(fp, 4), 'little')
        start = fp.tell()
        length = _vint(fp)
        end = fp.tell() + length
        if not 0 < length <= 65536:
            raise ValueError('RAR 文件头长度异常')
        fp.seek(start)
        header = _read(fp, end - start)
        if zlib.crc32(header) != crc:
            raise ValueError('RAR 文件头校验失败')
        h = io.BytesIO(header)
        _vint(h)
        kind, flags = _vint(h), _vint(h)
        if flags & 1:
            _vint(h)
        size = _vint(h) if flags & 2 else 0
        if flags & 24 or kind == 4:
            raise ValueError('不支持分卷或加密 RAR，请解压后重新打成 ZIP')
        if kind == 5:
            return
        if kind != 2:
            fp.seek(size, 1)
            continue
        mode, unpacked = _vint(h), _vint(h)
        _vint(h)
        if mode & 2:
            _read(h, 4)
        checksum = int.from_bytes(_read(h, 4), 'little') if mode & 4 else None
        codec = _vint(h)
        _vint(h)
        name = _read(h, min(_vint(h), 65536)).decode('utf8')
        if mode & 1 or not _is_asset(name):
            fp.seek(size, 1)
            continue
        if codec & 0x380 or size != unpacked or checksum is None:
            raise ValueError('仅支持带校验的存储型 RAR5，请解压后重新打成 ZIP')
        if not 0 < size <= MAX_FILE:
            raise ValueError('卡图文件大小异常')
        raw = _read(fp, size)
        if zlib.crc32(raw) != checksum:
            raise ValueError('RAR 卡图校验失败，请重新获取压缩包')
        yield name, raw
    raise ValueError('RAR 条目过多')


def _is_asset(name):
    return HASH_NAME_RE.fullmatch(name.replace('\\', '/').split('/')[-1].upper())


def entries(fp):
    if fp.read(8) == RAR5:
        yield from _rar(fp)
        return
    fp.seek(0)
    with zipfile.ZipFile(fp) as archive:
        if len(archive.filelist) > 4096:
            raise ValueError('ZIP 条目过多')
        total = actual_total = 0
        for info in archive.infolist():
            if not _is_asset(info.filename):
                continue
            total += info.file_size
            if info.flag_bits & 1 or not 0 < info.file_size <= MAX_FILE or total > MAX_UPLOAD:
                raise ValueError('卡图 ZIP 已加密或解压大小超限')
            with archive.open(info) as item:
                buf = bytearray()
                while True:
                    chunk = item.read(min(1 << 20, MAX_FILE - len(buf) + 1))
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) > MAX_FILE:
                        raise ValueError('卡图 ZIP 实际解压大小超限')
            actual_total += len(buf)
            if actual_total > MAX_UPLOAD:
                raise ValueError('卡图 ZIP 实际解压总大小超限')
            yield info.filename, bytes(buf)


def _picture(raw, row):
    plain, fmt = _try_decrypt_with_row(raw, row)
    if fmt != 'UnityFS':
        return None
    env = UnityPy.load(plain)
    textures = [o for o in env.objects if o.type.name == 'Texture2D']
    if len(textures) != 1:
        return None
    tex = textures[0].read()
    if not (0 < tex.m_Width <= 4096 and 0 < tex.m_Height <= 4096):
        return None
    return tex.image.convert('RGBA')


def collect(fp, sw, save):
    rows = sw._rows()
    targets = {}
    for card in sw.card_face_list()['cards']:
        for evo in range(2 if card['evo'] else 1):
            row = rows.get(sw.TEX_PREFIX + str(card['tex'] + evo))
            if row:
                key = row['h'].upper()
                target = (str(card['id']), 'evo' if evo else 'normal', row)
                targets[key] = target if key not in targets else None
    found = {}
    seen = set()
    failed = matched = 0
    for name, raw in entries(fp):
        key = re.split(r'[/\\]', name)[-1].upper()
        if key in seen:
            raise ValueError('压缩包有重复资源，请只保留一个版本')
        seen.add(key)
        if not targets.get(key):
            continue
        cid, slot, row = targets[key]
        matched += 1
        try:
            image = _picture(raw, row)
        except (ValueError, OSError, RuntimeError, KeyError, IndexError):
            image = None
        if image is None:
            failed += 1
            continue
        found.setdefault(cid, {})[slot] = save(cid, slot, image)
    if not seen:
        raise ValueError('未找到以 26 位游戏缓存编号命名的卡图文件')
    if not matched:
        raise ValueError(f'已读取 {len(seen)} 个资源，当前卡图索引未匹配。请核对区服、平台和游戏版本，或使用新版 Mod。')
    if not any('normal' in pics for pics in found.values()):
        raise ValueError(f'匹配 {matched} 个资源，但没有可读取的主卡面（解析失败 {failed} 个），未修改设置')
    return found, len(seen) - matched, failed


def commit(backend, found, stage):
    """调用方持有配置锁。已有图片可能被其他方案引用，失败时只撤销本次新增文件。"""
    from .core_base import norm_custom_cards

    cards = backend._custom_cards()
    dest = backend._custom_cards_dir()
    created = []
    added = existing = missing = 0
    cfg = backend.cfg
    absent = object()
    old = cfg.get('custom_cards', absent)
    try:
        for cid, pics in found.items():
            if cid in cards:
                existing += 1
                continue
            if 'normal' not in pics:
                missing += 1
                continue
            os.makedirs(dest, exist_ok=True)
            for pic in pics.values():
                path = os.path.join(dest, pic['file'])
                if os.path.lexists(path):
                    with open(path, 'rb') as fp:
                        if hashlib.file_digest(fp, 'sha1').hexdigest() != pic['sha1']:
                            raise ValueError('同名卡图与导入内容不一致，已保留原文件')
                    continue
                os.replace(os.path.join(stage, pic['file']), path)
                created.append(path)
            cards[cid] = dict(cid=int(cid), fit='stretch', evoSame=False, **pics)
            added += 1
        if added:
            cfg['custom_cards'] = norm_custom_cards(cards)
            backend._save_cfg()
    except BaseException:
        if old is absent:
            cfg.pop('custom_cards', None)
        else:
            cfg['custom_cards'] = old
        for path in reversed(created):
            try:
                os.remove(path)
            except OSError as exc:
                backend.log(f'未能清理本次新增的卡图：{exc}', 'warn')
        raise
    if added:
        backend._live().custom_cards = cfg['custom_cards']
    return added, existing, missing
