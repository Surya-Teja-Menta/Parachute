"""A tiny real X11 application used as the end-to-end test target.

Two buttons (Save, Send) and a key logger. Every event is appended to --log so
tests can assert what the *application* actually received, independent of what
the agent believes it did.
"""
import argparse
import sys

from Xlib import XK, X, display


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--cls", default="Fixture")
    ap.add_argument("--title", default="Fixture")
    ap.add_argument("--geom", default="0,0,400,300")
    ap.add_argument("--color", default="40,40,160")
    args = ap.parse_args()
    x, y, w, h = (int(v) for v in args.geom.split(","))
    r, g, b = (int(v) * 257 for v in args.color.split(","))

    d = display.Display()
    s = d.screen()
    cm = s.default_colormap
    bg = cm.alloc_color(r, g, b).pixel
    grey = cm.alloc_color(50000, 50000, 50000).pixel
    green = cm.alloc_color(0, 60000, 0).pixel
    red = cm.alloc_color(60000, 0, 0).pixel

    win = s.root.create_window(
        x, y, w, h, 0, s.root_depth, X.InputOutput, X.CopyFromParent,
        background_pixel=bg,
        event_mask=X.ExposureMask | X.ButtonPressMask | X.KeyPressMask,
    )
    win.set_wm_name(args.title)
    win.set_wm_class(args.cls.lower(), args.cls)
    win.map()
    d.sync()
    d.set_input_focus(win, X.RevertToParent, X.CurrentTime)
    d.sync()

    buttons = {"save": (20, 20, 100, 40), "send": (140, 20, 100, 40)}
    state = {"save": grey, "send": grey}
    gc = win.create_gc(foreground=grey)
    log = open(args.log, "a", buffering=1)

    def draw():
        for name, (bx, by, bw, bh) in buttons.items():
            gc.change(foreground=state[name])
            win.fill_rectangle(gc, bx, by, bw, bh)
        d.flush()

    def hit(ex, ey):
        for name, (bx, by, bw, bh) in buttons.items():
            if bx <= ex < bx + bw and by <= ey < by + bh:
                return name
        return None

    log.write("ready\n")
    draw()
    while True:
        ev = d.next_event()
        if ev.type == X.Expose:
            draw()
        elif ev.type == X.ButtonPress:
            n = hit(ev.event_x, ev.event_y)
            log.write(f"click:{n or 'none'}:{ev.detail}\n")
            if n:
                state[n] = green if n == "save" else red
                draw()
        elif ev.type == X.KeyPress:
            ks = d.keycode_to_keysym(ev.detail, 1 if ev.state & X.ShiftMask else 0)
            if ks == XK.XK_Return:
                name = "Return"
            else:
                name = XK.keysym_to_string(ks) or f"ks{ks}"
            log.write(f"key:{name}\n")


if __name__ == "__main__":
    sys.exit(main())
