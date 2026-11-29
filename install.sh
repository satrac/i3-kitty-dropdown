#!/usr/bin/env bash
# Install i3-kitty-dropdown for the current user. No sudo required.
set -euo pipefail

root=$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)
bin_dir=${HOME}/.local/bin
lib_dir=${HOME}/.local/lib/i3-kitty-dropdown
unit_dir=${HOME}/.config/systemd/user
enable_systemd=0

for arg in "$@"; do
    case $arg in
        --systemd) enable_systemd=1 ;;
        --no-systemd) enable_systemd=0 ;;
        -h|--help)
            cat <<EOF
Usage: ./install.sh [--systemd]

Copies the Python package into ~/.local/lib/i3-kitty-dropdown, installs
~/.local/bin/i3-kitty-dropdown, builds the native X11 tray helper, and
prints the i3 configuration snippet.  The checkout is only needed to
install or update; the installed app does not reference it.  The tray is
normally started by i3's own autostart.

  --systemd      also link and enable i3-kitty-dropdown.service
                 (only useful if your i3 session reaches
                 graphical-session.target)
  --no-systemd   do not touch systemd (default)
EOF
            exit 0
            ;;
        *)
            echo "unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

mkdir -p "$bin_dir" "$lib_dir"

backup_regular_file() {
    local path=$1
    if [[ -e $path && ! -L $path ]]; then
        local backup
        backup="${path}.bak.$(date +%Y%m%d%H%M%S)"
        mv -- "$path" "$backup"
        echo "backed up $path -> $backup"
    fi
}

backup_regular_file "$bin_dir/i3-kitty-dropdown"
backup_regular_file "$bin_dir/i3-kitty-dropdown-tray"

# Install a self-contained copy of the package under ~/.local/lib. The
# checkout may live on a network mount, or be moved/deleted later; the
# installed app must keep working from local files.
find "$lib_dir" -mindepth 1 -maxdepth 1 -type d \
    -name '.i3_kitty_dropdown.*' -exec rm -rf {} +
staging=$(mktemp -d "$lib_dir/.i3_kitty_dropdown.XXXXXX")
cp -a "$root/src/i3_kitty_dropdown/." "$staging/"
find "$staging" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$staging" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
chmod 755 "$staging"
rm -rf "$lib_dir/i3_kitty_dropdown"
mv -- "$staging" "$lib_dir/i3_kitty_dropdown"
cp -f "$root/LICENSE" "$lib_dir/LICENSE"

# Generate a local launcher that runs the installed copy. Keep it a regular
# file: never symlink into the checkout, which may be on a network mount.
cat > "$bin_dir/i3-kitty-dropdown" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$lib_dir\${PYTHONPATH:+:\$PYTHONPATH}"
export I3_KITTY_DROPDOWN_TRAY_BIN="$bin_dir/i3-kitty-dropdown-tray"
exec python3 -m i3_kitty_dropdown "\$@"
EOF
chmod 755 "$bin_dir/i3-kitty-dropdown"

tray_built=0
cc_bin=$(command -v cc || command -v gcc || true)
if [[ -n $cc_bin ]]; then
    if "$cc_bin" -std=c99 -O2 -Wall -Wextra \
        -o "$bin_dir/i3-kitty-dropdown-tray" \
        "$root/tray/i3-kitty-dropdown-tray.c" -lX11; then
        chmod 755 "$bin_dir/i3-kitty-dropdown-tray"
        tray_built=1
    else
        rm -f "$bin_dir/i3-kitty-dropdown-tray"
        echo "warning: could not build the native tray helper." >&2
        echo "         Install the X11 development headers (libx11) and retry." >&2
    fi
else
    echo "warning: no C compiler found; the native tray helper was not built." >&2
    echo "         The hotkey still works without it." >&2
fi

echo "installed:"
echo "  $lib_dir/i3_kitty_dropdown"
echo "  $bin_dir/i3-kitty-dropdown"
if [[ $tray_built -eq 1 ]]; then
    echo "  $bin_dir/i3-kitty-dropdown-tray"
fi

if [[ $enable_systemd -eq 1 ]]; then
    mkdir -p "$unit_dir"
    ln -sfn "$root/systemd/i3-kitty-dropdown.service" \
        "$unit_dir/i3-kitty-dropdown.service"
    systemctl --user daemon-reload
    systemctl --user enable --now i3-kitty-dropdown.service
    echo "  $unit_dir/i3-kitty-dropdown.service -> $root/systemd/i3-kitty-dropdown.service"
    echo "enabled i3-kitty-dropdown.service"
else
    echo "systemd unit not enabled (use --systemd if you want it)."
fi

if ! command -v kitty >/dev/null 2>&1; then
    echo "warning: kitty not found in PATH" >&2
fi
if ! command -v i3-msg >/dev/null 2>&1; then
    echo "warning: i3-msg not found in PATH" >&2
fi
if [[ $tray_built -eq 1 ]] && ! command -v rofi >/dev/null 2>&1 \
        && ! command -v dmenu >/dev/null 2>&1; then
    echo "note: neither rofi nor dmenu is installed; right-click will toggle" >&2
    echo "      the dropdown instead of opening the tray menu." >&2
fi

cat <<EOF

Next steps (add to ~/.config/i3/config, or an included file):

  # Start the XEmbed tray icon when i3 starts.
  exec --no-startup-id $bin_dir/i3-kitty-dropdown --tray

  # Toggle the dropdown (SUPER+F12 in the niri setup).
  bindsym \$mod+F12 exec --no-startup-id $bin_dir/i3-kitty-dropdown --toggle

  # Float it immediately, before the script can place it.
  for_window [class="^kitty-dropdown\$"] floating enable, border pixel 2

Then reload i3:  i3-msg reload

Logs: \${XDG_STATE_HOME:-\$HOME/.local/state}/i3-kitty-dropdown/
EOF
