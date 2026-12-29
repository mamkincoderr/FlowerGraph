"""Спасение данных из повреждённого файла записи: оборванная копия, сбойные места диска.

Страницы SQLite разбираются напрямую, поэтому потеря оглавления или соседних страниц не мешает.
"""

import json
import logging
import mmap
import struct
from pathlib import Path

import numpy as np

from core.columns import Packed
from core.fgdfile import BAD_DATA, CHUNK, Block, Channel, FgdError, Mark, PartWriter, delete_file, side_files
from core.i18n import tr

log = logging.getLogger(__name__)

_INDEX, _TABLE = 10, 13                # листовые страницы: таблица без номеров строк и обычная


def salvage(path, progress=lambda share: True) -> int:
    """Перенести уцелевшее в новый файл. Он встаёт на место повреждённого, а тот остаётся рядом как *.bad.
    Возвращает число отсчётов; 0 — прервали."""
    path = Path(path)
    fresh = path.with_name(f'~{path.name}')          # с «~» файл не виден в списке записей
    delete_file(fresh)
    with _Pages(path) as pages:
        found = _Found(pages)
        if not found.channels or not (found.chunks or found.pieces):
            raise FgdError(tr('в файле ничего не уцелело'))
        writer = PartWriter(fresh, found.channels, {**found.meta, 'closed': False}, planes=found.planes, durable=False)
        try:
            going = _refill(writer, found, progress)
            rows = writer.rows if going else 0
            writer.finish({'recovered': True}) if rows else writer.discard()
        except BaseException:
            writer.discard()
            raise
    if going and not rows:
        raise FgdError(tr('в файле ничего не уцелело'))
    if rows:
        bad, i = path.with_name(path.name + '.bad'), 1
        while bad.exists():
            i += 1
            bad = path.with_name(f'{path.name}.bad{i}')
        try:
            path.rename(bad)
        except OSError:                # открыт в другом окне: попробуем в другой раз
            delete_file(fresh)
            raise
        for old, new in zip(side_files(path), side_files(bad)):       # чужой журнал испортил бы новый файл
            if old.exists():
                old.rename(new)
        fresh.rename(path)
        log.info('%s: спасено отсчётов: %s', path, rows)
    return rows


def _refill(writer: PartWriter, found: '_Found', progress) -> bool:
    """Переложить отсчёты, разрывы и метки. False — прервали."""
    for t, kind, text in found.marks.values():
        writer.add_mark(Mark(t, text, kind))
    count, planes = len(found.channels), found.planes
    last, seen = -np.inf, 0            # время последнего отсчёта и номер следующего в старом файле

    def read(place):
        """Время и значения куска или None."""
        try:
            rows, *_, data = found.pages.row(*place)[1][1:]
            packed = Packed(data)
            block = Block(rows, packed=packed, channels=count)
            t = block.time()
            if len(packed) == 1 + planes * count and 0 < rows <= CHUNK and (np.diff(t) > 0).all():
                return t, np.stack([np.stack([block.col(q, c) for c in range(count)]) for q in range(planes)])
        except BAD_DATA:
            pass
        return None

    for k, i in enumerate(sorted(found.chunks)):
        got = next((x for x in map(read, found.chunks[i]) if x is not None and x[0][0] > last), None)
        if got is None:
            continue
        t, v = got
        first, shift = i * CHUNK, writer.rows - i * CHUNK
        if first != seen and writer.rows:
            writer.add_gap(last, float(t[0]))    # пропавшее место: линия через него не проводится
        for row, (t0, t1) in found.gaps.items():
            if first <= row < first + t.size:
                writer.add_gap(t0, t1, row + shift)
        writer.append(t, v)
        writer.commit()
        last, seen = float(t[-1]), first + t.size
        if not progress(k / len(found.chunks)):
            return False
    for t, v in sorted((x for x in map(read, found.pieces) if x is not None), key=lambda x: x[0][0]):
        if t[0] > last:
            writer.append(t, v)
            last = float(t[-1])
    return True


