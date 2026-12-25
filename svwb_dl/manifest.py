"""国服 Windows 正式服公开资源清单。只读，不替换游戏的根清单。"""
import json
import re

import lz4.block
import msgpack

from svwb_skinswap import remote

LIMIT = 32 << 20
PATH = 'manifests/Windows/develop/assetbundle.Chs.manifest'


def fetch():
    status, body = remote._get(remote.SERVERLIST_URL, 1 << 20, timeout=10)
    if status != 200:
        raise ValueError(f'服务器列表返回 {status}')
    servers = json.loads(body.decode('utf-8-sig'), strict=False)
    for entry in servers:
        if (entry.get('server') == '正式服' and entry.get('platform') == 'all'
                and str(entry.get('isDebug')) == '0'):
            cdn, patch = (entry[key].rstrip('/') + '/' for key in
                          ('resourceServerEndpointUrl', 'resourcePatchListEndpointUrl'))
            if not all(re.fullmatch(r'https://[\w.-]+\.netease\.com/[\w./-]*/', u) for u in (cdn, patch)):
                raise ValueError('无法确认官方资源地址')
            status, raw = remote._get(patch + PATH, LIMIT + 1, timeout=20)
            if status != 200:
                raise ValueError(f'清单服务器返回 {status}')
            return parse(raw), cdn + 'assetbundles/Windows/'
    raise ValueError('没有找到国服正式服')


def parse(raw):
    if not 16 < len(raw) <= LIMIT:
        raise ValueError('清单长度异常')
    stream = msgpack.Unpacker(max_buffer_size=LIMIT)
    stream.feed(raw)
    header = next(stream)
    start = stream.tell()
    rows, names = [], set()
    if start + max(off + size for off, size in header.values()) + 16 != len(raw):
        raise ValueError('清单不完整')
    for key, width in [('asset', 9), ('raw_asset', 6)]:
        offset, length = header[key]
        if offset < 0 or length <= 0 or start + offset + length > len(raw) - 16:
            raise ValueError('清单分段异常')
        section = msgpack.unpackb(raw[start + offset:start + offset + length])
        if not isinstance(section, msgpack.ExtType) or section.code != 99 or section.data[:1] != b'\xd2':
            raise ValueError('无法识别清单压缩格式')
        size = int.from_bytes(section.data[1:5], 'big')
        if not 0 < size <= 128 << 20:
            raise ValueError('清单解压长度异常')
        data = lz4.block.decompress(section.data[5:], uncompressed_size=size)
        if len(data) != size:
            raise ValueError('清单分段不完整')
        for row in msgpack.unpackb(data):
            if len(row) != width:
                raise ValueError('清单字段数量变化')
            name, h = row[:2]
            length, group, checksum = row[-4], row[-2], row[-1]
            if (not isinstance(name, str) or not name or name in names or not re.fullmatch('[A-Z2-7]{26}', h)
                    or not isinstance(length, int) or length < 0 or not isinstance(group, int)
                    or not isinstance(checksum, int) or not 0 <= checksum < 2**64):
                raise ValueError('清单资源记录异常')
            names.add(name)
            rows.append((name, h, length, checksum if checksum < 2**63 else checksum - 2**64, group))
    if not rows:
        raise ValueError('官方清单为空')
    return rows
