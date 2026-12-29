"""Время, числа и размеры для экрана. Без Qt."""

import math
import re
import time
from datetime import datetime

from core.i18n import get_lang, tr

_LONG_STEPS = (10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
_THIN = '\u202f'                       # узкий неразрывный пробел между тысячами


def point() -> str:
    """Десятичный разделитель языка."""
    return ',' if get_lang() == 'ru' else '.'


def nice_step(raw: float) -> float:
    """Ближайший не меньший шаг ряда 1-2-5."""
    if not raw > 0:
        return 1.0
    power = 10.0 ** math.floor(math.log10(raw) + 1e-9)
    for k in (1, 2, 5, 10):
        if power * k >= raw * (1 - 1e-9):
            return power * k
    return power * 10


def nice_time_step(raw: float) -> float:
    """То же для времени: после 10 секунд шаги кратны минутам, часам и суткам."""
    if raw <= 10:
        return nice_step(raw)
    for s in _LONG_STEPS:
        if s >= raw:
            return float(s)
    return 86400.0 * nice_step(raw / 86400)


def decimals(step: float) -> int:
    """Сколько знаков после запятой нужно, чтобы различать соседние деления."""
    return max(0, -math.floor(math.log10(step) + 1e-9)) if step > 0 else 0


def digits_for(x: float, n: int) -> int:
    """Знаков после запятой, при которых у числа такой величины n значащих цифр."""
    return max(0, n - 1 - math.floor(math.log10(abs(x)))) if x and math.isfinite(x) else 0


def ticks(lo: float, hi: float, step: float) -> list[float]:
    first = math.ceil(lo / step - 1e-9)
    last = math.floor(hi / step + 1e-9)
    return [i * step for i in range(first, min(last, first + 1000) + 1)]


def day_ticks(start: float, t0: float, t1: float, step: float) -> list[float]:
    """Деления на круглых отметках часов, а не начала записи."""
    shift = start + (time.localtime(start).tm_gmtoff or 0)
    base = math.floor((shift + t0) / step) * step - shift
    n = int((t1 - base) / step) + 1
    return [t for t in (base + i * step for i in range(min(n, 1000) + 1)) if t0 <= t <= t1]


def fmt_time(t: float, step: float, hours: bool = False) -> str:
    """Время от начала записи: м:сс или ч:мм:сс с долями по шагу."""
    n = min(decimals(step), 9)
    x = round(abs(t), n)
    whole = int(x)
    frac = f'{x - whole:.{n}f}'[2:] if n else ''
    h, m, s = whole // 3600, whole // 60 % 60, whole % 60
    text = f'{h}:{m:02d}:{s:02d}' if h or hours else f'{m}:{s:02d}'
    return ('−' if t < 0 and x else '') + text + (point() + frac if n else '')


def fmt_clock(unix: float, step: float) -> str:
    """Время суток с долями по шагу."""
    n = min(decimals(step), 6)
    x = round(unix, n)
    whole = math.floor(x)
    frac = f'{x - whole:.{n}f}'[2:] if n else ''
    return time.strftime('%H:%M:%S', time.localtime(whole)) + (point() + frac if n else '')


def fmt_date(unix: float, year: bool = True) -> str:
    return time.strftime('%d.%m.%Y' if year else '%d.%m', time.localtime(unix))


def fmt_span(dt: float, digits: int = 4) -> str:
    """Длительность словами: 12,35 мс; 2,503 с; 3 мин 20 с; 5 ч 12 мин; 3 сут 4 ч."""
    sign, x = ('−' if dt < 0 else ''), abs(dt)
    if x < 1e-3:
        return f'{sign}{fmt_num(x * 1e6, digits)} {tr("мкс")}'
    if x < 1:
        return f'{sign}{fmt_num(x * 1e3, digits)} {tr("мс")}'
    if x < 59.9995:
        return f'{sign}{fmt_num(x, digits)} {tr("с")}'
    if not math.isfinite(x):
        return '∞'
    x = max(x, 60.0)
    big, small, name, sub = ((86400, 3600, tr('сут'), tr('ч')) if x >= 86400 else
                             (3600, 60, tr('ч'), tr('мин')) if x >= 3600 else (60, 1, tr('мин'), tr('с')))
    a, b = divmod(round(x / small), big // small)
    return f'{sign}{a} {name}' + (f' {b} {sub}' if b else '')


def fmt_about(dt: float) -> str:
    """Примерная длительность одним числом: 97 сут, 5 ч, 40 мин."""
    for size, name in ((86400, tr('сут')), (3600, tr('ч')), (60, tr('мин'))):
        if dt >= 2 * size or (size == 60 and dt >= size):
            return f'{int(dt / size)} {name}'
    return f'{int(dt)} {tr("с")}'


def fmt_num(x: float, digits: int = 5, group: bool = True) -> str:
    """Число с заданной точностью: 230,14; 0,01234; 12 345; 1,234e-07."""
    if x is None or not math.isfinite(x):
        return '—'
    if x == 0:
        return '0'
    order = math.floor(math.log10(abs(x)))
    if order >= 9 or order < -5:
        return f'{x:.{digits - 1}e}'.replace('.', point()).replace('-', '−', 1 if x < 0 else 0)
    n = max(0, digits - 1 - order)
    text = f'{abs(x):.{n}f}'
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return ('−' if x < 0 and float(text) else '') + _group(text, group)


def fmt_fixed(x: float, n: int) -> str:
    """Число с n знаками после запятой: ширина не скачет при живом показе."""
    if x is None or not math.isfinite(x):
        return '—'
    if abs(x) >= 1e9:
        return fmt_num(x)
    text = f'{abs(x):.{n}f}'
    return ('−' if x < 0 and float(text) else '') + _group(text, True)


def fmt_tick(x: float, step: float) -> str:
    """Подпись деления оси величин."""
    if step < 1e-5 or abs(x) >= 1e9:
        return fmt_num(0.0 if abs(x) < step / 2 else x, 6)
    return fmt_fixed(0.0 if abs(x) < step / 2 else x, decimals(step))


def _group(text: str, group: bool) -> str:
    whole, _, frac = text.partition('.')
    if group and len(whole) > 4:
        whole = f'{int(whole):,}'.replace(',', _THIN)
    return whole + (point() + frac if frac else '')


def fmt_size(size: float) -> str:
    for unit in ('Б', 'КБ', 'МБ', 'ГБ'):
        if size < 1000 or unit == 'ГБ':
            return f'{fmt_num(size, 3 if unit != "Б" else 4)} {tr(unit)}'
        size /= 1024
    return ''


def fmt_rate(hz: float) -> str:
    if hz >= 1e6:
        return f'{fmt_num(hz / 1e6, 4)} {tr("МГц")}'
    if hz >= 1e4:
        return f'{fmt_num(hz / 1e3, 4)} {tr("кГц")}'
    return f'{fmt_num(hz, 4)} {tr("Гц")}'


# ---------------------------------------------------------------------------
# Разбор введённого
# ---------------------------------------------------------------------------

_UNITS = {'мкс': 1e-6, 'us': 1e-6, 'мс': 1e-3, 'ms': 1e-3, 'с': 1, 'сек': 1, 's': 1, 'sec': 1, 'мин': 60, 'м': 60,
          'min': 60, 'm': 60, 'ч': 3600, 'h': 3600, 'сут': 86400, 'д': 86400, 'd': 86400}


def parse_number(text: str) -> float:
    return float(re.sub(r'[\s\u202f\u00a0]', '', text).replace(',', '.').replace('−', '-'))


def parse_span(text: str) -> float | None:
    """Длительность: «90», «1:30», «5 мин», «1 ч 20 мин», «250 мс»."""
    s = text.strip().lower().replace(',', '.').replace('−', '-')
    if not s:
        return None
    if ':' in s:
        try:
            total = 0.0
            for part in s.lstrip('-').split(':'):
                total = total * 60 + float(part)
            return -total if s.startswith('-') else total
        except ValueError:
            return None
    found = re.findall(r'(-?\d+(?:\.\d+)?)\s*([a-zа-я]*)\.?', s)
    if not found or re.sub(r'(-?\d+(?:\.\d+)?)\s*([a-zа-я]*)\.?', '', s).strip():
        return None
    total = 0.0
    for value, unit in found:
        if unit and unit not in _UNITS:
            return None
        total += float(value) * (_UNITS[unit] if unit else 1)
    return total


def parse_moment(text: str, start: float, clock: bool) -> float | None:
    """Место на шкале записи. В режиме времени суток принимает «14:32[:05]» и «29.12 14:32»."""
    s = text.strip()
    if clock and ':' in s:
        base = datetime.fromtimestamp(start)
        m = re.fullmatch(r'(?:(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\s+)?(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?', s)
        if not m:
            return None
        day, month, year, hh, mm, ss, frac = m.groups()
        try:
            moment = base.replace(hour=int(hh), minute=int(mm), second=int(ss or 0), microsecond=0)
            if day:
                y = int(year) if year else base.year
                moment = moment.replace(day=int(day), month=int(month), year=y + 2000 if y < 100 else y)
        except ValueError:
            return None
        t = moment.timestamp() + (float('0.' + frac) if frac else 0.0) - start
        # Без даты время раньше начала записи означает следующие сутки.
        return t + 86400 if not day and t < -60 else t
    return parse_span(s)
