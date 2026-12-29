# -*- mode: python ; coding: utf-8 -*-
"""Сборка: .venv\\Scripts\\pyinstaller FlowerGraph.spec --clean --noconfirm

Версия берётся из ui/main_window.py::APP_VERSION. Модули программы PyInstaller находит сам.
"""

a = Analysis(
    ['main.py'],
    pathex=['.'],
    datas=[('assets', 'assets')],
    excludes=[
        # Крупное, что подключается заодно с библиотеками, а программе не нужно
        'PySide6.QtNetwork', 'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets', 'PySide6.QtQml', 'PySide6.QtQuick',
        'PySide6.QtPdf', 'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtXml',
        'tkinter', 'matplotlib', 'scipy', 'pandas', 'PIL', 'IPython', 'pytest', 'setuptools', 'pyqtgraph', 'cobs',
    ],
)
# Надстройки Qt для PDF и экранной клавиатуры тянут за собой Quick и Qml, запасной OpenGL не нужен вовсе:
# график рисуется без него. Из переводов Qt нужны только языки программы.
EXTRA = ('qpdf', 'qt6pdf', 'virtualkeyboard', 'qt6quick', 'qt6qml', 'qt6network', 'opengl32sw')
a.binaries = [b for b in a.binaries if not any(x in b[0].lower() for x in EXTRA)]
a.datas = [d for d in a.datas if 'translations' not in d[0] or d[0].endswith(('qtbase_ru.qm', 'qtbase_en.qm'))]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='FlowerGraph', console=False, upx=False, icon='assets/icon.ico')
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name='FlowerGraph')