class _Found:
    """Всё, что похоже на строки записи."""

    def __init__(self, pages: '_Pages'):
        self.pages = pages
        self.meta: dict = {}
        self.chunks: dict[int, list] = {}        # номер куска → где он может лежать
        self.pieces: list = []                   # куски хвоста и пирамиды; лишние отсеет чтение
        self.gaps: dict[int, tuple] = {}
        self.marks: dict[int, tuple] = {}
        channels: dict[int, Channel] = {}
        for place in pages.places():
            try:
                key, x = pages.row(*place, whole=False)
                if len(x) == 2:
                    self.meta[x[0]] = json.loads(x[1])
                elif len(x) == 5 and isinstance(x[4], bytes):
                    self.chunks.setdefault(key, []).append(place)
                elif len(x) == 3 and isinstance(x[2], bytes):
                    if key < 1 << 40:
                        self.pieces.append(place)
                elif len(x) == 3:
                    self.gaps[key] = (float(x[1]), float(x[2]))
                elif len(x) == 4:
                    self.marks[key] = (float(x[1]), str(x[2]), str(x[3]))
                elif len(x) == 8:
                    channels[key] = Channel(*map(str, x[1:4]), float(x[4]), float(x[5]), str(x[6]), bool(x[7]))
            except BAD_DATA:
                continue
        self.channels = [channels[i] for i in sorted(channels)]
        self.planes = 4 if self.meta.get('kind') == 'avg' else 1


class _Pages:
    """Страницы файла SQLite и свежие страницы из журнала рядом с ним."""

    def __init__(self, path):
        self._file = open(path, 'rb')
        self._map = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
        size = int.from_bytes(self._map[16:18], 'big')
        self.size = 65536 if size == 1 else size
        self.body = self.size - self._map[20]    # без служебного места в конце страницы
        self.count = len(self._map) // self.size
        self._fresh = self._journal(side_files(path)[0])

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._map.close()
        self._file.close()

    def _journal(self, path) -> dict[int, bytes]:
        try:
            data = path.read_bytes()
        except OSError:
            return {}
        out, new = {}, {}
        for at in range(32, len(data) - self.size - 23, self.size + 24):
            number, end = struct.unpack_from('>II', data, at)
            if data[at + 8:at + 16] != data[16:24]:
                break
            new[number] = data[at + 24:at + 24 + self.size]
            if end:                    # транзакция завершена
                out |= new
                new = {}
        return out

    def page(self, i: int) -> bytes:
        found = self._fresh.get(i)
        if found is not None:
            return found
        if not 0 < i <= self.count:
            raise IndexError(i)
        return self._map[(i - 1) * self.size:i * self.size]

    def places(self):
        """Где лежат строки: страница и место на ней."""
        for i in range(1, max(self.count, *self._fresh, 0) + 1):
            head = 100 if i == 1 else 0
            if i not in self._fresh and self._map[(i - 1) * self.size + head] not in (_INDEX, _TABLE):
                continue
            page = self.page(i)
            count = min(struct.unpack_from('>H', page, head + 3)[0], (self.size - head - 8) // 2)
            if page[head] in (_INDEX, _TABLE):
                for at in struct.unpack_from(f'>{count}H', page, head + 8):
                    yield i, at

    def row(self, i: int, at: int, whole: bool = True) -> tuple[int, list]:
        """Номер и значения строки. Без whole длинное последнее поле не дочитывается."""
        page = self.page(i)
        table = page[100 if i == 1 else 0] == _TABLE
        n, at = _varint(page, at)
        key, at = _varint(page, at) if table else (0, at)
        top = self.body - 35 if table else (self.body - 12) * 64 // 255 - 23
        keep = n
        if n > top:
            low = (self.body - 12) * 32 // 255 - 23
            keep = low + (n - low) % (self.body - 4)
            keep = keep if keep <= top else low
        out, at, left = [page[at:at + keep]], at + keep, n - keep
        while whole and left > 0:
            page = self.page(struct.unpack_from('>I', page, at)[0])
            out.append(page[4:4 + min(left, self.body - 4)])
            left -= self.body - 4
            at = 0
        return key, _values(b''.join(out))


def _varint(b, i: int) -> tuple[int, int]:
    x = 0
    for k in range(8):
        x = x << 7 | b[i + k] & 127
        if b[i + k] < 128:
            return x, i + k + 1
    return x << 8 | b[i + 8], i + 9


def _values(b: bytes) -> list:
    """Значения строки в записи SQLite."""
    size, i = _varint(b, 0)
    kinds = []
    while i < size:
        kind, i = _varint(b, i)
        kinds.append(kind)
    out = []
    for kind in kinds:
        n = (kind - 12) // 2 if kind >= 12 else (0, 1, 2, 3, 4, 6, 8, 8, 0, 0)[kind]
        x = b[i:i + n]
        if kind >= 12:
            out.append(x if kind % 2 == 0 else x.decode('utf-8'))
        elif kind == 7:
            out.append(struct.unpack('>d', x)[0])
        else:
            out.append(int.from_bytes(x, 'big', signed=True) if n else (None, 0, 1)[max(0, kind - 7)])
        i += n
    return out
