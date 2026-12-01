# -*- mode: python ; coding: utf-8 -*-
import os
import shutil
from PyInstaller.utils.hooks import collect_all, collect_submodules

yt_dlp_datas, yt_dlp_binaries, yt_dlp_hiddenimports = collect_all('yt_dlp')
curl_cffi_datas, curl_cffi_binaries, curl_cffi_hiddenimports = collect_all('curl_cffi')
pw_datas, pw_binaries, pw_hiddenimports = collect_all('playwright')

datas = yt_dlp_datas + curl_cffi_datas + pw_datas
if os.path.exists(os.path.join('assets', 'app.ico')):
    datas += [(os.path.join('assets', 'app.ico'), 'assets')]
if os.path.isdir('web'):
    datas += [('web', 'web')]

binaries = yt_dlp_binaries + curl_cffi_binaries + pw_binaries
for tool_name in ('ffmpeg', 'ffprobe', 'ffplay', 'deno'):
    tool_path = shutil.which(tool_name)
    if tool_path and os.path.isfile(tool_path):
        binaries.append((tool_path, '.'))

try:
    ejs_datas, ejs_binaries, ejs_hiddenimports = collect_all('yt_dlp_ejs')
    datas += ejs_datas
    binaries += ejs_binaries
except Exception:
    ejs_hiddenimports = []

hiddenimports = [
    'gui',
    'server',
    'download',
    'stream_sniffer',
    'series_detector',
    'browser_launcher',
    'cleanup_downloads',
    'playwright',
    'playwright.sync_api',
    'pyee',
    'greenlet',
    'PyQt6',
    'PyQt6.QtCore',
    'PyQt6.QtGui',
    'PyQt6.QtWidgets',
    'shlex',
    'concurrent.futures',
    'ctypes',
] + yt_dlp_hiddenimports + curl_cffi_hiddenimports + pw_hiddenimports + ejs_hiddenimports + collect_submodules('playwright._impl')

block_cipher = None

a = Analysis(
    ['gui.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'numpy', 'pandas', 'scipy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='UniversalVideoDownloader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/app.ico',
)
