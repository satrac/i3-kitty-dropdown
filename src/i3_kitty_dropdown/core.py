"""Core logic for i3-kitty-dropdown.

This module intentionally has no Qt imports, so the CLI can toggle the
dropdown without starting a graphical toolkit.

The kitty server runs hidden and single-instance.  Showing and hiding uses
kitty's own remote control, so the window disappears from i3 completely and
the shell keeps running.  Placement is done through i3's IPC with i3-msg.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterator

APP_ID = "kitty-dropdown"
INSTANCE_GROUP = "i3-kitty-dropdown"
DEFAULT_PERCENT = 85
DEFAULT_POSITION = "top"
DEFAULT_BORDER = 2
DEFAULT_MARGIN = 0
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
STATE_DIR = Path(
    os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))
) / "i3-kitty-dropdown"
SOCKET = RUNTIME_DIR / "i3-kitty-dropdown.sock"
TOGGLE_LOCK = RUNTIME_DIR / "i3-kitty-dropdown-toggle.lock"
TRAY_LOCK = RUNTIME_DIR / "i3-kitty-dropdown-tray.lock"
LOG_FILE = STATE_DIR / "tray.log"
KITTY_LOG = STATE_DIR / "kitty.log"


def clamp_percent(value: str | int | None, default: int = DEFAULT_PERCENT) -> int:
    """Clamp the dropdown height percentage to a sane range."""
    try:
        number = int(value) if value is not None else default
    except (TypeError, ValueError):
        number = default
    return max(10, min(100, number))


def normalize_position(value: str | None, default: str = DEFAULT_POSITION) -> str:
    """Return the dropdown edge: ``top`` or ``bottom``."""
    candidate = (value or "").strip().lower()
    return candidate if candidate in ("top", "bottom") else default


def env_int(
    name: str,
    default: int,
    *,
    minimum: int = 0,
    maximum: int = 1000,
) -> int:
    raw = os.environ.get(name)
    try:
        value = int(raw) if raw is not None else default
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


PERCENT = clamp_percent(
    os.environ.get("I3_KITTY_DROPDOWN_PERCENT")
    or os.environ.get("KITTY_DROPDOWN_PERCENT")
)
POSITION = normalize_position(os.environ.get("I3_KITTY_DROPDOWN_POSITION"))
BORDER = env_int("I3_KITTY_DROPDOWN_BORDER", DEFAULT_BORDER, maximum=20)
MARGIN = env_int("I3_KITTY_DROPDOWN_MARGIN", DEFAULT_MARGIN, maximum=500)


def log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
    try:
        print(line, file=sys.stderr, flush=True)
    except OSError:
        pass
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def _run(
    argv: list[str], *, timeout: float = 3.0, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout, check=False, env=env
    )


def _x11_env() -> dict[str, str]:
    """Force X11 for kitty even if the caller inherited a Wayland display."""
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    return env


def _detail(proc: subprocess.CompletedProcess[str]) -> str:
    return proc.stderr.strip() or proc.stdout.strip() or "unknown error"


def i3_json(*args: str) -> Any:
    """Run ``i3-msg -t <args>`` and return the decoded JSON reply."""
    proc = _run(["i3-msg", "-t", *args])
    if proc.returncode != 0:
        raise RuntimeError(f"i3-msg -t {' '.join(args)}: {_detail(proc)}")
    try:
        return json.loads(proc.stdout or "null")
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"invalid JSON from i3-msg -t {' '.join(args)}: {exc}"
        ) from exc


def i3_command(command: str) -> None:
    """Run one i3 command and raise if i3 reports a failure."""
    proc = _run(["i3-msg", command])
    if proc.returncode != 0:
        raise RuntimeError(f"i3-msg {command!r}: {_detail(proc)}")
    try:
        replies = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return
    if not isinstance(replies, list):
        replies = [replies]
    for reply in replies:
        if isinstance(reply, dict) and reply.get("success") is False:
            raise RuntimeError(
                f"i3 command failed: {command}: "
                f"{reply.get('error') or 'unknown error'}"
            )


def require_i3() -> None:
    """Fail before starting kitty if this is not an i3 session."""
    try:
        i3_json("get_version")
    except Exception as exc:
        raise RuntimeError(f"i3 is not reachable (is i3 running?): {exc}") from exc


def iter_tree(
    node: dict[str, Any],
    workspace: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
) -> Iterator[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]]:
    """Walk an i3 tree, including floating nodes, tracking workspace/output."""
    node_type = node.get("type")
    if node_type == "workspace":
        workspace = node
    elif node_type == "output":
        output = node

    yield node, workspace, output

    for key in ("nodes", "floating_nodes"):
        for child in node.get(key) or []:
            if isinstance(child, dict):
                yield from iter_tree(child, workspace, output)


def window_matches(node: dict[str, Any]) -> bool:
    props = node.get("window_properties") or {}
    return (
        props.get("class") == APP_ID
        or props.get("instance") == APP_ID
        or node.get("app_id") == APP_ID
    )


def find_window_in_tree(tree: Any) -> dict[str, Any] | None:
    """Return the first dropdown window found in an i3 get_tree reply."""
    if not isinstance(tree, dict):
        return None
    for node, workspace, output in iter_tree(tree):
        if node.get("window") and window_matches(node):
            return {"node": node, "workspace": workspace, "output": output}
    return None


def find_window() -> dict[str, Any] | None:
    return find_window_in_tree(i3_json("get_tree"))


def focused_workspace() -> dict[str, Any]:
    workspaces = i3_json("get_workspaces")
    if isinstance(workspaces, list):
        for workspace in workspaces:
            if isinstance(workspace, dict) and workspace.get("focused"):
                return workspace
    raise RuntimeError("no focused i3 workspace")


def compute_geometry(
    rect: dict[str, Any],
    percent: int = PERCENT,
    position: str = POSITION,
    margin: int = MARGIN,
) -> tuple[int, int, int, int]:
    """Return ``(x, y, width, height)`` in global pixels for a workspace rect."""
    x = int(rect.get("x") or 0) + margin
    y = int(rect.get("y") or 0) + margin
    width = max(1, int(rect.get("width") or 0) - 2 * margin)
    available = max(1, int(rect.get("height") or 0) - 2 * margin)
    height = max(1, min(available, int(round(available * percent / 100))))
    if position == "bottom":
        y += available - height
    return x, y, width, height


def quote_i3(value: str) -> str:
    """Quote a workspace name for the i3 command parser."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def border_spec(border: int = BORDER) -> str:
    return f"pixel {border}" if border > 0 else "none"


