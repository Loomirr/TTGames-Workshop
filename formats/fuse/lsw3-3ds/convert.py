"""Optional conversion of extracted files to common formats."""
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
import errno
import io
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import wave
import zlib

from addon.texture import levels, rgba
import data as tabular
import nintendo

TEXTURES = ('png', 'tga', 'dds', 'jpg')
MUSIC = ('mp3', 'ogg')  # the game's music is already WAV
SOUNDS = ('wav', 'ogg', 'mp3')
VIDEO = ('mp4',)
TABLES = ('csv',)
KINDS = {'btga', 'bwav', 'wav', 'moflex', 'icon', 'banner', 'logo',
         'bxls', 'customchar', 'loc', 'tnf'}
OUTPUT = 'Converted'
# Alpha is shine, not transparency, in character skins (which go on solid bodies) and in
# these textures, which every model draws solid together with the shine texture.
SKIN = re.compile('(upper|lower|head|hair)_(?!.*hologram)')
SHINY = frozenset('''
    ahsoka_fighter_visor char_a4d_head char_droideka_tpage char_grievous_tpage char_r2d2_p16
    char_r3s6_p16 char_upper_4leggedgonk edge_greyalpha extra_savage_head greyalphagrid
    jedi_starfighter_window mini_xwing_fighter minikit_tie_interceptor_3ds
    prop_s1e04r_demolitionpanel_combined prop_s1e04r_jigglepanel_combined
    prop_s1e07_crate_mod_tile_alpha prop_s1e19r_spydroid stardestroyer vent_darkgray
'''.split())


def opaque(pixels):
    return pixels[3::4].count(255) == len(pixels)//4


