# -*- mode: python ; coding: utf-8 -*-
# One-file build: pyinstaller JarvisVoice.spec  ->  dist/JarvisVoice.exe
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas = [
    ('lua/jarvis_voice.lua', 'lua'),
    ('jarvis/data/*.json', 'jarvis/data'),
    ('jarvis/meta/hero_ids.json', 'jarvis/meta'),
]
binaries = []
hiddenimports = []
datas += collect_data_files('certifi')
for package in ('vosk', 'piper_tts', 'pyaudiowpatch', 'onnxruntime', 'certifi'):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

a = Analysis(
    ['run_jarvis.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='JarvisVoice',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
