/*
 * i3-kitty-dropdown-tray.c - native X11/XEmbed tray icon.
 *
 * Docks a small window into the freedesktop system tray (XEmbed /
 * _NET_SYSTEM_TRAY_REQUEST_DOCK, hosted by i3bar).  No Qt, no D-Bus, no
 * StatusNotifierItem, no snixembed.
 *
 * Left/middle click toggles the dropdown.  Right click opens a small
 * rofi/dmenu menu.  The status dot is derived directly from X11:
 *
 *   green  -> viewable window with WM_CLASS=kitty-dropdown
 *   gray   -> window exists but is unmapped (kitty hid it)
 *   amber  -> no such window (terminal stopped)
 *
 * Build: make
 */
#define _DEFAULT_SOURCE

#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/select.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define SYSTEM_TRAY_REQUEST_DOCK 0
#define XEMBED_MAPPED (1L << 0)

#define APP_CLASS "kitty-dropdown"
#define TRAY_NAME "i3-kitty-dropdown-tray"
#define TRAY_CLASS "I3KittyDropdown"
#define CLI_NAME "i3-kitty-dropdown"
#define LOCK_NAME "i3-kitty-dropdown-tray.lock"

enum {
    STATE_STOPPED = 0,
    STATE_HIDDEN = 1,
    STATE_VISIBLE = 2
};

static Display *dpy;
static int screen;
static Window win;
static GC gc;
static Pixmap buf;
static int buf_w, buf_h;
static int win_w = 22, win_h = 22;
static Atom xembed_info, net_op, net_tray_s0;
static int state = STATE_STOPPED;
static int lock_fd = -1;

static const unsigned long color_bg = 0x1f2430;
static const unsigned long color_border = 0x3a4252;
static const unsigned long color_fg = 0xf3f4f6;
static const unsigned long color_visible = 0x22c55e;
static const unsigned long color_hidden = 0x94a3b8;
static const unsigned long color_stopped = 0xf59e0b;

static int xerr_handler(Display *d, XErrorEvent *e)
{
    char msg[256];

    if (XGetErrorText(d, e->error_code, msg, sizeof(msg)) != 0)
        snprintf(msg, sizeof(msg), "X error %d", e->error_code);
    if (e->error_code != BadDrawable && e->error_code != BadWindow &&
        e->error_code != BadMatch && e->error_code != BadAccess)
        fprintf(stderr, TRAY_NAME ": %s (ignored)\n", msg);
    return 0;
}

static int acquire_single_instance(void)
{
    char path[PATH_MAX];
    const char *runtime = getenv("XDG_RUNTIME_DIR");
    int fd;

    if (runtime && *runtime)
        snprintf(path, sizeof(path), "%s/%s", runtime, LOCK_NAME);
    else
        snprintf(path, sizeof(path), "/tmp/%s", LOCK_NAME);

    fd = open(path, O_CREAT | O_RDWR, 0600);
    if (fd < 0) {
        fprintf(stderr, TRAY_NAME ": cannot open lock %s: %s\n",
                path, strerror(errno));
        return 1;
    }
    if (flock(fd, LOCK_EX | LOCK_NB) != 0) {
        close(fd);
        return 0;
    }
    lock_fd = fd;
    return 1;
}

static const char *cli_path(void)
{
    static char path[PATH_MAX];
    const char *env = getenv("I3_KITTY_DROPDOWN_CLI");

    if (env && *env)
        return env;

    ssize_t n = readlink("/proc/self/exe", path, sizeof(path) - 1);
    if (n > 0) {
        char *slash;
        path[n] = '\0';
        slash = strrchr(path, '/');
        if (slash) {
            size_t room = sizeof(path) - (size_t)(slash + 1 - path);
            snprintf(slash + 1, room, "%s", CLI_NAME);
            if (access(path, X_OK) == 0)
                return path;
        }
    }
    snprintf(path, sizeof(path), "%s", CLI_NAME);
    return path;
}

