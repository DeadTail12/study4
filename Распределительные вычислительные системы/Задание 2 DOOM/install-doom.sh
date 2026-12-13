#!/bin/sh
# Запускать от обычного пользователя tc внутри Tiny Core Linux x86_64.
set -eu

if [ "$(id -u)" = 0 ]; then
    echo 'Запустите: sh install-doom.sh (без sudo).'
    exit 1
fi
if [ "$(uname -m)" != x86_64 ]; then
    echo 'Эта инструкция проверена на Tiny Core Linux x86_64.'
    exit 1
fi

echo '=== Установка библиотек для игры и загрузки файлов ==='
tce-load -wi sdl2 sdl2_mixer sdl2_net curl ca-certificates python3.9
echo '=== Установка инструментов сборки на текущий сеанс ==='
tce-load -wil compiletc cmake sdl2-dev sdl2_mixer-dev sdl2_net-dev

build_dir=$(mktemp -d /tmp/doom-build.XXXXXX)
game_dir="$HOME/doom"
mkdir -p "$game_dir"
cd "$build_dir"

echo '=== Загрузка Chocolate Doom 3.1.1 ==='
curl --fail --location --retry 3 \
    'https://codeload.github.com/chocolate-doom/chocolate-doom/tar.gz/refs/tags/chocolate-doom-3.1.1' \
    --output source.tar.gz
python3.9 -c 'import hashlib; from pathlib import Path; actual = hashlib.sha256(Path("source.tar.gz").read_bytes()).hexdigest(); expected = "1edcc41254bdc194beb0d33e267fae306556c4d24110a1d3d3f865717f25da23"; print("Source SHA256:", actual); assert actual == expected, "Source checksum mismatch"'
tar -xzf source.tar.gz
cd chocolate-doom-chocolate-doom-3.1.1
# В Linux SDL2main не требуется. Пакет Tiny Core не экспортирует эту цель;
# подключаем её только при наличии, сохраняя обязательную связь с SDL2.
python3.9 - <<'PY'
from pathlib import Path
path = Path('src/CMakeLists.txt')
source = path.read_text()
assert 'SDL2::SDL2main' in source, 'Unexpected CMake source layout'
path.write_text(source.replace('SDL2::SDL2main', '$<TARGET_NAME_IF_EXISTS:SDL2::SDL2main>'))
print('Applied Tiny Core SDL2main compatibility fix')
PY
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --target chocolate-doom --parallel 2
cp build/src/chocolate-doom "$game_dir/chocolate-doom"
cp COPYING.md "$game_dir/COPYING-chocolate-doom.md"

echo '=== Загрузка shareware-эпизода оригинального DOOM ==='
cd "$build_dir"
curl --fail --location --retry 3 \
    'https://youfailit.net/pub/idgames/idstuff/doom/win95/doom95.zip' \
    --output doom95.zip
python3.9 - "$game_dir" <<'PY'
import hashlib
import sys
import zipfile
from pathlib import Path

with zipfile.ZipFile('doom95.zip') as archive:
    data = archive.read('DOOM1.WAD')
    assert hashlib.md5(data).hexdigest() == 'f0cefca49926d00903cf57551d901abe', 'WAD checksum mismatch'
    target = Path(sys.argv[1])
    (target / 'doom1.wad').write_bytes(data)
    (target / 'README-doom95.txt').write_bytes(archive.read('README.TXT'))
print('DOOM1.WAD: MD5 OK, bytes:', len(data))
PY

cat > "$game_dir/play.sh" <<'SH'
#!/bin/sh
set -eu
cd "$HOME/doom"
if [ -z "${DISPLAY:-}" ]; then
    echo 'Сначала выполните startx, затем откройте Terminal и запустите sh ~/doom/play.sh.'
    exit 1
fi
export SDL_RENDER_DRIVER=software
exec ./chocolate-doom -iwad doom1.wad -window -width 640 -height 480 -nosound -nomouse "$@"
SH
chmod +x "$game_dir/play.sh" "$game_dir/chocolate-doom"

# При запуске графического рабочего стола игра откроется автоматически.
mkdir -p "$HOME/.X.d"
cat > "$HOME/.X.d/doom" <<'SH'
#!/bin/sh
"$HOME/doom/play.sh" > "$HOME/doom/game.log" 2>&1 &
SH
chmod +x "$HOME/.X.d/doom"

"$game_dir/chocolate-doom" --version
echo '=== Сохранение игры и настроек на диск ==='
filetool.sh -b
echo 'DOOM_INSTALL_OK'
echo 'Выполните startx: игра откроется вместе с рабочим столом.'
echo 'Для повторного запуска в графическом терминале: sh ~/doom/play.sh'
echo 'Исходники сборки остались в /tmp и исчезнут после перезагрузки.'
