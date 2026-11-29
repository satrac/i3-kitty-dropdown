#!/usr/bin/env bash
# Install i3-kitty-dropdown for the current user. No sudo required.
set -euo pipefail

root=$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)
bin_dir=${HOME}/.local/bin
unit_dir=${HOME}/.config/systemd/user
enable_systemd=0

for arg in "$@"; do
    case $arg in
        --systemd) enable_systemd=1 ;;
        --no-systemd) enable_systemd=0 ;;
        -h|--help)
            cat <<EOF
Usage: ./install.sh [--systemd]

Installs ~/.local/bin/i3-kitty-dropdown and prints the i3 configuration
snippet.  The tray is normally started by i3's own autostart.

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

mkdir -p "$bin_dir"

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

# Generate a local launcher instead of symlinking into the source tree. This
# keeps the i3/systemd entry points on the local filesystem (important when
# the project lives on a network mount) and lets the source tree move freely.
cat > "$bin_dir/i3-kitty-dropdown" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$root/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m i3_kitty_dropdown "\$@"
EOF
chmod 755 "$bin_dir/i3-kitty-dropdown"

echo "installed:"
echo "  $bin_dir/i3-kitty-dropdown"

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
if ! python3 -c 'import PySide6' >/dev/null 2>&1; then
    echo "warning: PySide6 is not importable; the tray mode will not work." >&2
    echo "         Install python-pyside6 (Arch) or PySide6 via pip." >&2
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
