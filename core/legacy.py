"""Старые .fgd (ZIP) и .pgc: потоковый перевод в новый формат без загрузки в память.

Исходный файл не меняется. Переведённая копия лежит в служебной папке, пока ей пользуются.
"""

import hashlib
import json
import logging
import os
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from core.calib_file import cal_path_for, load_calibration
from core.fgdfile import BAD_DATA, CHUNK, EXT, Channel, FgdError, Mark, PartWriter, delete_file, is_v2, reason
from core.i18n import tr
from core.places import local_dir
from core.recording import Recording, open_recording

log = logging.getLogger(__name__)

CACHE_LIMIT = 20 << 30
CACHE_DAYS = 30


@dataclass
class OldBlock:
    """Одна запись внутри старого файла."""
    index: int
    start: float
    rows: int
    channels: list[Channel]
    marks: list[Mark] = field(default_factory=list)
    source: str = ''
    note: str = ''


def is_old(path) -> bool:
    return zipfile.is_zipfile(path)


def read_blocks(path) -> list[OldBlock]:
    """Состав старого файла без чтения данных."""
    if Path(path).suffix.lower() == '.pgc':
        return [_pgc_block(_load_pgc(path))]
    saved = load_calibration(cal_path_for(path))
    try:
        with zipfile.ZipFile(path) as zf:
            meta = json.loads(zf.read('_meta.json'))
            if meta.get('version', 0) > 1:
                raise FgdError(tr('файл новее программы, нужна версия поновее'))
            out = []
            for i in range(meta['n_blocks']):
                m = json.loads(zf.read(f'b{i}_meta.json'))
                with zf.open(f'b{i}_values.npy') as f:
                    shape, _ = _npy_header(f)
                channels = [Channel(c['name'], c['name'], c.get('unit', ''), c.get('scale', 1.0), c.get('offset', 0.0))
                            for c in m['channels']]
                for c, cal in zip(channels, saved):
                    c.name, c.unit, c.a, c.b = cal['name'], cal['unit'], cal['coeff'], cal['offset']
                if shape[0] and len(channels) == shape[1]:
                    out.append(OldBlock(i, m['start_time'], shape[0], channels,
                                        [Mark(a['t'], a['text']) for a in m.get('annotations', [])],
                                        m.get('source_name', ''), m.get('description', '')))
            return out
    except OSError as e:
        raise FgdError(reason(e)) from e
    except (zipfile.BadZipFile, KeyError, *BAD_DATA) as e:
        with open(path, 'rb') as f:
            ours = f.read(2) == b'PK'
        raise FgdError(tr('файл повреждён') if ours else tr('не запись FlowerGraph')) from e


class Converter(threading.Thread):
    """Переводит одну запись старого файла. Её можно смотреть, не дожидаясь конца."""

    def __init__(self, path, block: OldBlock, target: Path):
        super().__init__(name='fgd-convert', daemon=True)
        self.path = Path(path)
        self.block = block
        self.progress = 0.0
        self.error = ''
        self.done = threading.Event()
        self._cancel = False
        meta = {'recording_id': target.stem, 'part': 1, 'start': block.start, 'average': 0.0,
                'source': {'name': block.source}, 'note': block.note, 'imported': str(self.path)}
        self._writer = PartWriter(target, block.channels, meta, durable=False)
        self.recording = Recording([self._writer.part], _title(self.path, block))
        self.recording.source_path = self.path
        self.start()

    def cancel(self):
        self._cancel = True
        self.done.wait()

    def run(self):
        w = self._writer
        try:
            for mark in self.block.marks:
                w.add_mark(mark)
            last = -np.inf
            rows = 0
            for t, v in _read(self.path, self.block):
                if self._cancel:
                    w.discard()
                    return
                rows += t.size
                # Строка «все каналы пусты» в старом файле отмечала потерянные пакеты.
                keep = ~np.isnan(v).all(axis=1)
                if not keep.all():
                    t, v = t[keep], v[keep]
                if t.size:
                    if t[0] <= last or (t.size > 1 and (np.diff(t) <= 0).any()):
                        t = np.maximum.accumulate(np.maximum(t, last + 1e-9)) + np.arange(t.size) * 1e-9
                    last = float(t[-1])
                    w.append(t, v.T[None])
                    w.commit()
                self.progress = rows / self.block.rows
            w.finish()
        except Exception as e:
            log.exception('перевод %s', self.path)
            self.error = tr('файл повреждён') if isinstance(e, (zipfile.BadZipFile, EOFError, *BAD_DATA)) else reason(e)
            w.abandon()
        finally:
            self.progress = 1.0
            self.recording.live = False
            self.done.set()