# Texture work is spread over a few processor cores, leaving the rest free.
CORES = min(4, max(1, (os.cpu_count() or 2)//2))


class CannotContinue(Exception):
    """Stops the whole job; every later file would fail the same way."""


def problem(exc, root):
    """Describe a failed file without naming folders outside the output, or stop the job."""
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        raise CannotContinue('The drive is full. Free some space, then extract into a new '
                             'folder.') from exc
    if isinstance(exc, OSError) and not Path(root).exists():
        raise CannotContinue('The output folder is gone. Check that its drive is still connected, '
                             'then extract into a new folder.') from exc
    message = isinstance(exc, OSError) and exc.strerror or str(exc)
    for base in (str(root), str(root).removeprefix('\\\\?\\')):
        message = message.replace(base + os.sep, '').replace(base, '')
    return message


def extended(path):
    """An absolute path that Windows accepts beyond 260 characters."""
    path = os.path.abspath(path)
    if sys.platform != 'win32' or path.startswith('\\\\?\\'):
        return Path(path)
    return Path('\\\\?\\UNC' + path[1:] if path.startswith('\\\\') else '\\\\?\\' + path)


def shiny(output):
    name = Path(output).stem.lower()
    return bool(SKIN.match(name)) or name in SHINY


def split(pixels):
    """Solid color, and the alpha as a gray picture."""
    solid, shine = bytearray(pixels), bytearray(pixels)
    solid[3::4] = shine[3::4] = b'\xff'*(len(pixels)//4)
    for i in range(3):
        shine[i::4] = pixels[3::4]
    return solid, shine


def flip(w, h, pixels):
    return b''.join(pixels[y*w*4:(y+1)*w*4] for y in range(h-1, -1, -1))


def rgb(pixels):
    out = bytearray(len(pixels)//4*3)
    for i in range(3):
        out[i::3] = pixels[i::4]
    return out


def flatten(pixels):
    """RGB for a format without transparency.

    Colors are kept as stored. A picture that is one flat color lives in its transparency
    alone, so it is drawn on black, or on white when the color itself is dark.
    """
    out = rgb(pixels)
    flat = bytes(out[:3])
    if opaque(pixels) or out != flat*(len(out)//3):
        return out
    ground = 0 if max(flat) > 127 else 255
    alpha = pixels[3::4]
    for i, value in enumerate(flat):
        out[i::3] = bytes(alpha).translate(bytes(
            (value*a + ground*(255-a) + 127)//255 for a in range(256)))
    return out


def swap(pixels):
    out = bytearray(pixels)
    out[0::4], out[2::4] = pixels[2::4], pixels[0::4]
    return out


def png(w, h, pixels):
    solid = opaque(pixels)
    data, n = (rgb(pixels), 3) if solid else (pixels, 4)
    raw = b''.join(b'\0' + data[y*w*n:(y+1)*w*n] for y in range(h))

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack(
            '>I', zlib.crc32(kind+body))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack(
        '>IIBBBBB', w, h, 8, 2 if solid else 6, 0, 0, 0))
        + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def tga(w, h, pixels):
    solid = opaque(pixels)
    data = swap(pixels)
    return struct.pack('<BBBHHBHHHHBB', 0, 0, 2, 0, 0, 0, 0, 0, w, h, 24 if solid else 32,
                       0x20 if solid else 0x28) + (rgb(data) if solid else data)


def dds(images):
    """Uncompressed BGRA with the native mip chain; ETC1 has no DDS equivalent."""
    w, h, pixels = images[0]
    many = len(images) > 1
    header = struct.pack('<7I44x', 124, 0x100f | 0x20000*many, h, w, w*4, 0, len(images))
    header += struct.pack('<2I4s5I', 32, 0x41, b'\0'*4, 32, 0xff0000, 0xff00, 0xff, 0xff000000)
    header += struct.pack('<5I', 0x1000 | 0x400008*many, 0, 0, 0, 0)
    return b'DDS ' + header + b''.join(swap(p) for _, _, p in images)


def wav(rate, channels, pcm):
    out = io.BytesIO()
    with wave.open(out, 'wb') as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm)
    return out.getvalue()


def sound(data):
    """The FIB's BWAV: a 40-byte block, then a sample block holding mono signed PCM16."""
    fields = struct.unpack_from('<16I', data)
    if (len(data) < 64 or fields[:5] != (1, 40, 40, 1, 1) or fields[7] != 16 or fields[13] != 1
            or not fields[11] == fields[14] == fields[15] == len(data)-64
            or len(data) % 2 or not 0 < fields[5] <= 192000):
        raise ValueError('Unsupported BWAV header')
    return wav(fields[5], 1, data[64:])


def moflex_rate(data):
    """Frame rate of a two-eye MOFLEX stream, whose frames alternate left then right."""
    if data[:2] != b'L2' or len(data) < 40:
        raise ValueError('Expected a MOFLEX video')
    # Descriptor 3 is a video stream with a stereo layout; layout 0 is left first.
    if data[14:16] != b'\x03\x0d' or data[28] != 0:
        raise ValueError('Unsupported MOFLEX stereo layout')
    num, den = struct.unpack_from('>HH', data, 18)
    if not num or not den:
        raise ValueError('Invalid MOFLEX frame rate')
    return f'{num}/{den*2}'


def ffmpeg_run(exe, args, data=None):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    source = {'input': data} if data is not None else {'stdin': subprocess.DEVNULL}
    result = subprocess.run([str(exe), '-hide_banner', '-nostdin', '-v', 'error', *args],
                            capture_output=True, creationflags=flags, **source)
    if result.returncode:
        raise ffmpeg_error(result.stderr)
    return result.stdout


def ffmpeg_error(log):
    message = 'Converter: ' + (log.decode('utf-8', 'replace').strip()[-400:] or
                            'stopped unexpectedly')
    if 'No space left on device' in message:
        return OSError(errno.ENOSPC, message)
    return ValueError(message)


def ffmpeg_watch(exe, args, size, report, stop):
    """Run a long conversion, reporting how much of the expected output size is written."""
    with tempfile.TemporaryFile() as log:
        job = subprocess.Popen(
            [str(exe), '-hide_banner', '-nostdin', '-v', 'error', '-progress', 'pipe:1', *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        with job:
            for line in job.stdout:
                if stop():
                    job.kill()
                name, _, value = line.partition(b'=')
                if name == b'total_size' and value.strip().isdigit():
                    report(min(int(value)/size, .97))
        if stop():
            raise ValueError('Stopped')
        if job.returncode:
            log.seek(0)
            raise ffmpeg_error(log.read())


def find_ffmpeg(path=None):
    """Use an explicit program, one beside this tool, or the one on PATH."""
    name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    if path:
        path = Path(path)
        path = path/name if path.is_dir() else path
        return str(path.resolve()) if path.is_file() else None
    here = Path(__file__).resolve().parent
    for item in (here/name, here/'ffmpeg'/name, here/'ffmpeg'/'bin'/name):
        if item.is_file():
            return str(item)
    return shutil.which('ffmpeg')


def save(exe, fmt, path, images):
    """Write one picture. Images are (width, height, RGBA), top row first, largest first."""
    w, h, pixels = images[0]
    if fmt != 'jpg':
        data = dds(images) if fmt == 'dds' else (png if fmt == 'png' else tga)(w, h, pixels)
        with path.open('xb') as f:
            f.write(data)
        return path
    if path.exists():
        raise ValueError('Conversion output already exists')
    try:
        ffmpeg_run(exe, ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}', '-i', 'pipe:0',
                         '-frames:v', '1', '-pix_fmt', 'yuvj444p', '-q:v', '2', '-update', '1',
                         '-n', str(path)], bytes(flatten(pixels)))
    except (ValueError, OSError):
        path.unlink(missing_ok=True)
        raise
    return path


def texture(exe, fmt, data, paths):
    """Convert one game texture; a second path is for its shine. Also runs in other processes."""
    chain = levels(data)
    images = [(w, h, flip(w, h, rgba((w, h, kind, raw)))) for w, h, kind, raw in (
        chain if fmt == 'dds' else chain[:1])]
    if len(paths) == 1 or opaque(images[0][2]):
        return [save(exe, fmt, paths[0], images)]
    pairs = [(w, h, split(pixels)) for w, h, pixels in images]
    return [save(exe, fmt, path, [(w, h, pair[i]) for w, h, pair in pairs])
            for i, path in enumerate(paths)]


def ignore_interrupt():
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the main process handles Ctrl+C


class Converter:
    def __init__(self, root, textures=None, music=None, sounds=None, video=None,
                 tables=None, ffmpeg=None):
        for value, choices in ((textures, TEXTURES), (music, MUSIC), (sounds, SOUNDS),
                               (video, VIDEO), (tables, TABLES)):
            if value and value not in choices:
                raise ValueError('Unknown conversion format: ' + value)
        self.root = extended(root)
        self.textures, self.video = textures, video
        self.music, self.sounds = music, sounds
        self.tables = tables
        self.exe = None
        if video or textures == 'jpg' or music or sounds in ('ogg', 'mp3'):
            self.exe = find_ffmpeg(ffmpeg)
            if not self.exe:
                raise ValueError('MP4, MP3, OGG and JPEG need the converter. Choose '
                                 'ffmpeg.exe, or use PNG/TGA/DDS and WAV without it.')
            if video:
                found = ffmpeg_run(self.exe, ['-decoders'])
                if b' mobiclip ' not in found:
                    raise ValueError('This converter cannot read the game\'s video')
        self.pool = ThreadPoolExecutor(min(8, os.cpu_count() or 1)) if self.exe else None
        self.many = False  # whether there is enough work to be worth starting processes
        self.cores = None
        self.used = set()
        self.stopped = False
        self.partial = {}  # how far each running video is, by source file

    def __bool__(self):
        return bool(self.textures or self.music or self.sounds or self.video or self.tables)

    def cost(self, kind, size):
        """Rough seconds to convert a file, measured; only the proportions matter."""
        size /= 1e6
        if kind == 'btga' and self.textures:
            each = size*(1.7 if self.textures == 'dds' else 1.35) + .2*(self.textures == 'jpg')
            return each/CORES if self.many else each
        if kind == 'bwav' and self.sounds:
            return .001 if self.sounds == 'wav' else .06
        if kind == 'wav' and self.music:
            return .035*size + .01
        if kind == 'moflex' and self.video:
            return .22*size
        if kind in ('bxls', 'customchar', 'loc', 'tnf') and self.tables:
            return .006
        if kind in ('banner', 'icon', 'logo') and (self.textures or self.sounds):
            return .1
        return 0  # nothing to do

    def room(self, kind, size):
        """Generous estimate of the bytes a converted copy takes."""
        if kind == 'btga' and self.textures:
            return 8192 + size*{'png': .4, 'jpg': .6, 'tga': 2.1, 'dds': 2.8}[self.textures]
        if kind == 'bwav' and self.sounds:
            return 4096 + size*(1 if self.sounds == 'wav' else .5)
        if kind == 'wav' and self.music:
            return size*.3
        return size*1.3 if kind == 'moflex' and self.video else 0

    def close(self, cancel=False):
        self.stopped = cancel
        for pool in (self.pool, self.cores):
            if pool:
                pool.shutdown(cancel_futures=cancel)

    def outputs(self, items):
        """Wait for the items from `convert` and list the files they wrote."""
        result = []
        for item in items:
            value = item.result() if isinstance(item, Future) else item
            result += [x.relative_to(self.root).as_posix() if isinstance(x, Path) else x
                       for x in (value if isinstance(value, list) else [value])]
        return result

    def target(self, output, ext, part=''):
        base = Path(OUTPUT)/output
        name = base.with_name(f'{base.stem}{part}.{ext}')
        if name in self.used:
            # Keep both when two sources differ only by extension.
            name = base.with_name(f'{base.name}{part}.{ext}')
        self.used.add(name)
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write(self, path, data):
        with path.open('xb') as f:
            f.write(data)
        return path.relative_to(self.root).as_posix()

    def encode(self, path, args, data=None, watch=None):
        def job():
            if path.exists():
                raise ValueError('Conversion output already exists')
            try:
                if watch:
                    source, size = watch
                    ffmpeg_watch(self.exe, [*args, '-n', str(path)], size,
                                 lambda part: self.partial.update({source: part}),
                                 lambda: self.stopped)
                else:
                    ffmpeg_run(self.exe, [*args, '-n', str(path)], data)
            except (ValueError, OSError):
                path.unlink(missing_ok=True)
                raise
            return path.relative_to(self.root).as_posix()
        return self.pool.submit(job)

    def picture(self, output, images, part=''):
        args = self.exe, self.textures, self.target(output, self.textures, part), images
        return self.pool.submit(save, *args) if self.textures == 'jpg' else save(*args)

    def texture(self, output, data):
        paths = [self.target(output, self.textures, part)
                 for part in (('', '_shine') if shiny(output) else ('',))]
        if self.many and not self.cores:
            self.cores = ProcessPoolExecutor(CORES, multiprocessing.get_context('spawn'),
                                             ignore_interrupt)
        pool = self.cores or (self.pool if self.textures == 'jpg' else None)
        args = self.exe, self.textures, data, paths
        return pool.submit(texture, *args) if pool else texture(*args)

    def sound(self, output, data, fmt):
        with wave.open(io.BytesIO(data)) as f:
            rate, short = f.getframerate(), f.getnframes() < 64
        # Silent placeholders are too short to encode; keep them as WAV.
        if fmt == 'wav' or short:
            return self.write(self.target(output, 'wav'), data)
        codec = {'ogg': ['-c:a', 'libvorbis', '-q:a', '6'],
                 'mp3': ['-c:a', 'libmp3lame', '-q:a', '2']}[fmt]
        # Neither encoder accepts the few effects stored below 8 kHz.
        extra = ['-ar', '8000'] if rate < 8000 else []
        return self.encode(self.target(output, fmt),
                           ['-f', 'wav', '-i', 'pipe:0', *extra, *codec], data)

    def movie(self, output, data):
        rate = moflex_rate(data)
        path = self.target(output, 'mp4')
        return self.encode(path, [
            '-i', str(self.root/output), '-filter_complex',
            f"[0:v:0]select='not(mod(n,2))',setpts=N/({rate})/TB[v]", '-map', '[v]', '-map', '0:a?',
            '-r', rate, '-c:v', 'libx264', '-crf', '14', '-preset', 'medium', '-pix_fmt',
            'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart'],
            watch=(output, 1.19*len(data)))  # the usual size of the result

    def convert(self, kind, output, data):
        """Return finished files and futures for one extracted file; see `outputs`."""
        if kind == 'btga' and self.textures:
            return [self.texture(output, data)]
        if kind == 'bwav' and self.sounds:
            return [self.sound(output, sound(data), self.sounds)]
        if kind == 'wav' and self.music:
            return [self.sound(output, data, self.music)]
        if kind == 'moflex' and self.video:
            return [self.movie(output, data)]
        if kind in ('icon', 'logo') and self.textures:
            pictures = nintendo.icons(data) if kind == 'icon' else nintendo.logo(data)
            return [self.picture(output, [(w, h, p)], '_'+name.lower())
                    for name, w, h, p in pictures]
        if kind in ('bxls', 'customchar', 'loc', 'tnf') and self.tables:
            sheets = tabular.tables(kind, data)
            return [self.write(self.target(output, 'csv', f'_{i}' if len(sheets) > 1 else ''),
                               tabular.sheet(rows)) for i, rows in enumerate(sheets, 1)]
        items = []
        if kind == 'banner' and (self.textures or self.sounds):
            graphics, jingle = nintendo.banner(data)
            if self.textures:
                items += [self.picture(output, [image], '_'+name.lower())
                          for name, image in nintendo.Graphics(graphics).textures.items()]
            if self.sounds:
                items.append(self.sound(output, wav(*nintendo.cwav(jingle)), self.sounds))
        return items
