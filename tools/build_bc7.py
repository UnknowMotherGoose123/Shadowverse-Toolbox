#!/usr/bin/env python3
"""把 tools/bc7/*.hlsl 编译成字节码，写进 svwb_skinswap/_bc7shader.py（显卡 BC7 编码用，见 gpubc7.py）。只在改了 .hlsl 后运行：

    python tools/build_bc7.py

现场编译要 8 秒左右，所以提前编译好。放在 .py 里：exe、更新包都不用另外带文件。用 Windows 自带的 d3dcompiler_47.dll。"""
import base64
import ctypes
import lzma
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 依次运行，后一个只处理前面误差还大于 SKIP 的块。TOP：双分区先粗估 64 种分法，细算最好的几种；ITER：端点优化几轮
PASSES = (('m6', {'ITER': 4}), ('m17', {'MODE': 7, 'ITER': 3, 'TOP': 4, 'SKIP': '1.0'}),
          ('m17', {'MODE': 1, 'ITER': 3, 'TOP': 4, 'SKIP': '1.0'}), ('m5', {'ITER': 3, 'SKIP': '1.0'}))


def compile_cs(src):
    k = ctypes.WinDLL('d3dcompiler_47')
    P = ctypes.c_void_p

    def call(o, i, res):
        return ctypes.WINFUNCTYPE(res, P)(ctypes.cast(ctypes.cast(o, ctypes.POINTER(P))[0], ctypes.POINTER(P))[i])(o)
    out, err = P(), P()
    hr = k.D3DCompile(src, ctypes.c_size_t(len(src)), None, None, None, b'main', b'cs_5_0', 1 << 15, 0, ctypes.byref(out), ctypes.byref(err))
    if hr < 0:
        raise SystemExit(ctypes.string_at(call(err, 3, P)).decode(errors='replace'))
    return ctypes.string_at(call(out, 3, P), call(out, 4, ctypes.c_size_t))


def main():
    blobs = []
    for name, defs in PASSES:
        with open(os.path.join(ROOT, 'tools', 'bc7', name + '.hlsl'), encoding='utf-8') as fp:
            src = ''.join(f'#define {k} {v}\n' for k, v in defs.items()) + fp.read()
        blobs.append(compile_cs(src.encode()))
        print(name, defs, len(blobs[-1]), '字节')
    data = lzma.compress(b''.join(len(b).to_bytes(4, 'little') + b for b in blobs), preset=9)
    text = base64.b85encode(data).decode()
    lines = '\n'.join(f"    '{text[i:i + 150]}'" for i in range(0, len(text), 150))
    with open(os.path.join(ROOT, 'svwb_skinswap', '_bc7shader.py'), 'w', encoding='utf-8', newline='\n') as fp:
        fp.write(f'"""tools/build_bc7.py 生成的，不要手改。显卡 BC7 编码的着色器字节码（cs_5_0），源码在 tools/bc7/。"""\nDATA = (\n{lines}\n)\n')
    print('压缩后', len(data), '字节')


if __name__ == '__main__':
    main()
