#!/bin/sh
# Runs the GUI tests in a headless sway session, so that no window
# appears on your screen. Skips (exit 0) if sway is not installed.
set -e
command -v sway >/dev/null 2>&1 || { echo "sway not installed: GUI tests skipped"; exit 0; }
rt=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
before=$(ls "$rt" | grep -E '^wayland-[0-9]+$' || true)
cfg=$(mktemp)
printf 'output HEADLESS-1 resolution 1200x800\n' > "$cfg"
env -u WAYLAND_DISPLAY -u DISPLAY -u SWAYSOCK XDG_RUNTIME_DIR="$rt" \
    WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman \
    sway -c "$cfg" >/dev/null 2>&1 &
pid=$!
trap 'kill $pid 2>/dev/null; rm -f "$cfg"' EXIT
wd=
for _ in $(seq 50); do
    wd=$(ls "$rt" | grep -E '^wayland-[0-9]+$' | grep -vxF "$before" | head -n1 || true)
    [ -n "$wd" ] && break
    sleep 0.1
done
[ -n "$wd" ] || { echo "headless sway did not start"; exit 1; }
WAYLAND_DISPLAY=$wd XDG_RUNTIME_DIR="$rt" GDK_BACKEND=wayland DDRESCUEMAP_GUI_TESTS=1 \
    python3 -W ignore::DeprecationWarning -m unittest -v ${GUI_TEST_ARGS:-tests.test_gui}
