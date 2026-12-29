"""Блок данных целиком в памяти: в таком виде его берут и отдают модули файлов PowerGraph."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class ChannelInfo:
    name:   str
    unit:   str   = ''
    scale:  float = 1.0
    offset: float = 0.0


@dataclass
class Annotation:
    t:    float
    text: str


@dataclass
class Block:
    start_time:  float           # Unix-время начала записи
    source_name: str
    sample_rate: int
    channels:    list[ChannelInfo]
    times:       np.ndarray      # float64 (n_samples,), относительное время от 0
    values:      np.ndarray      # float32 (n_samples, n_channels)
    description: str              = ''
    annotations: list[Annotation] = field(default_factory=list)

    @property
    def n_channels(self) -> int:
        return len(self.channels)

    @property
    def n_samples(self) -> int:
        return len(self.times)
