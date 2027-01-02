"""SkinSwapper 的一部分：读游戏资源：资源索引（只读）、皮肤目录、别的 Mod 改过的文件、官方原版取回、meta 健康检查和一键恢复、国际服。

2026-12-21 从 core.py 拆出来（纯搬家，方法体没改）。用到的模块级名字都从 core_base 取
（core_base 第一行导入 memuse，保证它在 numpy 之前）。"""
import functools
import weakref

from . import errlog
from .core_base import (_META_LOCAL_LOCK, _META_SNAP_LOCK, APPLY_LOGIC, ASSET_ANY, BACKUP_DIRNAME, BASE_ID_ASSET,
    CATEGORIES, categorize, checksum, CLASS_NAMES, CLASSIC_RETURN_HOME, content_name, fit_size, FRAME_ASSET,
    frame_native, gamefs, HOME_ASSET, HOME_BANK, HOME_LABEL, HOME_PREFAB, hotfix, hotfix_intl, IMAGE_KINDS,
    IMAGE_LOGIC, intl, is_special, json, LABEL_NUM_RE, LABEL_PATTERN, MASTER_NAME, MasterMemory, memuse,
    MERGE_LOGIC, model_bound, NATIVE_MASTER_DIR, os, re, rep, sha1, shutil, sleeve1, SLEEVE_PARTS, sqlite3, STATE_SCHEMA, struct,
    swap_list, take_schema, threading, time, TOKEN_NUM_RE, UnityPy, wants, wwise, xor_file, xstyle)

_VERIFY_LOCK = threading.Lock()
SKIN_LABEL_RE = re.compile(LABEL_PATTERN.replace('{id}', r'(?P<sid>\d+)'))
VERIFY_VER = 2                      # 核对缓存的格式版本，见 _verify_cache


