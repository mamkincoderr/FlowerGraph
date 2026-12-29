"""Пропуски в равномерном потоке. Функцию вызывают источники данных."""

import numpy as np


def mark_time_gaps(times: np.ndarray, values: np.ndarray, sample_rate: float,
                   previous_time: float | None = None
                   ) -> tuple[np.ndarray, np.ndarray, float | None]:
    """На месте пропущенных отсчётов вставить строку NaN. Третьим возвращается время последнего отсчёта."""
    if len(times) == 0:
        return times, values, previous_time
    rate = float(sample_rate)
    last = float(times[-1])
    if not np.isfinite(rate) or rate <= 0:
        return times, values, last
    max_step = 1.5 / rate
    at = np.flatnonzero(np.diff(times) > max_step) + 1
    middle = (times[at - 1] + times[at]) / 2.0
    if previous_time is not None and float(times[0]) - previous_time > max_step:
        at, middle = np.append(0, at), np.append((previous_time + float(times[0])) / 2.0, middle)
    if not at.size:
        return times, values, last
    values = np.asarray(values, np.float32)
    return np.insert(np.asarray(times, np.float64), at, middle), np.insert(values, at, np.nan, axis=0), last
