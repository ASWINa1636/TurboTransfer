"""Dashboard styling and bounded, display-only Tk widgets."""
import sys
import tkinter as tk
from collections import deque
from tkinter import font, ttk

from .controller import _format_bytes

PALETTES = {
    "Dark": dict(bg="#101826", card="#192536", field="#111d2d", border="#33455b",
                 text="#edf3fa", muted="#a3b4c9", blue="#72afff", accent="#285fb2",
                 hover="#3372cd", soft="#213953", good="#72ddb1", warn="#f2c176", bad="#ff9eaa"),
    "Light": dict(bg="#eff3f8", card="#ffffff", field="#f6f8fb", border="#c6d2df",
                  text="#182a40", muted="#4e637b", blue="#215ca9", accent="#255eaf",
                  hover="#184b94", soft="#e3eefc", good="#187047", warn="#865008", bad="#b33544"),
}


def nav_icon(root, name, color):
    """Small line icons with no platform font or image-library dependency."""
    image = tk.PhotoImage(master=root, width=18, height=18)
    paths = {
        "Transfer": ((2, 5, 15, 5, 11, 1), (15, 12, 2, 12, 6, 16)),
        "History": ((3, 5, 6, 2, 11, 2, 15, 6, 15, 11, 11, 15, 6, 15, 2, 11),
                    (2, 2, 2, 6, 6, 6), (9, 5, 9, 9, 12, 10)),
        "Devices": ((2, 10, 5, 3, 12, 3, 15, 10, 15, 14, 2, 14, 2, 10, 15, 10),
                    (11, 12, 13, 12)),
        "Settings": ((2, 4, 15, 4), (2, 9, 15, 9), (2, 14, 15, 14),
                     (5, 2, 5, 6), (12, 7, 12, 11), (7, 12, 7, 16)),
    }
    for path in paths[name]:
        for i in range(0, len(path) - 2, 2):
            x1, y1, x2, y2 = path[i:i+4]
            steps = max(abs(x2-x1), abs(y2-y1))
            for step in range(steps+1):
                x = round(x1 + (x2-x1)*step/steps)
                y = round(y1 + (y2-y1)*step/steps)
                image.put(color, to=(x, y, x+2, y+2))
    return image