static void spawn_cli(const char *arg)
{
    const char *cli = cli_path();
    pid_t pid = fork();

    if (pid < 0) {
        perror(TRAY_NAME ": fork");
        return;
    }
    if (pid == 0) {
        setsid();
        if (strchr(cli, '/'))
            execl(cli, cli, arg, (char *)NULL);
        else
            execlp(cli, cli, arg, (char *)NULL);
        _exit(127);
    }
}

/* Run rofi/dmenu with three actions.  Returns 1 when the tray should quit. */
static int show_menu(void)
{
    int in_pipe[2];
    int out_pipe[2];
    pid_t pid;
    char line[128] = {0};
    const char *items = "Toggle dropdown\nClose terminal\nQuit tray\n";
    ssize_t ignored;
    int status = 0;
    FILE *fp;

    if (pipe(in_pipe) != 0)
        return 0;
    if (pipe(out_pipe) != 0) {
        close(in_pipe[0]);
        close(in_pipe[1]);
        return 0;
    }

    pid = fork();
    if (pid < 0) {
        close(in_pipe[0]);
        close(in_pipe[1]);
        close(out_pipe[0]);
        close(out_pipe[1]);
        return 0;
    }
    if (pid == 0) {
        if (dup2(in_pipe[0], STDIN_FILENO) < 0 ||
            dup2(out_pipe[1], STDOUT_FILENO) < 0)
            _exit(127);
        close(in_pipe[0]);
        close(in_pipe[1]);
        close(out_pipe[0]);
        close(out_pipe[1]);
        execlp("rofi", "rofi", "-dmenu", "-i", "-p", "i3-kitty-dropdown",
               (char *)NULL);
        execlp("dmenu", "dmenu", "-i", "-p", "i3-kitty-dropdown",
               (char *)NULL);
        _exit(127);
    }

    close(in_pipe[0]);
    close(out_pipe[1]);
    ignored = write(in_pipe[1], items, strlen(items));
    (void)ignored;
    close(in_pipe[1]);

    fp = fdopen(out_pipe[0], "r");
    if (fp) {
        if (!fgets(line, sizeof(line), fp))
            line[0] = '\0';
        fclose(fp);
    } else {
        close(out_pipe[0]);
    }

    while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
        ;

    line[strcspn(line, "\r\n")] = '\0';
    if (strcmp(line, "Close terminal") == 0) {
        spawn_cli("--close-terminal");
        return 0;
    }
    if (strcmp(line, "Quit tray") == 0) {
        spawn_cli("--hide");
        return 1;
    }
    if (strcmp(line, "Toggle dropdown") == 0) {
        spawn_cli("--toggle");
        return 0;
    }
    if (line[0] == '\0' && WIFEXITED(status) && WEXITSTATUS(status) == 127) {
        /* Neither rofi nor dmenu is installed; make right-click useful. */
        spawn_cli("--toggle");
    }
    return 0;
}

static void scan_window(Window w, int *found, int *viewable)
{
    XClassHint ch;
    Window root, parent, *children = NULL;
    unsigned int n = 0;

    if (XGetClassHint(dpy, w, &ch)) {
        int match = 0;
        if (ch.res_name && strcmp(ch.res_name, APP_CLASS) == 0)
            match = 1;
        if (ch.res_class && strcmp(ch.res_class, APP_CLASS) == 0)
            match = 1;
        if (ch.res_name)
            XFree(ch.res_name);
        if (ch.res_class)
            XFree(ch.res_class);
        if (match) {
            XWindowAttributes wa;
            *found = 1;
            if (XGetWindowAttributes(dpy, w, &wa) && wa.map_state == IsViewable)
                *viewable = 1;
        }
    }

    if (XQueryTree(dpy, w, &root, &parent, &children, &n)) {
        for (unsigned int i = 0; i < n; i++)
            scan_window(children[i], found, viewable);
        if (children)
            XFree(children);
    }
}

static int detect_state(void)
{
    int found = 0;
    int viewable = 0;

    scan_window(RootWindow(dpy, screen), &found, &viewable);
    if (viewable)
        return STATE_VISIBLE;
    if (found)
        return STATE_HIDDEN;
    return STATE_STOPPED;
}

static const char *state_name(int state)
{
    if (state == STATE_VISIBLE)
        return "visible";
    if (state == STATE_HIDDEN)
        return "hidden";
    return "stopped";
}

