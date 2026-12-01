# -*- mode: python ; coding: utf-8 -*-
import sys
import os
import glob
from PyInstaller.utils.hooks import collect_all

import os as _os
_sys32 = r'C:\Windows\System32'
_vc_dlls = ['vcruntime140.dll', 'vcruntime140_1.dll', 'vcruntime140_threads.dll',
            'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll',
            'msvcp140_atomic_wait.dll', 'msvcp140_codecvt_ids.dll']

datas = [
    ('icon.ico', '.'),
    ('web/templates', 'templates'),   # Flask templates end up at sys._MEIPASS/templates
]
binaries = [(_os.path.join(_sys32, dll), '.') for dll in _vc_dlls
            if _os.path.exists(_os.path.join(_sys32, dll))]

hiddenimports = [
    'pyodbc',
    'win32serviceutil', 'win32service', 'win32event',
    'win32api', 'win32con', 'win32timezone',
    'servicemanager', 'pywintypes',
    'flask', 'waitress', 'werkzeug', 'jinja2', 'click',
    'itsdangerous', 'markupsafe',
    'web', 'web.app',
    'crypto', 'config', 'database', 'scheduler', 'attendance',
    'report_excel', 'report_pdf', 'emailer',
]

for pkg in ('openpyxl', 'reportlab', 'flask', 'waitress', 'jinja2'):
    tmp = collect_all(pkg)
    datas    += tmp[0]
    binaries += tmp[1]
    hiddenimports += tmp[2]

# pywin32 DLLs
import importlib.util
_pywt = importlib.util.find_spec('pywintypes')
if _pywt and _pywt.origin:
    for _f in glob.glob(os.path.join(os.path.dirname(_pywt.origin), '*.dll')):
        binaries.append((_f, '.'))

a = Analysis(
    ['wsvc.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['rthook_pywin32.py'],
    excludes=['tkinter', 'pystray'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='LenelWebSvc',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
)