class MetaMixin:
    # ------------------------------------------------------------ io（meta 只读）
    def _path(self, h):
        return os.path.join(self.dat, h[:2], h)

    def _connect(self):
        from pathlib import Path
        meta = self._meta_local()          # 手机版：拷一份到本地再打开；国际服：解出普通 SQLite 副本
        if getattr(self, 'hold_meta', False) and os.path.normcase(os.path.abspath(meta)) == os.path.normcase(os.path.abspath(self.meta)):
            meta = self._meta_snapshot()   # 游戏开着又没有缓存（比如游戏运行中才打开工具）：读一份副本，不在游戏的索引上加锁
        con = sqlite3.connect(Path(meta).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def _rows(self, con=None):
        """meta 的资源表（只读）。按 meta 文件的修改时间/大小缓存，游戏改了 meta 才重新读。"""
        cached = getattr(self, '_rows_cache', None)
        if con is None and cached and getattr(self, 'hold_meta', False):
            return cached[1]            # 游戏开着：不打开 meta（会让游戏同步资源清单失败、把索引清空），见 server._watch_game
        key = gamefs.FS.stat_key(self.meta)
        if con is None and key and cached and cached[0] == key:
            return cached[1]
        own = con is None
        con = con or self._connect()
        try:
            rows = {r['n']: dict(r) for r in con.execute('select i,n,g,l,c,h,k,s,e from a')}
        finally:
            if own:
                con.close()
        if key:
            self._rows_cache = (key, rows)
        return rows

    def _file_ok(self, row):
        n = gamefs.FS.getsize(self._path(row['h']))
        if n == row['l']:
            return True
        rec = self.state.get('files', {}).get(row['h'])
        if rec and rec.get('size') and n == rec['size']:
            return True                                                  # 本工具按实验开关写大的文件
        if n <= 0 or (rec and not rec.get('foreign')):
            return False
        return self._foreign_valid(row, n)                               # 别的 Mod 写进去的、大小不同但完整的文件

    # ---- 别的 Mod 改过的文件（大小和索引对不上，但内容完整）----
    # 游戏不核对文件大小，别的 Mod 工具常常直接写进更大/更小的文件（或者旧版本的主数据），
    # 以前这里一律当成「没下载完」，主数据读不到就整个皮肤列表都出不来。现在先检查内容是否完整：
    # 主数据能完整解析、资源包的 UnityFS 头里记的总大小和文件大小一致，就把它当成现在的底子来用。
    def _foreign_check(self, row, raw):
        """raw 是游戏里（或备份里）那份加密的文件；内容完整就返回解密后的数据，否则 None。"""
        if not raw or len(raw) < 64:
            return None
        if row['n'] == MASTER_NAME:
            try:
                data = xor_file(raw, row['e'])
                mm = MasterMemory(data)
                hdr = mm.header
                if not isinstance(hdr, dict) or len(hdr) < 10:
                    return None
                end = max(off + ln for off, ln in hdr.values())
                if mm.base + end > len(data):
                    return None                                  # 表的位置超出文件：不完整
                mm.table('MasterTextLabel')                      # 试读一张大表，坏文件会在这里出错
                return data
            except Exception:
                return None
        if raw[:4] == b'AKPK' and row['n'].lower().endswith('.pck'):
            try:
                data = xor_file(raw, row['e'])
                hdr_sz, _, lang_sz, bank_sz, snd_sz, ext_sz = struct.unpack_from('<6I', data, 4)
                off = 28 + lang_sz
                if off + bank_sz + snd_sz + ext_sz > len(data):
                    return None
                for tbl_sz, idsz in ((bank_sz, 4), (snd_sz, 4), (ext_sz, 8)):
                    if tbl_sz < 4:
                        off += tbl_sz
                        continue
                    cnt = struct.unpack_from('<I', data, off)[0]
                    if 4 + cnt * (idsz + 16) > tbl_sz:
                        return None
                    p_lut = off + 4
                    for _ in range(cnt):
                        if idsz == 8:
                            _, blk, sz, start, _ = struct.unpack_from('<QIIII', data, p_lut)
                        else:
                            _, blk, sz, start, _ = struct.unpack_from('<IIIII', data, p_lut)
                        p_lut += idsz + 16
                        end_off = (start * blk if blk > 0 else start) + sz
                        if end_off > len(data):
                            return None
                    off += tbl_sz
                pk = wwise.Pck(data)
                if (pk.banks or pk.sounds) and all(len(b['payload']) >= 8 and b['payload'][:4] == b'BKHD' for b in pk.banks):
                    return data
            except Exception:
                return None
            return None
        if raw[:4] == b'CRID' and row['n'].lower().endswith('.usm'):
            try:
                sz0 = struct.unpack_from('>I', raw, 4)[0]
                return xor_file(raw, row['e']) if 8 + sz0 <= len(raw) else None
            except Exception:
                return None
        if raw[:8] != b'UnityFS\0':
            return None
        try:
            i = raw.index(b'\0', 12) + 1                           # 跳过版本号后面的两个字符串
            i = raw.index(b'\0', i) + 1
            total = struct.unpack('>q', raw[i:i + 8])[0]
        except (ValueError, struct.error):
            return None
        return xor_file(raw, row['e']) if total == len(raw) else None

    def _foreign_valid(self, row, size):
        key = (row['h'], size)
        cache = self.__dict__.setdefault('_foreign_cache', {})
        if key not in cache:
            try:
                raw = gamefs.FS.read(self._path(row['h']))
                cache[key] = len(raw) == size and self._foreign_check(row, raw) is not None
            except OSError:
                cache[key] = False
            if cache[key]:
                self._foreign_note(row)
        return cache[key]

    def _foreign_note(self, row):
        seen = self.__dict__.setdefault('_foreign_seen', set())
        if row['h'] in seen or row['n'] == MASTER_NAME:       # 主数据的提示在服务端（顶部提示条）
            return
        seen.add(row['h'])
        if len(seen) <= 3:
            self.log(f'资源 {row["n"]} 被别的 Mod 改过（大小和索引不同，但内容完整），按现在这份当作原版。', 'debug')

    def grown_status(self):
        """实验开关写入的更大文件现在的情况：(还在的个数, [被换回原版/被删的资源名])。
        游戏要是核对文件大小，会把它们当坏文件重新下载，这里就能看出来。"""
        kept, lost = 0, []
        for h, rec in (self.state.get('files') or {}).items():
            if not rec.get('size'):
                continue
            p = self._path(h)
            n = gamefs.FS.getsize(p)
            same = False
            if n == rec['size']:
                try:
                    same = sha1(gamefs.FS.read(p)) == rec.get('new')
                except OSError:
                    pass
            if same:
                kept += 1
            else:
                lost.append(rec.get('name') or h)
        return kept, lost

    def _backup_path(self, h):
        return os.path.join(self.backup_dir, h)

    @staticmethod
    def _write_backup(bp, raw):
        """先写临时文件再改名：中途失败（磁盘满、被强制结束）不会留下半截的备份。"""
        tmp = bp + f'.{threading.get_ident()}.tmp'
        try:
            os.makedirs(os.path.dirname(bp), exist_ok=True)
            with open(tmp, 'wb') as fp:
                fp.write(raw)
                fp.flush()
                os.fsync(fp.fileno())         # 断电时不能只留下一个大小对、内容全是 0 的备份
            os.replace(tmp, bp)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _content_ok(self, row, raw):
        """raw（加密的原样文件）是不是完整的：官方原版，或者别的 Mod 写的完整文件。断电、磁盘出错后会留下
        大小对、内容却坏了的文件（多半全是 0）。row 是 None（索引里已经没有）或格式认不出时，只看是不是空的。"""
        if not raw or not any(raw[:4096]):
            return False
        if row is None or self._verify(row, raw) or self._foreign_check(row, raw) is not None:
            return True
        if raw[:8] == b'UnityFS\0':
            try:
                i = raw.index(b'\0', raw.index(b'\0', 12) + 1) + 1
                return struct.unpack_from('>q', raw, i)[0] <= len(raw)      # 工具写的会在后面补零凑够长度
            except (ValueError, struct.error):
                return False
        return row['n'] != MASTER_NAME and not row['n'].lower().endswith(('.pck', '.usm'))

    def _good_backup(self, h, rec):
        """要写回游戏的备份：内容是完整的就返回它，丢了或者坏了返回 None。"""
        try:
            with open(self._backup_path(h), 'rb') as fp:
                raw = fp.read()
        except FileNotFoundError:
            return None
        if rec.get('backup_sha') and sha1(raw) != rec['backup_sha']:
            return None
        return raw if self._backup_ok(h, rec) and self._content_ok(self._row_by_h(h, rec.get('name')), raw) else None

    @staticmethod
    def _backup_stamp(bp):
        st = os.stat(bp)
        return [st.st_size, st.st_mtime_ns, st.st_ino]

    def _remember_backup(self, bp, raw, rec):
        rec['backup_sha'] = sha1(raw)
        rec['backup_stat'] = self._backup_stamp(bp)

    def seal_backups(self, stop=None):
        """v2.7.7 及以前的替换记录没有备份的内容摘要，等长损坏的备份看不出来。能证明是官方原版的补记摘要；
        证明不了的（底子是别的 Mod、索引里已经没有）不动。每份单独占锁，不挡住替换。返回 (补了几份, 证明不了的几份)。"""
        n = unsure = 0
        for h in [h for h, rec in list(self.state.get('files', {}).items()) if not rec.get('backup_sha')]:
            if stop and stop():
                break
            with self._io_lock:
                rec, bp = self.state.get('files', {}).get(h), self._backup_path(h)
                if not rec or rec.get('backup_sha'):
                    continue
                try:
                    with open(bp, 'rb') as fp:
                        raw = fp.read()
                    row = self._row_by_h(h, rec.get('name'))
                    if row and self._verify(row, raw):
                        self._remember_backup(bp, raw, rec)
                        n += 1
                        continue
                except OSError:
                    pass
                unsure += 1
        if n:
            with self._io_lock:
                self._save_state()
        return n, unsure

    def _is_broken(self, h, rec, cur):
        """游戏里这个文件（和记录对不上）是坏的，不是游戏更新过或别的 Mod 改过的。"""
        return cur is not None and not self._content_ok(self._row_by_h(h, rec.get('name')), cur)

    def _backup_ok(self, h, rec=None, stamp=None):
        """备份在不在、完不完整。2026-12-19 审查复现：以前备份直接往正式文件里拷，C 盘满时留下半截，下次替换当成原版用，
        「全部还原」就把半截写回游戏。比索引记的小、又不是完整的 Mod 文件，就是半截的。"""
        bp = self._backup_path(h)
        try:
            stamp = stamp or self._backup_stamp(bp)
            n = stamp[0]
            if rec and rec.get('backup_sha'):
                if stamp == rec.get('backup_stat') and n > 0:
                    return True
                with open(bp, 'rb') as fp:
                    if not n or sha1(fp.read()) != rec['backup_sha'] or self._backup_stamp(bp) != stamp:
                        return False
                rec['backup_stat'] = stamp
                return True
            with open(bp, 'rb') as fp:
                if not any(fp.read(4096)):
                    return False                  # 断电后留下的：大小对，内容全是 0
        except OSError:
            return False
        if rec and rec.get('foreign'):
            return n > 0                              # 底子是别的 Mod 改过的：大小本来就和索引不一样
        try:
            row = self._rows().get((rec or {}).get('name'))
        except Exception:
            row = None
        if not row or row['h'] != h or n >= row['l']:
            return n > 0                              # 索引里已经没有这个资源了，没法核对
        with open(bp, 'rb') as fp:
            return self._foreign_check(row, fp.read()) is not None

    def _make_backup(self, h, name, row, p, record=None):
        """写游戏文件之前备份好原文件。返回底子是不是别的 Mod 改过的（大小和索引不一样）。
        已经有备份、却没有记录（上次替换中途断了）：核对是完整的才用，不然重新备份。"""
        bp, size = self._backup_path(h), (row or {}).get('l', -1)
        if os.path.exists(bp):
            with open(bp, 'rb') as fp:
                old = fp.read()
            expected = (record or {}).get('backup_sha')
            if (not expected or sha1(old) == expected) and (
                    (len(old) >= size and self._content_ok(row, old)) or self._foreign_check(row, old) is not None):
                if record is not None:
                    self._remember_backup(bp, old, record)
                return len(old) != size
            self.log(f'{name} 以前留下的备份不完整（{len(old)} / {size} 字节），重新备份', 'warn')
        raw = gamefs.FS.read(p)
        if row and os.path.exists(bp) and not self._verify(row, raw):
            raw = self._fetch_original(row) or raw    # 那次断掉时可能已经写过游戏文件：先取官方原版
        self._write_backup(bp, raw)
        if record is not None:
            self._remember_backup(bp, raw, record)
        self._mirror_put(h, raw)
        return len(raw) != size

    # ---- 原版资源 ----
    # 别的 Mod 工具常常直接改游戏缓存里的文件（主数据、主战者立绘、模型、语音……），游戏不核对，
    # 工具读到的「原版」就成了 Mod 的内容：皮肤列表缺原版主战者、图是 Mod 的，替换也以 Mod 为底子。
    # 资源索引（meta）里每个文件都记着内容哈希（文件名 h）和 xxh64 校验值（c 列），读原版时先核对，
    # 对不上就依次找：工具缓存过的原版 → 工具自带的原版主数据 → 从官方资源服务器下载（remote.py），
    # 核对无误才用。都拿不到时才退回读现有的那份（以前的做法）。
    @staticmethod
    def _verify(row, raw):
        """raw（加密的原样文件）是不是索引里记的原版。"""
        if raw is None or len(raw) != row['l']:
            return False
        if row['n'] != MASTER_NAME and content_name(raw) == row['h']:
            return True                       # 大多数资源按内容 MD5 命名，比算 xxh64 快
        return checksum(raw) == row['c']      # 语音、视频、主数据不按内容命名，用校验值

    def _base_sig(self, row):
        """这个目标文件「替换前」的内容不是官方原版（别的 Mod 改过）时返回它的指纹，是原版返回 ''。结果缓存的键要带上：
        生成时用它当底子，光看索引里的哈希，换回官方原版后还会用 Mod 底子做的结果（2026-12-25）。按修改时间和大小记住。"""
        h, bp = row['h'], self._backup_path(row['h'])
        own = h in self.state.get('files', {}) and os.path.exists(bp)
        try:
            st = os.stat(bp) if own else None
            key = [st.st_mtime_ns, st.st_size] if own else list(gamefs.FS.stat_key(self._path(h)) or [])
            memo = self.__dict__.get('_base_sigs')
            if memo is None:
                memo = self._base_sigs = self._load_json(self._base_sig_file()) or {}
            hit = memo.get(('b' if own else 'g') + h)
            if hit and hit[0] == key:
                return hit[1]
            if own:
                with open(bp, 'rb') as fp:
                    raw = fp.read()
            else:
                raw = gamefs.FS.read(self._path(h))
        except OSError:
            return ''
        sig = '' if self._verify(row, raw) else sha1(raw)
        memo[('b' if own else 'g') + h] = [key, sig]
        self._base_sigs_new = True
        return sig

    def _base_sig_file(self):
        return os.path.join(self.state_dir, f'base_sig_{os.path.basename(self.backup_dir)}.json')

    def _save_base_sigs(self):
        if self.__dict__.pop('_base_sigs_new', False):
            try:
                tmp = self._base_sig_file() + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as fp:
                    json.dump(dict(self._base_sigs), fp)
                os.replace(tmp, self._base_sig_file())
            except OSError:
                pass                                        # 只是省得下次再读一遍

    def _orig_cache_path(self, h):
        return os.path.join(self.state_dir, 'orig_cache', h)

    def _platform(self):
        from . import phonedirs
        return 'Android' if phonedirs.is_android_path(self.persist) else 'Windows'

    def _fetch_original(self, row):
        """本地没有可信原版时：缓存 → 自带主数据 → 官方服务器。返回加密的原样文件或 None。"""
        h = row['h']
        cp = self._orig_cache_path(h)
        try:
            with open(cp, 'rb') as fp:
                raw = fp.read()
            if self._verify(row, raw):
                return raw
            os.remove(cp)                         # 缓存坏了（断电、磁盘出错）：重新取
        except OSError:
            pass
        raw = None
        if row['n'] == MASTER_NAME:
            bundled = os.path.join(NATIVE_MASTER_DIR, f'{row["c"] & 0xFFFFFFFFFFFFFFFF:016x}.xz')
            if os.path.exists(bundled):
                try:
                    import lzma
                    raw = lzma.decompress(open(bundled, 'rb').read())
                except Exception:
                    raw = None
                if not self._verify(row, raw):
                    raw = None
        if raw is None:
            fails = self.__dict__.setdefault('_fetch_fails', {})
            intl = self.is_intl()
            if h in fails and time.time() - fails[h] < 600:
                return None
            from . import remote
            raw = remote.download(os.path.join(self.state_dir, 'remote'), self._platform(), h, row['l'],
                                  **({'intl': True} if intl else {}))
            if not self._verify(row, raw):
                # 国际服连接中断由 remote 统一退避。未发请求的文件不能记成十分钟失败。
                if not intl or raw is not None:
                    fails[h] = time.time()
                if not self.__dict__.get('_fetch_fail_said'):
                    self._fetch_fail_said = True
                    self.log(f'从官方资源服务器取 {row["n"]} 的原版失败（没联网或服务器拒绝），这个文件没法读取', 'warn')
                return None
        if raw is None:
            return None
        try:
            os.makedirs(os.path.dirname(cp), exist_ok=True)
            tmp = cp + f'.{threading.get_ident()}.tmp'
            with open(tmp, 'wb') as fp:
                fp.write(raw)
            os.replace(tmp, cp)
        except OSError:
            pass
        return raw

    def _drop_caches(self):
        """游戏文件或替换记录整个换过之后：读出来的都要重读。
        2026-12-24 以前漏了主战者皮肤表和主页插画表，一键还原原版后还按别的 Mod 改过的表算，重开工具才好。"""
        for k in ('_master_cache', '_labels_cache', '_lsm_cache', '_him_cache', '_stale_cache', '_foreign_cache', '_foreign_seen',
                  '_foreign_files_seen', '_foreign_master_said', '_rows_cache', '_asset_idx_cache'):
            self.__dict__.pop(k, None)

    def _foreign_rows(self, rows):
        """foreign_scan 要核对的文件：[(索引行, 资源名, 皮肤 ID 或 '')]。"""
        by_id, _ = self._asset_index(rows)
        todo, seen = [], set()
        for name, sid in [(n, sid) for sid, ns in by_id.items() for n in ns] + [(MASTER_NAME, '')]:
            r = rows.get(name)
            if r and r['h'] not in seen:
                seen.add(r['h'])
                todo.append((r, name, sid))
        return todo

    # ---- 别的 Mod 改过的主战者：启动时检查，一键写回官方原版 ----
    def foreign_scan(self, rows=None, busy=None, stop=None):
        """被别的 Mod（不是本工具）改过的主战者资源和主数据：[(h, 资源名, 皮肤 ID 或 '')]。
        逐个按内容哈希 / 校验值核对，结果按 (文件修改时间, 大小) 缓存在 verify_cache.json，以后启动只核对变过的文件
        （电脑上第一次全量约 3.9GB、十来秒；手机要几分钟到几十分钟，所以边核对边存，中途关掉下次接着做）。
        后台核对时传：busy() 为真（正在替换）就停下来等；stop() 为真（换了目录、退出）就不做了，返回 None。"""
        todo = self._foreign_rows(rows or self._rows())
        cpath = os.path.join(self.state_dir, f'verify_cache_{os.path.basename(self.backup_dir)}.json')
        cache, bad, last, saved, changed = self._verify_cache(cpath), {}, False, time.monotonic(), False
        try:
            while todo:
                while busy and busy() and not (stop and stop()):
                    time.sleep(0.3)
                # 修改时间一次取完再逐个读：手机上目录列表只缓存几秒，边读边取会把整个 dat 反复重新列
                keys = {}
                for r, _n, _s in todo:
                    if stop and stop():
                        return None
                    keys[r['h']] = gamefs.FS.stat_key(self._path(r['h']))
                todo, batch = [], todo
                for i, (r, name, sid) in enumerate(batch):
                    h, key = r['h'], keys[r['h']]
                    if stop and stop():
                        return None
                    if not key or h in self.state.get('files', {}):
                        continue
                    c = cache.get(h)
                    if not (c and c[0] == key[0] and c[1] == key[1]):
                        # 开始替换了：这一份不算，等替换完从这里接着做。没读到内容的不能拿去核对：
                        # v2.7.9 读之前忙、读之后刚好忙完时，没读过的文件也被记成「被改过」
                        paused = bool(busy and busy())
                        if not paused:
                            try:
                                raw = gamefs.FS.read(self._path(h))
                            except OSError:
                                continue
                            paused = bool(busy and busy())
                        if paused:
                            todo, last = batch[i:], False
                            break
                        c = cache[h] = [key[0], key[1], self._verify(r, raw)]
                        changed = True
                        if time.monotonic() - saved > 5:
                            self._save_verify_cache(cpath, cache)
                            saved, changed = time.monotonic(), False
                    if not c[2]:
                        bad[h] = (r, name, sid, key)
                if not todo and not last:
                    # 核对要好一会儿，对不上的最后再看一眼：期间文件又变了（替换、还原、游戏更新）的重新核对
                    last = True
                    for h, (r, name, sid, key) in list(bad.items()):
                        if gamefs.FS.stat_key(self._path(h)) != key:
                            del bad[h]
                            todo.append((r, name, sid))
        finally:
            if changed:
                self._save_verify_cache(cpath, cache)
        return [(h, name, sid) for h, (_r, name, sid, _k) in bad.items() if h not in self.state.get('files', {})]

    def _verify_cache(self, path):
        """核对过的文件：{哈希: [修改时间, 大小, 是不是原版]}。同时有两处在核对时共用一份，免得互相盖掉。
        键 '' 存格式版本。没有版本的是 v2.7.9 及以前写的，「不是原版」的结论可能是误报，重新核对一次。"""
        with _VERIFY_LOCK:
            if self.__dict__.get('_verified') is None:
                got = self._load_json(path)
                got = got if isinstance(got, dict) else {}
                trust = got.get('') == VERIFY_VER
                self._verified = {h: c for h, c in got.items() if isinstance(c, list) and len(c) == 3 and (trust or c[2] is True)}
                self._verified[''] = VERIFY_VER
            return self._verified

    @staticmethod
    def _save_verify_cache(path, cache):
        with _VERIFY_LOCK:
            try:
                with open(path + '.tmp', 'w', encoding='utf-8') as fp:
                    json.dump(cache.copy(), fp)
                os.replace(path + '.tmp', path)
            except OSError:                             # 磁盘满等：原来那份还在，只去掉写了一半的
                errlog.note()
                try:
                    os.remove(path + '.tmp')
                except OSError:
                    pass

    def restore_foreign(self, items=None, progress=None):
        """把别的 Mod 改过的文件换回官方原版（核对无误才写）。返回 (写回个数, [失败的资源名])。
        本工具自己改过的文件不在这里处理（那些由「全部还原」负责）。"""
        self.stop_classic_bg()
        with self._io_lock:
            rows = self._rows()
            items = self.foreign_scan(rows) if items is None else items
            done, fail = 0, []
            for i, (h, name, _sid) in enumerate(items):
                if progress:
                    progress(i, len(items), f'还原原版：{name}')
                r = rows.get(name)
                if not r or r['h'] != h or h in self.state.get('files', {}):
                    continue
                raw = self._fetch_original(r)
                if raw is None:
                    fail.append(name)
                    continue
                gamefs.FS.write_atomic(self._path(h), raw)
                done += 1
                try:
                    os.remove(self._orig_cache_path(h))      # 游戏里已经是原版了，缓存的那份不用留
                except OSError:
                    pass
            if progress:
                progress(len(items), len(items), '完成')
            self._drop_caches()
            return done, fail

    # ---- 本工具在别的数据目录里做的替换（2026-12-11）----
    # 便携版（exe 旁边的 data）和安装版（%LOCALAPPDATA%\SVWBSkinSwap）各用一份数据、或数据目录被清掉时，
    # 当前目录里没有之前的替换记录，foreign_scan 就把本工具自己写的文件当成「别的 Mod」。
    # 这里到用过的其它数据目录里找：同一份状态文件记着这个哈希、记录的写入后 sha1 和游戏里现在的一样、备份也在，
    # 就是本工具在那边做的替换，可以把记录和备份导入当前目录（之后照常还原/替换）。
    @staticmethod
    def _load_json(path):
        try:
            with open(path, encoding='utf-8') as fp:
                return json.load(fp)
        except Exception:
            return None

    def _game_matches(self, h, rec, memo, quick=False):
        """游戏里这个文件还是记录里写进去的那份吗。先比（修改时间, 大小），对不上再读文件算 sha1；按哈希记住结果。
        quick：除了主数据，只比修改时间和大小，不读文件。"""
        want = rec.get('new')
        if not want:
            return False
        st = rec.get('stat')
        p = self._path(h)
        try:
            if st and list(gamefs.FS.stat_key(p) or []) == list(st):
                return True
            if quick and rec.get('name') != MASTER_NAME:
                return False
            if h not in memo:
                memo[h] = sha1(gamefs.FS.read(p)) if gamefs.FS.getsize(p) >= 0 else None
            return memo[h] == want
        except OSError:
            return False

    def elsewhere_unrecorded(self, dirs):
        """替换前快速查一遍：当前没有记录、却是本工具在别的数据目录里换过的文件，格式和 foreign_scan 一样。
        不拦住的话会把改过的存成「原版备份」，全部还原也回不去（2026-12-27 反馈：皮肤原名变成替换后的名字）。"""
        if not dirs:
            return []
        mine = self.state.get('files', {})
        found = [(r['h'], n, s) for r, n, s in self._foreign_rows(self._rows()) if r['h'] not in mine]
        hs = set((self.elsewhere_scan(dirs, found, quick=True) or {}).get('hs') or ())
        return [x for x in found if x[0] in hs]

    def elsewhere_scan(self, dirs, found, quick=False):
        """found（foreign_scan 的结果）里哪些是本工具在别的数据目录 dirs 里做的替换。
        返回对上最多的那一份：{'dir', 'state', 'key', 'hs': [对上的哈希]}；一个都对不上返回 None。
        只读：不写任何目录。"""
        want = {h for h, _n, _s in found}
        if not want or not dirs:
            return None
        memo, best = {}, None
        for d in dirs:
            try:
                names = sorted(n for n in os.listdir(d) if re.fullmatch(r'state_[0-9a-f]{12}\.json', n))
            except OSError:
                continue
            # 同一个游戏的状态文件名一样（state_<游戏目录的哈希>.json），排在前面；游戏搬过家时别的状态文件也查
            names.sort(key=lambda n: n != os.path.basename(self.state_path))
            for n in names:
                st = self._load_json(os.path.join(d, n))
                files = (st or {}).get('files') if isinstance(st, dict) and st.get('engine') == 'inplace' else None
                if not isinstance(files, dict) or take_schema(st)[0] > STATE_SCHEMA:
                    continue
                key = n[len('state_'):-len('.json')]
                bdir = os.path.join(d, BACKUP_DIRNAME, key)
                hs = [h for h in want if isinstance(files.get(h), dict)
                      and os.path.isfile(os.path.join(bdir, h))
                      and self._game_matches(h, files[h], memo, quick)]
                if hs and (best is None or len(hs) > len(best['hs'])):
                    best = {'dir': d, 'state': os.path.join(d, n), 'key': key, 'hs': sorted(hs)}
        return best

    def elsewhere_plan(self, src_state, src_key):
        """导入那份状态时要拷的记录：[(哈希, 记录, 源备份路径, 大小)]。
        不只拷 foreign_scan 扫到的主战者文件：那边的卡面、语音等替换同样还在游戏里，只导一部分的话「全部还原」会漏掉。
        条件和 elsewhere_scan 一样（游戏里还是那边写的那份、备份在），当前目录已经有记录的不动。"""
        st = self._load_json(src_state) or {}
        files = st.get('files') if isinstance(st.get('files'), dict) else {}
        bdir = os.path.join(os.path.dirname(src_state), BACKUP_DIRNAME, src_key)
        mine = self.state.get('files', {})
        memo, out = {}, []
        for h, rec in files.items():
            if h in mine or not isinstance(rec, dict) or not re.fullmatch(r'[A-Za-z0-9_\-]+', h):
                continue
            bp = os.path.join(bdir, h)
            try:
                size = os.path.getsize(bp)
            except OSError:
                continue
            if self._game_matches(h, rec, memo):
                out.append((h, rec, bp, size))
        return st, out

    def import_elsewhere(self, src_state, src_key, progress=None, free_bytes=None):
        """把别的数据目录里那份状态的替换记录和备份复制到当前数据目录。返回导入的文件数。
        备份先拷成临时文件、全部成功再改名，最后才写状态；中途失败就删掉拷了的、恢复原来的，当前状态不变。
        free_bytes 只给测试用（模拟磁盘空间）。"""
        if os.path.normcase(os.path.abspath(os.path.dirname(src_state))) == \
                os.path.normcase(os.path.abspath(self.state_dir)):
            raise RuntimeError('那份替换记录就在当前数据目录里，不用导入')
        self.stop_classic_bg()
        with self._io_lock:
            src, items = self.elsewhere_plan(src_state, src_key)
            # 给界面写总结用：already = 那边的记录里当前已经有的文件数；hotfix_* = 游戏代码补丁记录合并了几条、跳过几条
            self.last_import = {'n': len(items), 'already': 0, 'hotfix_merged': 0, 'hotfix_skipped': 0}
            if not items:
                sf = src.get('files') if isinstance(src.get('files'), dict) else {}
                mine = self.state.get('files', {})
                self.last_import['already'] = sum(1 for h in sf if h in mine)
                if self.last_import['already'] and self._merge_hotfix(src):
                    self._save_state()      # 以前导入时没接代码补丁记录的，再点一次能补上
                return 0
            total = sum(x[3] for x in items)
            os.makedirs(self.backup_dir, exist_ok=True)
            free = shutil.disk_usage(self.backup_dir).free if free_bytes is None else free_bytes
            need = total + 200 * 2 ** 20                      # 留 200MB 余量，别把盘塞满
            if free < need:
                raise RuntimeError(f'数据目录所在的盘空间不够：备份要 {total / 2 ** 20:.0f} MB，'
                                   f'剩 {free / 2 ** 20:.0f} MB。清出空间后再导入')
            mb = max(1, int(total / 2 ** 20 + 0.999))
            done_b, tmps, olds, placed = 0, [], [], []
            old_state = json.loads(json.dumps(self.state))
            try:
                for i, (h, rec, sp, size) in enumerate(items):
                    tmp = self._backup_path(h) + '.import.tmp'
                    tmps.append(tmp)
                    with open(sp, 'rb') as fi, open(tmp, 'wb') as fo:
                        while True:
                            chunk = fi.read(4 * 2 ** 20)
                            if not chunk:
                                break
                            fo.write(chunk)
                            done_b += len(chunk)
                            if progress:
                                progress(min(mb, int(done_b / 2 ** 20)), mb,
                                         f'导入备份 {i + 1}/{len(items)}：{rec.get("name") or h}')
                    if os.path.getsize(tmp) != size:
                        raise OSError(f'复制 {rec.get("name") or h} 的备份不完整')
                for h, *_x in items:
                    bp = self._backup_path(h)
                    if os.path.exists(bp):                     # 没有记录的旧备份：先挪开，失败时放回
                        os.replace(bp, bp + '.import.old')
                        olds.append(bp)
                    os.replace(bp + '.import.tmp', bp)
                    placed.append(bp)
                files = self.state.setdefault('files', {})
                if not files and not self._code_records():
                    # 当前目录什么都没替换过：那边的其它记录（方案、游戏代码补丁等）一起接过来，「全部还原」才能连代码补丁一起还原。
                    # 指纹（fp）不要：它按那边的配置算，留着会让下次替换误以为什么都不用做
                    for k, v in src.items():
                        if k not in ('files', 'fp'):
                            self.state[k] = v
                    files = self.state.setdefault('files', {})
                    src_hf = src.get('hotfix')
                    self.last_import['hotfix_merged'] = len(src_hf) if isinstance(src_hf, dict) else 0
                else:
                    # 2026-12-11 复核：当前目录已经替换过（常见：换了目录后以为是别人的 Mod，照样点了「一键替换」），
                    # 以前就不接那边的代码补丁记录，「全部还原」撤不掉那边打的补丁，和「之后可以照常还原」对不上。
                    # 现在按文件合并：那边有、当前没有的接过来；同一个文件两边都有记录的不动（记录的偏移各算各的，混不得）
                    self._merge_hotfix(src)
                for h, rec, _sp, _sz in items:
                    files[h] = rec
                self.state['inc_dirty'] = True
                self._save_state()
            except BaseException:
                # 回滚：状态文件是先写临时文件再改名的，写失败时磁盘上还是旧的，只需把内存里的换回来；
                # 拷进来的备份删掉（这些哈希原来都没有记录），挪开的旧备份放回去
                self.state = old_state
                for p in tmps + placed:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                for bp in olds:
                    try:
                        os.replace(bp + '.import.old', bp)
                    except OSError:
                        pass
                raise
            for bp in olds:
                try:
                    os.remove(bp + '.import.old')
                except OSError:
                    pass
            if self.mirror_dir:                                # 手机版：卸载也不丢的那份备份一起补上
                for h, *_x in items:
                    if gamefs.FS.getsize(f'{self.mirror_dir}/{h}') < 0:
                        with open(self._backup_path(h), 'rb') as fp:
                            self._mirror_put(h, fp.read())
            if progress:
                progress(mb, mb, '完成')
            self._drop_caches()
            return len(items)

    def _merge_hotfix(self, src):
        """把那份状态里当前没有的游戏代码补丁记录（按文件路径）合并进 self.state['hotfix']，返回合并的条数。
        还原时会先核对游戏文件里还是补丁后的字节（hotfix.revert），过时的记录不会误改文件。"""
        src_hf = self._code_records(src)
        cur = self.state.get('hotfix') if isinstance(self.state.get('hotfix'), dict) else {}
        add = {k: v for k, v in src_hf.items() if k not in cur}
        info = getattr(self, 'last_import', None)
        if isinstance(info, dict):
            info['hotfix_merged'] = len(add)
            info['hotfix_skipped'] = sum(1 for k, v in src_hf.items() if k in cur and cur[k] != v)
        if add:
            self.state['hotfix'] = dict(cur, **add)
        return len(add)

    @staticmethod
    def _foil_left(data):
        """主数据里有没有本工具做的「卡面异画」：普通卡、闪卡被映射到高级异画卡（见 _rewrite_cards）。
        官方的映射只给初始卡组用，从不把普通卡、闪卡指到异画。这种主数据要配上游戏代码补丁，不然卡面只剩卡框。"""
        mm = MasterMemory(data)
        if 'StarterCardIdMapper' not in mm.header:
            return False
        foil = {r[0]: r[5] for r in mm.table('CardMaster')}         # [5] FoilType：0 普通、1 闪卡、2 高级异画
        return any(foil.get(a) in (0, 1) and foil.get(b) == 2 for a, b, *_ in mm.table('StarterCardIdMapper'))

    def _own_master(self, data, official=None):
        """这份主数据是不是本工具改过的：换过主战者（_own_skins），或者留着卡面异画（_foil_left）。"""
        return self._own_skins(data, official) or self._foil_left(data)

    @staticmethod
    def _own_skins(data, official=None):
        """主数据里的主战者是不是本工具换过的。看换皮留下的两种痕迹：换成一代主战者的，声优写成「——」；
        二代互换的，名字和台词整套照抄来源皮肤。官方主数据里都没有。official：有官方原版时，和原版一样的不算。"""
        def skins(raw):
            out = {}
            for key, text, *_ in MasterMemory(raw).table('MasterTextLabel'):
                m = None if key.startswith(HOME_LABEL) else SKIN_LABEL_RE.match(key)
                if m:
                    out.setdefault(m['sid'], {})[key[:m.start('sid')] + '#' + key[m.end('sid'):]] = text
            return out
        cur, ref, same = skins(data), skins(official) if official else {}, {}
        for sid, labs in cur.items():
            if labs.get('LSPT_C#') == '——' and (ref.get(sid) or {}).get('LSPT_C#') != '——':
                return True
            if labs.get('LSPT_N#'):
                same.setdefault(labs['LSPT_N#'], []).append(sid)
        for ids in same.values():
            for i, a in enumerate(ids):
                for b in ids[i + 1:]:
                    keys = cur[a].keys() & cur[b].keys()
                    if len(keys) >= 6 and all(cur[a][k] == cur[b][k] for k in keys) and (cur[a], cur[b]) != (ref.get(a), ref.get(b)):
                        return True
        return False

    def _true_master(self, row, data):
        """当成原版读出来的主数据其实是本工具改过的（记录丢过）：能取到官方原版就换成官方的。"""
        try:
            if self._verify(row, xor_file(data, row['e'])) or not self._own_master(data):
                return data
            raw = self._fetch_original(row)
            good = xor_file(raw, row['e']) if raw is not None else None
            return good if good and self._own_master(data, good) else data
        except Exception:
            errlog.note()
            return data

    def heal_master(self):
        """替换、还原之前：主数据的「原版备份」存成了本工具改过的，或者游戏里是本工具改过的却没有记录时，用官方原版补好备份和记录。
        返回 '' 没有这个问题 / 'healed' 补好了 / 'lost' 取不到官方原版（没联网）/
        'foil' 也取不到，但只留着卡面异画：不影响名字，照常替换，代码补丁由 _run_code 补上。"""
        with self._io_lock:
            try:
                row = self._rows().get(MASTER_NAME)
            except Exception:                               # 资源索引读不了：不耽误还原
                row = None
            if not row:
                return ''
            h = row['h']
            files = self.state.setdefault('files', {})
            rec, bp = files.get(h), self._backup_path(h)
            try:
                if rec:
                    with open(bp, 'rb') as fp:
                        raw = fp.read()
                else:
                    raw = gamefs.FS.read(self._path(h))
            except OSError:
                return ''
            try:
                data = None if self._verify(row, raw) else self._foreign_check(row, raw)
                if data is None or not self._own_master(data):
                    return ''
                good = self._fetch_original(row)
                if good is None:
                    return 'lost' if self._own_skins(data) else 'foil'
                if not self._own_master(data, xor_file(good, row['e'])):
                    return ''
            except Exception as ex:                         # 认不出来就照以前的做，不拦住替换和还原
                self.log(f'核对主数据的原版备份时出错：{ex}', 'debug')
                return ''
            try:
                os.makedirs(self.backup_dir, exist_ok=True)
                self._write_backup(bp, good)
            except OSError as ex:                           # 磁盘满等：原来的备份没动
                self.log(f'官方原版的主数据存不下来：{ex}', 'warn')
                return 'lost'
            if not rec:
                rec = files[h] = {'name': MASTER_NAME, 'new': sha1(raw), 'group': 'master'}
            rec.pop('foreign', None)
            self._remember_backup(bp, good, rec)
            self._mirror_put(h, good)
            self.state.pop('fp', None)
            self.state['inc_dirty'] = True                  # 以前按错的原版做的，整套重做
            self._save_state()
            with self._meta_cache_lock:
                for k in ('_master_cache', '_labels_cache', '_lsm_cache', '_him_cache'):
                    self.__dict__.pop(k, None)
        self.log('主数据的替换记录丢过，工具改过的那份被当成了原版（皮肤原名会显示成替换后的名字）。已换回官方原版作备份', 'ok')
        return 'healed'

    def _read_orig(self, row):
        data = self._read_kept(row)
        return self._true_master(row, data) if data and row['n'] == MASTER_NAME else data

    def _read_kept(self, row):
        """读取资源「替换前」的内容（解密后）：本工具没改过的按游戏里现有的那份，改过的按备份。
        别的 Mod 改过的文件就按 Mod 的版本用（2026-12-07 扫描到 Mod 主战就显示 Mod 主战，
        想要原版点顶部「一键还原原版」，见 restore_foreign）；大小和索引对不上的只要内容完整也照用。
        文件不完整（没下载完、坏了）时才去取官方原版（工具缓存 / 自带主数据 / 官方服务器）。拿不到返回 None。"""
        h = row['h']
        rec = self.state.get('files', {}).get(h)
        bp = self._backup_path(h)
        braw = None
        if rec and os.path.exists(bp):
            braw = open(bp, 'rb').read()               # 本工具改过的文件：替换前的样子在备份里
            if len(braw) == row['l'] and any(braw[:4096]):
                return xor_file(braw, row['e'])
            data = self._foreign_check(row, braw)
            if data is not None:
                return data
        p = self._path(h)
        game = None
        ours = False
        if gamefs.FS.getsize(p) >= 0:
            game = gamefs.FS.read(p)
            if rec and sha1(game) == rec.get('new'):
                game = None                            # 游戏里是本工具写的版本
                ours = True
            else:
                if len(game) == row['l'] and any(game[:4096]):
                    return xor_file(game, row['e'])
                data = self._foreign_check(row, game)
                if data is not None:
                    self._foreign_note(row)
                    return data
        if game is None and braw is None and not ours:
            return None                                # 没下载过、也没有备份：和以前一样当作缺失
        # 游戏里是本工具写的、备份却丢了（2026-12-18 手机体检包：卸载重装工具后早期建的备份没有保留副本，主数据原版没了，
        # 以前这里返回 None，皮肤列表、主页插画全都加载不出来）：和文件坏了一样，去缓存/自带主数据/官方服务器取原版
        raw = self._fetch_original(row)
        return xor_file(raw, row['e']) if raw is not None else None

    def _read_master(self, rows=None):
        """读原版主数据；读不到时抛出说明原因和解决办法的 RuntimeError（界面会直接显示）。"""
        rows = rows or self._rows()
        row = rows.get(MASTER_NAME)
        tips = '请先启动游戏，进到主界面等资源下载完成，完全退出游戏后再打开本工具。'
        if not row:
            raise RuntimeError('资源索引里没有游戏主数据，可能选的不是影之诗的安装目录，或游戏还没下载过资源。' + tips)
        data = self._read_orig(row)
        if data:
            return data
        h, need = row['h'], row['l']
        p, bp = self._path(h), self._backup_path(h)
        gsz = gamefs.FS.getsize(p)
        if h in self.state.get('files', {}) and os.path.exists(bp) and os.path.getsize(bp) != need:
            why = f'主数据的备份已损坏（备份 {os.path.getsize(bp)} 字节，应为 {need} 字节），游戏里那份是本工具改过的'
        elif h in self.state.get('files', {}) and not os.path.exists(bp):
            why = ('游戏里的主数据是本工具改过的，原版备份却不在了（多半是卸载重装过工具），'
                   '从官方资源服务器取原版也没成功')
            tips = '请连上网络后重新打开本工具（先别点「一键替换」或「全部还原」）。'
        elif gsz < 0:
            why = f'游戏主数据文件还没下载（{p}）'
        elif gsz == need:
            why = (f'游戏主数据的内容校验没通过（文件大小和索引记录一样，都是 {need} 字节，内容却对不上），'
                   '可能被别的工具改过或文件损坏，从官方资源服务器取原版也没成功')
        else:
            why = (f'游戏主数据文件和资源索引对不上（文件 {gsz} 字节，索引记录 {need} 字节），'
                   '通常是游戏刚更新、新数据还没下载完')
        try:
            if self.meta_status().get('broken'):
                tips = '资源索引处于被重置的状态，可以先点顶部的「一键恢复」；不行的话' + tips
        except Exception:
            errlog.note()
        raise RuntimeError(f'{why}。{tips}')

    # 兼容旧接口
    def _orig_rows(self):
        return self._rows()

    def _read_row_file(self, row):
        return self._read_orig(row)

    def _master(self, rows=None):
        """只读 MasterMemory 实例（按主数据哈希缓存，避免各个列表接口重复反序列化）。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return None
        with self._meta_cache_lock:
            c = getattr(self, '_master_cache', None)
            if c and c[0] == mrow['h']:
                return c[1]
        data = self._read_orig(mrow)
        if not data:
            return None
        mm = MasterMemory(data)
        with self._meta_cache_lock:
            self._master_cache = (mrow['h'], mm)
        return mm

    def _labels(self, rows=None):
        """缓存标签字典 {key: text} 及按数字分桶的标签键列表，加速 catalogue/preview 查询。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return {}, {}
        with self._meta_cache_lock:
            c = getattr(self, '_labels_cache', None)
            if c and c[0] == mrow['h']:
                return c[1], c[2]
        mm = self._master(rows)
        if not mm:
            return {}, {}
        labels = {r[0]: r[1] for r in mm.table('MasterTextLabel')}
        by_id = {}
        for k in labels:
            for m in LABEL_NUM_RE.finditer(k):
                by_id.setdefault(m.group(0), []).append(k)
        with self._meta_cache_lock:
            self._labels_cache = (mrow['h'], labels, by_id)
        return labels, by_id

    def _asset_index(self, rows=None):
        """一次性扫描 rows，建立按皮肤 ID / 主页插画 ID 索引的资源列表（按 id(rows) 缓存）。"""
        rows = rows or self._rows()
        with self._meta_cache_lock:
            c = getattr(self, '_asset_idx_cache', None)
            if c and c[0] is rows:
                return c[1], c[2]
        skin_by_id, home_by_id = {}, {}
        for n in rows:
            is_skin = bool(ASSET_ANY.search(n))
            is_home = bool(HOME_ASSET.search(n)) and not n.startswith('sound/')
            if not is_skin and not is_home:
                continue
            for m in TOKEN_NUM_RE.finditer(n):
                sid = m.group(1)
                if is_skin:
                    skin_by_id.setdefault(sid, []).append(n)
                if is_home:
                    home_by_id.setdefault(sid, []).append(n)
        with self._meta_cache_lock:
            self._asset_idx_cache = (rows, skin_by_id, home_by_id)
        return skin_by_id, home_by_id

    def _home_bank_files(self, rows, hid):
        """主页插画 hid 的语音包 sound/…/d/<语言>/dx_home_<hid>.pck（_asset_index 的主页索引不收 sound/，这里单独找）。"""
        hid = str(hid)
        return sorted(n for n in rows if (m := HOME_BANK.match(n)) and m.group(1) == hid)

    def _lsm(self, rows=None):
        """原始主数据里的 LeaderSkinMaster：{皮肤 ID: 行}（按主数据文件缓存）。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return {}
        with self._meta_cache_lock:
            c = getattr(self, '_lsm_cache', None)
            if c and c[0] == mrow['h']:
                return c[1]
        mm = self._master(rows)
        lsm = {str(r[0]): r for r in mm.table('LeaderSkinMaster')} if mm else {}
        with self._meta_cache_lock:
            self._lsm_cache = (mrow['h'], lsm)
        return lsm

    def _him_ids(self, rows=None):
        """原始主数据里 HomeIllustrationMaster 的插画 ID 集合（按主数据文件缓存）。"""
        rows = rows or self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return set()
        with self._meta_cache_lock:
            c = getattr(self, '_him_cache', None)
            if c and c[0] == mrow['h']:
                return c[1]
        mm = self._master(rows)
        him = {str(r[0]) for r in mm.table('HomeIllustrationMaster')} if mm else set()
        with self._meta_cache_lock:
            self._him_cache = (mrow['h'], him)
        return him

    def _home_source(self, rows, b, lsm=None, him_ids=None):
        """解析主战者皮肤 b 对应的主页插画 ID（卡池主战者靠 LeaderSkinMaster[10]，初代回归靠 CLASSIC_RETURN_HOME）。
        来源本身没有对应主页插画时返回 None。"""
        b = str(b)
        if HOME_PREFAB + b in rows:
            return b
        lsm = lsm if lsm is not None else self._lsm(rows)
        him_ids = him_ids if him_ids is not None else self._him_ids(rows)
        rb = lsm.get(b)
        if rb and len(rb) > 10 and rb[10]:
            c10 = str(rb[10])
            if c10 in him_ids and HOME_PREFAB + c10 in rows:
                return c10
        cr = CLASSIC_RETURN_HOME.get(b)
        if cr and cr in him_ids and HOME_PREFAB + cr in rows:
            return cr
        return None

    def logic_stale(self):
        """已应用的替换是旧版替换逻辑做的、而且新逻辑做出来会不一样（需要重新替换一次）：
        来源模型带进化时间轴/特效的组合一定要重做；其它组合只有主数据的改法变了，只比主数据。
        结果按状态缓存（界面会频繁查询）。"""
        applied = self.state.get('applied') or []
        has_cards = (self.state.get('card_art') or self.state.get('card_style')
                     or self.state.get('card_faces') or self.state.get('frame_gold')
                     or self.state.get('custom_cards') or self.state.get('foil_scenes'))
        if not (applied or has_cards) or self.state.get('logic') == APPLY_LOGIC:
            return False
        rows = self._rows()
        mrow = rows.get(MASTER_NAME)
        if not mrow:
            return False
        key = (json.dumps(applied), self.state.get('time'), mrow['h'])
        c = getattr(self, '_stale_cache', None)
        if c and c[0] == key:
            return c[1]
        stale = True
        try:
            swaps = swap_list(applied)
            deps = self._deps()
            lsm = self._lsm(rows)
            him_ids = self._him_ids(rows)
            if (self.state.get('logic') or 0) < IMAGE_LOGIC:
                pass                       # 图片（卡面、立绘等）的写法变了，所有方案都要重做
            elif (self.state.get('logic') or 0) < MERGE_LOGIC and any(
                    wants(parts, 'model') and model_bound(rows, deps, b)[0]
                    and rep(f'Prefabs/LeaderSkin/class_{b}', b, a) in rows for a, b, parts in swaps):
                pass                       # 模型带进化时间轴/特效的组合：旧版做法游戏加载不到，要重做
            elif (self.state.get('logic') or 0) < 12 and any(
                    parts not in (('home',), SLEEVE_PARTS) and wants(parts, 'home')
                    and HOME_PREFAB + a in rows
                    and (hb := self._home_source(rows, b, lsm, him_ids)) and hb != b
                    for a, b, parts in swaps):
                pass                       # 默认主战者换皮旧版漏换关联主页插画，要重做一次
            elif (mdata := self._read_orig(mrow)):
                out, n, m = self._rewrite_master(mdata, swaps)
                rec = self.state.get('files', {}).get(mrow['h'])
                if not n and not m:
                    stale = rec is not None
                else:
                    fitted = fit_size('master', out, mrow['l'])
                    stale = fitted is None or not rec or rec.get('new') != sha1(xor_file(fitted, mrow['e']))
        except Exception:
            stale = True
        self._stale_cache = (key, stale)
        return stale

    # ------------------------------------------------------------ catalogue
    def catalogue(self):
        """全部主战者皮肤的信息（取原始资源，不受当前替换影响）。
        一键替换期间（apply_auto）算一次就记住：增量替换算签名、替换、自校验都要用，每次都要逐个检查两千多个文件。"""
        memo = getattr(self, '_cat_memo', None)
        if memo is not None and 'v' in memo:
            return memo['v']
        out = self._catalogue()
        if memo is not None:
            memo['v'] = out
        return out

    def _catalogue(self):
        rows = self._rows()
        mm = self._master(rows)
        if mm is None:
            self._read_master(rows)
        labels, lab_by_id = self._labels(rows)
        lsm = mm.table('LeaderSkinMaster')
        by_id, _ = self._asset_index(rows)
        out = []
        for r in lsm:
            sid = str(r[0])
            names = by_id.get(sid, ())
            cats, missing = {}, 0
            for n in names:
                c = categorize(n)
                cats[c] = cats.get(c, 0) + 1
                if not self._file_ok(rows[n]):
                    missing += 1
            pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(sid)))
            n_labels = sum(1 for k in lab_by_id.get(sid, ()) if pat.match(k))
            model = rows.get(f'Prefabs/LeaderSkin/class_{sid}')
            cv = (labels.get(f'LSPT_C{sid}') or '').replace('声优：', '').strip()
            cls = int(r[3]) if isinstance(r[3], int) else 0
            out.append({
                'id': sid, 'name': labels.get(f'LSPT_N{sid}') or r[2], 'nameJp': r[2], 'order': r[1],
                'cls': cls, 'clsName': CLASS_NAMES.get(cls) or labels.get(f'ClassName_{cls:04d}') or '特殊',
                'cv': '' if cv in ('——', '-', '—') else cv, 'cvEn': labels.get(f'LSPT_C{sid}_ENG') or '',
                'downloaded': bool(model) and self._file_ok(model),
                'assets': cats, 'assetTotal': len(names), 'missing': missing, 'labels': n_labels,
                'hasVoice': cats.get('voice', 0) > 0, 'hasEvolve': cats.get('evolve', 0) > 0,
                'hasEvoPoint': cats.get('evo_point', 0) > 0,
                'skinType': r[6] if len(r) > 6 else 0, 'deluxe': len(r) > 6 and r[6] == 1,
            })
        return out

    def preview(self, a, b):
        """预览把 a 显示为 b 时会替换哪些资源。原皮肤没有对应资源的项目无法替换（不能往索引里加东西）。"""
        a, b = str(a), str(b)
        rows = self._rows()
        lsm = self._lsm(rows)
        him_ids = self._him_ids(rows)
        ra, rb = lsm.get(a), lsm.get(b)
        frames = frame_native(ra, rb, None)
        bound, mb = model_bound(rows, self._deps(), b)
        hb = self._home_source(rows, b, lsm, him_ids)
        a_has_home = HOME_PREFAB + a in rows
        mapped_home = bool(a_has_home and hb and hb != b)
        items = []
        replaced_a = set()
        skin_by_id, home_by_id = self._asset_index(rows)
        for nb in sorted(skin_by_id.get(b, ())):
            if HOME_ASSET.search(nb) and (hb != b or not a_has_home):
                continue
            na = rep(nb, b, a)
            cat = categorize(nb)
            if BASE_ID_ASSET.search(nb):
                status = 'native'                  # 进化特效：改 BaseSkinId 后直接用来源原生资源
            elif nb in bound:
                cat = 'model'                      # 模型自己的进化时间轴/特效：并进模型主文件
                status = ('skip' if rep(mb, b, a) not in rows else
                          'missing' if not self._file_ok(rows[nb]) else 'merge')
            elif na not in rows and frames and FRAME_ASSET.search(nb):
                status = 'native'                  # 战斗边框/遮罩/进化点框：同样按 BaseSkinId 加载来源的
            elif na not in rows:
                status = 'skip'                    # A 没有这个资源，无法替换
            elif not self._file_ok(rows[nb]):
                status = 'missing'                 # 来源没下载
            elif not self._file_ok(rows[na]):
                status = 'target_missing'          # 目标没下载
            else:
                status = 'replace'
                replaced_a.add(na)
            # 并进模型的项目在原皮肤里不一定有同名资源，显示来源的名字
            items.append({'name': nb if status == 'merge' else na, 'from': nb, 'cat': cat, 'status': status})
        if mapped_home:
            for nb in sorted(home_by_id.get(hb, ())) + self._home_bank_files(rows, hb):
                na = rep(nb, hb, a)
                if na not in rows:
                    continue
                status = ('missing' if not self._file_ok(rows[nb]) else
                          'target_missing' if not self._file_ok(rows[na]) else 'replace')
                if status == 'replace':
                    replaced_a.add(na)
                items.append({'name': na, 'from': nb, 'cat': 'home', 'status': status})
        keep = sorted(n for n in skin_by_id.get(a, ()) if n not in replaced_a
                      and rep(n, a, b) not in rows)
        labels, lab_by_id = self._labels(rows)
        evolve = None
        if rb and len(rb) > 9:
            evolve = {'skinType': rb[6], 'deluxe': rb[6] == 1, 'base': str(rb[9] or rb[0]),
                      # 原皮肤没有专属边框、来源有：战斗边框和进化点插图只能一起换（游戏按同一个编号加载）
                      'frameLink': is_special(rb) and not is_special(ra),
                      # 换进化演出会连带换掉战斗边框和进化点插图
                      'evolveFrames': frame_native(ra, rb, ('evolve',)) or (is_special(ra) and not is_special(rb))}
        pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(b)))
        subs = [{'key': rep(k, b, a), 'text': labels[k]} for k in lab_by_id.get(b, ())
                if pat.match(k) and not k.startswith(HOME_LABEL)]
        h_pat = re.compile(LABEL_PATTERN.replace('{id}', re.escape(hb))) if hb else None
        homes = ([{'name': rep(k, hb, a), 'text': labels[k], 'cat': 'home', 'status': 'replace'}
                  for k in lab_by_id.get(hb, ()) if h_pat.match(k) and k.startswith(HOME_LABEL) and rep(k, hb, a) in labels]
                 if h_pat else [])
        items += homes
        cats = []
        for key, label, _ in CATEGORIES:
            its = [x for x in items if x['cat'] == key]
            if its:
                good = ('replace', 'native', 'merge')
                cats.append({'key': key, 'label': label, 'count': sum(1 for x in its if x['status'] in good),
                             'missing': sum(1 for x in its if x['status'] not in good), 'items': its})
        if subs:
            cats.append({'key': 'subtitle', 'label': '字幕与名字', 'count': len(subs), 'missing': 0,
                         'items': [{'name': s['key'], 'text': s['text'], 'cat': 'subtitle', 'status': 'replace'} for s in subs]})
        good = ('replace', 'native', 'merge')
        ok = sum(1 for x in items if x['status'] in good)
        return {'target': a, 'source': b, 'categories': cats, 'total': ok + len(subs), 'evolve': evolve,
                'homeUnavail': bool(a_has_home and not hb),
                'missing': sum(1 for x in items if x['status'] not in good),
                'keep': [{'name': n, 'cat': categorize(n)} for n in keep]}

    @staticmethod
    def _img_fmt():
        """预览图存什么格式：优先 WebP；手机版（Chaquopy）的 Pillow 没编进 WebP（存图报 KeyError('WEBP')，
        2026-11-30 朋友手机上图片全不显示就是它），改存 PNG。"""
        try:
            from PIL import features
            if features.check('webp'):
                return 'webp', 'WEBP', {'quality': 88, 'method': 2}
        except Exception:
            errlog.note()
        return 'png', 'PNG', {'compress_level': 3}

    def export_image(self, kind, sid, cache_dir):
        """把皮肤的某张图导出为 WebP（带缓存），返回文件路径或 None。"""
        srcs = IMAGE_KINDS.get(kind)
        if not srcs:
            return None
        if kind == 'cardtex' and xstyle.is_xstyle(sid):        # 国际服风格：缩略图在数据包里
            data = xstyle.thumb(sid)
            if not data:
                return None
            os.makedirs(cache_dir, exist_ok=True)
            out = os.path.join(cache_dir, f'xstyle_{sid}_v{xstyle.version()}.png')
            if not os.path.exists(out):
                tmp = out + f'.{threading.get_ident()}.tmp'
                with open(tmp, 'wb') as fp:
                    fp.write(data)
                os.replace(tmp, out)
            return out
        if kind == 'sleeve' and sleeve1.is_classic(sid):
            if not self.sleeve1:
                return None
            os.makedirs(cache_dir, exist_ok=True)
            ext, fmt, opts = self._img_fmt()
            out = os.path.join(cache_dir, f'sleeve_{sid}_{self.sleeve1.ident[:12]}.{ext}')
            if not os.path.exists(out):
                try:
                    img = self.sleeve1.image(sid)
                    img.thumbnail(srcs[0][1])
                    tmp = out + f'.{threading.get_ident()}.tmp'
                    img.save(tmp, fmt, **opts)
                    os.replace(tmp, out)
                except Exception as ex:
                    self.last_image_error = f'sleeve/{sid}：{ex!r}'
                    return None
            return out
        rows = self._rows()
        for tpl, size in srcs:
            row = rows.get(tpl.format(id=sid, id2=sid.zfill(2)))
            if not row or not self._file_ok(row):
                continue
            os.makedirs(cache_dir, exist_ok=True)
            ext, fmt, opts = self._img_fmt()
            # 文件名带上游戏文件的修改时间和大小：别的 Mod 改了它、或「一键还原原版」写回后会重新导出
            sk = gamefs.FS.stat_key(self._path(row['h']))
            ver = f'{sk[0] % 1000000007:x}{sk[1]:x}' if sk else 'x'
            # 2026-12-11 有替换记录的按备份（原版）出图、没有的按游戏里现在那份：导入别处的替换记录后游戏文件没变，
            # 光看修改时间和大小会一直用导入前那张（替换后的图），所以有没有记录也算进文件名
            if row['h'] in self.state.get('files', {}):
                ver += 'r'
            out = os.path.join(cache_dir, f'{kind}_{sid}_{row["h"][:10]}_{ver}.{ext}')
            if os.path.exists(out):
                return out
            try:
                raw = self._read_orig(row)
                memuse.done(2 * len(raw or b''))          # 翻页时一张接一张，上一张用完的及时还回去
                env = UnityPy.load(raw)
                texs = [o for o in env.objects if o.type.name == 'Texture2D']
                if kind == 'sleeve':
                    texs.sort(key=lambda o: o.read().m_Name != f'sleeve_{sid}')
                for obj in texs:
                    if obj.type.name == 'Texture2D':
                        img = obj.read().image.convert('RGBA')
                        if size:
                            img.thumbnail(size)
                        tmp = out + f'.{threading.get_ident()}.tmp'
                        img.save(tmp, fmt, **opts)
                        os.replace(tmp, out)
                        return out
            except Exception as ex:
                # 记下原因（界面后端会写进日志一次；手机上图片全不显示时靠它排查）
                import traceback
                self.last_image_error = f'{kind}/{sid}（{tpl.format(id=sid)}）：{ex!r}\n{traceback.format_exc()}'
                continue
        return None

    # ------------------------------------------------------------ meta 健康检查 / 一键恢复
    @staticmethod
    def meta_stats(path):
        from pathlib import Path
        con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
        try:
            total, done = con.execute('select count(*), coalesce(sum(s=1),0) from a').fetchone()
            need = con.execute('select coalesce(sum(l),0) from a where s=0').fetchone()[0]
            root = (con.execute("select h from c where n='//root'").fetchone() or [''])[0]
            return {'total': total, 'done': done, 'needGb': round(need / 2 ** 30, 1), 'root': root,
                    'healthy': bool(total) and done >= total * 0.5}
        finally:
            con.close()

    def _meta_backups(self):
        """可用的健康 meta 备份（新的在前）：本工具的备份、旧版工具留在游戏目录的备份。国际服索引是加密的，不走明文恢复。"""
        if self.is_intl():
            return []
        out = []
        for p in (os.path.join(self.backup_dir, 'meta.good'), os.path.join(self.persist, 'meta.skinswap.bak')):
            if os.path.isfile(p):
                try:
                    st = self.meta_stats(p)
                    if st['healthy']:
                        out.append((os.path.getmtime(p), p, st))
                except Exception:
                    errlog.note()
        return [(p, st) for _, p, st in sorted(out, reverse=True)]

    def _meta_snapshot(self):
        """游戏运行时读资源索引用的副本（2026-12-14）。
        12-13 查到：游戏登录同步资源清单时要整理数据库，这时别的程序用 SQLite 打开着 meta（哪怕只读也会持有共享锁），
        游戏就同步失败、下次启动把索引清空（要求重新下载约 31.5 GB）。游戏开着时一般用缓存，但工具是在游戏运行中
        才打开的、还没有缓存时，只能读一次：这里按普通文件把字节复制出来（不走 SQLite、不加锁），再打开副本。
        复制前后文件的修改时间/大小要一致（游戏正好在写就重试），三次都不一致就报错，由调用方按「读不出索引」处理。
        审查修正：多个线程（皮肤列表、各图片请求）会同时第一次读，所以加锁；副本按 meta 的修改时间/大小起名，
        同一份 meta 只复制一次、大家共用，不去替换别的线程正开着读的文件；旧副本能删就删，删不掉（正在读）下次再删。"""
        os.makedirs(self.cache_dir, exist_ok=True)
        with _META_SNAP_LOCK:
            for _ in range(3):
                k1 = gamefs.FS.stat_key(self.meta)
                if not k1:
                    break
                dst = os.path.join(self.cache_dir, f'meta_snapshot_{k1[0]:x}_{k1[1]:x}.db')
                if os.path.exists(dst):
                    return dst
                tmp = dst + f'.{threading.get_ident()}.tmp'
                with open(self.meta, 'rb') as src, open(tmp, 'wb') as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                if gamefs.FS.stat_key(self.meta) == k1:
                    os.replace(tmp, dst)
                    for f in os.listdir(self.cache_dir):
                        if f.startswith('meta_snapshot_') and os.path.join(self.cache_dir, f) != dst:
                            try:
                                os.remove(os.path.join(self.cache_dir, f))
                            except OSError:
                                pass
                    return dst
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                time.sleep(0.5)
        raise RuntimeError('游戏正在写资源索引，暂时读不了，退出游戏后再试')

    def _meta_local(self):
        """当前 meta 的本地可读路径（电脑版就是游戏里那份；手机版是拷到本地的副本；
        国际服的 meta 是加密的，换成解密后的普通 SQLite 副本——只读，游戏里的 meta 不动）。"""
        with _META_LOCAL_LOCK:
            # 2026-12-18 手机体检包：读皮肤列表、启动检查、索引状态检查在不同线程同时把 meta 拷到同一个临时文件名，
            # 先拷完的把 game_meta.local.tmp 改名拿走，后面的报 No such file，皮肤列表加载不出来
            # 每个游戏一个文件夹：2.7.4 及更早的安装包里副本只按文件名起名，换到另一个游戏再换回来会读到另一个的
            own = os.path.join(self.cache_dir, 'meta_' + sha1(self.meta.replace('\\', '/').lower().encode('utf-8'))[:12])
            p = gamefs.FS.local_path(self.meta, own)
            old = os.path.join(self.cache_dir, 'game_meta.local')
            if os.path.isfile(old):                # 以前的副本，没人用了，几十 MB
                try:
                    os.remove(old)
                except OSError:
                    pass
        try:
            return intl.plain_meta(p, self.state_dir, self.cache_dir, src=self.meta)
        except intl.IntlError as ex:
            raise RuntimeError(f'读不了国际服的资源索引：{ex}。')

    def backup_meta_if_healthy(self):
        if getattr(self, 'hold_meta', False) or self.is_intl():
            return False                # 游戏开着不打开 meta（见 _rows）；国际服索引加密，不做明文恢复备份
        try:
            if not self.meta_stats(self._meta_local())['healthy']:
                return False
            os.makedirs(self.backup_dir, exist_ok=True)
            dst = os.path.join(self.backup_dir, 'meta.good')
            tmp = dst + f'.{threading.get_ident()}.tmp'
            gamefs.FS.copy_out(self.meta, tmp)
            os.replace(tmp, dst)
            return True
        except Exception:
            return False

    def meta_status(self):
        """{'broken': 游戏是否把索引重置了, 'needGb', 'canRestore'}"""
        if getattr(self, 'hold_meta', False):
            return {'broken': False, 'needGb': 0, 'canRestore': False, 'held': True}   # 游戏开着不打开 meta
        try:
            cur = self.meta_stats(self._meta_local())
        except Exception as ex:
            # 读不出来（游戏正在更新/占用、国际服解密失败等）不等于被重置：单独报，带上原因
            # （旧版这里报成“被重置了，要重新下载约 0 GB”，用户看不出真正的问题）
            return {'broken': False, 'unreadable': True, 'needGb': 0, 'canRestore': False, 'error': str(ex)}
        if cur['healthy']:
            return {'broken': False, 'needGb': cur['needGb'], 'canRestore': False}
        return {'broken': True, 'needGb': cur['needGb'], 'canRestore': bool(self._meta_backups()),
                'syncFailed': bool(self.last_sync_failed())}

    def game_log_path(self):
        """游戏自己的 Player.log（LocalLow/公司/产品名/）。手机版和找不到时返回 None。"""
        if os.name != 'nt':
            return None
        import glob
        product = os.path.basename(self.data_dir)
        if product.lower().endswith('_data'):
            product = product[:-5]
        low = os.path.join(os.path.expanduser('~'), 'AppData', 'LocalLow')
        found = glob.glob(os.path.join(glob.escape(low), '*', glob.escape(product), 'Player.log'))
        return max(found, key=os.path.getmtime) if found else None

    def last_sync_failed(self):
        """游戏最近一次启动时，登录后的资源清单同步是不是失败了、之后也没进过主页。
        2026-12-12 实测（国服）：同步失败（日志 Wizard2AssetDownloader::SetNtDownloadErrorInfo）后游戏软重启，
        下次启动时直接把资源索引删掉重建（要求重新下载约 31.5 GB）。这时候用备份恢复索引没用——
        下次启动还会被清掉；要先让游戏在空索引上同步成功一次（启动游戏，出现下载提示时直接关掉），再恢复。
        读不到日志时返回 None（不拦）。"""
        p = self.game_log_path()
        if not p:
            return None
        try:
            text = memuse.read_tail(p)
        except OSError:
            return None
        err = text.rfind(b'SetNtDownloadErrorInfo')
        if err < 0:
            return False
        return text.find(b'ChangeScene:Home', err) < 0

    def restore_meta(self):
        """用健康的备份恢复 meta；备份里标为已下载但文件已不在的条目改回未下载（让游戏补下）。"""
        if self.is_intl():
            raise RuntimeError('国际服的资源索引是加密的，暂不支持一键恢复；请用游戏启动器（Steam / Epic）或游戏内修复功能')
        backs = self._meta_backups()
        if not backs:
            raise RuntimeError('没有找到可用的索引备份')
        src, st = backs[0]
        os.makedirs(self.backup_dir, exist_ok=True)
        gamefs.FS.copy_out(self.meta, os.path.join(self.backup_dir, f'meta.before-restore-{time.strftime("%Y%m%d-%H%M%S")}'))
        # 先在本地副本上改好，再整个替换游戏里的 meta
        work = os.path.join(self.backup_dir, 'meta.restore.tmp')
        shutil.copyfile(src, work)
        con = sqlite3.connect(work, timeout=30)
        try:
            bad = []
            roots = []
            for i, n, h, l in con.execute('select i,n,h,l from a where s=1 and h<>""').fetchall():
                if n.startswith('//'):
                    continue                   # 根清单（//rootChs）记的大小是 0，实际文件有几 MB，不能按大小判断
                if gamefs.FS.getsize(self._path(h)) == l or (h in self.state.get('files', {})):
                    continue
                bad.append(i)
            # 根清单在就标成已下载（和游戏同步成功后一样）。旧版按大小判断把它改成了未下载（2026-12-12 修）
            for i, h in con.execute("select i,h from a where n like '//%' and s=0 and h<>''").fetchall():
                if gamefs.FS.getsize(self._path(h)) > 0:
                    roots.append(i)
            if bad:
                con.executemany('update a set s=0 where i=?', [(i,) for i in bad])
            if roots:
                con.executemany('update a set s=1 where i=?', [(i,) for i in roots])
            if bad or roots:
                con.commit()
        finally:
            con.close()
        gamefs.FS.copy_in(work, self.meta)
        os.remove(work)
        self._rows_cache = None
        now = self.meta_stats(self._meta_local())
        return {'from': src, 'done': now['done'], 'total': now['total'], 'needGb': now['needGb'], 'fixed': len(bad)}

    # ------------------------------------------------------------ intl
    def is_intl(self):
        """国际服的 meta 是加密的（国服是明文 SQLite）。
        手机版游戏目录只能经 Shizuku 读，直接打开 meta 会失败（以前就被当成国服）：按包名判断，
        国服官服 com.netease.yzs、B 站服 com.netease.yzs.bili 都带 yzs，国际服 jp.co.cygames.ShadowverseWorldsBeyond 不带。"""
        meta = getattr(self, 'meta', None)
        if not meta:
            return False
        from . import phonedirs
        pkg = phonedirs.pkg_of(meta)
        if pkg:
            return 'yzs' not in pkg.lower()
        try:
            return intl.is_encrypted(meta)
        except OSError:
            return False

    def _phone_dir(self):
        """手机版的游戏目录（files，热更新代码在它下面的 Hotfix/Android/Release）；电脑上返回 None。"""
        from . import fps
        return self.persist if not self.is_intl() and fps.is_phone_dir(self.persist) else None

    def _register_online_code(self):
        """手机版：把「游戏在线下载的热更新代码在哪、怎么核对」交给 fps，认手机上的代码是不是旧的用（见 fps.ONLINE_CODE）。"""
        from . import fps
        if fps.is_phone_dir(self.persist):
            fps.ONLINE_CODE[os.path.normpath(self.persist)] = weakref.WeakMethod(self._online_code)

    def _online_code(self):
        """{文件名: (dat 里的路径, 核对内容的函数)}：资源索引里 Hotfix/Android/Release 下的文件，没有返回 {}。"""
        pre = 'Hotfix/Android/Release/'
        return {n[len(pre):]: (self._path(r['h']), functools.partial(self._verify, r))
                for n, r in self._rows().items() if n.startswith(pre)}

    def _phone_seed(self, report):
        """手机版要打代码补丁前：游戏没下载过热更新时，先从游戏安装包复制一份热更新代码（见 fps.android_seed）。"""
        d = self._phone_dir()
        if not d:
            return
        from . import fps
        try:
            fps.android_seed(d, self.log)
        except Exception as ex:
            report.append(f'游戏代码：没法准备手机上的热更新代码（{ex}），卡面异画等效果可能不生效')

    def _phone_fix_stale(self, report):
        """手机版：files/Hotfix/Android/Release 是游戏更新安装包之前留下的旧代码时，换成安装包自带的（fps.android_seed）。
        没有这个目录、或代码不旧时什么都不做（不会为了纯换皮去新建热更新目录）。"""
        d = self._phone_dir()
        if not d:
            return False
        from . import fps
        try:
            if fps.android_stale(d):
                return fps.android_seed(d, self.log)
        except Exception as ex:
            report.append(f'游戏代码：检查手机上的旧版游戏代码时出错（{ex}），如果进游戏闪退，请点右上角「⋮」→「诊断」把报告发给作者')
        return False

    def _phone_sync(self):
        """手机版打完 / 还原代码补丁后：代码和安装包不一样就让版本号比安装包新（游戏才加载这份），一样了就改回去。"""
        d = self._phone_dir()
        if not d:
            return
        from . import fps
        try:
            fps.android_sync_version(d, self.log)
        except Exception as ex:
            self.log(f'同步手机热更新代码版本号失败：{ex}', 'warn')

    def _code_patch(self):
        """要改的游戏代码：国服是 Hotfix 程序集（View.bytes），国际服是 GameAssembly.dll 的原生代码。"""
        return hotfix_intl if self.is_intl() else hotfix

    def _can_card_art(self):
        """卡面异画（含卡面互换选异画）和主页插画借用语音需要改游戏代码：国服全平台支持；国际服需有可写 GameAssembly.dll（手机版不支持）。"""
        return not self.is_intl() or bool(hotfix_intl.copies(getattr(self, 'data_dir', '')))

    def _can_foil(self):
        """普卡显示为闪卡是否可用：国服全平台；国际服要有可写的 GameAssembly.dll（电脑版，hotfix_intl ⑦），手机国际服没有。"""
        return not self.is_intl() or bool(hotfix_intl.copies(getattr(self, 'data_dir', '')))

    def _can_gold(self):
        """暗金卡框是否可用：国服全平台支持；国际服需有可写 GameAssembly.dll（电脑版支持，手机版不支持）。"""
        return not self.is_intl() or bool(hotfix_intl.copies(getattr(self, 'data_dir', '')))