static int win_alive(void)
{
    XWindowAttributes wa;

    if (!win)
        return 0;
    return XGetWindowAttributes(dpy, win, &wa) != 0;
}

static int is_embedded(void)
{
    Window root, parent, *children = NULL;
    unsigned int n = 0;
    int embedded;

    if (!win)
        return 0;
    if (!XQueryTree(dpy, win, &root, &parent, &children, &n))
        return 0;
    if (children)
        XFree(children);
    embedded = parent != root;
    return embedded;
}

static void try_dock(void)
{
    static time_t last_attempt = 0;
    Window tray;
    time_t now;
    XEvent ev;

    if (!win)
        return;
    tray = XGetSelectionOwner(dpy, net_tray_s0);
    if (tray == None || is_embedded())
        return;

    now = time(NULL);
    if (last_attempt && now - last_attempt < 1)
        return;
    last_attempt = now;

    memset(&ev, 0, sizeof(ev));
    ev.xclient.type = ClientMessage;
    ev.xclient.window = tray;
    ev.xclient.message_type = net_op;
    ev.xclient.format = 32;
    ev.xclient.data.l[0] = CurrentTime;
    ev.xclient.data.l[1] = SYSTEM_TRAY_REQUEST_DOCK;
    ev.xclient.data.l[2] = win;
    XSendEvent(dpy, tray, False, NoEventMask, &ev);
    XSync(dpy, False);
}

static void ensure_buffer(void)
{
    if (buf && buf_w == win_w && buf_h == win_h)
        return;
    if (buf) {
        XFreePixmap(dpy, buf);
        buf = 0;
    }
    buf = XCreatePixmap(dpy, win, win_w, win_h, DefaultDepth(dpy, screen));
    buf_w = win_w;
    buf_h = win_h;
}

static void draw_icon(void)
{
    int lw, x0, x1, y0, y1, y2, r, cx, cy;
    unsigned long dot;

    if (!win || !gc || win_w < 4 || win_h < 4)
        return;

    ensure_buffer();
    if (!buf)
        return;

    XSetForeground(dpy, gc, color_bg);
    XFillRectangle(dpy, buf, gc, 0, 0, win_w, win_h);

    XSetLineAttributes(dpy, gc, 1, LineSolid, CapButt, JoinMiter);
    XSetForeground(dpy, gc, color_border);
    XDrawRectangle(dpy, buf, gc, 0, 0, win_w - 1, win_h - 1);

    lw = win_w >= 20 ? 2 : 1;
    XSetLineAttributes(dpy, gc, lw, LineSolid, CapRound, JoinRound);
    XSetForeground(dpy, gc, color_fg);

    x0 = win_w * 22 / 100;
    x1 = win_w * 46 / 100;
    y0 = win_h * 30 / 100;
    y1 = win_h * 52 / 100;
    y2 = win_h * 74 / 100;
    XDrawLine(dpy, buf, gc, x0, y0, x1, y1);
    XDrawLine(dpy, buf, gc, x1, y1, x0, y2);
    XDrawLine(dpy, buf, gc, win_w * 53 / 100, y2, win_w * 79 / 100, y2);

    dot = state == STATE_VISIBLE ? color_visible :
          state == STATE_HIDDEN ? color_hidden : color_stopped;
    r = win_w / 7;
    if (r < 2)
        r = 2;
    cx = win_w - r - 1;
    cy = win_h - r - 1;
    XSetForeground(dpy, gc, dot);
    XFillArc(dpy, buf, gc, cx - r, cy - r, 2 * r, 2 * r, 0, 360 * 64);

    XCopyArea(dpy, buf, win, gc, 0, 0, win_w, win_h, 0, 0);
    XFlush(dpy);
}

