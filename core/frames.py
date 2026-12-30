"""Кадры COM-порта: из каких полей сложен кадр и что лежит в пришедших байтах.

Приём разбирает кадры сам, в plugins/. Здесь то же устройство кадра описано для показа.
"""

import struct
from binascii import crc_hqx
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise

from core.i18n import tr
from core.timefmt import fmt_fixed, fmt_num
from plugins.cobs_codec import cobs_decode

ASCII = 8                              # байт на канал: знак, шесть символов числа, пробел
CODES = {'int16': '<h', 'uint16': '<H', 'int32': '<i', 'uint32': '<I', 'float32': '<f'}
MANY = 96                              # столько полей одного кадра показывается


@dataclass(frozen=True)
class Field:
    kind: str                          # code, count, value, crc, end
    size: int
    channel: int = 0
    sample: int = 0


@dataclass(frozen=True)
class Cell:
    field: Field | None                # None — байты, которые не удалось разложить по полям
    data: bytes
    text: str = ''
    good: bool = True


@dataclass(frozen=True)
class Frame:
    cells: list
    channels: int = 0
    problem: str = ''


@dataclass(frozen=True)
class Layout:
    """Устройство кадра при выбранных настройках."""
    text: bool
    fmt: str = ''
    batch: int = 1
    count: bool = False
    crc: bool = False
    channels: int = 0                  # 0 — определяется по кадрам

    @classmethod
    def of(cls, kind: str, cfg) -> 'Layout':
        if kind == 'com_ascii':
            return cls(True, channels=cfg.n_channels)
        return cls(False, cfg.data_format, max(1, getattr(cfg, 'batch_size', 1)), cfg.has_count, cfg.use_crc, cfg.n_channels)

    @property
    def size(self) -> int:
        """Байт на одно число."""
        return ASCII if self.text else struct.calcsize(CODES[self.fmt])

    @property
    def service(self) -> int:
        """Байт в кадре сверх чисел, без кодирования COBS."""
        return self.count + 2 * self.crc

    def length(self, channels: int) -> int:
        """Байт на линии вместе с кодом COBS и концом кадра."""
        raw = self.service + self.batch * channels * self.size
        return raw + 1 if self.text else raw + raw // 254 + 2

    def rate(self, channels: int, baud: int) -> float:
        """Больше отсчётов в секунду линия не пропустит: на байт уходит 10 бит."""
        return baud / (10 * self.length(channels)) * self.batch

    # -- разбор ------------------------------------------------------------------

    def parse(self, body: bytes) -> Frame:
        """body — кадр без разделителя, как он пришёл."""
        return self._text(body) if self.text else self._binary(body)

    def _text(self, body: bytes) -> Frame:
        n, rest = divmod(len(body), ASCII)
        if rest or not n:
            return self.raw(body, tr('Длина {} не делится на 8').format(len(body)))
        cells, good = [], True
        for i in range(n):
            part = body[i * ASCII:(i + 1) * ASCII]
            try:
                value = float(part[1:7].decode('ascii')) * (-1 if part[:1] == b'-' else 1)
                cell = Cell(Field('value', ASCII, i), part, fmt_fixed(value, 1))
            except ValueError:
                cell, good = Cell(Field('value', ASCII, i), part, '?', False), False
            cells.append(cell)
        return self._checked(cells, n, '' if good else tr('Не число'))

    def _binary(self, body: bytes) -> Frame:
        raw = cobs_decode(body)
        if raw is None:
            return self.raw(body, tr('Не раскодируется COBS'))
        n, rest = divmod(len(raw) - self.service, self.size * self.batch)
        if rest or n < 1:
            return self.raw(raw, tr('Длина {} не подходит под эти настройки').format(len(raw)))
        cells = [Cell(Field('count', 1), raw[:1], str(raw[0]))] if self.count else []
        values = struct.unpack_from(f'<{n * self.batch}{CODES[self.fmt][1]}', raw, self.count)
        for i, v in enumerate(values[:MANY]):
            at = self.count + i * self.size
            cells.append(Cell(Field('value', self.size, i % n, i // n), raw[at:at + self.size],
                              fmt_num(v) if self.fmt == 'float32' else str(v).replace('-', '−')))
        if not self.crc:
            return self._checked(cells, n, '')
        good = crc_ok(raw)
        cells.append(Cell(Field('crc', 2), raw[-2:], '✓' if good else '✗', good))
        return self._checked(cells, n, '' if good else tr('CRC-16 не сходится'))

    def _checked(self, cells, n: int, problem: str) -> Frame:
        if not problem and self.channels and n != self.channels:
            problem = tr('Каналов в кадре: {}').format(n)
        return Frame(cells, n, problem)

    @staticmethod
    def raw(data: bytes, problem: str) -> Frame:
        return Frame([Cell(None, data[:MANY])], 0, problem)

    # -- что видно по самим кадрам ---------------------------------------------------

    def found(self, bodies: list) -> int:
        """Сколько каналов в большинстве кадров."""
        seen = Counter(f.channels for f in map(self.parse, bodies[-16:]) if f.channels and not f.problem)
        return seen.most_common(1)[0][0] if seen else 0

    def hint(self, bodies: list) -> str:
        """Флажок снят, а счётчик или CRC в кадрах есть. Говорит только при полном совпадении."""
        raws = [r for r in map(cobs_decode, bodies[-32:]) if r and len(r) > 3] if not self.text else []
        if len(raws) < 16:
            return ''
        crc = all(map(crc_ok, raws))
        steps = all((b[0] - a[0]) & 255 == 1 for a, b in pairwise(raws))
        odd = all((len(r) - 2 * crc) % self.size for r in raws)
        found = [name for name, seen, on in (('COUNT', steps and odd, self.count), ('CRC-16', crc, self.crc)) if seen and not on]
        return tr('В кадрах есть {}: включите').format(' + '.join(found)) if found else ''


def crc_ok(raw: bytes) -> bool:
    return crc_hqx(raw[:-2], 0xFFFF) == int.from_bytes(raw[-2:], 'little')
