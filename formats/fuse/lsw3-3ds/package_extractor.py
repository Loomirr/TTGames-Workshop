"""Build the Windows download: the extractor with everything it needs inside.

The Blender addon is released separately and is not part of this download.

python package_extractor.py CONVERTER_FOLDER TARGET.zip [ICON.ico]

CONVERTER_FOLDER is the "out" folder made by build_ffmpeg.sh. Needs PyInstaller 6.17.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from extract import VERSION

NAME = 'Clone Wars Extractor'
# The extractor shares its model and texture readers with the addon's source folder.
SOURCE = (f'{NAME}.pyw', 'archive.py', 'convert.py', 'data.py', 'extract.py', 'nintendo.py',
          'names.txt', 'matches.txt', 'build_lists.py', 'addon/__init__.py', 'addon/native.py', 'addon/texture.py', 'addon/LICENSE',
          'package_extractor.py', 'build_ffmpeg.sh')
DOCS = ('README.md', 'FORMAT.md', 'THIRD_PARTY_NOTICES.txt')


# Parts of Python the extractor never uses, mainly encryption and networking.
UNUSED = ('ssl', '_ssl', '_hashlib', '_decimal', '_lzma', '_bz2', 'pyexpat', 'xml', 'email',
          'http', 'pydoc', 'unittest')
DETAILS = '''VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', '{name}'),
      StringStruct('ProductName', '{name}'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('ProductVersion', '{version}'),
      StringStruct('LegalCopyright', 'GPL-3.0-or-later')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
'''


def freeze(ffmpeg, work, icon=None):
    here = Path(__file__).resolve().parent
    # Keep PyInstaller's cache in the work folder instead of the user profile.
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work/'cache'))
    details = work/'version.txt'
    numbers = (*map(int, VERSION.split('.')), 0)
    details.write_text(DETAILS.format(numbers=numbers, name=NAME, version=VERSION),
                       encoding='utf8')
    subprocess.run([
        sys.executable, '-m', 'PyInstaller', '--noconfirm', '--log-level', 'WARN', '--windowed',
        '--name', NAME, '--paths', str(here), '--add-data', f'{here/"names.txt"};.',
        '--add-data', f'{here/"matches.txt"};.', '--version-file', str(details),
        *(x for name in UNUSED for x in ('--exclude-module', name)),
        '--add-binary', f'{ffmpeg/"ffmpeg.exe"};.', '--distpath', str(work/'dist'),
        '--workpath', str(work/'build'), '--specpath', str(work),
        '--icon', str(Path(icon).resolve()) if icon else 'NONE', str(here/f'{NAME}.pyw')],
        check=True, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return work/'dist'/NAME


def package(ffmpeg, target, icon=None):
    here = Path(__file__).resolve().parent
    ffmpeg, target = (Path(p).resolve() for p in (ffmpeg, target))
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        app = freeze(ffmpeg, Path(work), icon)
        for name in DOCS:
            shutil.copy(here/name, app/name)
        for name in SOURCE:
            (app/'source'/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(here/name, app/'source'/name)
        shutil.copytree(ffmpeg/'licenses', app/'licenses')
        shutil.copy(here/'LICENSE', app/f'licenses/{NAME}.txt')
        shutil.copy(ffmpeg/'versions.txt', app/'licenses/FFmpeg libraries.txt')
        python = Path(sys.base_prefix)
        shutil.copy(python/'LICENSE.txt', app/'licenses/Python.txt')
        shutil.copy(python/'tcl/tk8.6/license.terms', app/'licenses/Tcl and Tk.txt')
        with ZipFile(target, 'x', compression=ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(app.rglob('*')):
                if path.is_file():
                    archive.write(path, Path(NAME)/path.relative_to(app))


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    package(*sys.argv[1:])