static void create_icon(void)
{
    XSetWindowAttributes swa;
    unsigned long info[2] = {0, XEMBED_MAPPED};
    XClassHint ch = {.res_name = TRAY_NAME, .res_class = TRAY_CLASS};

    memset(&swa, 0, sizeof(swa));
    swa.override_redirect = True;
    swa.background_pixel = color_bg;
    win = XCreateWindow(dpy, RootWindow(dpy, screen), 0, 0, win_w, win_h, 0,
                        CopyFromParent, InputOutput, CopyFromParent,
                        CWOverrideRedirect | CWBackPixel, &swa);
    if (!win)
        return;

    XSelectInput(dpy, win,
                 ExposureMask | StructureNotifyMask | ButtonPressMask);
    XChangeProperty(dpy, win, xembed_info, xembed_info, 32,
                    PropModeReplace, (unsigned char *)info, 2);
    XSetClassHint(dpy, win, &ch);

    gc = XCreateGC(dpy, win, 0, NULL);
    draw_icon();
}

static void destroy_icon(void)
{
    if (buf) {
        XFreePixmap(dpy, buf);
        buf = 0;
        buf_w = buf_h = 0;
    }
    if (gc) {
        XFreeGC(dpy, gc);
        gc = 0;
    }
    if (win) {
        XDestroyWindow(dpy, win);
        win = 0;
    }
}

int main(void)
{
    int xfd;
    time_t last_poll = 0;

    /* This helper and everything it launches are X11-only.  A leaked
     * WAYLAND_DISPLAY (for example when i3 runs nested under a Wayland
     * session) makes rofi and kitty try the wrong backend. */
    (void)unsetenv("WAYLAND_DISPLAY");

    if (!acquire_single_instance()) {
        fprintf(stderr, TRAY_NAME ": another instance is already running\n");
        return 0;
    }

    dpy = XOpenDisplay(NULL);
    if (!dpy) {
        fprintf(stderr, TRAY_NAME ": cannot open display\n");
        return 1;
    }
    screen = DefaultScreen(dpy);
    net_tray_s0 = XInternAtom(dpy, "_NET_SYSTEM_TRAY_S0", False);
    net_op = XInternAtom(dpy, "_NET_SYSTEM_TRAY_OPCODE", False);
    xembed_info = XInternAtom(dpy, "_XEMBED_INFO", False);

    XSetErrorHandler(xerr_handler);
    signal(SIGPIPE, SIG_IGN);

    state = detect_state();
    create_icon();
    try_dock();

    xfd = ConnectionNumber(dpy);

    for (;;) {
        while (XPending(dpy)) {
            XEvent ev;
            XNextEvent(dpy, &ev);
            switch (ev.type) {
            case Expose:
                if (ev.xexpose.window == win && ev.xexpose.count == 0)
                    draw_icon();
                break;
            case ConfigureNotify:
                if (ev.xconfigure.window == win) {
                    win_w = ev.xconfigure.width;
                    win_h = ev.xconfigure.height;
                    draw_icon();
                }
                break;
            case DestroyNotify:
                if (ev.xdestroywindow.window == win) {
                    win = 0;
                    destroy_icon();
                    create_icon();
                    try_dock();
                }
                break;
            case ButtonPress:
                if (ev.xbutton.button == Button1 ||
                    ev.xbutton.button == Button2) {
                    spawn_cli("--toggle");
                } else if (ev.xbutton.button == Button3) {
                    if (show_menu())
                        goto done;
                }
                break;
            default:
                break;
            }
        }

        time_t now = time(NULL);
        if (now != last_poll) {
            int new_state;
            last_poll = now;
            new_state = detect_state();
            if (new_state != state) {
                state = new_state;
                fprintf(stderr, TRAY_NAME ": state: %s\n", state_name(state));
                draw_icon();
            }
            if (!win_alive()) {
                destroy_icon();
                create_icon();
                try_dock();
            } else {
                try_dock();
            }
        }

        while (waitpid(-1, NULL, WNOHANG) > 0)
            ;

        fd_set fds;
        struct timeval tv = {1, 0};
        int rc;

        FD_ZERO(&fds);
        FD_SET(xfd, &fds);
        rc = select(xfd + 1, &fds, NULL, NULL, &tv);
        if (rc < 0 && errno != EINTR)
            break;
    }

done:
    if (dpy) {
        if (win)
            XDestroyWindow(dpy, win);
        XCloseDisplay(dpy);
    }
    if (lock_fd >= 0)
        close(lock_fd);
    return 0;
}
