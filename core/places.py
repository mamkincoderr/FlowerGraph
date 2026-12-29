"""Папки программы: настройки, служебные файлы, записи."""

import os
import sys
from pathlib import Path


def config_dir() -> Path:
    if os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or Path.home())
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'FlowerGraph'


def local_dir(name: str = '') -> Path:
    """Служебные файлы этого компьютера: переведённые старые записи, метки занятости."""
    if os.name == 'nt':
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home())
    else:
        base = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
    path = base / 'FlowerGraph' / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def recordings_dir() -> Path:
    """Папка записей по умолчанию. Не в OneDrive: он блокирует и выгружает растущий файл."""
    docs = _documents()
    if 'onedrive' in str(docs).lower():
        docs = Path.home()
    return docs / 'FlowerGraph'


def _documents() -> Path:
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    docs = Path.home() / 'Documents'
    return docs if docs.is_dir() else Path.home()


class BusyMark:
    """Пока запись идёт, файл-метка занята. Система освобождает её сама, даже если программа упала."""

    def __init__(self, name: str):
        self._path = local_dir('busy') / f'{name}.lock'
        self._file = None

    def take(self) -> bool:
        try:
            f = open(self._path, 'a+b')
        except OSError:
            return False
        try:
            f.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._file = f
        return True

    def free(self, forget: bool = True):
        if self._file is not None:
            self._file.close()
            self._file = None
            if forget:
                try:
                    self._path.unlink()
                except OSError:
                    pass

    def busy(self) -> bool | None:
        """Идёт ли эта запись в другом окне программы. None — метки нет: запись начали не здесь."""
        if not self._path.exists():
            return None
        if self.take():
            self.free(forget=False)    # оборванную запись ещё предстоит восстановить
            return False
        return True
