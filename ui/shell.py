"""Действия с файлами средствами системы."""

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QUrl
from PySide6.QtGui import QDesktopServices


def show_in_folder(path):
    """Открыть папку и выделить в ней файл."""
    path = Path(path)
    if sys.platform == 'win32' and path.exists():
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if path.is_dir() else path.parent)))


def to_trash(path) -> bool:
    ok = QFile.moveToTrash(str(path))
    return ok[0] if isinstance(ok, tuple) else bool(ok)
