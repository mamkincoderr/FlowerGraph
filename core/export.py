"""Выгрузка записи или её участка: .fgd, CSV/TXT, MATLAB, старый .fgd, .pgc. Всё потоком, кусками."""

import io
import json
import os
import struct
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core.fgdfile import FgdError, Mark, PartWriter, delete_file
from core.i18n import tr
from core.pyramid import MAX, MEAN, MIN
from core.recorder import Averager
from core.recording import Recording

STEP = 1 << 17                         # отсчётов за один заход
EXCEL_ROWS = 1_048_575                 # строк на листе Excel без заголовка
MAT_LIMIT = (1 << 31) - (1 << 16)      # переменную больше 2 ГБ MATLAB из такого файла не прочитает


class Cancelled(Exception):
    pass


@dataclass
class CsvOptions:
    separator: str = ';'
    decimal: str = ','
    time: str = 's'                    # s, ms, clock
    header: bool = True
    average: float = 0.0               # среднее за интервал, с; 0 — все отсчёты
    extremes: bool = False             # рядом со средним — минимум и максимум
    split: int = 0                     # строк в одном файле; 0 — не делить


def count_rows(rec: Recording, t0: float, t1: float) -> int:
    return _size(_ranges(rec, t0, t1))


def _ranges(rec: Recording, t0, t1) -> list:
    """Участок как снимок: число строк в нём не меняется, даже если запись идёт и старые части удаляются."""
    out = [(view, view.row_at(t0), view.row_at(t1, right=True)) for view in rec.views()]
    return [r for r in out if r[2] > r[1]]


def _size(ranges) -> int:
    return sum(b - a for _, a, b in ranges)


def _chunks(ranges, cols, progress):
    """Куски (время, показатели) участка; progress(доля) может прервать работу."""
    total = max(1, _size(ranges))
    done = 0
    for view, a, b in ranges:
        view.part.try_again()
        for i in range(a, b, STEP):
            j = min(b, i + STEP)
            piece = view.read_rows(i, j, cols)
            if view.part.absent:                 # пустоту вместо данных не сохранять
                raise FgdError(f'{view.part.path.name}: ' + tr('нет доступа'))
            yield piece
            done += j - i
            if progress and progress(done / total) is False:
                raise Cancelled


def _temp(path: Path) -> Path:
    """Рядом с целью: прежний файл цел, пока новый не готов."""
    return path.with_name(f'~{uuid.uuid4().hex[:8]}_{path.name}')


def save_fgd(rec: Recording, path, t0=None, t1=None, cols=None, progress=None) -> Path:
    """Запись или участок одним новым файлом, со всеми отсчётами."""
    path = Path(path)
    a, b = rec.span()
    t0, t1 = a if t0 is None else t0, b if t1 is None else t1
    cols = list(range(len(rec.channels)) if cols is None else cols)
    temp = _temp(path)
    keep = {k: v for k, v in rec.meta.items() if k in ('source', 'note', 'average')}
    meta = {**keep, 'recording_id': uuid.uuid4().hex, 'part': 1, 'start': rec.start, 'created': time.time()}
    w = PartWriter(temp, [rec.channels[c].copy() for c in cols], meta, planes=rec.parts[0].planes, durable=False)
    try:
        for t, v in _chunks(_ranges(rec, t0, t1), cols, progress):
            w.append(t, v)
            w.commit()
        for m in rec.marks:
            if t0 <= m.t <= t1:
                w.add_mark(Mark(m.t, m.text, m.kind))
        for g in rec.gaps:
            if t0 <= g.t0 and g.t1 <= t1:
                w.add_gap(g.t0, g.t1)
        w.finish()
        os.replace(temp, path)
    except BaseException:
        w.abandon()
        delete_file(temp)
        raise
    return path


def part_name(path: Path, i: int) -> Path:
    """Имя файла таблицы, разделённой на несколько: первый — как просили."""
    return path if i == 0 else path.with_name(f'{path.stem}_{i + 1}{path.suffix}')