def open_block(path, block: OldBlock):
    """Recording, если копия уже есть, иначе работающий Converter."""
    target = _cache_path(path, block.index)
    if target.exists():
        try:
            if is_v2(target):
                rec = open_recording(target)
                if rec.parts[0].closed:
                    os.utime(target)
                    rec.title = _title(Path(path), block)
                    rec.source_path = Path(path)
                    return rec
                rec.close()
        except (FgdError, OSError):
            pass
        delete_file(target)
    return Converter(path, block, target)


def clean_cache():
    """Убрать давно не нужные копии."""
    now = time.time()
    files = []
    for p in local_dir('cache').glob(f'*{EXT}'):
        try:
            st = p.stat()
        except OSError:
            continue
        files.append((st.st_mtime, st.st_size, p))
    total = sum(f[1] for f in files)
    for mtime, size, p in sorted(files):
        if total > CACHE_LIMIT or now - mtime > CACHE_DAYS * 86400:
            try:
                delete_file(p)
                total -= size
            except OSError:
                pass


def _title(path: Path, block: OldBlock) -> str:
    return path.stem


def _cache_path(path, index: int) -> Path:
    st = os.stat(path)
    cal = cal_path_for(path)
    key = f'{Path(path).resolve()}|{st.st_size}|{st.st_mtime_ns}|{cal.stat().st_mtime_ns if cal.exists() else 0}'
    return local_dir('cache') / f'{hashlib.sha1(key.encode()).hexdigest()[:16]}_b{index}{EXT}'


def _npy_header(f):
    version = np.lib.format.read_magic(f)
    read = np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0
    shape, fortran, dtype = read(f)
    if fortran or dtype.hasobject:
        raise FgdError(tr('файл повреждён'))
    return shape, dtype


def _read(path, block: OldBlock):
    """Куски (время, значения) старой записи."""
    if Path(path).suffix.lower() == '.pgc':
        b = _load_pgc(path)
        yield b.times, b.values
        return
    with zipfile.ZipFile(path) as zf, zf.open(f'b{block.index}_times.npy') as ft, \
            zf.open(f'b{block.index}_values.npy') as fv:
        (rows,), tt = _npy_header(ft)
        (_, cols), vt = _npy_header(fv)
        step = max(1, (8 << 20) // (cols * vt.itemsize) // CHUNK) * CHUNK
        for i in range(0, rows, step):
            n = min(step, rows - i)
            t = np.frombuffer(ft.read(n * tt.itemsize), tt).astype(np.float64)
            v = np.frombuffer(fv.read(n * cols * vt.itemsize), vt).reshape(-1, cols).astype(np.float32, copy=False)
            m = min(t.size, len(v))
            yield t[:m], v[:m]


def _load_pgc(path):
    from plugins import pg_import
    try:
        return pg_import.load(path)
    except OSError as e:
        raise FgdError(reason(e)) from e
    except BAD_DATA as e:
        raise FgdError(tr('файл повреждён')) from e


def _pgc_block(b) -> OldBlock:
    channels = [Channel(c.name, c.name, c.unit, c.scale, c.offset) for c in b.channels]
    return OldBlock(0, b.start_time, b.n_samples, channels, [], b.source_name, b.description)
