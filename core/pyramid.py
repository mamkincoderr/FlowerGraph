"""Пирамида для быстрого показа: корзины по 64 отсчёта, на каждом следующем уровне в 8 раз крупнее."""

import warnings

import numpy as np

BIN = 64
STEP = 8
BLOCK = 1024                           # корзин в одном блоке файла
MIN, MAX, MEAN, STD = range(4)


def bin_rows(level: int) -> int:
    return BIN * STEP ** level


def from_rows(v: np.ndarray, k: int = BIN) -> np.ndarray:
    """(каналы, n·k) отсчётов → (4, каналы, n): минимум, максимум, среднее, СКО."""
    c, n = v.shape
    w = v.reshape(c, n // k, k)
    out = np.empty((4, c, n // k), np.float32)
    with np.errstate(invalid='ignore', over='ignore'):
        w.min(axis=2, out=out[MIN])
        w.max(axis=2, out=out[MAX])
        mean = w.mean(axis=2, dtype=np.float64)
        d = w - mean[..., None]
        out[MEAN] = mean
        out[STD] = np.sqrt(np.einsum('ijk,ijk->ij', d, d) / k)
    bad = ~np.isfinite(out[STD])
    if bad.any():
        g = np.where(np.isfinite(w[bad]), w[bad], np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)
            for q, f in ((MIN, np.nanmin), (MAX, np.nanmax), (MEAN, np.nanmean), (STD, np.nanstd)):
                out[q][bad] = f(g, axis=1)
    return out


def merge(b: np.ndarray, k: int = STEP) -> np.ndarray:
    """Свести по k соседних корзин в одну: (4, каналы, n·k) → (4, каналы, n)."""
    _, c, n = b.shape
    w = b.reshape(4, c, n // k, k)
    out = np.empty((4, c, n // k), np.float32)
    mean = w[MEAN].mean(axis=2, dtype=np.float64)
    if np.isnan(mean).any():
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)
            out[MIN] = np.nanmin(w[MIN], axis=2)
            out[MAX] = np.nanmax(w[MAX], axis=2)
            mean = np.nanmean(w[MEAN], axis=2, dtype=np.float64)
            d = w[MEAN] - mean[..., None]
            out[STD] = np.sqrt(np.nanmean(w[STD].astype(np.float64) ** 2 + d * d, axis=2))
    else:
        w[MIN].min(axis=2, out=out[MIN])
        w[MAX].max(axis=2, out=out[MAX])
        d = w[MEAN] - mean[..., None]
        out[STD] = np.sqrt((w[STD].astype(np.float64) ** 2 + d * d).mean(axis=2))
    out[MEAN] = mean
    return out