def save_csv(rec: Recording, path, cols, t0, t1, opt: CsvOptions, progress=None) -> list[Path]:
    """Таблица в физических величинах. Возвращает созданные файлы."""
    path = Path(path)
    cols = list(cols)
    ch = [rec.channels[c] for c in cols]
    a = np.array([c.a for c in ch])[:, None]
    b = np.array([c.b for c in ch])[:, None]
    averaged = opt.average > 0 or rec.parts[0].planes == 4
    extremes = opt.extremes and averaged
    names = [f'{c.name}, {c.unit}' if c.unit else c.name for c in ch]
    if extremes:
        names = [f'{n} {k}' for n in names for k in (tr('среднее'), tr('мин', 'столбец'), tr('макс'))]
    head = {'s': tr('Время, с'), 'ms': tr('Время, мс'), 'clock': tr('Дата и время')}[opt.time]
    header = opt.separator.join([head, *names]) + '\n'
    line = ('%s' if opt.time == 'clock' else '%.6f' if opt.time == 's' else '%.3f') \
        + (opt.separator + '%.7g') * len(names) + '\n'
    width = 1 + len(names)

    def physical(v):
        mean, lo, hi = (v[0],) * 3 if v.shape[0] == 1 else (v[MEAN], v[MIN], v[MAX])
        y = a * mean + b
        if not extremes:
            return y
        p, q = a * lo + b, a * hi + b
        return np.stack((y, np.minimum(p, q), np.maximum(p, q)), axis=1).reshape(-1, y.shape[1])

    def text(t, y) -> list[str]:
        if opt.time == 'clock':
            stamp = ((t + rec.start + _local_shift(rec.start)) * 1e6).round().astype('int64').astype('datetime64[us]')
            table = np.empty((t.size, width), object)
            table[:, 0] = np.char.replace(np.datetime_as_string(stamp, 'ms'), 'T', ' ')
            table[:, 1:] = y.T
        else:
            table = np.column_stack((t if opt.time == 's' else t * 1e3, y.T))
        out = (line * t.size) % tuple(table.ravel().tolist())
        if opt.decimal == ',':
            out = out.replace('.', ',')
        return out.replace('nan', '')

    averager = Averager(opt.average) if opt.average > 0 else None

    def pieces():
        for t, v in _chunks(_ranges(rec, t0, t1), cols, progress):
            if averager:
                t, v = averager.add(t, v[MEAN if v.shape[0] == 4 else 0])
            if t.size:
                yield t, v
        if averager:
            t, v = averager.flush()
            if t.size:
                yield t, v

    files, out, rows = [], None, 0           # files — пары «временный, настоящий»
    try:
        for t, v in pieces():
            y = physical(v)
            i = 0
            while i < t.size:
                if out is None or (opt.split and rows == opt.split):
                    if out:
                        out.close()
                    name = part_name(path, len(files))
                    if name.exists():
                        open(name, 'r+b').close()        # занят другой программой — сказать сразу, а не в конце
                    temp = _temp(name)
                    out = open(temp, 'w', encoding='utf-8-sig', newline='')
                    files.append((temp, name))
                    rows = 0
                    if opt.header:
                        out.write(header)
                n = min(t.size - i, opt.split - rows if opt.split else t.size, 1 << 14)
                out.write(text(t[i:i + n], y[:, i:i + n]))
                rows += n
                i += n
        if out:
            out.close()
        for temp, name in files:
            os.replace(temp, name)
    except BaseException:
        if out:
            out.close()
        for temp, _ in files:
            temp.unlink(missing_ok=True)
        raise
    return [name for _, name in files]


def _local_shift(unix: float) -> float:
    return time.localtime(unix).tm_gmtoff or 0


