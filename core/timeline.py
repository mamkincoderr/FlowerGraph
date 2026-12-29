"""Шкала времени записи по часам компьютера.

Точного времени отсчётов источник не сообщает: частота платы известна примерно, пакеты приходят неровно,
часть теряется, связь пропадает. Отсчёты раскладываются равномерно, частота уточняется всё время записи,
а молчание источника становится разрывом на шкале, а не сжимает её.
"""

import math
import threading

import numpy as np

HOLD = 0.6                             # сколько копить после начала и паузы, чтобы оценить частоту, с
JUMP = 0.25                            # отставание данных, после которого проверяется, была ли пауза, с
BLOCK = 0.1                            # из пакетов за это время верим самому быстрому
FLUSH = 0.015                          # пачками не чаще отдаём дальше
MEMORY = 120.0                         # память оценки частоты, с
PULL = 5.0                             # за сколько секунд устраняется накопленная ошибка шкалы
SLOW = 0.1                             # если пакеты реже, время ставится прямо по приходу
GAP = 0.5                              # перерыв короче не отмечается

_HOLD, _RUN, _SLOW = range(3)


class _Fit:
    """Прямая «номер отсчёта — время прихода» по точкам с забыванием старых."""

    def __init__(self):
        self.w = self.x = self.y = self.xx = self.xy = 0.0

    def add(self, x: float, y: float, keep: float = 1.0):
        w = self.w * keep
        dx, dy = x - self.x, y - self.y
        self.w = w + 1.0
        share = w / self.w
        self.xx = self.xx * keep + dx * dx * share
        self.xy = self.xy * keep + dx * dy * share
        self.x += dx / self.w
        self.y += dy / self.w

    @property
    def slope(self) -> float:
        return self.xy / self.xx if self.xx > 0 else 0.0

    def at(self, x: float) -> float:
        return self.y + self.slope * (x - self.x)

    def restart(self, span: float):
        """Начать прямую заново, помня наклон с весом, как у span отсчётов наблюдений."""
        most = 50 * span * span / 12
        k = min(1.0, most / self.xx) if self.xx > 0 else 0.0
        self.xx *= k
        self.xy *= k
        self.w = self.x = self.y = 0.0


