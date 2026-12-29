"""Шкала времени: неровный приход пакетов, паузы, потери, смена частоты."""

import unittest

import numpy as np

from core.timeline import Timeline


class Feed:
    """Плата с частотой rate и канал связи, который отдаёт пакеты пачками."""

    def __init__(self):
        self.t, self.v, self.gaps = [], [], []
        self.line = Timeline(lambda t, v: (self.t.append(t), self.v.append(v)), lambda a, b: self.gaps.append((a, b)))
        self.k = 0
        self.poll = 0.0

    def send(self, true, arrive, rows=1, skip=()):
        """true — моменты взятия отсчётов, arrive — приход пакетов по часам компьютера."""
        for i in range(0, len(true) - rows + 1, rows):
            self.k += rows
            if i // rows in skip:
                continue
            now = arrive[i // rows]
            while self.poll < now:
                self.line.poll(self.poll)
                self.poll += 0.2
            self.line.add(true[i:i + rows, None].astype(np.float64), self.k, now)

    def done(self, now):
        self.line.finish(now)
        t, v = np.concatenate(self.t), np.concatenate(self.v)[:, 0]
        self.err = t - (v - v[0])                # ошибка шкалы; значения — настоящее время отсчётов
        return t, v


def chunks(true, period=0.016, seed=1):
    """Приход пачками раз в period с дрожанием, как у переходника USB."""
    rng = np.random.default_rng(seed)
    at = np.ceil(true / period) * period + 0.0005
    return at + rng.exponential(0.0003, int(true[-1] / period) + 3)[(true / period).astype(int)]


class TimelineTest(unittest.TestCase):
    def check(self, feed, now, worst, rows=None):
        t, v = feed.done(now)
        self.assertTrue((np.diff(t) > 0).all(), 'время должно расти')
        self.assertLess(np.abs(feed.err).max(), worst)
        if rows is not None:
            self.assertEqual(len(t), rows)
        return t, v

    def test_even_stream(self):
        """Частота верна с первой секунды, а не после минут подстройки."""
        true = 5.0 + np.arange(5000 * 60) / 4983.7
        feed = Feed()
        feed.send(true, chunks(true))
        t, v = self.check(feed, true[-1] + 1, 0.010, len(true))
        rate = lambda a, b: np.polyfit(np.arange(b - a), t[a:b], 1)[0] * 4983.7 - 1
        self.assertLess(abs(rate(0, 5000)), 0.006)
        self.assertLess(abs(rate(200_000, 250_000)), 0.0002)
        self.assertEqual(feed.gaps, [])

    def test_pause_becomes_gap(self):
        true = np.concatenate((np.arange(20000), np.arange(20000) + 70000)) / 1000.0
        feed = Feed()
        feed.k = 0
        feed.send(true, chunks(true))            # источник о потере не сообщил
        self.check(feed, true[-1] + 1, 0.030, len(true))
        self.assertEqual(len(feed.gaps), 1)
        self.assertAlmostEqual(feed.gaps[0][1] - feed.gaps[0][0], 50.0, delta=0.05)

    def test_stall_is_not_gap(self):
        """Компьютер подвис на 3 секунды, данные подождали в буфере."""
        true = np.arange(20000) / 1000.0
        at = chunks(true)
        late = (at > 8) & (at < 11)
        at[late] = 11.0 + np.arange(late.sum()) * 20e-6
        feed = Feed()
        feed.send(true, np.maximum.accumulate(at))
        self.check(feed, 21, 0.030, len(true))
        self.assertEqual(feed.gaps, [])

    def test_slow_source(self):
        """Раз в секунду: время по приходу, без ложных разрывов."""
        true = np.concatenate((np.arange(30.0), np.arange(30.0) + 90))
        feed = Feed()
        feed.send(true, true + 0.01)
        self.check(feed, 125, 0.001, 60)
        self.assertEqual(len(feed.gaps), 1)

    def test_counted_losses(self):
        """Счётчик платы показал потерю: соседние отсчёты остаются на своих местах."""
        true = np.arange(10000) / 1000.0
        feed = Feed()
        feed.send(true, chunks(true), skip=set(range(5000, 5003)) | set(range(7000, 7800)))
        t, v = self.check(feed, 11, 0.030, 10000 - 803)
        i = int(np.searchsorted(v, 5.0))
        self.assertAlmostEqual(t[i] - t[i - 1], 0.004, delta=2e-4)
        self.assertEqual(len(feed.gaps), 1)
        self.assertAlmostEqual(feed.gaps[0][1] - feed.gaps[0][0], 0.8, delta=0.02)

    def test_wrong_counter(self):
        """Плата перезапустилась, счётчик скакнул на миллиарды."""
        true = np.arange(6000) / 1000.0
        at = chunks(true)
        feed = Feed()
        feed.send(true[:3000], at[:3000])
        feed.k = 4_000_000_000
        feed.send(true[3000:], at[3000:])
        self.check(feed, 7, 0.030, 6000)
        self.assertEqual(feed.gaps, [])

    def test_batches(self):
        """Пакеты по 61 отсчёту, как у осциллографа."""
        true = np.arange(61 * 800) / 6100.0
        feed = Feed()
        rng = np.random.default_rng(2)
        feed.send(true, true[60::61] + 0.003 + rng.exponential(0.002, 800), rows=61)
        self.check(feed, 10, 0.030, len(true))

    def test_wifi(self):
        """Сеть замирает на треть секунды, иногда дважды подряд, и теряет пакеты молча."""
        rng = np.random.default_rng(3)
        true = np.arange(60 * 400) / 397.0
        wait = 0.003 + rng.exponential(0.004, len(true))
        for i in np.flatnonzero(rng.random(len(true)) < 0.002):
            tail = 0.3 - np.arange(min(120, len(true) - i)) / 397.0
            wait[i:i + 120] = np.maximum(wait[i:i + 120], tail)
        at = np.maximum.accumulate(true + wait)
        for keep in (np.ones(len(true), bool), rng.random(len(true)) > 0.02):
            feed = Feed()
            feed.send(true[keep], at[keep])
            self.check(feed, 62, 0.1, keep.sum())
            self.assertEqual(feed.gaps, [])

    def test_rate_change(self):
        true = np.concatenate((np.arange(10000) / 1000.0, 10 + np.arange(30000) / 3000.0, 20 + np.arange(5000) / 500.0))
        feed = Feed()
        feed.send(true, chunks(true))
        t, v = feed.done(31)
        self.assertTrue((np.diff(t) > 0).all())
        self.assertLess(np.abs(feed.err).max(), 0.7)
        self.assertLess(abs(feed.err[-1]), 0.35)

    def test_drift(self):
        """Кварца на плате нет: частота уходит на 0,3 % за час."""
        k = np.arange(100 * 3600)
        true = np.cumsum((1 + 0.003 * k / k[-1]) / 100.0)
        feed = Feed()
        feed.send(true, chunks(true))
        self.check(feed, true[-1] + 1, 0.030, len(true))


if __name__ == '__main__':
    unittest.main()
