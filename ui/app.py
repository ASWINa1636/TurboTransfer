"""Tk desktop dashboard. Workers return metadata and never touch widgets."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .controller import (CANCELLED, COMPLETED, COPYING, FAILED, FLUSHING,
                         FLUSHING_CHECKPOINT, IDLE, PAUSED, PLANNING, SAVING_CHECKPOINT,
                         TERMINAL, TransferController, _format_bytes, describe, destination_path)
from . import branding
from .store import HISTORY_LIMIT, LocalState
from .widgets import ScrollPage, ThroughputGraph, apply_theme, nav_icon, tooltip, wrapped

APP_VERSION = "1.0.0-rc.2"
APP_ID = "TurboTransfer.Desktop"

MODES = {
    "Automatic": ("", "Use the native selector and validated destination profiles."),
    "Buffered": ("buffered", "Sequential reads and writes using one reusable buffer."),
    "Preallocation": ("preallocate", "Reserve staging space before copying."),
    "Kernel-assisted": ("kernel", "Ask the operating system to copy file ranges."),
    "Asynchronous": ("async", "Experimental. Submit one asynchronous write at a time."),
    "Pipeline": ("pipeline", "Experimental. Overlap one reader and one writer using two buffers."),
    "Direct I/O": ("direct", "Experimental. Request aligned, uncached I/O on supported volumes."),
}


def rate(value):
    return "—" if value is None else _format_bytes(value) + "/s"


def duration(seconds):
    if seconds is None:
        return "—"
    if 0 < seconds < 1:
        return f"{max(1, round(seconds * 1000))} ms"
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:d}:{secs:02d}"


def card(parent, title):
    panel = ttk.Frame(parent, style="Panel.TFrame", padding=(12, 4))
    panel.columnconfigure(0, weight=1)
    panel.heading = ttk.Label(panel, text=title, style="Heading.TLabel")
    panel.heading.grid(row=0, column=0, sticky="w", pady=(0, 4))
    return panel


def field(parent, text, row):
    ttk.Label(parent, text=text, style="Muted.TLabel").grid(row=row, column=0, sticky="w", pady=(2, 1))


class TurboTransferApp:
    def __init__(self, root, controller=None, *, data_dir=None):
        self.root = root
        self.controller = controller or TransferController()
        self.store = None
        self.storage_error = ""
        theme = "Dark"
        try:
            self.store = LocalState(data_dir)
            theme = self.store.theme()
        except (OSError, sqlite3.Error) as error:
            self.storage_error = f"Local history and preferences unavailable. {error}"
        self.theme = tk.StringVar(root, theme)
        self.palette = apply_theme(root, theme)
        self.source = tk.StringVar(root)
        self.destination = tk.StringVar(root)
        self.custom_name = tk.StringVar(root)
        self.strategy = tk.StringVar(root, "Automatic")
        self.allow_fallback = tk.BooleanVar(root, False)
        self.verify = tk.BooleanVar(root, True)
        self.resume = tk.BooleanVar(root, True)
        self.preallocate = tk.BooleanVar(root, False)
        self.chunk_kib = tk.StringVar(root, "4096")
        self.retries = tk.StringVar(root, "0")
        self.smart_mode = tk.StringVar(root, "Automatic")
        self._smart = {}
        self._plan_valid = False
        self._plan_error = ""
        self._native_error = ""
        self._last_paths = ("", "")
        self._manual_controls = []
        self._applying_smart = False
        self._preview_pool = ThreadPoolExecutor(1, thread_name_prefix="turbo-inspect")
        self._preview_future = None
        self._preview_cancel = threading.Event()
        self._revision = 0
        self._preview_due = None
        self._last_render = None
        self._last_values = {}
        self._shown_fraction = 0.0
        self._shown_started = None
        self._graph_dirty = False
        self._recorded = False
        self._pending_action = ""
        self._closing = False
        self._after = None
        self._controls = []
        self._wide = None
        self._brand_icon = branding.photo(root, "icon.png")
        self._brand_logo = branding.photo(root, "logo-32.png") or branding.photo(root, "logo.png")
        self._about_logo = branding.photo(root, "logo-48.png") or self._brand_logo
        root.title("TurboTransfer")
        if self._brand_icon is not None:
            try:
                root.iconphoto(True, self._brand_icon)
            except tk.TclError:
                pass
        if os.name == "nt":
            icon_file = branding.path("icon.ico")
            if icon_file.is_file():
                try:
                    root.iconbitmap(str(icon_file))
                    root.iconbitmap(default=str(icon_file))
                except tk.TclError:
                    pass
        root.minsize(620, 450)
        root.geometry(f"{min(1090, root.winfo_screenwidth()-40)}x{min(800, root.winfo_screenheight()-90)}")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build()
        self._paint()
        try:
            self.controller.check_native()
        except (OSError, RuntimeError) as error:
            self._native_error = str(error)
            self._plan_error = self._native_error
            self.plan_reason.configure(text=self._native_error, style="Error.TLabel")
            self.smart_reason.configure(text=self._native_error, style="Error.TLabel")
        self.theme.trace_add("write", self._theme_changed)
        for var in (self.source, self.destination, self.custom_name, self.strategy,
                    self.allow_fallback, self.chunk_kib, self.preallocate):
            var.trace_add("write", self._selection_changed)
        self.root.bind("<Destroy>", self._destroyed, add="+")
        self._refresh_history()
        self._poll()

    def _build(self):
        shell = ttk.Frame(self.root, padding=(16, 8, 14, 8))
        shell.pack(expand=True, fill="both")
        header = ttk.Frame(shell)
        header.pack(fill="x", pady=(0, 4))
        self._logo_canvas = None
        if self._brand_logo is not None:
            self.logo = tk.Label(header, image=self._brand_logo, bd=0, highlightthickness=0,
                                 background=self.palette["bg"])
        else:
            self.logo = tk.Canvas(header, width=30, height=30, highlightthickness=0)
            self._logo_canvas = self.logo
        self.logo.pack(side="left", padx=(1, 9))
        ttk.Label(header, text="TurboTransfer", style="Brand.TLabel").pack(side="left")
        self.tabs = ttk.Notebook(shell)
        self.tabs.pack(fill="both", expand=True)
        self.tabs.enable_traversal()
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed, add="+")
        transfer = ttk.Frame(self.tabs)
        self.history = ttk.Frame(self.tabs)
        self.devices = ScrollPage(self.tabs)
        self.settings = ScrollPage(self.tabs)
        for page, name in ((transfer, "Transfer"), (self.history, "History"),
                           (self.devices, "Devices"), (self.settings, "Settings")):
            self.tabs.add(page, text=name)
        self.transfer = ScrollPage(transfer)
        self.transfer.pack(fill="both", expand=True)
        self.pages = {
            "Transfer": self.transfer,
            "History": self.history,
            "Devices": self.devices,
            "Settings": self.settings,
        }
        body = self.transfer.body
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="Transfer dashboard", style="Page.TLabel").grid(
            row=0, column=0, sticky="w", pady=(4, 4))
        self.columns = ttk.Frame(body)
        self.columns.grid(row=1, column=0, sticky="ew")
        self.setup = ttk.Frame(self.columns)
        self.activity = ttk.Frame(self.columns)
        self._build_setup()
        self._build_monitor()
        self.columns.bind("<Configure>", self._reflow)
        self._reflow()
        self._build_actions(transfer)
        self._build_history()
        self._build_devices()
        self._build_settings()

    def _control(self, widget, state="normal"):
        self._controls.append((widget, state))
        return widget

    def _build_setup(self):
        route = card(self.setup, "Transfer paths")
        route.pack(fill="x")
        field(route, "Source", 1)
        picks = ttk.Frame(route, style="Card.TFrame")
        picks.grid(row=2, column=0, sticky="ew")
        source_path = self._control(ttk.Entry(picks, textvariable=self.source, width=10))
        source_path.pack(side="left", fill="x", expand=True)
        self.source_entry = source_path
        tooltip(source_path, lambda: self.source.get() or "Path to the source file or folder")
        for label, handler in (("File…", self._pick_file), ("Folder…", self._pick_folder)):
            self._control(ttk.Button(picks, text=label, command=handler)).pack(side="left", padx=(4, 0))
        self.source_detail = wrapped(route, text="Select a file or folder.")
        self.source_detail.grid(row=3, column=0, sticky="ew", pady=(2, 3))
        field(route, "Destination folder", 4)
        dest = ttk.Frame(route, style="Card.TFrame")
        dest.grid(row=5, column=0, sticky="ew")
        destination = self._control(ttk.Entry(dest, textvariable=self.destination, width=10))
        destination.pack(side="left", fill="x", expand=True)
        self.destination_entry = destination
        tooltip(destination, lambda: self.destination.get() or "Folder to receive the transfer")
        self._control(ttk.Button(dest, text="Browse…", command=self._pick_destination)).pack(
            side="left", padx=(4, 0))
        self.volume = wrapped(route, text="Select a folder to inspect its storage.")
        self.volume.grid(row=6, column=0, sticky="ew", pady=(2, 3))
        field(route, "Custom name (optional)", 7)
        self._control(ttk.Entry(route, textvariable=self.custom_name)).grid(row=8, column=0, sticky="ew")
        self.target_name = wrapped(route, text="Uses the source name by default.")
        self.target_name.grid(row=9, column=0, sticky="ew", pady=(2, 0))

        options = card(self.setup, "Transfer options")
        options.pack(fill="x", pady=(6, 0))
        self.plan_label = wrapped(options, "Blue.TLabel", "Automatic strategy")
        self.plan_label.grid(row=1, column=0, sticky="ew")
        self.plan_reason = wrapped(options, text="Select both paths to preview the native strategy.")
        self.plan_reason.grid(row=2, column=0, sticky="ew", pady=(1, 3))
        self._control(ttk.Checkbutton(options, text="Verify file contents", variable=self.verify)).grid(
            row=3, column=0, sticky="w")
        checkpoint = self._control(ttk.Checkbutton(options, text="Enable pause and resume", variable=self.resume))
        checkpoint.grid(row=4, column=0, sticky="w")
        tooltip(checkpoint, "Files use validated checkpoints. Folder transfers can resume while this app stays open.")
        self.advanced_toggle = ttk.Button(options, text="Show advanced settings", command=self._toggle_advanced)
        self.advanced_toggle.grid(row=5, column=0, sticky="w", pady=(4, 0))
        self.advanced = ttk.Frame(options, style="Card.TFrame")
        self.advanced.columnconfigure(1, weight=1)
        self.advanced.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        self.advanced.grid_remove()
        ttk.Label(self.advanced, text="Strategy").grid(row=0, column=0, sticky="w")
        self.strategy_box = self._control(ttk.Combobox(self.advanced, values=list(MODES),
            textvariable=self.strategy, state="readonly", width=15), "readonly")
        self.strategy_box.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self._manual_controls.append(self.strategy_box)
        tooltip(self.strategy_box, lambda: MODES[self.strategy.get()][1] +
                " Automatic uses the native selector; unsupported overrides fall back only when allowed.")
        self.mode_hint = wrapped(self.advanced, text=MODES["Automatic"][1])
        self.mode_hint.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 6))
        for row, caption, variable, start, end, hint, manual_only in (
            (2, "Chunk size (KiB)", self.chunk_kib, 1, 65536,
             "Per-request copy buffer. 4 MiB is the experimental default; it is not a proven optimum.", True),
            (3, "Retry count", self.retries, 0, 5,
             "Bounded retries for transient open/read/write failures (0–5). Integrity is never relaxed.", False)):
            ttk.Label(self.advanced, text=caption).grid(row=row, column=0, sticky="w")
            control = self._control(ttk.Spinbox(self.advanced, from_=start, to=end, width=8,
                                                textvariable=variable))
            control.grid(row=row, column=1, sticky="w", padx=8)
            if manual_only:
                self._manual_controls.append(control)
            tooltip(control, hint)
        for row, caption, var, hint in (
            (4, "Allow buffered fallback", self.allow_fallback,
             "If the chosen strategy cannot run here, continue buffered and report the fallback."),
            (5, "Preallocate staging space", self.preallocate,
             "Reserve staging space before writing; a failed reservation falls back safely.")):
            control = self._control(ttk.Checkbutton(self.advanced, text=caption, variable=var))
            control.grid(row=row, column=0, columnspan=2, sticky="w")
            self._manual_controls.append(control)
            tooltip(control, hint)

    def _build_smart(self, parent):
        panel = card(parent, "Smart configuration")
        panel.pack(fill="x", pady=(6, 0))
        panel.columnconfigure(1, weight=2, minsize=185)
        panel.columnconfigure(3, weight=1, minsize=105)
        rows = (
            (1, 0, "Source", "source", "The detected class of the source storage."),
            (2, 0, "Destination", "destination", "The detected class of the destination storage."),
            (3, 0, "Connection", "connection", "Filesystem, bus and workload relationship."),
            (4, 0, "Profile", "profile",
             "Only repeated, checksum-verified, flush-inclusive evidence can promote a setting."),
            (1, 2, "Strategy", "strategy", "The effective transfer strategy for this device combination."),
            (2, 2, "Chunk", "chunk", "Bounded copy buffer. Starting candidates are not validated optima."),
            (3, 2, "Fallback", "fallback",
             "If the selected strategy cannot run, continue buffered and report the fallback."),
            (4, 2, "Prealloc", "preallocate", "Reserve staging space only when supported or validated."),
        )
        self.smart_fields = {}
        for row, col, caption, key, hint in rows:
            label = ttk.Label(panel, text=caption, style="Muted.TLabel")
            label.grid(row=row, column=col, sticky="nw",
                       padx=(10 if col else 0, 0), pady=(1, 1))
            value = wrapped(panel, "Value.TLabel", "Select paths" if key in
                            ("source", "destination") else "—")
            value.grid(row=row, column=col + 1, sticky="ew", padx=(6, 0), pady=(1, 1))
            self.smart_fields[key] = value
            tooltip(label, hint)
            tooltip(value, hint)

        mode_row = ttk.Frame(panel, style="Card.TFrame")
        mode_row.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(4, 1))
        ttk.Label(mode_row, text="Mode", style="Muted.TLabel").pack(side="left")
        for text, value in (("Automatic", "Automatic"), ("Manual", "Manual")):
            radio = ttk.Radiobutton(mode_row, text=text, value=value, variable=self.smart_mode,
                                    command=self._smart_mode_changed)
            radio.pack(side="left", padx=(10, 0))
            self._control(radio)
        self.reset_smart = self._control(ttk.Button(mode_row, text="Reset to Automatic",
                                                   command=self._reset_smart))
        self.reset_smart.pack(side="right")

        self.smart_reason = wrapped(panel, "Muted.TLabel",
                                    "Select source and destination to configure.")
        self.smart_reason.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(2, 0))

    def _build_monitor(self):
        panel = card(self.activity, "Transfer activity")
        panel.pack(fill="x")
        self.status = wrapped(panel, "Blue.TLabel", "Ready")
        self.status.grid(row=1, column=0, sticky="ew")
        self.current = wrapped(panel, text="No active transfer")
        self.current.grid(row=2, column=0, sticky="ew", pady=(1, 4))
        progress = ttk.Frame(panel, style="Card.TFrame")
        progress.grid(row=3, column=0, sticky="ew", pady=(0, 4))
        self.bar = ttk.Progressbar(progress, maximum=100)
        self.bar.pack(side="left", expand=True, fill="x")
        self.percent = ttk.Label(progress, width=6, anchor="e", style="Blue.TLabel")
        self.percent.pack(side="left")
        self.byte_line = wrapped(panel)
        self.byte_line.grid(row=4, column=0, sticky="ew")
        ttk.Separator(panel).grid(row=5, column=0, sticky="ew", pady=5)
        self.graph_title = ttk.Label(panel, text="Copy throughput", style="Heading.TLabel")
        self.graph_title.grid(row=6, column=0, sticky="w")
        self.graph = ThroughputGraph(panel)
        self.graph.grid(row=7, column=0, sticky="ew", pady=(3, 4))
        tooltip(self.graph, "Logical bytes reported during copying. End-to-end speed includes flush, publication and requested verification.")
        metrics = ttk.Frame(panel, style="Card.TFrame")
        metrics.grid(row=8, column=0, sticky="ew")
        self.metrics = {}
        for index, label in enumerate(("Current", "Copy average", "Sampled peak", "Elapsed", "Copy ETA", "Files done")):
            row, col = divmod(index, 3)
            metrics.columnconfigure(col, weight=1, uniform="metric")
            ttk.Label(metrics, text=label, style="Muted.TLabel").grid(row=row*2, column=col, sticky="w")
            value = ttk.Label(metrics, text="—", style="Metric.TLabel")
            value.grid(row=row*2+1, column=col, sticky="w", pady=(0, 2))
            self.metrics[label] = value
        tooltip(self.metrics["Copy average"], "Copy-phase bytes per second. The final average includes flushing each file.")
        tooltip(self.metrics["Sampled peak"], "Highest observed copy rate over at least 200 ms. Short copies can finish between samples.")
        tooltip(self.metrics["Elapsed"], "Active elapsed time. Paused intervals are excluded; the summary reports total wall time.")
        self._build_smart(self.activity)
        self.summary = card(self.activity, "Transfer summary")
        self.summary_text = wrapped(self.summary, "Value.TLabel")
        self.summary_text.grid(row=1, column=0, sticky="ew")
        self.summary_note = wrapped(self.summary)
        self.summary_note.grid(row=2, column=0, sticky="ew", pady=(5, 0))

    def _build_actions(self, parent):
        footer = ttk.Frame(parent, padding=(0, 5))
        footer.pack(side="bottom", fill="x")
        self.notice = wrapped(footer, "Notice.TLabel")
        self.notice.pack(fill="x", pady=(0, 3))
        row = ttk.Frame(footer)
        row.pack(fill="x")
        self.start_button = ttk.Button(row, text="Start transfer", style="Accent.TButton", command=self._start)
        self.pause_button = ttk.Button(row, text="Pause", command=self._pause_or_resume)
        self.cancel_button = ttk.Button(row, text="Cancel", command=self._cancel)
        self.new_button = ttk.Button(row, text="New transfer", command=self._new_transfer)
        self.open_button = ttk.Button(row, text="Open destination", command=self._open_destination)
        for button in (self.start_button, self.pause_button, self.cancel_button):
            button.pack(side="left", padx=(0, 6))

    def _build_history(self):
        p = self.history
        p.columnconfigure(0, weight=1)
        p.rowconfigure(2, weight=1)
        ttk.Label(p, text="Transfer history", style="Page.TLabel").grid(row=0, column=0, sticky="w", pady=(12, 0))
        self.history_info = ttk.Label(p, style="Outside.TLabel")
        self.history_info.grid(row=1, column=0, sticky="w", pady=(2, 10))
        columns = ("Date", "Status", "Size", "Files", "Duration", "End-to-end", "Strategy", "Verification")
        self.history_table = ttk.Treeview(p, columns=columns, show="headings", selectmode="browse")
        self.history_table.grid(row=2, column=0, sticky="nsew")
        for name, width in zip(columns, (150, 98, 85, 50, 78, 105, 153, 94)):
            self.history_table.heading(name, text=name)
            self.history_table.column(name, width=width, minwidth=width, anchor="w")
        for orient, row, col, sticky, view in (("vertical", 2, 1, "ns", "y"), ("horizontal", 3, 0, "ew", "x")):
            bar = ttk.Scrollbar(p, orient=orient, command=getattr(self.history_table, view+"view"))
            bar.grid(row=row, column=col, sticky=sticky)
            self.history_table.configure(**{view+"scrollcommand": bar.set})

    def _build_devices(self):
        p = self.devices.body
        p.columnconfigure(0, weight=1)
        ttk.Label(p, text="Storage devices", style="Page.TLabel").grid(row=0, column=0, sticky="w", pady=(12, 8))
        self.device_labels = {}
        self.capacity_bars = {}
        for row, key in enumerate(("source", "destination"), start=1):
            panel = card(p, key.title() + " storage")
            panel.grid(row=row, column=0, sticky="ew", pady=(0, 9))
            label = wrapped(panel, "Value.TLabel", f"Select a {key} on the Transfer tab.")
            label.grid(row=1, column=0, sticky="ew")
            self.device_labels[key] = label
            meter = ttk.Progressbar(panel, maximum=100)
            self.capacity_bars[key] = meter
            tooltip(meter, "Proportion of volume capacity currently occupied.")
        panel = card(p, "Validated performance profiles")
        panel.grid(row=3, column=0, sticky="ew")
        self.profile = wrapped(panel, "Value.TLabel", "Select both paths to check the destination profile.")
        self.profile.grid(row=1, column=0, sticky="ew")
        ttk.Button(p, text="Refresh storage details", command=self._selection_changed).grid(
            row=4, column=0, sticky="w", pady=9)

    def _build_settings(self):
        p = self.settings.body
        ttk.Label(p, text="Settings", style="Page.TLabel").pack(anchor="w", pady=(12, 8))
        panel = card(p, "Appearance")
        panel.pack(fill="x")
        row = ttk.Frame(panel, style="Card.TFrame")
        row.grid(row=1, column=0, sticky="w")
        for mode in ("Dark", "Light"):
            ttk.Radiobutton(row, text=mode, variable=self.theme, value=mode).pack(side="left", padx=(0, 14))
        local = card(p, "Local history")
        local.pack(fill="x", pady=(10, 0))
        self.store_info = wrapped(local, "Value.TLabel")
        self.store_info.grid(row=1, column=0, sticky="ew")
        self._storage_message()
        about = card(p, "About TurboTransfer")
        about.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(about, style="Card.TFrame")
        row.grid(row=1, column=0, sticky="ew")
        self.about_logo = None
        if self._about_logo is not None:
            self.about_logo = tk.Label(row, image=self._about_logo, bd=0,
                                       highlightthickness=0, background=self.palette["card"])
            self.about_logo.pack(side="left", padx=(0, 12))
        copy = ttk.Frame(row, style="Card.TFrame")
        copy.pack(side="left", fill="x", expand=True)
        ttk.Label(copy, text="TurboTransfer", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(copy, text=f"Version {APP_VERSION}   ·   C++20 Native Transfer Engine",
                  style="Muted.TLabel").pack(anchor="w", pady=(1, 4))
        self.about_text = wrapped(copy, text=(
            "Fast, safe local file transfer with a native C++ engine. "
            "Bounded memory, validated checkpoints, explicit flush and verified "
            "publication. The Python interface never carries file payload data."))
        self.about_text.pack(fill="x")

    def _storage_message(self):
        message = self.storage_error or (
            f"The latest {HISTORY_LIMIT} transfer records are kept on this computer. "
            f"Records contain statistics only.\n{self.store.path}" if self.store else "History unavailable.")
        self.store_info.configure(text=message)

    def _paint(self):
        p = self.palette
        self._nav_images = []
        for tab in self.tabs.tabs():
            icon = nav_icon(self.root, self.tabs.tab(tab, "text"), p["blue"])
            self._nav_images.append(icon)
            self.tabs.tab(tab, image=icon, compound="left")
        if self._logo_canvas is not None:
            self.logo.configure(background=p["bg"])
            self.logo.delete("all")
            self.logo.create_rectangle(0, 0, 30, 30, fill=p["accent"], outline="")
            for x, y, sign in ((6, 10, 1), (24, 20, -1)):
                self.logo.create_line(x, y, x+17*sign, y, fill="white", width=2)
                self.logo.create_line(x+12*sign, y-5, x+17*sign, y, x+12*sign, y+5, fill="white", width=2)
        else:
            self.logo.configure(background=p["bg"])
        if getattr(self, "about_logo", None) is not None:
            self.about_logo.configure(background=p["card"])
        for page in (self.transfer, self.devices, self.settings):
            page.canvas.configure(bg=p["bg"])
        self.graph.palette = p
        self.graph.draw()

    def _theme_changed(self, *_):
        self.palette = apply_theme(self.root, self.theme.get())
        self._paint()
        if self.store:
            try:
                self.store.set_theme(self.theme.get())
            except sqlite3.Error as error:
                self.storage_error = f"Could not save appearance. {error}"
                self._storage_message()

    def _reflow(self, event=None):
        wide = event is None or event.width >= 810
        if wide == self._wide:
            return
        self._wide = wide
        self.columns.columnconfigure(0, weight=1, uniform="dashboard" if wide else "")
        self.columns.columnconfigure(1, weight=int(wide), uniform="dashboard" if wide else "")
        self.setup.grid(row=0, column=0, sticky="new", padx=(0, 5 if wide else 0))
        self.activity.grid(row=0 if wide else 1, column=1 if wide else 0, sticky="new",
                           padx=(5 if wide else 0, 0), pady=(0 if wide else 10, 0))

    def _toggle_advanced(self):
        if self.advanced.winfo_manager():
            self.advanced.grid_remove()
            self.advanced_toggle.configure(text="Show advanced settings")
        else:
            self.advanced.grid()
            self.advanced_toggle.configure(text="Hide advanced settings")

    def _pick_file(self):
        chosen = filedialog.askopenfilename(parent=self.root, title="Select source file")
        if chosen:
            self.source.set(chosen)

    def _pick_folder(self):
        chosen = filedialog.askdirectory(parent=self.root, title="Select source folder", mustexist=True)
        if chosen:
            self.source.set(chosen)

    def _pick_destination(self):
        chosen = filedialog.askdirectory(parent=self.root, title="Select destination folder", mustexist=True)
        if chosen:
            self.destination.set(chosen)

    def _inputs(self):
        source, folder = self.source.get(), self.destination.get()
        target = destination_path(source, folder, self.custom_name.get())
        try:
            chunk, retries = int(self.chunk_kib.get()), int(self.retries.get())
        except ValueError as error:
            raise ValueError("Enter whole numbers for chunk size and retry count.") from error
        automatic = self.smart_mode.get() == "Automatic"
        if not (0 if automatic else 1) <= chunk <= 65536 or not 0 <= retries <= 5:
            raise ValueError("Use 1–65536 KiB per chunk and 0–5 retries.")
        return source, target

    def _selection_changed(self, *_):
        if self._applying_smart:
            return
        self._plan_valid = False
        self._plan_error = self._native_error
        self._preview_cancel.set()
        self._revision += 1
        self._preview_due = time.monotonic() + .3
        self.mode_hint.configure(text=MODES[self.strategy.get()][1])
        source, folder = self.source.get(), self.destination.get()
        self.source_detail.configure(text=Path(source).name if source else "Select a file or folder.")
        name = self.custom_name.get() or Path(source).name
        self.target_name.configure(text=f"Destination name   {name}" if name else "Uses the source name by default.")
        self.notice.configure(text=self._native_error,
                              style="Notice.TLabel" if self._native_error else "Outside.TLabel")
        paths = (source, folder)
        paths_changed = paths != self._last_paths
        self._last_paths = paths
        if paths_changed:
            self._smart = {}
        if not source or not folder:
            self._metadata({})
        else:
            self.plan_reason.configure(text="Inspecting paths…", style="Muted.TLabel")
            self.smart_reason.configure(text="Inspecting paths…", style="Muted.TLabel")
        self._buttons()

    def _check_preview(self):
        if self._preview_future and self._preview_future.done():
            future, self._preview_future = self._preview_future, None
            if self._preview_id == self._revision:
                try:
                    self._metadata(future.result())
                except Exception as error:
                    self._metadata({"error": str(error)})
        if self._preview_future or self._preview_due is None or time.monotonic() < self._preview_due:
            return
        self._preview_due = None
        source, folder = self.source.get(), self.destination.get()
        if source or folder:
            manual = self.smart_mode.get() == "Manual"
            try:
                chunk = int(self.chunk_kib.get()) if manual else 0
            except ValueError:
                chunk = 0
            self._preview_cancel = threading.Event()
            self._preview_id = self._revision
            self._preview_future = self._preview_pool.submit(
                self.controller.preview, source, folder, self.custom_name.get(),
                MODES[self.strategy.get()][0] if manual else "",
                self.allow_fallback.get() if manual else True,
                not manual, chunk,
                self.preallocate.get() if manual else False, self._preview_cancel.is_set)

    def _metadata(self, info):
        plan = info.get("plan", {})
        self._plan_valid = bool(plan.get("valid")) and not info.get("error") and not self._native_error
        self._plan_error = str(info.get("error") or self._native_error or "")
        caps = info.get("capabilities", {})
        name = Path(self.source.get()).name
        size = plan.get("bytes") if plan.get("valid") else info.get("size")
        if size is not None:
            count = plan.get("files", 0)
            suffix = f"   ·   {count} {'file' if count == 1 else 'files'}" if plan.get("source_is_directory") else ""
            self.source_detail.configure(text=f"{name}   ·   {_format_bytes(size)}{suffix}")
        selected = plan.get("strategy", "")
        mode = self.strategy.get()
        self.plan_label.configure(text=f"{mode}   /   {selected}" if selected else f"{mode} strategy")
        error = self._plan_error
        reason = plan.get("reason", "").removeprefix("automatic: ")
        explanation = ". ".join(part[:1].upper() + part[1:] for part in reason.split("; ") if part)
        self.plan_reason.configure(text=error or explanation or "Select both paths to preview the native strategy.",
                                   style="Error.TLabel" if error else "Muted.TLabel")
        for key, label in self.device_labels.items():
            vol = caps.get(key, {})
            if not vol or not vol.get("total_bytes") and not vol.get("filesystem"):
                self.capacity_bars[key].grid_remove()
                label.configure(text=f"Select a {key} on the Transfer tab to inspect storage.")
                if key == "destination":
                    self.volume.configure(text="Storage details available after inspection.")
                continue
            kind, fs = vol.get("kind") or "unknown", vol.get("filesystem") or "unknown"
            total = vol.get("total_bytes")
            free = _format_bytes(vol["free_bytes"]) if total else "Unknown"
            capacity = _format_bytes(total) if total else "Unknown"
            summary = f"{kind.title()}   ·   {fs}   ·   {free} free of {capacity}"
            alignment = vol.get("alignment_bytes")
            sector = vol.get("logical_sector")
            direct = ("Supported" if vol.get("direct_io") else "Unavailable") if vol.get("direct_io_known") else "Unknown"
            media = ("Rotational" if vol.get("rotational") else "Non-rotational") if vol.get("rotational_known") else "Unknown"
            label.configure(text=f"{summary}\n{vol.get('mount') or 'Unknown mount'}   ·   {vol.get('device_id') or 'Unknown device'}"
                f"\nAlignment   {_format_bytes(alignment) if alignment else 'Unknown'}"
                f"     Logical sector   {_format_bytes(sector) if sector else 'Unknown'}"
                f"\nMedia   {media}     Direct I/O   {direct}")
            meter = self.capacity_bars[key]
            if total:
                meter.configure(value=100 * (1 - vol["free_bytes"]/total))
                meter.grid(row=2, column=0, sticky="ew", pady=(8, 0))
            else:
                meter.grid_remove()
            if key == "destination":
                self.volume.configure(text=summary)
        selection = plan.get("selection", {})
        profile = selection.get("profile_status")
        lines = [f"Destination profile   {profile.title()}"] if profile else []
        for candidate in selection.get("candidates", []):
            if candidate.get("profile_validated"):
                lines.append(f"{candidate['strategy'].title()}   ·   {candidate['reason']}")
        if profile and len(lines) == 1:
            lines.append(selection.get("profile_error") or "No validated strategy for this transfer.")
        self.profile.configure(text="\n".join(lines) or "Select a valid source and destination to check profiles.")
        smart = info.get("smart") or plan.get("smart_config")
        if smart and self._plan_valid:
            self._apply_smart(smart)
        else:
            self._smart = {}
            self._apply_partial_capabilities(
                caps, error=error if self.source.get() and self.destination.get() else None)
            if smart and not smart.get("valid", True):
                self._apply_smart(smart)
        self._buttons()

    def _apply_partial_capabilities(self, caps, error=None):
        """Show detected endpoint classes even before both paths are chosen."""
        for key, label in (("source", self.smart_fields["source"]),
                           ("destination", self.smart_fields["destination"])):
            volume = caps.get(key) or {}
            if not volume:
                label.configure(text=f"Select a {key} to detect its storage.")
                continue
            device = volume.get("device_class_label") or "Unknown storage"
            filesystem = volume.get("filesystem") or "unknown filesystem"
            label.configure(text=f"{device}   ·   {filesystem}")
        self.smart_fields["connection"].configure(text="Select both paths for a workload match.")
        self.smart_fields["strategy"].configure(text="—")
        self.smart_fields["chunk"].configure(text="—")
        self.smart_fields["fallback"].configure(text="Enabled")
        self.smart_fields["preallocate"].configure(text="—")
        self.smart_fields["profile"].configure(text="Missing")
        if error:
            self.smart_reason.configure(text=error, style="Error.TLabel")
        else:
            self.smart_reason.configure(
                text="Select both paths to configure the transfer automatically.",
                style="Muted.TLabel",
            )

    def _apply_smart(self, config):
        if not config:
            self.smart_reason.configure(text="Smart configuration is unavailable.", style="Error.TLabel")
            return
        valid = bool(config.get("valid", True))
        source = config.get("source_class_label") or ("Unknown storage" if valid else "")
        destination = config.get("destination_class_label") or ("Unknown storage" if valid else "")
        if source:
            self.smart_fields["source"].configure(
                text=f"{source}   ·   {config.get('source_filesystem') or 'unknown filesystem'}")
        if destination:
            self.smart_fields["destination"].configure(
                text=f"{destination}   ·   {config.get('destination_filesystem') or 'unknown filesystem'}")
        if config.get("workload"):
            self.smart_fields["connection"].configure(
                text=f"{config.get('workload', 'unknown').replace('-', ' ').title()}"
                     f"   ·   {config.get('bottleneck', 'unknown').replace('-', ' ').title()}"
                     f"   ·   {config.get('source_bus', 'unknown')} → {config.get('destination_bus', 'unknown')}")
        if not valid:
            error = config.get("error") or "Smart configuration is unavailable."
            self.smart_reason.configure(text=error, style="Error.TLabel")
            return
        self.smart_reason.configure(style="Muted.TLabel")
        self._smart = config
        strategy = config.get("strategy", "buffered")
        level = config.get("level", "supported")
        self.smart_fields["strategy"].configure(text=f"{strategy.title()}   ·   {level.title()}")
        chunk = int(config.get("chunk_kib", 0) or 0)
        evidence = "   ·   profile evidence" if config.get("chunk_evidence") else ""
        self.smart_fields["chunk"].configure(text=f"{chunk} KiB{evidence}")
        self.smart_fields["fallback"].configure(
            text="Enabled" if config.get("buffered_fallback") else "Disabled")
        preallocate = bool(config.get("preallocate"))
        evidence = "   ·   profile evidence" if config.get("preallocate_evidence") else ""
        self.smart_fields["preallocate"].configure(
            text=("Enabled" if preallocate else "Disabled") + evidence)
        profile = str(config.get("profile_status", "missing")).title()
        if config.get("profile_error"):
            profile += f"   ·   {config['profile_error']}"
        self.smart_fields["profile"].configure(text=profile)
        self.smart_reason.configure(text=config.get("reason") or "Automatic configuration applied.")
        if self.smart_mode.get() == "Automatic":
            self._apply_automatic_values(config)

    def _apply_automatic_values(self, config):
        if self._applying_smart or self.controller.busy or self.controller.snapshot.state == PAUSED:
            return
        self._applying_smart = True
        try:
            self.strategy.set("Automatic")
            self.chunk_kib.set(str(int(config["chunk_kib"])) if config.get("chunk_kib") else "4096")
            self.preallocate.set(bool(config.get("preallocate")))
            self.allow_fallback.set(bool(config.get("buffered_fallback", bool(config))))
        finally:
            self._applying_smart = False

    def _seed_manual_values(self):
        config = self._smart or {}
        if not config:
            return
        strategy = config.get("strategy", "buffered")
        label = next((name for name, (value, _) in MODES.items() if value == strategy), "Buffered")
        self._applying_smart = True
        try:
            self.strategy.set(label)
            if config.get("chunk_kib"):
                self.chunk_kib.set(str(int(config["chunk_kib"])))
            self.preallocate.set(bool(config.get("preallocate")))
            self.allow_fallback.set(bool(config.get("buffered_fallback", True)))
        finally:
            self._applying_smart = False

    def _smart_mode_changed(self):
        self._plan_valid = False
        self._plan_error = self._native_error
        manual = self.smart_mode.get() == "Manual"
        if manual:
            self._seed_manual_values()
            if not self.advanced.winfo_manager():
                self.advanced.grid()
                self.advanced_toggle.configure(text="Hide advanced settings")
            self.notice.configure(
                text="Manual configuration. Detection keeps updating; your settings are kept.",
                style="Outside.TLabel")
        else:
            self._apply_automatic_values(self._smart or {})
            self.notice.configure(text="Automatic configuration restored.", style="Outside.TLabel")
        self._revision += 1
        self._preview_due = time.monotonic() + .05
        self._buttons()

    def _reset_smart(self):
        if self.controller.busy or self.controller.snapshot.state == PAUSED:
            return
        self.smart_mode.set("Automatic")
        self._plan_valid = False
        self._plan_error = self._native_error
        self._apply_automatic_values(self._smart or {})
        self.notice.configure(text="Automatic configuration restored.", style="Outside.TLabel")
        self._revision += 1
        self._preview_due = time.monotonic() + .05
        self._buttons()

    def _start(self):
        if self._closing or self._pending_action:
            return
        if self.controller.busy or self.controller.snapshot.state == PAUSED:
            return
        try:
            source, target = self._inputs()
            if self._plan_error:
                self.notice.configure(text=self._plan_error, style="Notice.TLabel")
                return
            automatic = self.smart_mode.get() == "Automatic"
            started = self.controller.start(
                source, target,
                strategy="" if automatic else MODES[self.strategy.get()][0],
                allow_fallback=True if automatic else self.allow_fallback.get(),
                verify=self.verify.get(), resume=self.resume.get(),
                preallocate=bool(self._smart.get("preallocate")) if automatic
                else self.preallocate.get(),
                retries=int(self.retries.get()),
                chunk_kib=0 if automatic else int(self.chunk_kib.get()),
                smart=automatic)
        except (OSError, ValueError) as error:
            self.notice.configure(text=str(error), style="Notice.TLabel")
            return
        if started:
            self._preview_cancel.set()
            self._wake_poll(20)
            self._active_folder = self.destination.get()
            self._revision += 1
            self._preview_due = None
            self._recorded = False
            self._pending_action = ""
            self._shown_fraction = 0.0
            self._shown_started = None
            self._last_values = {}
            self.notice.configure(text="")
            if self._last_render is None or self._last_render[0].state != PAUSED:
                self.graph.samples.clear()
            self.graph.stall_seconds = 0.0
            self.graph.draw()
            self._render(self.controller.snapshot)
            self._buttons()

    def _pause_or_resume(self):
        if self.pause_button.cget("text") == "Resume":
            self._resume()
        else:
            self._pause()

    def _wake_poll(self, delay=20):
        if self._after is not None:
            self.root.after_cancel(self._after)
        self._after = self.root.after(delay, self._poll)

    def _pause(self):
        if self._pending_action or not self.controller.pause():
            return
        self._pending_action = "pause"
        self.notice.configure(text="Pausing at a safe point…", style="Outside.TLabel")
        self._wake_poll(20)
        self._buttons()

    def _resume(self):
        if self._closing or self._pending_action or not self.controller.resume():
            return
        self._recorded = False
        self._pending_action = "resume"
        message = ("Resuming folder transfer…" if self.controller.busy
                   else "Resuming from the validated checkpoint…")
        self.notice.configure(text=message, style="Outside.TLabel")
        self._wake_poll(20)
        self._buttons()

    def _cancel(self):
        if self._pending_action == "cancel" or not self.controller.cancel():
            return
        self._pending_action = "cancel"
        if self._recorded:
            # A paused single-file transfer has no worker left; its discarded
            # checkpoint is a new terminal transition that must be reported.
            self._recorded = False
            self._last_render = None
        self.notice.configure(text="Cancellation requested. Waiting for the engine…", style="Outside.TLabel")
        self._wake_poll(20)
        self._buttons()

    def _new_transfer(self):
        if self.controller.busy:
            return
        self.controller.reset()
        self.source.set("")
        self.destination.set("")
        self.custom_name.set("")
        self.smart_mode.set("Automatic")
        self._smart = {}
        self._apply_automatic_values({})
        self.graph.samples.clear()
        self.graph.stall_seconds = 0.0
        self.graph.draw()
        self._recorded = False
        self._pending_action = ""
        self._shown_fraction = 0.0
        self._shown_started = None
        self._last_values = {}
        self._render(self.controller.snapshot)
        self._buttons()
        self.transfer.canvas.yview_moveto(0)

    def _open_destination(self):
        try:
            if not os.path.isdir(self._active_folder):
                raise OSError("The destination folder is unavailable.")
            if os.name == "nt":
                os.startfile(self._active_folder)
            else:
                subprocess.Popen(["xdg-open", os.path.abspath(self._active_folder)])
        except OSError as error:
            self.notice.configure(text=str(error), style="Notice.TLabel")

    def _on_close(self):
        if self._closing:
            return
        snap = self.controller.snapshot
        if self.controller.busy:
            if not messagebox.askyesno("TurboTransfer", "Cancel the active transfer and close when the engine finishes?",
                                       parent=self.root):
                return
            self._closing = True
            self._cancel()
        elif snap.state == PAUSED:
            if not messagebox.askyesno(
                    "TurboTransfer",
                    "Close while paused? The validated file checkpoint is kept for a later resume.",
                    parent=self.root):
                return
            self._save_terminal(snap)
            self.root.destroy()
        else:
            self._save_terminal(snap)
            self.root.destroy()

    def _destroyed(self, event):
        if event.widget is self.root:
            self._closing = True
            if self._after is not None:
                self.root.after_cancel(self._after)
                self._after = None
            self._preview_cancel.set()
            self._preview_pool.shutdown(wait=False, cancel_futures=True)

    def _buttons(self):
        snap = self.controller.snapshot
        busy, paused = self.controller.busy, snap.state == PAUSED
        finished = snap.state in (COMPLETED, CANCELLED, FAILED) and not busy
        locked = busy or snap.state in TERMINAL
        pending = self._pending_action
        for widget, normal in self._controls:
            widget.configure(state="disabled" if locked else normal)
        if self.smart_mode.get() == "Automatic" and not locked:
            for widget in self._manual_controls:
                widget.configure(state="disabled")

        self.start_button.configure(
            text="Start transfer",
            state="normal" if not locked and not pending and self._plan_valid else "disabled",
        )
        pause_text = "Pause"
        pause_state = "disabled"
        if pending == "cancel":
            pause_text = "Resume" if paused else "Pause"
        elif pending == "pause" or (paused and not self.controller.can_resume):
            pause_text = "Pausing…"
        elif paused and pending != "resume":
            pause_text = "Resume"
            pause_state = "normal" if not pending else "disabled"
        elif pending == "resume":
            pause_text = "Resuming…"
        elif busy and snap.pause_available:
            pause_state = "normal"
        self.pause_button.configure(text=pause_text, state=pause_state)
        self.cancel_button.configure(
            state="normal" if (busy or paused) and not self._closing and pending != "cancel"
            else "disabled",
        )

        if finished:
            for btn in (self.start_button, self.pause_button, self.cancel_button):
                btn.pack_forget()
            self.new_button.pack(side="left", padx=(0, 6))
            self.open_button.pack(side="left")
        else:
            self.new_button.pack_forget()
            self.open_button.pack_forget()
            for btn in (self.start_button, self.pause_button, self.cancel_button):
                if not btn.winfo_manager():
                    btn.pack(side="left", padx=(0, 6))

    def _refresh_history(self):
        rows = []
        if self.store:
            try:
                rows = self.store.history()
            except sqlite3.Error as error:
                self.storage_error = f"Could not read transfer history. {error}"
                self._storage_message()
        if rows:
            count = len(rows)
            summary = f"{count} local {'record' if count == 1 else 'records'}"
        else:
            summary = "Completed and interrupted transfers will appear here."
        self.history_info.configure(text=self.storage_error or summary)
        self.history_table.delete(*self.history_table.get_children())
        for row in rows:
            stamp = datetime.fromisoformat(row["date"]).strftime("%Y-%m-%d %H:%M:%S")
            strategy = f"{row['requested']} → {row['strategy'] or '—'}"
            self.history_table.insert("", "end", values=(stamp, row["status"].title(), _format_bytes(row["size"]),
                row["files"], duration(row["duration"]), rate(row["average"]), strategy, row["verification"]))

    def _save_terminal(self, snap):
        if self._recorded or snap.state not in TERMINAL or self.controller.busy:
            return
        self._recorded = True
        self._pending_action = ""
        self.notice.configure(text=snap.message, style="Notice.TLabel")
        if self.store:
            try:
                self.store.record(snap)
            except sqlite3.Error as error:
                self.storage_error = f"Could not save transfer history. {error}"
                self._storage_message()
        self._refresh_history()
        self._buttons()

    def _poll(self):
        self._after = None
        self._check_preview()
        redraw = False
        for event in self.controller.drain():
            if "plan" in event:
                plan = event["plan"]
                self._metadata({"plan": plan, "capabilities": plan.get("capabilities", {}),
                                "smart": plan.get("smart_config", {})})
            if "sample_bps" in event:
                self.graph.samples.append((event["sampled_at"], event["sample_bps"]))
                redraw = True
            if event["kind"] == "held":
                if self._pending_action == "pause":
                    self._pending_action = ""
                self.notice.configure(text="Folder paused. Keep this window open to resume.", style="Outside.TLabel")
        snap = self.controller.snapshot
        if self._pending_action == "pause" and snap.state == PAUSED:
            self._pending_action = ""
        elif self._pending_action == "resume" and snap.state not in (IDLE, PLANNING, PAUSED):
            self._pending_action = ""
            if self.notice.cget("text").startswith("Resuming"):
                self.notice.configure(text="")
        elif self._pending_action == "cancel" and snap.state in (COMPLETED, CANCELLED, FAILED):
            self._pending_action = ""
        if redraw:
            if self._graph_visible():
                self.graph.draw()
                self._graph_dirty = False
            else:
                self._graph_dirty = True
        key = (snap, self.controller.busy, self._pending_action,
               int(time.monotonic()) if snap.running else None)
        if self._last_render != key:
            self._render(snap)
            self._buttons()
            self._last_render = key
        self._save_terminal(snap)
        if self._closing and not self.controller.busy:
            self.root.destroy()
            return
        interval = 400
        if self._closing or self._pending_action:
            interval = 20
        elif snap.running:
            interval = 33
        elif snap.state == PAUSED:
            interval = 250
        if self._preview_future is not None or self._preview_due is not None:
            interval = min(interval, 100)
        try:
            if self.root.state() == "iconic":
                interval = max(interval, 500)
        except tk.TclError:
            pass
        self._after = self.root.after(interval, self._poll)

    def _graph_visible(self):
        try:
            return self.tabs.index(self.tabs.select()) == 0
        except tk.TclError:
            return True

    def _tab_changed(self, _=None):
        if self._graph_dirty and self._graph_visible():
            self._graph_dirty = False
            self.graph.draw()

    def _render(self, snap):
        finished = snap.state in TERMINAL
        if self.graph.finished != finished:
            self.graph.finished = finished
            self.graph.draw()
        if self._shown_started != snap.started:
            self._shown_started = snap.started
            self._shown_fraction = 0.0
        fraction = snap.fraction
        if snap.state != COMPLETED:
            # Never show 100% before flush, publication and verification finish.
            fraction = min(fraction, .99)
        if snap.state == CANCELLED and snap.bytes_done == 0:
            self._shown_fraction = 0.0
        else:
            self._shown_fraction = max(self._shown_fraction, fraction)
        now = time.monotonic()
        anchor = snap.last_progress_at or snap.sampled_at or snap.started
        wait_seconds = max(0.0, now - anchor) if snap.running and anchor else 0.0
        stalled = (snap.running and
                   snap.state in (COPYING, FLUSHING_CHECKPOINT, SAVING_CHECKPOINT, FLUSHING) and
                   wait_seconds >= 2.0)
        stall_for_graph = wait_seconds if (stalled and not finished and self.graph.samples) else 0.0
        if (abs(self.graph.stall_seconds - stall_for_graph) >= 1.0 or
                (bool(self.graph.stall_seconds) != bool(stall_for_graph))):
            self.graph.stall_seconds = stall_for_graph
            if self._graph_visible():
                self.graph.draw()
                self._graph_dirty = False
            else:
                self._graph_dirty = True
        status = {COMPLETED: "Transfer successful", PAUSED: "Transfer paused",
                  CANCELLED: "Cancelled", FAILED: "Transfer failed"}.get(snap.state)
        style = {COMPLETED: "Success", PAUSED: "Warning", CANCELLED: "Warning", FAILED: "Error"}.get(snap.state, "Blue")
        if self._pending_action == "cancel" and self.controller.busy:
            status_text = "Cancel pending (waiting for safe I/O)…"
            style = "Warning"
        elif snap.state == FLUSHING_CHECKPOINT:
            status_text = f"Flushing checkpoint ({int(wait_seconds)} s)…" if wait_seconds >= 2.0 else "Flushing checkpoint"
            style = "Warning" if wait_seconds >= 2.0 else "Blue"
        elif snap.state == SAVING_CHECKPOINT:
            status_text = "Saving checkpoint"
        elif snap.state == FLUSHING:
            status_text = f"Finalizing destination ({int(wait_seconds)} s)…" if wait_seconds >= 2.0 else "Finalizing destination"
            style = "Warning" if wait_seconds >= 2.0 else "Blue"
        elif snap.state == COPYING and wait_seconds >= 2.0:
            status_text = f"Waiting for storage ({int(wait_seconds)} s)…"
            style = "Warning"
        else:
            status_text = status or describe(snap).split(":")[0]
        remaining = max(0, snap.bytes_total - snap.bytes_done)
        byte_text = (f"{_format_bytes(snap.bytes_done)} of {_format_bytes(snap.bytes_total)}"
                     f"   ·   {_format_bytes(remaining)} remaining"
                     if snap.state != IDLE and (snap.state != PLANNING or snap.bytes_done)
                     else "— transferred   ·   — remaining")
        elapsed = (now - snap.started - snap.paused_seconds
                   if snap.running else snap.elapsed_seconds)
        recent = (snap.state == COPYING and snap.sampled_at and
                  now - snap.sampled_at < 2.0 and wait_seconds < 2.0)
        if recent:
            current_rate = rate(snap.display_speed_bps)
            eta_text = duration(snap.display_eta_seconds)
        elif stalled:
            current_rate = "Flushing…" if snap.state in (FLUSHING_CHECKPOINT, FLUSHING) else "Waiting…"
            eta_text = "Recalculating…"
        else:
            current_rate = "—"
            eta_text = "—"
        values = (current_rate, rate(snap.average_bps),
                  rate(snap.peak_bps), duration(elapsed) if snap.state != IDLE else "—",
                  eta_text,
                  f"{snap.files_done} / {snap.files_total}" if snap.state != IDLE else "—")
        current_text = Path(snap.current).name or "No active transfer"
        updates = {
            "bar": round(self._shown_fraction * 100, 1),
            "percent": f"{int(self._shown_fraction*100)}%",
            "status": (status_text, style + ".TLabel"),
            "current": current_text,
            "bytes": byte_text,
            "metrics": values,
        }
        if self._last_values.get("bar") != updates["bar"]:
            self.bar["value"] = updates["bar"]
        if self._last_values.get("percent") != updates["percent"]:
            self.percent.configure(text=updates["percent"])
        if self._last_values.get("status") != updates["status"]:
            self.status.configure(text=updates["status"][0], style=updates["status"][1])
        if self._last_values.get("current") != updates["current"]:
            self.current.configure(text=current_text)
        if self._last_values.get("bytes") != updates["bytes"]:
            self.byte_line.configure(text=byte_text)
        if self._last_values.get("metrics") != values:
            for widget, value in zip(self.metrics.values(), values):
                widget.configure(text=value)
        self._last_values = updates
        if finished:
            self.summary.pack(fill="x", pady=(10, 0))
            heading = {
                COMPLETED: ("Transfer complete", "Success.TLabel"),
                PAUSED: ("Transfer paused", "Warning.TLabel"),
                CANCELLED: ("Transfer cancelled", "Warning.TLabel"),
                FAILED: ("Transfer failed", "Error.TLabel"),
            }.get(snap.state, ("Transfer summary", "Heading.TLabel"))
            self.summary.heading.configure(text=heading[0], style=heading[1])
            timing = f"Active {duration(elapsed)}"
            if snap.paused_seconds >= .5:
                timing += (f"   ·   Paused {duration(snap.paused_seconds)}"
                           f"   ·   Wall {duration(elapsed + snap.paused_seconds)}")
            note = snap.message
            if snap.fallback:
                note = "\n".join(filter(None, (note, "Fallback   " + " · ".join(filter(None, (snap.reason, snap.notes))))))
            if snap.state == PAUSED:
                # Keep the paused summary compact so the Resume control and the
                # saved position stay visible in the default and compact layouts.
                lines = [
                    f"{_format_bytes(snap.bytes_done)} saved   ·   {snap.files_done} "
                    f"{'file' if snap.files_done == 1 else 'files'}   ·   {timing}",
                    f"Requested   {snap.strategy_requested}     Actual   {snap.strategy_used or 'Unreported'}",
                    f"Verification   {snap.verification}",
                    ("Resume continues this paused folder in place." if self.controller.busy else
                     "Resume revalidates the saved prefix before continuing."),
                ]
            else:
                title = "Verified end-to-end" if snap.verification == "Verified" else "End-to-end"
                lines = [
                    f"{_format_bytes(snap.bytes_done)}   ·   {snap.files_done} "
                    f"{'file' if snap.files_done == 1 else 'files'}   ·   {timing}",
                    f"{title}   {rate(snap.end_to_end_bps)}",
                ]
                if snap.resumed:
                    lines.append(f"Resumed from   {_format_bytes(snap.resumed_from)}")
                lines.extend((
                    f"Requested   {snap.strategy_requested}     Actual   {snap.strategy_used or 'Unreported'}",
                    f"Verification   {snap.verification}",
                ))
            self.summary_text.configure(text="\n".join(lines))
            self.summary_note.configure(text=note)
        else:
            self.summary.pack_forget()


def main(argv=None):
    if "--self-check" in (sys.argv[1:] if argv is None else argv):
        controller = TransferController()
        try:
            identity = controller.check_native()
        except (OSError, RuntimeError) as error:
            print(f"native self-check failed: {error}", file=sys.stderr)
            return 1
        print("controller ready:", describe(controller.snapshot))
        print("native engine:", identity)
        return 0
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    TurboTransferApp(root)
    root.mainloop()
    return 0