def place_window(info: dict[str, Any]) -> None:
    """Float, size, move and focus the dropdown on the focused workspace."""
    node = info.get("node") or {}
    con_id = node.get("id")
    if con_id is None:
        raise RuntimeError("dropdown window has no i3 container id")

    workspace = focused_workspace()
    name = str(workspace.get("name") or "")
    x, y, width, height = compute_geometry(workspace.get("rect") or {})
    criteria = f"[con_id={con_id}]"

    commands = (
        f"{criteria} move container to workspace {quote_i3(name)}",
        f"{criteria} floating enable",
        f"{criteria} border {border_spec()}",
        f"{criteria} move position {x}px {y}px",
        f"{criteria} resize set {width}px {height}px",
        f"{criteria} focus",
    )
    for command in commands:
        i3_command(command)

    log(
        f"placed dropdown window {con_id} on workspace {name!r} "
        f"({width}x{height}+{x}+{y})"
    )


def wait_for_window(timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            window = find_window()
        except Exception as exc:
            window = None
            last_error = exc
        if window:
            return window
        time.sleep(0.1)
    detail = f": {last_error}" if last_error else ""
    raise RuntimeError(f"dropdown window did not appear in i3{detail}")


def kitty_remote(*args: str, timeout: float = 3.0) -> subprocess.CompletedProcess[str]:
    return _run(
        ["kitty", "@", "--to", f"unix:{SOCKET}", *args],
        timeout=timeout,
        env=_x11_env(),
    )


def server_alive() -> bool:
    if not SOCKET.exists():
        return False
    try:
        return kitty_remote("ls", timeout=1.0).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def kitty_ls() -> Any | None:
    try:
        proc = kitty_remote("ls", timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def has_terminal(data: Any) -> bool:
    """Return True if kitty's JSON listing contains a terminal window."""
    if not isinstance(data, list):
        return False
    for os_window in data:
        if not isinstance(os_window, dict):
            continue
        for tab in os_window.get("tabs") or []:
            if isinstance(tab, dict) and tab.get("windows"):
                return True
    return False


def _kitty_log_tail(lines: int = 15) -> str:
    try:
        content = KITTY_LOG.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def ensure_server() -> None:
    """Start the hidden kitty server if it is not already running."""
    if server_alive():
        return

    if SOCKET.exists():
        try:
            SOCKET.unlink()
        except OSError as exc:
            log(f"could not remove stale kitty socket {SOCKET}: {exc}")

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    command = [
        "kitty",
        "--single-instance",
        "--instance-group",
        INSTANCE_GROUP,
        "--class",
        APP_ID,
        "--name",
        APP_ID,
        "--start-as=hidden",
        "-o",
        "allow_remote_control=socket",
        "--listen-on",
        f"unix:{SOCKET}",
    ]
    log("starting hidden kitty server")
    try:
        with KITTY_LOG.open("ab") as kitty_log:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=kitty_log,
                stderr=kitty_log,
                start_new_session=True,
                close_fds=True,
                env=_x11_env(),
            )
    except OSError as exc:
        raise RuntimeError(f"could not start kitty: {exc}") from exc

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if server_alive():
            return
        time.sleep(0.1)

    tail = _kitty_log_tail()
    detail = f"; kitty log tail:\n{tail}" if tail else ""
    raise RuntimeError(f"kitty server did not start within 5s{detail}")


def _spawn_kitty_client() -> None:
    """Create a window in the existing hidden kitty instance."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    command = [
        "kitty",
        "--single-instance",
        "--instance-group",
        INSTANCE_GROUP,
        "--class",
        APP_ID,
        "--name",
        APP_ID,
    ]
    with KITTY_LOG.open("ab") as kitty_log:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=kitty_log,
            stderr=kitty_log,
            start_new_session=True,
            close_fds=True,
            env=_x11_env(),
        )


def ensure_window() -> None:
    """Make sure at least one terminal window exists in the kitty server."""
    if has_terminal(kitty_ls()):
        return

    log("creating kitty window")
    proc = kitty_remote("launch", "--type=os-window", timeout=5.0)
    if proc.returncode != 0:
        log(f"kitty launch failed ({_detail(proc)}); trying a kitty client")
        _spawn_kitty_client()

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if has_terminal(kitty_ls()):
            return
        time.sleep(0.1)
    raise RuntimeError("kitty window did not appear")


def show() -> None:
    require_i3()
    ensure_server()
    ensure_window()

    proc = kitty_remote(
        "resize-os-window", "--action=show", "--match", "all", timeout=3.0
    )
    if proc.returncode != 0:
        raise RuntimeError(f"could not show kitty window: {_detail(proc)}")

    # Float early so i3 does not briefly tile the window before we place it.
    try:
        i3_command(f'[class="^{APP_ID}$"] floating enable')
    except Exception as exc:
        log(f"could not pre-float dropdown: {exc}")

    place_window(wait_for_window(5.0))


def hide() -> None:
    if not server_alive():
        return
    if not has_terminal(kitty_ls()):
        return

    proc = kitty_remote(
        "resize-os-window", "--action=hide", "--match", "all", timeout=3.0
    )
    if proc.returncode != 0:
        raise RuntimeError(f"could not hide kitty window: {_detail(proc)}")

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            if find_window() is None:
                break
        except Exception:
            break
        time.sleep(0.05)
    log("hid dropdown")


def toggle() -> None:
    window = find_window()
    if window is None:
        show()
        return

    workspace = window.get("workspace") or {}
    node = window.get("node") or {}
    focused = focused_workspace()

    if workspace.get("name") == focused.get("name") and node.get("focused"):
        hide()
    else:
        # Visible on another workspace, or on this workspace but behind
        # another window: bring it here and focus it.
        place_window(window)


def kitty_server_pids() -> list[int]:
    """Find the hidden kitty server belonging to this application."""
    pids: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text(encoding="utf-8").strip() != "kitty":
                continue
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if "--start-as=hidden" not in argv:
            continue
        group = None
        for index, arg in enumerate(argv):
            if arg == "--instance-group" and index + 1 < len(argv):
                group = argv[index + 1]
            elif arg.startswith("--instance-group="):
                group = arg.split("=", 1)[1]
        if group == INSTANCE_GROUP:
            pids.append(int(entry.name))
    return pids


def close_terminal() -> None:
    if server_alive():
        proc = kitty_remote("close-window", "--match", "all", timeout=3.0)
        if proc.returncode != 0:
            log(f"kitty close-window failed: {_detail(proc)}")
    time.sleep(0.2)
    for pid in kitty_server_pids():
        try:
            os.kill(pid, signal.SIGTERM)
            log(f"stopped kitty server pid {pid}")
        except OSError:
            pass


def acquire_lock(path: Path, *, quiet: bool = False) -> int | None:
    """Acquire a non-blocking exclusive flock. Returns the fd or None."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        if not quiet:
            log(f"cannot open lock {path}: {exc}")
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        return None


def tray_service_running() -> bool:
    fd = acquire_lock(TRAY_LOCK, quiet=True)
    if fd is None:
        return True
    os.close(fd)
    return False


def tray_binary() -> str | None:
    """Locate the native X11 XEmbed tray helper."""
    override = os.environ.get("I3_KITTY_DROPDOWN_TRAY_BIN")
    if override and os.access(override, os.X_OK):
        return override

    found = shutil.which("i3-kitty-dropdown-tray")
    if found:
        return found

    candidate = Path(sys.argv[0]).resolve().with_name("i3-kitty-dropdown-tray")
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)

    # Source checkout after `make -C tray`.
    project_tray = (
        Path(__file__).resolve().parents[2] / "tray" / "i3-kitty-dropdown-tray"
    )
    if project_tray.is_file() and os.access(project_tray, os.X_OK):
        return str(project_tray)
    return None


def ensure_tray_running() -> None:
    """Start the native tray helper if it is not already running."""
    if os.environ.get("I3_KITTY_DROPDOWN_NO_TRAY"):
        return
    if tray_service_running():
        return
    if not os.environ.get("DISPLAY"):
        return

    path = tray_binary()
    if not path:
        log("native tray helper not found; hotkey-only mode")
        return

    try:
        subprocess.Popen(
            [path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        log("started native tray helper")
    except OSError as exc:
        log(f"could not start tray helper: {exc}")


def current_state() -> str:
    """Return ``visible``, ``hidden`` or ``stopped``."""
    try:
        if find_window() is not None:
            return "visible"
    except Exception:
        return "stopped"

    if has_terminal(kitty_ls()):
        return "hidden"
    return "stopped"
