"""Список записей в папке и восстановление оставшихся после сбоя."""

import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from core.fgdfile import EXT, FgdError, _connect_read, is_v2, recover, side_files
from core.legacy import is_old
from core.places import is_busy
from core.recording import _PART_NAME

log = logging.getLogger(__name__)

_seen: dict = {}                       # прочитанные сведения по файлу, размеру и времени правки


@dataclass
class Item:
    """Одна запись: все её файлы вместе."""
    title: str
    paths: list[Path]
    start: float = 0.0
    seconds: float = 0.0
    size: int = 0
    channels: list[str] = field(default_factory=list)
    source: str = ''
    note: str = ''
    old: bool = False                  # файл прежнего формата
    closed: bool = True
    busy: bool = False                 # пишется прямо сейчас


def _describe(path: Path) -> dict | None:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key in _seen:
        return _seen[key]
    if is_v2(path):
        con = _connect_read(path)
        try:
            meta = {k: json.loads(v) for k, v in con.execute('SELECT key, value FROM meta')}
            names = [n for n, in con.execute('SELECT name FROM channel ORDER BY idx')]
            t0, t1 = con.execute('SELECT min(t0), max(t1) FROM chunk').fetchone()
        finally:
            con.close()
        source = meta.get('source') or {}
        info = dict(id=meta.get('recording_id', str(path)), part=meta.get('part', 1), start=meta.get('start', 0.0),
                    t0=t0 or 0.0, t1=t1 or 0.0, channels=names, source=source.get('name', ''),
                    note=meta.get('note', ''), closed=bool(meta.get('closed')), old=False)
    elif path.suffix.lower() != EXT or is_old(path):
        info = dict(id=str(path), part=1, start=st.st_mtime, t0=0.0, t1=0.0, channels=[], source='', note='',
                    closed=True, old=True)
    else:
        return None
    if info['closed']:
        _seen[key] = info
    return info


def _files(folder) -> list[Path]:
    """Записи папки. Имя с «~» — недописанный экспорт."""
    return sorted(p for p in Path(folder).glob(f'*{EXT}') if not p.name.startswith('~'))


def scan(folder, also=()) -> list[Item]:
    """Записи папки и отдельные файлы из других мест, новые сверху."""
    groups: dict[tuple, dict] = {}
    paths = {os.path.normcase(p): p for p in (*_files(folder), *map(Path, also))}
    for path in sorted(paths.values()):
        try:
            info = _describe(path)
        except (OSError, sqlite3.Error, FgdError, ValueError):
            continue
        if info:
            group = groups.setdefault((info['id'], path.parent, _PART_NAME.match(path.stem)['base']), {})
            if info['part'] in group:            # копия того же файла, а не часть записи
                group = groups.setdefault((info['id'], path), {})
            group[info['part']] = (path, info)
    items = []
    for (rid, *_), group in groups.items():
        files = [group[part] for part in sorted(group)]
        first = files[0][1]
        stem = files[0][0].stem
        size = 0
        for p, _ in files:
            for q in (p, *side_files(p)):
                try:
                    size += q.stat().st_size
                except OSError:
                    pass
        closed = all(f[1]['closed'] for f in files)
        items.append(Item(stem if len(files) == 1 else _PART_NAME.match(stem)['base'], [f[0] for f in files],
                          first['start'], files[-1][1]['t1'] - first['t0'], size, first['channels'], first['source'],
                          first['note'], first['old'], closed, not closed and is_busy(rid)))
    return sorted(items, key=lambda i: i.start, reverse=True)


def rename(item: Item, name: str):
    """Новое имя для всех файлов записи. ValueError — имя не годится или занято."""
    if not name or name != name.strip(' .') or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        raise ValueError(name)
    pairs = []
    for i, path in enumerate(item.paths):
        tail = '' if len(item.paths) == 1 else re.search(r'(_\d{2,4})?$', path.stem)[0]
        pairs.append((path, path.with_name(f'{name}{tail}{path.suffix}')))
    if any(new.exists() and not new.samefile(old) for old, new in pairs):
        raise ValueError(name)
    done = []
    try:
        for old, new in pairs:
            old.rename(new)
            done.append((old, new))
    except OSError:
        for old, new in reversed(done):          # все части под одним именем или ни одной
            new.rename(old)
        raise


def recover_all(folder) -> list[tuple[Path, int]]:
    """Закрыть записи, оборванные сбоем. Те, что пишутся сейчас, не трогаются."""
    out = []
    for path in _files(folder):
        try:
            if not is_v2(path):
                continue
            info = _describe(path)
            if info is None or info['closed'] or _alive(path, info['id']):
                continue
            out.append((path, recover(path)))
        except Exception as e:
            log.warning('не удалось восстановить %s: %s', path, e)
    return out


def _alive(path: Path, rid: str) -> bool:
    if is_busy(rid):
        return True
    # Общая папка: другой компьютер отмечается в самом файле раз в несколько секунд.
    con = _connect_read(path)
    try:
        row = con.execute("SELECT value FROM meta WHERE key='heartbeat'").fetchone()
        host = con.execute("SELECT value FROM meta WHERE key='host'").fetchone()
    finally:
        con.close()
    import platform
    same = host is not None and json.loads(host[0]) == platform.node()
    return not same and row is not None and abs(time.time() - json.loads(row[0])) < 30
