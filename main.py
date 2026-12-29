"""Запуск FlowerGraph: журнал, заставка на время загрузки, окно.

FlowerGraph.exe [файл.fgd] [--record]
"""

import faulthandler
import logging
import os
import sys
import threading
import time
import traceback
from pathlib import Path

os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')       # иначе numpy занимает 0,8 ГБ под ненужные потоки

FROZEN = getattr(sys, 'frozen', False)
BASE = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parent
LOG_LINES = 2000                       # столько строк прежнего журнала остаётся


def _open_log():
    """Журнал лежит рядом с программой, а если туда нельзя писать — в служебной папке."""
    from core.places import local_dir
    near = Path(sys.executable).resolve().parent if FROZEN else BASE
    for path in (near / 'flowergraph.log', local_dir() / 'flowergraph.log'):
        try:
            if path.exists():
                lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
                if len(lines) > LOG_LINES:
                    path.write_text('\n'.join(lines[-LOG_LINES:]) + '\n', encoding='utf-8')
            file = open(path, 'a', encoding='utf-8', buffering=1)
            file.write(f'\n==== FlowerGraph {time.strftime("%Y-%m-%d %H:%M:%S")} ====\n')
            return path, file
        except OSError:
            continue
    return None, None


def _start_log():
    path, file = _open_log()
    if file is None:
        return None
    logging.basicConfig(stream=file, level=logging.WARNING, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
    from core.system import Calm
    logging.getLogger().handlers[0].addFilter(Calm())
    faulthandler.enable(file)
    if sys.stdout is None or FROZEN:
        sys.stdout = sys.stderr = file
    return path


def _catch(window, log_path):
    """Сбой в одном действии не закрывает программу: запись важнее."""
    def report(kind, value, tb):
        if issubclass(kind, KeyboardInterrupt):
            return
        logging.error('ошибка программы\n%s', ''.join(traceback.format_exception(kind, value, tb)))
        if threading.current_thread() is threading.main_thread():
            window.report_failure(log_path)
    sys.excepthook = report
    threading.excepthook = lambda e: report(e.exc_type, e.exc_value, e.exc_traceback)


def main():
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('FlowerGraph.Desktop.0.6')
    log_path = _start_log()

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication, QSplashScreen
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName('FlowerGraph')
    app.setOrganizationName('FlowerGraph')
    app.setQuitOnLastWindowClosed(False)         # окно может быть убрано, пока идёт запись

    picture = QPixmap(str(BASE / 'assets' / 'Splash.png'))
    splash = None
    if not picture.isNull():
        splash = QSplashScreen(picture.scaled(picture.size() / 2, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation))
        splash.show()
        app.processEvents()

    from core.app_icon import app_icon
    from ui.main_window import MainWindow
    app.setWindowIcon(app_icon())
    window = MainWindow()
    _catch(window, log_path)
    window.show()
    if splash:
        splash.finish(window)
    files = [a for a in sys.argv[1:] if not a.startswith('-')]
    if files:
        QTimer.singleShot(0, lambda: window.open_path(files[0]))
    elif '--record' in sys.argv:
        QTimer.singleShot(0, window.record)
    code = app.exec()
    if window.stuck:                             # всё своё уже сохранено, ждать пропавший диск незачем
        os._exit(code)
    sys.exit(code)


if __name__ == '__main__':
    main()
