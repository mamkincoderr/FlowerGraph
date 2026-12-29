"""Работа вне потока окна: выборка с рисованием и разовые долгие дела."""

import logging
import threading

from PySide6.QtCore import QObject, QThread, Signal

from core.fgdfile import reason

log = logging.getLogger(__name__)

QUICK = ('plot', 'cursor', 'overview')     # по важности
SLOW = ('measure', 'freq', 'spectrum', 'find')


class Job(QThread):
    """Разовое дело: чтение папки, экспорт. func(progress) — progress(доля) вернёт False, если пора прервать."""
    ready = Signal(object)
    failed = Signal(str)
    progress = Signal(float)

    def __init__(self, func, parent=None):
        super().__init__(parent)
        self._func = func
        self._told = -1.0
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def _step(self, share: float) -> bool:
        if share - self._told >= 0.002:
            self._told = share
            self.progress.emit(share)
        return not self.cancelled

    def run(self):
        try:
            result = self._func(self._step)
        except Exception as e:
            if not self.cancelled:
                log.exception('дело не выполнено')
            self.failed.emit(reason(e))
            return
        self.ready.emit(result)


class Fetcher(QObject):
    """Выборка в двух потоках: рисование не ждёт долгих расчётов."""
    ready = Signal(str, object, object)          # вид, метка запроса, результат

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = _Worker(QUICK, self.ready.emit)
        self._slow = _Worker(SLOW, self.ready.emit)

    def _of(self, kind: str) -> '_Worker':
        return self._quick if kind in QUICK else self._slow

    def ask(self, kind: str, func, tag=None):
        """func выполнится в потоке выборки, результат придёт сигналом ready."""
        self._of(kind).ask(kind, func, tag)

    def forget(self, kind: str):
        self._of(kind).forget(kind)

    def drain(self):
        """Забыть всё и дождаться текущих запросов: после этого запись можно закрывать."""
        self._quick.clear()
        self._slow.clear()
        self._quick.wait()
        self._slow.wait()

    def stop(self):
        self._quick.stop()
        self._slow.stop()
        self._quick.join(5)
        self._slow.join(5)


class _Worker(threading.Thread):
    """Каждому виду выборки нужен только последний запрос, прежние отбрасываются."""

    def __init__(self, order: tuple, done):
        super().__init__(name=order[0], daemon=True)
        self._order, self._done = order, done
        self._cv = threading.Condition()
        self._busy = threading.Lock()
        self._asked: dict = {}
        self._over = False
        self.start()

    def ask(self, kind, func, tag):
        with self._cv:
            self._asked[kind] = (func, tag)
            self._cv.notify()

    def forget(self, kind):
        with self._cv:
            self._asked.pop(kind, None)

    def clear(self):
        with self._cv:
            self._asked.clear()

    def wait(self):
        with self._busy:
            pass

    def stop(self):
        with self._cv:
            self._over = True
            self._asked.clear()
            self._cv.notify()

    def run(self):
        while True:
            with self._cv:
                while not self._asked and not self._over:
                    self._cv.wait()
                if self._over:
                    return
                kind = next(k for k in self._order if k in self._asked)
                func, tag = self._asked.pop(kind)
                self._busy.acquire()
            try:
                result = func()
            except Exception:
                log.exception('выборка %s', kind)
                result = None
            finally:
                self._busy.release()
            try:
                self._done(kind, tag, result)
            except RuntimeError:       # окно уже закрыто
                return
