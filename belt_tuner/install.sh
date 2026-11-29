#!/bin/bash
# Link the belt tuner into Klipper/Kalico and Moonraker. Edits no config:
# it prints the two sections to add. Run again after moving this folder.
#   KLIPPER_DIR=~/klipper MOONRAKER_DIR=~/moonraker ./install.sh
#   ./install.sh --uninstall
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

klipper="${KLIPPER_DIR:-}"
if [ -z "$klipper" ]; then
    for d in "$HOME/klipper" "$HOME/kalico"; do
        [ -d "$d/klippy" ] && klipper="$d" && break
    done
fi
moonraker="${MOONRAKER_DIR:-$HOME/moonraker}"
[ -n "$klipper" ] && [ -d "$klipper/klippy" ] || { echo "Klipper not found; set KLIPPER_DIR" >&2; exit 1; }
[ -d "$moonraker/moonraker/components" ] || { echo "Moonraker not found; set MOONRAKER_DIR" >&2; exit 1; }

# Kalico keeps third-party modules in klippy/plugins (already git-ignored)
if [ -f "$klipper/klippy/plugins/__init__.py" ]; then
    kdest="$klipper/klippy/plugins"
else
    kdest="$klipper/klippy/extras"
fi
mdest="$moonraker/moonraker/components"

if [ "${1:-}" = "--uninstall" ]; then
    rm -fv "$kdest/belt_tuner.py" "$mdest/belt_tuner_web.py"
    echo "Now remove [belt_tuner] from printer.cfg and [belt_tuner_web] from moonraker.conf, then restart both."
    exit 0
fi

"${KLIPPY_PYTHON:-$HOME/klippy-env/bin/python}" -c "import numpy" 2>/dev/null \
    || echo "WARNING: numpy is missing from Klipper's Python: ~/klippy-env/bin/pip install numpy"

ln -sfv "$here/belt_tuner.py" "$kdest/belt_tuner.py"
ln -sfv "$here/moonraker/belt_tuner_web.py" "$mdest/belt_tuner_web.py"
# keep the links out of 'git status' so the update manager stays happy
for pair in "$klipper:klippy/extras/belt_tuner.py" "$moonraker:moonraker/components/belt_tuner_web.py"; do
    repo="${pair%%:*}"; path="${pair#*:}"
    if [ -d "$repo/.git" ] && ! grep -qxF "$path" "$repo/.git/info/exclude" 2>/dev/null; then
        mkdir -p "$repo/.git/info" && echo "$path" >> "$repo/.git/info/exclude"
    fi
done

cat <<MSG

Linked. Add to printer.cfg:

    [belt_tuner]

and to moonraker.conf:

    [belt_tuner_web]

then:  sudo systemctl restart klipper moonraker
The page is at  http://<printer>/server/belt_tuner
MSG
