# i3-kitty-dropdown

A tray-aware dropdown terminal for [i3](https://i3wm.org/) and
[kitty](https://sw.kovidgoyal.net/kitty/), adapted from
[niri-kitty-dropdown](https://github.com/satrac/niri-kitty-dropdown).

The kitty process runs as a hidden single-instance server. Showing and hiding
uses kitty's own remote control (`resize-os-window`), so the window disappears
completely from i3's window list — no scratchpad, no parked window, and the
shell state survives. A small native X11 tray icon (XEmbed, hosted by i3bar)
toggles the dropdown and exposes a menu.

```
SUPER+F12 / tray click  ->  show on the focused output (floating, 100% x 85%)
SUPER+F12 / tray click  ->  hide (kitty unmaps its own window)
```

## Why an i3 version?

niri-kitty-dropdown uses niri's IPC to float, move and size the window. This
version replaces that layer with i3's IPC (`i3-msg`) and replaces the Qt tray
with a small C X11/XEmbed helper. That is the native protocol i3bar speaks, so
there is no Qt, no D-Bus, no StatusNotifierItem and no `snixembed` in the tray
path. The kitty hide/show mechanism is unchanged.

## Requirements

- Linux, i3 4.20+ (tested with 4.25), kitty (tested with 0.51.1)
- Python 3.10+
- A C compiler and X11 development headers for the tray helper
  (`base-devel` + `libx11` on Arch, `build-essential` + `libx11-dev` on Debian)
- i3bar with a tray, for example:

  ```i3config
  bar {
      tray_output primary
      ...
  }
  ```

  The tray is optional. Without a compiler or the X11 headers the helper is
  not built, but the hotkey/CLI still works.
- `kitty` remote control is enabled **for this instance only** via the
  per-instance `allow_remote_control=socket` option; no global config change is
  needed.

## Install

```sh
git clone https://github.com/satrac/i3-kitty-dropdown.git
cd i3-kitty-dropdown
./install.sh
```

`install.sh` copies the Python package to
`~/.local/lib/i3-kitty-dropdown/i3_kitty_dropdown`, writes the launcher
`~/.local/bin/i3-kitty-dropdown`, and compiles the native tray helper to
`~/.local/bin/i3-kitty-dropdown-tray`. The package does not need to be
pip-installed, and the installed app does not reference the checkout — the
source tree may live on a network mount, be moved, or be removed after
installation. Re-run `install.sh` to update the installed copy.

The source-tree wrappers in `bin/` run against the checkout directly and are
only useful while developing. The installer does not edit your i3
configuration; it prints the snippet below.

`--systemd` additionally links and enables the optional user unit. The normal
i3 setup starts the tray from i3's own autostart, so systemd is not required.

## i3 configuration

Add these lines to `~/.config/i3/config` (or an included file):

```i3config
# Start the native XEmbed tray icon at login. No Qt, D-Bus or snixembed is
# involved; i3bar hosts the icon directly.
exec --no-startup-id ~/.local/bin/i3-kitty-dropdown --tray

# Toggle the dropdown. The niri setup uses SUPER+F12; pick whatever is free
# in your i3 config.
bindsym $mod+F12 exec --no-startup-id ~/.local/bin/i3-kitty-dropdown --toggle

# Float it as soon as it maps, so it never flashes as a tiled window.
for_window [class="^kitty-dropdown$"] floating enable, border pixel 2
```

Then reload i3:

```sh
i3-msg reload
```

The `for_window` rule is optional but recommended. The script also floats the
window itself before placing it.

## Usage

```sh
i3-kitty-dropdown --toggle          # toggle (hotkey)
i3-kitty-dropdown --show            # show, place, focus
i3-kitty-dropdown --hide            # hide
i3-kitty-dropdown --status          # visible | hidden | stopped
i3-kitty-dropdown --close-terminal  # close the shell and the kitty server
i3-kitty-dropdown --tray            # run the native XEmbed tray helper
i3-kitty-dropdown                   # same as --tray
```

Tray menu (right-click, via rofi or dmenu):

- **Toggle dropdown** — show/hide the dropdown
- **Close terminal** — closes the shell and the hidden kitty server
- **Quit tray** — hides the dropdown and stops the tray process; the hidden
  kitty server stays, so the next launch restores the same shell

Left-click or middle-click the tray icon to toggle. The icon shows a green dot
when the dropdown is visible, gray when hidden, and amber when no terminal is
running.

### Toggle behaviour

- Hidden / no terminal -> show on the focused workspace and focus it.
- Visible on the focused workspace, focused -> hide.
- Visible on the focused workspace but behind another window -> focus it.
- Visible on another workspace -> move it to the focused workspace and focus it.

### Single monitor / HiDPI

Placement uses the focused workspace's rect, so it behaves the same on a
laptop with one display. HiDPI coordinates are still X pixels: on the 2736x1824
internal panel with a 41px i3bar, 85% gives a 2736x1516 dropdown. Lower
`I3_KITTY_DROPDOWN_PERCENT` if that feels too tall. The tray is optional — the
hotkey works without a tray.

### Lightweight tray

The tray is one small C binary, not a Qt application. It docks through XEmbed
and derives the status dot directly from the X11 window tree, so it does not
poll Python or `i3-msg`. It sits at about 3 MB RSS (the Qt tray it replaced was
around 109 MB); the only other long-lived process is the hidden kitty server,
which is the terminal itself.

Set `I3_KITTY_DROPDOWN_NO_TRAY=1` to run the hotkey-only dropdown with no tray
process at all.

## How it works

1. The CLI checks whether a `kitty-dropdown` window exists in i3's tree, and
   whether the hidden kitty server has a terminal. The native tray helper
   independently sees the same window through X11: viewable = visible,
   present-but-unmapped = hidden, absent = stopped.
2. On show, it starts this hidden kitty server if needed:

   ```sh
   kitty --single-instance --instance-group i3-kitty-dropdown \
         --class kitty-dropdown --name kitty-dropdown \
         --start-as=hidden \
         -o allow_remote_control=socket \
         --listen-on unix:$XDG_RUNTIME_DIR/i3-kitty-dropdown.sock
   ```

3. It creates a terminal with `kitty @ launch --type=os-window`, shows the OS
   window with `kitty @ resize-os-window --action=show --match all`, and then
   uses i3 IPC to move the window to the focused workspace, float it, size it,
   and focus it. The geometry comes from the focused workspace's rect, so it
   automatically excludes i3bar and works on any output.
4. On hide, `kitty @ resize-os-window --action=hide --match all` unmaps the
   window. The kitty process and shell keep running.
5. The native tray helper docks into i3bar with `_NET_SYSTEM_TRAY_REQUEST_DOCK`,
   scans the X11 window tree once per second to update its status dot, and
   spawns the CLI on click. No Python process sits between clicks.

Logs: `~/.local/state/i3-kitty-dropdown/tray.log` and `kitty.log` (written by
the CLI). Tray helper errors go to its stderr, normally the i3 session log.

## Environment

- `I3_KITTY_DROPDOWN_PERCENT` — height percentage (default `85`, clamped 10–100)
- `I3_KITTY_DROPDOWN_POSITION` — `top` or `bottom` (default `top`)
- `I3_KITTY_DROPDOWN_BORDER` — border width in pixels (default `2`; `0` disables)
- `I3_KITTY_DROPDOWN_MARGIN` — inset from the workspace edges in pixels
  (default `0`)
- `I3_KITTY_DROPDOWN_NO_TRAY` — set to a non-empty value to skip the tray
  entirely (hotkey-only, useful on a minimal laptop)
- `I3_KITTY_DROPDOWN_TRAY_BIN` — explicit path to the native tray helper
- `I3_KITTY_DROPDOWN_CLI` — path the tray helper should execute (normally
  derived from its own location)

`KITTY_DROPDOWN_PERCENT` is also accepted as a fallback for parity with
niri-kitty-dropdown.

## Uninstall

```sh
systemctl --user disable --now i3-kitty-dropdown.service 2>/dev/null || true
rm -f ~/.config/systemd/user/i3-kitty-dropdown.service \
      ~/.local/bin/i3-kitty-dropdown \
      ~/.local/bin/i3-kitty-dropdown-tray
rm -rf ~/.local/lib/i3-kitty-dropdown
systemctl --user daemon-reload
```

Remove the three i3 configuration lines, then `i3-msg reload`.

## Caveats

- Hiding is a kitty feature; other terminals are not supported.
- i3 must be the running window manager; the placement code uses `i3-msg`.
- The tray icon requires i3bar's XEmbed tray. The CLI/hotkey does not; if the
  helper is not built, everything except the icon still works.
- The tray menu needs `rofi` or `dmenu`; without either, right-click toggles.
- The current kitty window gets a new i3 container id each time it is shown;
  the app always re-discovers it by its `kitty-dropdown` WM_CLASS.
- If i3 is restarted, the hidden kitty server survives. If the X session ends,
  kitty is killed with the rest of the session and the next launch starts a
  fresh shell.

## License

MIT. See [LICENSE](LICENSE).
