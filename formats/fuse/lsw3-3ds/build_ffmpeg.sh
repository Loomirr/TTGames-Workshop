#!/usr/bin/env bash
# Builds the small FFmpeg bundled with the extractor, from an MSYS2 UCRT64 shell:
#   pacman -S make diffutils tar xz pkgconf mingw-w64-ucrt-x86_64-{gcc,nasm,pkgconf,x264,lame,libvorbis}
#   ./build_ffmpeg.sh ffmpeg-7.1.1.tar.xz
# Source: https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz
set -euo pipefail
source=$(realpath "$1")
echo "733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1  $source" | sha256sum -c -
rm -rf /build && mkdir /build && cd /build
tar xf "$source" --strip-components=1
./configure --prefix=/build/out --enable-gpl --enable-version3 --disable-everything \
  --disable-autodetect --disable-network --disable-doc --disable-debug --disable-ffplay \
  --disable-ffprobe --disable-avdevice --enable-small --disable-shared --enable-static \
  --pkg-config-flags=--static --extra-ldflags='-static -s' --extra-libs='-lmpg123 -lshlwapi -lstdc++' \
  --enable-libx264 --enable-libmp3lame --enable-libvorbis \
  --enable-demuxer=moflex,wav,rawvideo \
  --enable-decoder=mobiclip,fastaudio,adpcm_ima_moflex,pcm_s16le,rawvideo \
  --enable-encoder=libx264,aac,libmp3lame,libvorbis,mjpeg,pcm_s16le \
  --enable-muxer=mp4,mp3,ogg,wav,image2 --enable-protocol=file,pipe \
  --enable-filter=select,setpts,tile,scale,format,null,anull,aresample,aformat
make -j"$(nproc)" ffmpeg.exe
# Everything package_extractor.py needs, licenses included.
mkdir -p out/licenses
cp ffmpeg.exe out/
cp COPYING.* LICENSE.md out/licenses/
for part in libogg mpg123 gcc winpthreads crt; do
  for file in /ucrt64/share/licenses/$part/*; do cp "$file" "out/licenses/$part $(basename "$file")"; done
done
pacman -Q | grep -E 'x264|lame|mpg123|libvorbis|libogg' > out/versions.txt