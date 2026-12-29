"""Часы и питание компьютера: чтобы запись шла сутками и не сбивалась."""

import logging
import os
import threading
import time

log = logging.getLogger(__name__)


class Clock:
    """Секунды, которые не зависят от перевода часов, но идут и во время сна компьютера."""

    def __init__(self):
        self._lock = threading.Lock()
        self._extra = 0.0
        self._skew = time.monotonic() - time.perf_counter()

    def __call__(self) -> float:
        with self._lock:
            now = time.perf_counter()
            skew = time.monotonic() - now
            if skew - self._skew > 1.0:
                self._extra += skew - self._skew
            self._skew = skew
            return now + self._extra


class Calm(logging.Filter):
    """Одна и та же строка журнала — не чаще пяти раз в минуту: иначе ошибка в каждой пачке за сутки забьёт диск."""

    def __init__(self):
        super().__init__()
        self._seen = {}

    def filter(self, record) -> bool:
        key, now = (record.name, record.lineno), time.monotonic()
        since, n = self._seen.get(key, (now, 0))
        if now - since > 60:
            since, n = now, 0
        self._seen[key] = since, n + 1
        return n < 5


def keep_awake(on: bool):
    """Не давать компьютеру уснуть. Запрет держится за поток: снимать в том же, где поставлен."""
    if os.name != 'nt':
        return
    import ctypes
    continuous, system = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(continuous | (system if on else 0)))


def full_speed(on: bool):
    """Свёрнутую программу Windows замедляет и отодвигает в очереди. Приёму данных это мешает."""
    if os.name != 'nt':
        return
    import ctypes
    from ctypes import wintypes

    class State(ctypes.Structure):
        _fields_ = [('version', wintypes.ULONG), ('control', wintypes.ULONG), ('state', wintypes.ULONG)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetProcessInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    me = kernel.GetCurrentProcess()
    # Управляем скоростью (1) и точностью таймеров (4), состояние 0 — не ограничивать.
    state = State(1, 5 if on else 0, 0)
    if not kernel.SetProcessInformation(me, 4, ctypes.byref(state), ctypes.sizeof(state)):
        log.info('ограничение скорости не снято: %s', ctypes.get_last_error())
    kernel.SetPriorityClass(me, 0x8000 if on else 0x20)