class Timeline:
    def __init__(self, emit, gap):
        """emit(время, значения) — готовые отсчёты; gap(t0, t1) — перерыв. Вызываются из потока приёма."""
        self._emit, self._gap = emit, gap
        self._lock = threading.Lock()
        self.zero: float | None = None           # показание часов в нуле шкалы
        self.seen = -math.inf                    # когда пришла последняя пачка
        self._mode = _HOLD
        self._fit = _Fit()
        self._k: int | None = None               # сколько отсчётов было, с потерянными
        self._shift = 0
        self._last = -math.inf                   # время последнего отданного отсчёта
        self._k0, self._t0, self._p = 0, 0.0, 0.0     # шкала: t = t0 + (k − k0)·p
        self._lead = 0.0                         # насколько шкала впереди часов: назад она не ходит
        self._held: list = []                    # (номер после пачки, приход, значения)
        self._from = 0.0
        self._trend = (0.0, 0.0)
        self._rows: list = []
        self._ends: list = []
        self._flushed = 0.0
        self._best = None                        # самый быстрый пакет блока: отставание, номер, приход
        self._block = 0.0
        self._usual = 0.0                        # обычный промежуток между редкими пакетами

    @property
    def rate(self) -> float:
        """Отсчётов в секунду."""
        return 1.0 / self._p if self._p > 0 else 0.0

    def add(self, v: np.ndarray, k: int, now: float):
        """v — (отсчёты, каналы); k — сколько отсчётов насчитал источник вместе с этой пачкой и потерянными."""
        with self._lock:
            n = len(v)
            k += self._shift
            if self._k is None:
                self._k = k - n
                self._from = now
            lost = k - n - self._k
            if lost < 0 or lost * self._p > now - self.seen + 1.0 or (lost and not self._p):
                # Счётчик начат заново или показал невозможное: потери видны по часам.
                self._shift -= lost
                k -= lost
            before, self.seen, self._k = self.seen, now, k
            if self._mode == _RUN:
                self._run(v, k, now)
            elif self._mode == _SLOW:
                self._slow(v, now, now - before)
            else:
                self._keep(v, k, now)

    def poll(self, now: float):
        """Звать несколько раз в секунду: отдать задержанное, если источник замолчал."""
        with self._lock:
            if self._mode == _HOLD and self._held and now - self._from >= HOLD:
                self._decide(now, True)
            elif self._rows and now - self._flushed >= FLUSH:
                self._flush(now)

    def finish(self, now: float):
        """Приём закончен, больше ничего не придёт."""
        with self._lock:
            if self._held:
                self._decide(now, True)
            self._flush(now)

    # -- равномерный поток ------------------------------------------------------

    def _lag(self, k, at) -> float:
        """Насколько пакет пришёл позже своего места на шкале."""
        return at - self.zero - self._t0 - (k - 1 - self._k0) * self._p + self._lead

    def _run(self, v, k, now):
        lag = self._lag(k, now)
        if lag > JUMP or lag < -JUMP:
            self._flush(now)
            self._mode, self._from = _HOLD, now
            self._trend = (now, lag)
            self._keep(v, k, now)
            return
        self._rows.append(v)
        self._ends.append(k)
        if self._best is None or lag < self._best[0]:
            self._best = (lag, k - 1, now)
        if now - self._flushed >= FLUSH:
            self._flush(now)
            if now >= self._block:
                self._tune(k, now)

    def _tune(self, k, now):
        """Уточнить частоту. Самый быстрый пакет меньше всего искажён задержкой в пути."""
        _, x, y = self._best
        self._fit.add(x, y, math.exp(-min(1.0, (now - self._block + BLOCK) / MEMORY)))
        self._best, self._block = None, now + BLOCK
        t = self._t0 + (k - 1 - self._k0) * self._p
        off = self._fit.at(k - 1) - self.zero - t
        self._lead = min(self._lead, max(0.0, -off))
        # Шкала не прыгает: ошибка устраняется небольшой поправкой хода.
        self._k0, self._t0 = k - 1, t
        self._p = self._fit.slope * (1.0 + min(0.005, max(-0.005, off / PULL)))

    def _flush(self, now):
        self._flushed = now
        if not self._rows:
            return
        rows, ends = self._rows, self._ends
        self._rows, self._ends = [], []
        if len(rows) == len(ends) and all(len(r) == 1 for r in rows):
            k = np.array(ends, np.float64) - 1
        else:
            k = np.concatenate([np.arange(e - len(r), e, dtype=np.float64) for r, e in zip(rows, ends)])
        self._send(self._t0 + (k - self._k0) * self._p, rows[0] if len(rows) == 1 else np.concatenate(rows))

    def _send(self, t, v):
        if self._last > -math.inf:
            steps = np.diff(t, prepend=self._last)
            if steps.max() > GAP:
                limit = max(GAP, 20 * self._p, 5 * self._usual)
                for i in np.flatnonzero(steps > limit):
                    self._gap(float(t[i] - steps[i]), float(t[i]))
        self._last = float(t[-1])
        self._emit(t, v)

    # -- начало и паузы -----------------------------------------------------------

    def _keep(self, v, k, now):
        self._held.append((k, now, v))
        if self._p and abs(self._lag(k, now)) < JUMP / 2:
            self._resume(now)                    # пакет догнал часы: данные задержались, но не потеряны
        elif now - self._from >= (HOLD / 2 if self._p else HOLD):
            self._decide(now, False)

    def _decide(self, now, quiet):
        """Накоплено достаточно: начать шкалу или продолжить её после паузы."""
        held = self._held
        k, at, _ = held[-1]
        if self._p and not quiet:
            t0, lag0 = self._trend
            lag = self._lag(k, at)
            if lag > 0 and lag0 - lag > 0.3 * (now - t0):
                # Задержанное ещё приходит, отставание тает.
                if now - t0 > 0.2:
                    self._trend = (now, lag)
                return
        if len(held) < 4 or (at - held[0][1]) / (len(held) - 1) > SLOW:
            self._go_slow()
            return
        first = held[0][0] - len(held[0][2])     # номер первого отсчёта
        points, even = self._points()
        old = self._fit.slope if self._p else 0.0
        if old and (not even or abs(points.slope / old - 1) < 0.03):
            # Частота прежняя, или участок слишком рваный, чтобы судить о новой.
            self._fit.restart(PULL / old)
            for x, y in self._mins(old):
                self._fit.add(x, y)
        else:
            self._fit = points
        p = self._fit.slope
        if self.zero is None:
            self.zero = self._fit.at(first)
        t = self._fit.at(first) - self.zero
        self._t0 = max(t, self._last + p)
        self._lead = self._t0 - t
        self._k0, self._p, self._usual = first, p, 0.0
        self._resume(now)

    def _resume(self, now):
        self._mode = _RUN
        for k, _, v in self._held:
            self._rows.append(v)
            self._ends.append(k)
        self._held = []
        self._best, self._block = None, now + BLOCK
        self._flush(now)

    def _mins(self, p):
        """Самые быстрые пакеты накопленного, по одному на блок."""
        out, end, best = [], -math.inf, None
        for k, at, _ in self._held:
            if at >= end:
                if best:
                    out.append(best[1:])
                end, best = at + BLOCK, None
            lag = at - k * p
            if best is None or lag < best[0]:
                best = (lag, k - 1, at)
        return out + [best[1:]]

    def _points(self) -> tuple[_Fit, bool]:
        """Прямая по накопленному и ровно ли оно пришло."""
        k, at, _ = self._held[-1]
        k0, at0, _ = self._held[0]
        p = max(at - at0, 1e-6) / max(1, k - k0)
        for _ in range(2):
            fit, mins = _Fit(), self._mins(p)
            for x, y in mins:
                fit.add(x, y)
            p = fit.slope if fit.slope > 0 else p
        if not fit.slope > 0:
            fit = _Fit()
            fit.add(0.0, at - p * (k - 1))
            fit.add(k - 1, at)
        miss = max(abs(y - fit.at(x)) for x, y in mins)
        return fit, len(mins) > 2 and miss < 0.1 * (at - at0)

    # -- редкие пакеты ----------------------------------------------------------------

    def _go_slow(self):
        held, self._held = self._held, []
        self._mode, self._p, self._fit = _SLOW, 0.0, _Fit()
        self._flushed = held[-1][1]
        before = held[0][1]
        for _, at, v in held:
            self._slow(v, at, at - before)
            before = at

    def _slow(self, v, now, pause):
        n = len(v)
        if self.zero is None:
            self.zero = now
        t = now - self.zero
        if pause > 0:
            if self._usual and pause > max(2.0, 5 * self._usual):
                pause = self._usual              # после перерыва пачка не растягивается на весь перерыв
            else:
                self._usual += (pause - self._usual) * (0.3 if self._usual else 1.0)
        step = min(pause, self._usual) / n
        t = t - step * np.arange(n - 1, -1, -1.0)
        if t[0] <= self._last:
            t = np.maximum(t, self._last + 1e-6 * np.arange(1, n + 1))
        self._send(t, v)
        if self._usual and self._usual < SLOW / 2:
            # Пошёл частый поток: оценить его частоту.
            self._mode, self._from, self._usual = _HOLD, now, 0.0