def apply_theme(root, name):
    p = PALETTES[name]
    style = ttk.Style(root)
    style.theme_use("clam")
    family = font.nametofont("TkDefaultFont").actual("family")
    size = 10
    def face(points, weight="normal"):
        return (family, points, weight)
    root.configure(bg=p["bg"])
    style.configure(".", font=face(size), background=p["bg"], foreground=p["text"],
                    bordercolor=p["border"], focuscolor=p["blue"], troughcolor=p["field"],
                    lightcolor=p["border"], darkcolor=p["border"], arrowsize=12)
    style.configure("TFrame", background=p["bg"])
    style.configure("Card.TFrame", background=p["card"])
    style.configure("Panel.TFrame", background=p["card"], borderwidth=0, relief="flat")
    style.configure("TLabel", background=p["card"], foreground=p["text"])
    for label, color, points, weight, surface in [
        ("Brand", "text", 17, "bold", "bg"), ("Page", "text", 19, "bold", "bg"),
        ("Heading", "text", 12, "bold", "card"), ("Metric", "text", 13, "bold", "card"),
        ("Muted", "muted", 9, "normal", "card"), ("Outside", "muted", 9, "normal", "bg"),
        ("Value", "text", 10, "normal", "card"), ("Blue", "blue", 10, "bold", "card"),
        ("Success", "good", 10, "bold", "card"), ("Warning", "warn", 10, "bold", "card"),
        ("Error", "bad", 10, "bold", "card"), ("Notice", "bad", 10, "normal", "bg"),
    ]:
        style.configure(label + ".TLabel", background=p[surface], foreground=p[color],
                        font=face(points, weight))
    style.configure("TButton", background=p["field"], foreground=p["text"], padding=(10, 5),
                    borderwidth=1, relief="flat", lightcolor=p["border"], darkcolor=p["border"])
    style.map("TButton", background=[("active", p["soft"])],
              foreground=[("disabled", p["muted"])])
    style.configure("Accent.TButton", background=p["accent"], foreground="white",
                    lightcolor=p["accent"], bordercolor=p["accent"], darkcolor=p["accent"],
                    font=face(10, "bold"), padding=(15, 7))
    style.map("Accent.TButton", background=[("disabled", p["field"]), ("active", p["hover"])],
              foreground=[("disabled", p["muted"]), ("!disabled", "white")])
    style.configure("TNotebook", background=p["bg"], borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure("TNotebook.Tab", font=face(10, "bold"), padding=(17, 7),
                    foreground=p["muted"], background=p["bg"], borderwidth=0,
                    bordercolor=p["bg"], lightcolor=p["bg"], darkcolor=p["bg"])
    style.map("TNotebook.Tab", background=[("selected", p["soft"]), ("active", p["card"])],
              foreground=[("selected", p["blue"])])
    for cls in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(cls, fieldbackground=p["field"], foreground=p["text"], padding=5,
                        insertcolor=p["text"], arrowcolor=p["text"], background=p["field"])
        style.map(cls, fieldbackground=[("readonly", p["field"]), ("disabled", p["card"])],
                  foreground=[("disabled", p["muted"])])
    root.option_add("*TCombobox*Listbox.background", p["field"])
    root.option_add("*TCombobox*Listbox.foreground", p["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
    for cls in ("TCheckbutton", "TRadiobutton"):
        style.configure(cls, background=p["card"], foreground=p["text"],
                        indicatorbackground=p["field"], indicatorforeground=p["blue"])
        style.map(cls, background=[("active", p["card"])],
                  foreground=[("active", p["blue"]), ("disabled", p["muted"])])
    style.configure("Horizontal.TProgressbar", background=p["blue"], troughcolor=p["field"],
                    lightcolor=p["blue"], darkcolor=p["blue"], borderwidth=0, thickness=6)
    style.configure("TSeparator", background=p["border"])
    style.configure("Treeview", background=p["card"], fieldbackground=p["card"],
                    foreground=p["text"], rowheight=30)
    style.configure("Treeview.Heading", background=p["soft"], foreground=p["text"],
                    font=face(9, "bold"), padding=5)
    style.map("Treeview", background=[("selected", p["accent"])],
              foreground=[("selected", "white")])
    style.configure("TScrollbar", background=p["border"], troughcolor=p["bg"],
                    arrowcolor=p["muted"], borderwidth=0)
    return p


def wrapped(master, style="Muted.TLabel", text="", **options):
    label = ttk.Label(master, text=text, style=style, anchor="w", width=1, **options)
    label.bind("<Configure>", lambda e: label.configure(wraplength=max(40, e.width - 2)))
    return label


class ScrollPage(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, width=1, height=1, highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar = ttk.Scrollbar(self, command=self.canvas.yview)
        bar.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=bar.set)
        self.body = ttk.Frame(self.canvas, padding=(2, 0, 10, 12))
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.winfo_toplevel().bind("<MouseWheel>", self.wheel, add="+")
        for sequence in ("<Button-4>", "<Button-5>"):
            self.winfo_toplevel().bind(sequence, self.wheel, add="+")
        self.winfo_toplevel().bind("<FocusIn>", self.show_focus, add="+")

    _LEAF_FOCUS_CLASSES = frozenset({
        "TEntry", "Entry", "TSpinbox", "Spinbox", "TCombobox",
        "TButton", "Button", "TCheckbutton", "Checkbutton",
        "TRadiobutton", "Radiobutton", "Treeview", "Text", "Scale",
    })

    def show_focus(self, event):
        widget = event.widget
        if not str(widget).startswith(str(self.body) + "."):
            return
        try:
            if widget.winfo_class() not in self._LEAF_FOCUS_CLASSES:
                return
            widget_h = widget.winfo_height()
            canvas_h = self.canvas.winfo_height()
            body_h = self.body.winfo_height()
        except tk.TclError:
            return
        if widget_h <= 1 or canvas_h <= 1 or widget_h >= canvas_h or body_h <= canvas_h:
            return
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + widget_h - canvas_h
        offset = top if top < 0 else (bottom if bottom > 0 else 0)
        if offset:
            fraction = (self.canvas.canvasy(0) + offset) / max(body_h, 1)
            self.canvas.yview_moveto(min(1.0, max(0.0, fraction)))

    def wheel(self, event):
        if not self.winfo_ismapped() or not (
            event.widget is self or str(event.widget).startswith(str(self) + ".")
        ):
            return
        if self.body.winfo_height() <= self.canvas.winfo_height():
            return
        if event.num in (4, 5):
            units = -3 if event.num == 4 else 3
        elif sys.platform == "win32":
            units = -int(event.delta / 120) or (-1 if event.delta > 0 else 1 if event.delta < 0 else 0)
        else:
            units = -event.delta
        if units:
            self.canvas.yview_scroll(units, "units")


def tooltip(widget, message):
    popup = None
    timer = None
    def hide(_=None):
        nonlocal popup, timer
        if timer:
            widget.after_cancel(timer)
            timer = None
        if popup:
            popup.destroy()
            popup = None
    def show():
        nonlocal popup, timer
        timer = None
        popup = tk.Toplevel(widget)
        popup.wm_overrideredirect(True)
        label = ttk.Label(popup, text=message() if callable(message) else message,
                          padding=8, relief="solid", borderwidth=1, wraplength=290)
        label.pack()
        popup.update_idletasks()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - popup.winfo_reqwidth())
        popup.geometry(f"+{max(0, x)}+{widget.winfo_rooty() + widget.winfo_height() + 3}")
    def schedule(_):
        nonlocal timer
        hide()
        timer = widget.after(500, show)
    widget.bind("<Enter>", schedule, add="+")
    for event in ("<Leave>", "<ButtonPress>", "<Unmap>", "<Destroy>"):
        widget.bind(event, hide, add="+")


class ThroughputGraph(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, height=60, width=1, highlightthickness=0)
        self.samples = deque(maxlen=120)
        self.palette = PALETTES["Dark"]
        self.finished = False
        self.stall_seconds = 0.0
        self._static_key = None
        self._lines = []
        self._gaps = []
        self._dots = []
        self._text = {}
        self._dot = None
        self.bind("<Configure>", lambda _: self._size_changed())

    def _size_changed(self):
        self._static_key = None
        self.draw()

    def _label(self, name, x, y, text, anchor, fill, font):
        item = self._text.get(name)
        if item is None:
            self._text[name] = self.create_text(x, y, text=text, anchor=anchor,
                                                fill=fill, font=font)
        else:
            self.coords(item, x, y)
            self.itemconfigure(item, text=text, fill=fill)

    def draw(self):
        p = self.palette
        self.configure(background=p["field"])
        width, height = self.winfo_width(), self.winfo_height()
        if width < 2:
            return
        key = (p["field"], p["border"], p["muted"], p["blue"], p["warn"],
               self.finished, width, height, bool(self.samples))
        if key != self._static_key:
            # Structural redraw only when the theme, size or empty state changes.
            self.delete("all")
            self._static_key = key
            self._lines = []
            self._gaps = []
            self._dots = []
            self._text = {}
            self._dot = None
            if not self.samples:
                caption = "No sampled peak for this transfer" if self.finished else "Awaiting copy samples"
                self.create_text(width/2, height/2, text=caption, fill=p["muted"],
                                 font="TkSmallCaptionFont")
                return
            left, right, top, bottom = 78, width - 10, 13, height - 19
            for step in range(4):
                y = top + step * (bottom - top) / 3
                self.create_line(left, y, right, y, fill=p["border"], dash=(2, 5))
            self._label("high", left-5, top, "", "e", p["muted"], "TkSmallCaptionFont")
            self._label("zero", left-5, bottom, "0 B/s", "e", p["muted"], "TkSmallCaptionFont")
            self._label("span", left, height-2, "", "sw", p["muted"], "TkSmallCaptionFont")
            self._label("latest", right, height-2, "Latest sample", "se", p["muted"],
                        "TkSmallCaptionFont")
        if not self.samples:
            return
        left, right, top, bottom = 78, width - 10, 13, height - 19
        end = self.samples[-1][0]
        span = max(1.0, min(30.0, end - self.samples[0][0]))
        start = end - span
        visible = [(t, v) for t, v in self.samples if t >= start]
        # Keep recent pre-stall samples visible when a >30s stall separates samples.
        if len(visible) < 2 and len(self.samples) >= 2:
            span = max(1.0, end - self.samples[0][0])
            start = self.samples[0][0]
            visible = list(self.samples)
        high = max(1, max(v for _, v in visible))
        segments = []
        gaps = []
        isolated = []
        previous = None
        for t, value in visible:
            x = left + (t - start) / span * (right - left)
            y = bottom - (value / high) * (bottom - top)
            if previous is not None:
                dt = t - previous[0]
                if dt <= 1.5:
                    segments.append((previous[1], previous[2], x, y))
                else:
                    gaps.append((previous[1], previous[2], x, y))
                    isolated.append((previous[1], previous[2]))
                    isolated.append((x, y))
            elif len(visible) == 1:
                isolated.append((x, y))
            previous = (t, x, y)
        for index, segment in enumerate(segments):
            if index < len(self._lines):
                self.coords(self._lines[index], *segment)
                self.itemconfigure(self._lines[index], state="normal")
            else:
                self._lines.append(self.create_line(*segment, fill=p["blue"], width=2,
                                                    state="normal"))
        for item in self._lines[len(segments):]:
            self.itemconfigure(item, state="hidden")
        for index, gap in enumerate(gaps):
            if index < len(self._gaps):
                self.coords(self._gaps[index], *gap)
                self.itemconfigure(self._gaps[index], state="normal")
            else:
                self._gaps.append(self.create_line(*gap, fill=p["warn"], width=1,
                                                   dash=(3, 4), state="normal"))
        for item in self._gaps[len(gaps):]:
            self.itemconfigure(item, state="hidden")
        for index, (dx, dy) in enumerate(isolated):
            if index < len(self._dots):
                self.coords(self._dots[index], dx-2, dy-2, dx+2, dy+2)
                self.itemconfigure(self._dots[index], state="normal")
            else:
                self._dots.append(self.create_oval(dx-2, dy-2, dx+2, dy+2,
                                                   fill=p["blue"], outline="", state="normal"))
        for item in self._dots[len(isolated):]:
            self.itemconfigure(item, state="hidden")
        if previous:
            if self._dot is None:
                self._dot = self.create_oval(previous[1]-2, previous[2]-2,
                                             previous[1]+2, previous[2]+2,
                                             fill=p["blue"], outline="")
            else:
                self.coords(self._dot, previous[1]-2, previous[2]-2,
                            previous[1]+2, previous[2]+2)
        self.itemconfigure(self._text["high"], text=_format_bytes(high)+"/s")
        span_text = f"−{span:g} s" if span == int(span) else f"−{span:.1f} s"
        if gaps:
            span_text += f" ({len(gaps)} stall {'gap' if len(gaps) == 1 else 'gaps'})"
        self.itemconfigure(self._text["span"], text=span_text)
        latest_text = (f"Stalled {int(self.stall_seconds)} s"
                       if not self.finished and self.stall_seconds >= 2.0 else "Latest sample")
        self.itemconfigure(self._text["latest"], text=latest_text,
                           fill=p["warn"] if not self.finished and self.stall_seconds >= 2.0 else p["muted"])