def save_old_fgd(rec: Recording, path, t0, t1, cols=None, progress=None) -> Path:
    """Файл первой версии — для FlowerGraph 0.7 и старше."""
    path = Path(path)
    cols = list(range(len(rec.channels)) if cols is None else cols)
    ranges = _ranges(rec, t0, t1)
    rows = _size(ranges)
    ch = [rec.channels[c] for c in cols]
    span = max(1e-9, t1 - t0)
    meta = {'index': 0, 'start_time': rec.start, 'description': str(rec.meta.get('note', '')), 'source_name': rec.title,
            'sample_rate': max(1, round(rows / span)),
            'channels': [{'name': c.name, 'unit': c.unit, 'scale': c.a, 'offset': c.b} for c in ch],
            'annotations': [{'t': m.t, 'text': m.text} for m in rec.marks if t0 <= m.t <= t1]}
    temp = _temp(path)
    try:
        with zipfile.ZipFile(temp, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            zf.writestr('_meta.json', json.dumps({'version': 1, 'created': rec.start, 'n_blocks': 1}))
            zf.writestr('b0_meta.json', json.dumps(meta, ensure_ascii=False))
            half = (lambda x: progress(x / 2)) if progress else None
            rest = (lambda x: progress(0.5 + x / 2)) if progress else None
            with zf.open('b0_times.npy', 'w', force_zip64=True) as f:
                f.write(_npy_head((rows,), '<f8'))
                for t, _ in _chunks(ranges, (), half):
                    f.write(t.astype('<f8').tobytes())
            with zf.open('b0_values.npy', 'w', force_zip64=True) as f:
                f.write(_npy_head((rows, len(cols)), '<f4'))
                for _, v in _chunks(ranges, cols, rest):
                    f.write(np.ascontiguousarray(v[MEAN if v.shape[0] == 4 else 0].T, '<f4').tobytes())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return path


def _npy_head(shape, descr: str) -> bytes:
    buf = io.BytesIO()
    np.lib.format.write_array_header_1_0(buf, {'descr': descr, 'fortran_order': False, 'shape': shape})
    return buf.getvalue()


def save_mat(rec: Recording, path, t0, t1, cols=None, progress=None) -> Path:
    """Файл MATLAB (его же читает SciPy): время t в секундах, матрица y — столбец на канал, names, units, start."""
    path = Path(path)
    cols = list(range(len(rec.channels)) if cols is None else cols)
    ch = [rec.channels[c] for c in cols]
    a = np.array([c.a for c in ch])[:, None]
    b = np.array([c.b for c in ch])[:, None]
    ranges = _ranges(rec, t0, t1)
    rows, n = _size(ranges), len(cols)
    if rows * max(8, 4 * n) > MAT_LIMIT:
        raise ValueError(tr('участок слишком велик'))
    start = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(rec.start)) + f'{rec.start % 1:.3f}'[1:]
    temp = _temp(path)
    try:
        with open(temp, 'wb') as f:
            f.write(b'MATLAB 5.0 MAT-file, FlowerGraph'.ljust(124) + b'\x00\x01IM')
            f.write(_mat_words('names', [c.name for c in ch]) + _mat_words('units', [c.unit for c in ch])
                    + _mat_text('start', start))
            f.write(_mat_head('t', 6, (rows, 1), 9, 8 * rows))
            t_at = f.tell()
            f.seek(t_at + 8 * rows)
            f.write(_mat_head('y', 7, (rows, n), 7, 4 * rows * n))
            y_at = f.tell()
            f.truncate(y_at + _whole(4 * rows * n))
            done = 0
            for t, v in _chunks(ranges, cols, progress):
                f.seek(t_at + 8 * done)
                f.write(t.astype('<f8').tobytes())
                y = (a * v[MEAN if v.shape[0] == 4 else 0] + b).astype('<f4')
                for i in range(n):
                    f.seek(y_at + 4 * (rows * i + done))
                    f.write(y[i].tobytes())
                done += t.size
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return path


def _whole(size: int) -> int:
    """Каждая часть файла .mat занимает целое число восьмёрок байт."""
    return -(-size // 8) * 8


def _mat_head(name: str, kind: int, shape, stored: int, size: int) -> bytes:
    """Начало переменной до самих данных: вид массива, размеры, имя, вид и длина хранимых чисел."""
    tag = name.encode('ascii')
    inner = struct.pack('<4I', 6, 8, kind, 0) + struct.pack('<2I2i', 5, 8, *shape) \
        + struct.pack('<2I', 1, len(tag)) + tag.ljust(_whole(len(tag)), b'\0') + struct.pack('<2I', stored, size)
    return struct.pack('<2I', 14, len(inner) + _whole(size)) + inner


def _mat_text(name: str, text: str) -> bytes:
    data = text.encode('utf-16-le')
    return _mat_head(name, 4, (1, len(data) // 2), 17, len(data)) + data.ljust(_whole(len(data)), b'\0')


def _mat_words(name: str, words: list) -> bytes:
    """Список строк — cell-массив."""
    tag = name.encode('ascii')
    cells = b''.join(_mat_text('', w) for w in words)
    inner = struct.pack('<4I', 6, 8, 1, 0) + struct.pack('<2I2i', 5, 8, len(words), 1) \
        + struct.pack('<2I', 1, len(tag)) + tag.ljust(_whole(len(tag)), b'\0') + cells
    return struct.pack('<2I', 14, len(inner)) + inner


def save_pgc(rec: Recording, path, t0, t1, cols=None, progress=None) -> Path:
    """PowerGraph держит файл в памяти целиком, поэтому участок собирается целиком."""
    from core.session import Block, ChannelInfo
    from plugins import pg_export
    cols = list(range(len(rec.channels)) if cols is None else cols)
    ch = [rec.channels[c] for c in cols]
    parts = list(_chunks(_ranges(rec, t0, t1), cols, progress))
    t = np.concatenate([p[0] for p in parts])
    v = np.concatenate([p[1][MEAN if p[1].shape[0] == 4 else 0] for p in parts], axis=1)
    y = (np.array([c.a for c in ch])[:, None] * v + np.array([c.b for c in ch])[:, None]).T.astype(np.float32)
    rate = max(1, round((t.size - 1) / max(1e-9, t[-1] - t[0]))) if t.size > 1 else 1
    path = Path(path)
    if path.suffix.lower() != '.pgc':
        path = path.with_name(path.name + '.pgc')
    temp = _temp(path)
    try:
        pg_export.save(Block(rec.start, rec.title, rate, [ChannelInfo(c.name, c.unit) for c in ch], t - t[0], y), temp)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return path
