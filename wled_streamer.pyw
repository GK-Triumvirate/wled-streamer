#!/usr/bin/env python3
"""
WLED Streamer - a small Windows GUI that streams animated GIFs, videos and
animations to one or more WLED or MoonLight (MoonModules) matrices over DDP, each
with its own optional daily schedule. Includes the LED Triumvirate cube layout.

Requirements:
    pip install pillow opencv-python pystray icalendar recurring-ical-events tzdata

Keep wled_core.py (the engine, shared with the web server) and the "animations"
folder next to this file. The animation engine and the
built-in animations come from DDP Streamer by Bob Kojima
(https://github.com/bobko69/ddp-streamer), licensed GPL-3.0. Your own
animation scripts can go in %APPDATA%\\WLEDStreamer\\animations.

Run:
    double-click wled_streamer.pyw   (or: pythonw wled_streamer.pyw)
    add --minimized to start hidden in the system tray

Settings are saved to %APPDATA%\\WLEDStreamer\\settings.json.

Copyright (C) 2026 the WLED Streamer authors. Free software under the GNU General
Public License version 3 - see LICENSE. No warranty.
"""
import datetime as dt
import json
import os
import queue
import re
import socket
import struct
import sys
import threading
import time
import tkinter as tk
import uuid
import urllib.error
import urllib.parse
import urllib.request
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageFile, ImageSequence, ImageTk

# The engine (receivers, DDP, content sources, MoonLight, clock/weather/stocks/scores and
# the data feeds) is wled_core.py, shared with the web server. Keep it next to this file.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np                                          # noqa: E402
import wled_core as core                                    # noqa: E402,F401
from wled_core import (                                     # noqa: E402
    _team_match, _yt_error, animation_info, animation_list, APP_NAME, BLUESKY, CALENDARS,
    canvas_size, clean_handle, device_release, device_turn_on, stream_targets, content_label, CUBE_CHOICES, cube_face_index, CubeInfoRenderer,
    CubeOverlayStrip, DAYS, fetch_bluesky, fetch_calendar, fetch_scores, fetch_screener,
    fetch_weather, fmt_price, folder_files, get_mapper, IMAGE_EXTS, in_schedule, INFO_DEFAULTS,
    InfoRenderer, load_settings, ml_layers, ml_layout_size, ml_module, ml_receive_modes,
    ml_setup_stream_layer, ml_switch_to_effects, ml_switch_to_stream, MOVER_LISTS, normalize_info,
    normalize_receiver, open_receiver_source, OverlayStrip, parse_cal_urls, parse_hhmm, parse_size,
    parse_symbols, RECEIVER_DEFAULTS, render_preview, Runtime, schedule_summary, scripting, SPORTS,
    STOCKS, Streamer, TRI_CANVAS, TRI_CHAIN, TRI_FACES, TRI_ROTATIONS, VIDEO_EXTS, wled_get_info,
    wled_post_state, write_settings, youtube_lookup, ytdlp_update, ytdlp_version)


INSTANCE_PORT = 47321          # localhost port used to keep a single copy running
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "WLEDStreamer"


def claim_single_instance():
    """Returns a listening socket if we're the first copy, or None if another
    copy is already running (in which case it's asked to show its window)."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", INSTANCE_PORT))
        srv.listen(2)
        return srv
    except OSError:
        srv.close()
        try:
            with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=2) as c:
                c.sendall(b"show")
        except OSError:
            pass
        return None


def autostart_command():
    if getattr(sys, "frozen", False):                      # built .exe
        return f'"{sys.executable}" --minimized'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw                                          # no console window
    return f'"{exe}" "{os.path.abspath(sys.argv[0])}" --minimized'


def autostart_supported():
    try:
        import winreg  # noqa: F401
        return True
    except ImportError:
        return False


def set_autostart(enabled):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def get_autostart():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
            return True
    except (ImportError, OSError):
        return False


def make_tray_image(streaming):
    """A little 4x4 LED-matrix icon; lit when streaming, dim when idle."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 61, 61), radius=10, fill=(25, 25, 30, 255))
    lit = [(255, 60, 60), (255, 160, 0), (255, 230, 0), (60, 220, 80),
           (0, 200, 255), (70, 110, 255), (170, 80, 255), (255, 80, 200)]
    for r in range(4):
        for c in range(4):
            x, y = 9 + c * 12, 9 + r * 12
            col = lit[(r + c) % len(lit)] if streaming else (80, 80, 90)
            d.ellipse((x, y, x + 9, y + 9), fill=col + (255,))
    return img


# --------------------------------------------------------------------------- #
class ReceiverDialog(tk.Toplevel):
    PREVIEW_PX = 192
    DEVICES = {"wled": "WLED", "moonlight": "MoonLight (MoonModules)"}
    LAYOUTS = {"matrix": "Plain matrix", "triumvirate": "LED Triumvirate cube"}
    PITCHES = {"2": "P2 (128 mm faces)", "2.5": "P2.5 (160 mm faces)"}

    def __init__(self, parent, receiver, title, app=None, rid=None):
        super().__init__(parent)
        self.app, self.rid = app, rid           # main window + which receiver (None = not added yet)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        self._test_result = None
        r = receiver
        pad = {"padx": 8, "pady": 4}
        body = ttk.Frame(self, padding=10)
        body.grid(sticky="nsew")

        dev = ttk.LabelFrame(body, text="Receiver")
        dev.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(dev, text="Name:").grid(row=0, column=0, sticky="w", **pad)
        self.name_var = tk.StringVar(value=r["name"])
        ttk.Entry(dev, textvariable=self.name_var, width=24).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(dev, text="IP / hostname:").grid(row=1, column=0, sticky="w", **pad)
        self.host_var = tk.StringVar(value=r["host"])
        ttk.Entry(dev, textvariable=self.host_var, width=24).grid(row=1, column=1, sticky="w", **pad)
        ttk.Button(dev, text="Test", command=self.test_connection).grid(row=1, column=2, **pad)
        ttk.Label(dev, text="Device:").grid(row=2, column=0, sticky="w", **pad)
        self.device_var = tk.StringVar(value=self.DEVICES[r.get("device", "wled")])
        cb = ttk.Combobox(dev, textvariable=self.device_var, values=list(self.DEVICES.values()),
                          state="readonly", width=21)
        cb.grid(row=2, column=1, sticky="w", **pad)
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        ttk.Label(dev, text="Pixel layout:").grid(row=3, column=0, sticky="w", **pad)
        self.layout_var = tk.StringVar(value=self.LAYOUTS[r.get("layout", "matrix")])
        cb = ttk.Combobox(dev, textvariable=self.layout_var, values=list(self.LAYOUTS.values()),
                          state="readonly", width=21)
        cb.grid(row=3, column=1, sticky="w", **pad)
        cb.bind("<<ComboboxSelected>>", lambda e: (setattr(self, "_layout_picked", True), self.on_layout_change()))
        ttk.Label(dev, text="Matrix size:").grid(row=4, column=0, sticky="w", **pad)
        self.size_var = tk.StringVar(value=r["size"])
        self.size_entry = ttk.Entry(dev, textvariable=self.size_var, width=10)
        self.size_entry.grid(row=4, column=1, sticky="w", **pad)

        # LED Triumvirate: which face each chained panel is on, and how it's turned
        self.tri_frame = ttk.Frame(dev)
        self.tri_frame.grid(row=5, column=0, columnspan=3, sticky="w", padx=4)
        self.tri_vars = []
        for i, (face, rot) in enumerate(r.get("tri_panels") or RECEIVER_DEFAULTS["tri_panels"]):
            ttk.Label(self.tri_frame, text=f"Chain panel {i + 1}:").grid(row=i, column=0, sticky="w", padx=4, pady=2)
            fv = tk.StringVar(value=TRI_FACES[face])
            rv = tk.StringVar(value=TRI_ROTATIONS[rot])
            ttk.Combobox(self.tri_frame, textvariable=fv, values=TRI_FACES, state="readonly", width=6).grid(
                row=i, column=1, padx=4, pady=2)
            ttk.Combobox(self.tri_frame, textvariable=rv, values=TRI_ROTATIONS, state="readonly", width=4).grid(
                row=i, column=2, padx=4, pady=2)
            ttk.Label(self.tri_frame, text="°").grid(row=i, column=3, sticky="w")
            fv.trace_add("write", lambda *a: self.on_layout_change())
            rv.trace_add("write", lambda *a: self.on_layout_change())
            self.tri_vars.append((fv, rv))
        ttk.Label(self.tri_frame, text="Panel 1 is the one plugged into the board. Content is drawn\n"
                                       "on a 128×128 canvas; the cube shows its middle hexagon.",
                  foreground="gray", justify="left").grid(row=3, column=0, columnspan=4, sticky="w", padx=4,
                                                          pady=(2, 4))
        ttk.Label(self.tri_frame, text="Panels:").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        self.pitch_var = tk.StringVar(value=self.PITCHES[r.get("tri_pitch", "2")])
        cb = ttk.Combobox(self.tri_frame, textvariable=self.pitch_var, values=list(self.PITCHES.values()),
                          state="readonly", width=18)
        cb.grid(row=4, column=1, columnspan=3, sticky="w", padx=4, pady=2)
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_layout_change())
        self.tri_row = [dict(c) for c in (r.get("tri_row") or [])]
        rowf = ttk.Frame(self.tri_frame)
        rowf.grid(row=5, column=0, columnspan=4, sticky="w", padx=4, pady=(2, 4))
        ttk.Button(rowf, text="Cubes in a row…", command=self.edit_row).pack(side="left")
        self.row_info = ttk.Label(rowf, foreground="gray")
        self.row_info.pack(side="left", padx=8)
        self._row_summary()

        # MoonLight: which layers to switch when streaming starts and stops
        self.ml_frame = ttk.Frame(dev)
        self.ml_frame.grid(row=6, column=0, columnspan=3, sticky="w", padx=4)
        ttk.Label(self.ml_frame, text="Stream layer:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.ml_stream_var = tk.StringVar(value=r.get("ml_stream_layer", "Stream"))
        ttk.Entry(self.ml_frame, textvariable=self.ml_stream_var, width=14).grid(row=0, column=1, sticky="w",
                                                                                padx=4, pady=2)
        ttk.Button(self.ml_frame, text="Set up on device", command=self.setup_moonlight).grid(
            row=0, column=2, padx=4, pady=2)
        ttk.Label(self.ml_frame, text="Effects layer:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.ml_effects_var = tk.StringVar(value=r.get("ml_effects_layer", "Layer"))
        self.ml_effects_cb = ttk.Combobox(self.ml_frame, textvariable=self.ml_effects_var, width=12)
        self.ml_effects_cb.grid(row=1, column=1, sticky="w", padx=4, pady=2)
        ttk.Label(self.ml_frame, text="(switched off while streaming)", foreground="gray").grid(
            row=1, column=2, sticky="w", padx=4)
        self.ml_info = ttk.Label(self.ml_frame, text="", foreground="gray", wraplength=360, justify="left")
        self.ml_info.grid(row=2, column=0, columnspan=3, sticky="w", padx=4, pady=(0, 4))

        self.dev_info = ttk.Label(dev, text="", foreground="gray", wraplength=380, justify="left")
        self.dev_info.grid(row=7, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 6))

        med = ttk.LabelFrame(body, text="Content")
        med.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.source_var = tk.StringVar(value=r.get("source", "file"))
        srcbox = ttk.Frame(med)
        srcbox.grid(row=0, column=0, columnspan=3, sticky="w", **pad)
        row = ttk.Frame(srcbox)
        row.pack(anchor="w")
        ttk.Radiobutton(row, text="GIF / video file", value="file", variable=self.source_var,
                        command=self.on_source_change).pack(side="left")
        ttk.Radiobutton(row, text="Animation", value="animation", variable=self.source_var,
                        command=self.on_source_change).pack(side="left", padx=(12, 0))
        ttk.Radiobutton(row, text="YouTube link", value="youtube", variable=self.source_var,
                        command=self.on_source_change).pack(side="left", padx=(12, 0))
        row2 = ttk.Frame(srcbox)
        row2.pack(anchor="w", pady=(4, 0))
        ttk.Radiobutton(row2, text="Clock / weather / stocks", value="info", variable=self.source_var,
                        command=self.on_source_change).pack(side="left")
        ttk.Radiobutton(row2, text="Bluesky feed", value="bluesky", variable=self.source_var,
                        command=self.on_source_change).pack(side="left", padx=(12, 0))
        ttk.Radiobutton(row2, text="Folder (rotate)", value="folder", variable=self.source_var,
                        command=self.on_source_change).pack(side="left", padx=(12, 0))
        self.info_settings = normalize_info(r.get("info"))

        self.file_frame = ttk.Frame(med)
        self.file_frame.grid(row=1, column=0, columnspan=3, sticky="w")
        self.file_var = tk.StringVar(value=r["file"])
        ttk.Entry(self.file_frame, textvariable=self.file_var, width=38).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(self.file_frame, text="Browse…", command=self.browse).grid(row=0, column=2, **pad)
        ttk.Label(self.file_frame, text="Fit:").grid(row=1, column=0, sticky="w", **pad)
        self.fit_var = tk.StringVar(value=r["fit"])
        ttk.Combobox(self.file_frame, textvariable=self.fit_var, values=["contain", "cover", "stretch"],
                     state="readonly", width=10).grid(row=1, column=1, sticky="w", **pad)

        self.yt_frame = ttk.Frame(med)
        self.yt_frame.grid(row=1, column=0, columnspan=3, sticky="w")
        self.yt_var = tk.StringVar(value=r.get("youtube_url", ""))
        ttk.Entry(self.yt_frame, textvariable=self.yt_var, width=38).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(self.yt_frame, text="Check link", command=self.check_youtube).grid(row=0, column=2, **pad)
        ttk.Label(self.yt_frame, text="Fit:").grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(self.yt_frame, textvariable=self.fit_var, values=["contain", "cover", "stretch"],
                     state="readonly", width=10).grid(row=1, column=1, sticky="w", **pad)
        ttk.Button(self.yt_frame, text="Update YouTube support", command=self.update_youtube).grid(row=1, column=2, **pad)
        self.yt_info = ttk.Label(self.yt_frame, foreground="gray", wraplength=380, justify="left",
                                 text="Paste a video or live-stream link. Videos are downloaded once (small, "
                                      "no sound) and looped; live streams play directly.")
        self.yt_info.grid(row=2, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        self.folder_frame = ttk.Frame(med)
        self.folder_frame.grid(row=1, column=0, columnspan=3, sticky="w")
        ff = self.folder_frame
        ttk.Label(ff, text="Folder:").grid(row=0, column=0, sticky="w", **pad)
        self.folder_var = tk.StringVar(value=r.get("folder", ""))
        ttk.Entry(ff, textvariable=self.folder_var, width=34).grid(row=0, column=1, sticky="w", **pad)
        ttk.Button(ff, text="Browse…", command=self.browse_folder).grid(row=0, column=2, **pad)
        row = ttk.Frame(ff)
        row.grid(row=1, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(row, text="Change every").pack(side="left")
        self.folder_min_var = tk.StringVar(value=f"{r.get('folder_minutes', 5):g}")
        ttk.Spinbox(row, from_=0.5, to=1440, increment=0.5, width=6,
                    textvariable=self.folder_min_var).pack(side="left", padx=4)
        ttk.Label(row, text="minutes").pack(side="left")
        self.folder_order_var = tk.StringVar(value=r.get("folder_order", "order"))
        ttk.Radiobutton(row, text="In order", value="order", variable=self.folder_order_var).pack(side="left", padx=(16, 0))
        ttk.Radiobutton(row, text="Shuffle", value="shuffle", variable=self.folder_order_var).pack(side="left", padx=(8, 0))
        row = ttk.Frame(ff)
        row.grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        self.folder_sub_var = tk.BooleanVar(value=r.get("folder_subfolders", False))
        ttk.Checkbutton(row, text="Include subfolders", variable=self.folder_sub_var,
                        command=self.count_folder).pack(side="left")
        ttk.Label(row, text="   Fit:").pack(side="left")
        ttk.Combobox(row, textvariable=self.fit_var, values=["contain", "cover", "stretch"],
                     state="readonly", width=10).pack(side="left", padx=4)
        self.folder_info = ttk.Label(ff, foreground="gray", wraplength=380, justify="left",
                                     text="GIFs, videos and pictures in the folder play one after another. "
                                          "New files join in on the next round.")
        self.folder_info.grid(row=3, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))
        self.folder_var.trace_add("write", lambda *a: self.after_idle(self.count_folder))
        self.count_folder()

        self.bsky_frame = ttk.Frame(med)
        self.bsky_frame.grid(row=1, column=0, columnspan=3, sticky="w")
        bf = self.bsky_frame
        ttk.Label(bf, text="Bluesky account:").grid(row=0, column=0, sticky="w", **pad)
        self.bsky_var = tk.StringVar(value=r.get("bsky_handle", ""))
        ttk.Entry(bf, textvariable=self.bsky_var, width=24).grid(row=0, column=1, sticky="w", **pad)
        ttk.Button(bf, text="Check", command=self.check_bluesky).grid(row=0, column=2, **pad)
        row = ttk.Frame(bf)
        row.grid(row=1, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(row, text="Show the latest").pack(side="left")
        self.bsky_count_var = tk.IntVar(value=r.get("bsky_count", 5))
        ttk.Spinbox(row, from_=1, to=20, width=3, textvariable=self.bsky_count_var).pack(side="left", padx=4)
        ttk.Label(row, text="posts,").pack(side="left")
        self.bsky_secs_var = tk.IntVar(value=r.get("bsky_seconds", 10))
        ttk.Spinbox(row, from_=3, to=120, width=4, textvariable=self.bsky_secs_var).pack(side="left", padx=4)
        ttk.Label(row, text="seconds per photo").pack(side="left")
        row = ttk.Frame(bf)
        row.grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        self.bsky_today_var = tk.BooleanVar(value=r.get("bsky_today", True))
        self.bsky_cap_var = tk.BooleanVar(value=r.get("bsky_captions", True))
        self.bsky_vid_var = tk.BooleanVar(value=r.get("bsky_videos", True))
        ttk.Checkbutton(row, text="Only today's (when there are any)", variable=self.bsky_today_var).pack(side="left")
        ttk.Checkbutton(row, text="Captions", variable=self.bsky_cap_var).pack(side="left", padx=(10, 0))
        ttk.Checkbutton(row, text="Play videos", variable=self.bsky_vid_var).pack(side="left", padx=(10, 0))
        row = ttk.Frame(bf)
        row.grid(row=3, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(row, text="Fit:").pack(side="left")
        ttk.Combobox(row, textvariable=self.fit_var, values=["contain", "cover", "stretch"],
                     state="readonly", width=10).pack(side="left", padx=4)
        self.bsky_info = ttk.Label(bf, foreground="gray", wraplength=380, justify="left",
                                   text="Any public Bluesky account - e.g. weratedogs.com. New posts are "
                                        "checked every 5 minutes; no Bluesky account needed.")
        self.bsky_info.grid(row=4, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        self.anim_frame = ttk.Frame(med)
        self.anim_frame.grid(row=2, column=0, columnspan=3, sticky="w")
        ttk.Label(self.anim_frame, text="Animation:").grid(row=0, column=0, sticky="w", **pad)
        self.anim_choice = tk.StringVar()
        self.anim_combo = ttk.Combobox(self.anim_frame, textvariable=self.anim_choice, state="readonly", width=30, height=24)
        self.anim_combo.grid(row=0, column=1, sticky="w", **pad)
        self.anim_combo.bind("<<ComboboxSelected>>", lambda e: self.on_animation_change())
        ttk.Label(self.anim_frame, text="Frame rate:").grid(row=1, column=0, sticky="w", **pad)
        row = ttk.Frame(self.anim_frame)
        row.grid(row=1, column=1, sticky="w", **pad)
        self.fps_var = tk.IntVar(value=r.get("anim_fps", 30))
        ttk.Spinbox(row, from_=5, to=60, increment=5, textvariable=self.fps_var, width=5).pack(side="left")
        ttk.Label(row, text="fps").pack(side="left", padx=(4, 0))
        self.anim_about = ttk.Label(self.anim_frame, text="", foreground="gray", wraplength=330, justify="left")
        self.anim_about.grid(row=2, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        info_row = ttk.Frame(med)
        info_row.grid(row=5, column=0, columnspan=3, sticky="w", **pad)
        ttk.Button(info_row, text="Clock, weather, calendar & stocks…", command=self.edit_info).pack(side="left")
        self.info_summary = ttk.Label(info_row, text="", foreground="gray", wraplength=300, justify="left")
        self.info_summary.pack(side="left", padx=(8, 0))
        self.update_info_summary()

        common = ttk.Frame(med)
        common.grid(row=3, column=0, columnspan=3, sticky="w")
        ttk.Label(common, text="Brightness:").grid(row=0, column=0, sticky="w", **pad)
        self.bri_var = tk.IntVar(value=r["brightness"])
        row = ttk.Frame(common)
        row.grid(row=0, column=1, columnspan=2, sticky="w", **pad)
        ttk.Scale(row, from_=1, to=100, variable=self.bri_var, length=180,
                  command=lambda v: self.bri_lbl.config(text=f"{int(float(v))}%")).pack(side="left")
        self.bri_lbl = ttk.Label(row, text=f"{r['brightness']}%", width=5)
        self.bri_lbl.pack(side="left", padx=(6, 0))
        ttk.Label(common, text="When stopped:").grid(row=1, column=0, sticky="w", **pad)
        self.stop_var = tk.StringVar(value=r["stop_action"])
        row = ttk.Frame(common)
        row.grid(row=1, column=1, columnspan=2, sticky="w", **pad)
        ttk.Radiobutton(row, text="Back to its own effects", value="effects", variable=self.stop_var).pack(side="left")
        ttk.Radiobutton(row, text="Turn it off", value="off", variable=self.stop_var).pack(side="left", padx=(8, 0))
        self.launch_var = tk.BooleanVar(value=r["stream_on_launch"])
        ttk.Checkbutton(common, text="Start streaming when the app opens (if no schedule)",
                        variable=self.launch_var).grid(row=2, column=0, columnspan=3, sticky="w", **pad)

        # Right-hand panel: animation preview + its settings
        self.anim_panel = ttk.LabelFrame(body, text="Animation settings")
        self.anim_panel.grid(row=0, column=1, rowspan=4, sticky="nsew", padx=(10, 0))
        self.anim_preview = tk.Label(self.anim_panel, bg="black", width=self.PREVIEW_PX, height=self.PREVIEW_PX)
        self.anim_preview.grid(row=0, column=0, padx=8, pady=8)
        self.params_frame = ttk.Frame(self.anim_panel)
        self.params_frame.grid(row=1, column=0, sticky="new", padx=4)
        self.reset_btn = ttk.Button(self.anim_panel, text="Reset to defaults", command=self.reset_params)
        self.reset_btn.grid(row=2, column=0, sticky="w", padx=8, pady=8)
        self.anim_error = ttk.Label(self.anim_panel, text="", foreground="red", wraplength=self.PREVIEW_PX)
        self.anim_error.grid(row=3, column=0, sticky="w", padx=8)

        # animation state
        self.all_params = {k: dict(v) for k, v in (r.get("anim_params") or {}).items()}
        self.anim_name = r.get("animation") or "plasma.py"
        self.anim_choices = []                    # [(label, file name)]
        self.param_vars = {}
        self.preview_gen = None
        self.preview_t0 = time.monotonic()
        self._preview_job = None
        self._rebuild_job = None
        self.anim_available = True
        try:
            self.anim_choices = [(f"{title}" + ("  (mine)" if group != "Built-in" else ""), name)
                                 for title, name, group in animation_list()]
        except Exception as err:
            self.anim_available = False
            self.anim_about.config(text=str(err), foreground="red")
        self.anim_combo["values"] = [label for label, _ in self.anim_choices]
        names = [n for _, n in self.anim_choices]
        if self.anim_name not in names and names:
            self.anim_name = names[0]
        if self.anim_name in names:
            self.anim_choice.set(self.anim_choices[names.index(self.anim_name)][0])

        sch = ttk.LabelFrame(body, text="Schedule")
        sch.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.sched_var = tk.BooleanVar(value=r["schedule_enabled"])
        ttk.Checkbutton(sch, text="Start and stop this receiver automatically",
                        variable=self.sched_var).grid(row=0, column=0, columnspan=4, sticky="w", **pad)
        ttk.Label(sch, text="On at:").grid(row=1, column=0, sticky="w", **pad)
        self.on_var = tk.StringVar(value=r["on_time"])
        ttk.Entry(sch, textvariable=self.on_var, width=7).grid(row=1, column=1, sticky="w", **pad)
        ttk.Label(sch, text="Off at:").grid(row=1, column=2, sticky="w", **pad)
        self.off_var = tk.StringVar(value=r["off_time"])
        ttk.Entry(sch, textvariable=self.off_var, width=7).grid(row=1, column=3, sticky="w", **pad)
        row = ttk.Frame(sch)
        row.grid(row=2, column=0, columnspan=4, sticky="w", padx=4, pady=(0, 2))
        self.day_vars = []
        for i, d in enumerate(DAYS):
            v = tk.BooleanVar(value=r["days"][i])
            self.day_vars.append(v)
            ttk.Checkbutton(row, text=d, variable=v).pack(side="left", padx=2)
        ttk.Label(sch, text="24-hour HH:MM. Off earlier than On runs overnight.",
                  foreground="gray").grid(row=3, column=0, columnspan=4, sticky="w", padx=8, pady=(0, 6))

        btns = ttk.Frame(body)
        btns.grid(row=3, column=0, sticky="ew")
        self.dlg_start_btn = ttk.Button(btns, text="▶  Start", command=self.start_here)
        self.dlg_start_btn.pack(side="left")
        self.dlg_stop_btn = ttk.Button(btns, text="■  Stop", command=self.stop_here)
        self.dlg_stop_btn.pack(side="left", padx=(6, 0))
        self.dlg_stop_btn.state(["disabled"])
        self.dlg_status = ttk.Label(btns, text="", foreground="gray", width=10)
        self.dlg_status.pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="OK", command=self.ok).pack(side="right", padx=(0, 6))
        if self.app is None:
            self.dlg_start_btn.state(["disabled"])
            self.dlg_stop_btn.state(["disabled"])
        self.after(100, self._poll_running)
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.on_device_change()
        self.on_layout_change(quiet=True)
        self._layout_picked = bool(receiver.get("host"))   # an existing receiver keeps its layout on Test
        self.on_source_change()
        self.size_var.trace_add("write", lambda *a: self.source_var.get() == "animation"
                                and self.anim_available and self.set_param_refresh())

        self.update_idletasks()
        x = parent.winfo_rootx() + 40
        y = parent.winfo_rooty() + 40
        self.geometry(f"+{x}+{y}")
        self.grab_set()
        self.focus_set()

    # ---------- clock / weather / stocks ----------
    def update_info_summary(self):
        i = self.info_settings
        bits = []
        if i["zip"]:
            bits.append(f"weather for {i['zip']}")
        if i["sports"]:
            n = len(i["sports"].split(","))
            bits.append(f"{n} sport{'s' if n != 1 else ''}")
        cals = parse_cal_urls(i["calendars"])
        if cals:
            bits.append(f"{len(cals)} calendar{'s' if len(cals) != 1 else ''}")
        syms = parse_symbols(i["stocks"])
        if syms:
            bits.append(f"{len(syms)} stock{'s' if len(syms) != 1 else ''}")
        if i["overlay"] != "none":
            bits.insert(0, f"strip at the {i['overlay']}")
        elif self.source_var.get() != "info":
            bits.insert(0, "no strip")
        self.info_summary.config(text=", ".join(bits).capitalize() if bits else "Not set up yet")

    def edit_info(self):
        try:
            size = TRI_CANVAS if self.layout_key() == "triumvirate" else parse_size(self.size_var.get())
        except ValueError:
            size = (64, 32)
        dlg = InfoDialog(self, self.info_settings, size, info_screen=self.source_var.get() == "info",
                         cube=self.layout_key() == "triumvirate")
        self.wait_window(dlg)
        if dlg.result is not None:
            self.info_settings = dlg.result
            self.update_info_summary()

    # ---------- Bluesky ----------
    def check_bluesky(self):
        handle = clean_handle(self.bsky_var.get())
        if not handle:
            self.bsky_info.config(text="Enter a Bluesky handle, e.g. weratedogs.com", foreground="red")
            return
        self.bsky_var.set(handle)

        def done(res):
            import datetime
            name, posts = res
            today = datetime.datetime.now().astimezone().date()
            n_today = sum(1 for p in posts if p["created"] and p["created"].date() == today)
            latest = posts[0]["text"][:90] if posts else ""
            self.bsky_info.config(foreground="green", text=(
                f"✓ {name}: {len(posts)} recent posts with photos or videos, {n_today} today."
                + (f"\nLatest: {latest}" if latest else "")))
            with BLUESKY.lock:                                 # use it straight away
                BLUESKY.data[handle] = (time.time(), name, posts)
        self._yt_background("Looking up the account…", lambda: fetch_bluesky(handle), done,
                            label=self.bsky_info)

    # ---------- YouTube ----------
    def _yt_background(self, label_text, work, done, label=None):
        label = label or self.yt_info
        label.config(text=label_text, foreground="gray")
        box = {}

        def run():
            try:
                box["ok"] = work()
            except Exception as err:
                box["err"] = err
        threading.Thread(target=run, daemon=True).start()

        def poll():
            if not self.winfo_exists():
                return
            if not box:
                self.after(200, poll)
            elif "err" in box:
                label.config(text="✗ " + _yt_error(box["err"]), foreground="red")
            else:
                done(box["ok"])
        self.after(200, poll)

    def check_youtube(self):
        url = self.yt_var.get().strip()
        if not re.match(r"https?://", url):
            self.yt_info.config(text="Paste a link starting with https://", foreground="red")
            return

        def done(info):
            if info["live"]:
                extra = "live stream"
            elif info["duration"]:
                m, sec = divmod(int(info["duration"]), 60)
                extra = f"{m // 60}:{m % 60:02d}:{sec:02d}" if m >= 60 else f"{m}:{sec:02d}"
            else:
                extra = "video"
            self.yt_info.config(text=f"✓ {info['title']}  ({extra})", foreground="green")
        self._yt_background("Looking up the link…" if ytdlp_version() else
                            "Getting YouTube support (one-time download)…", lambda: youtube_lookup(url), done)

    def update_youtube(self):
        old = ytdlp_version()
        self._yt_background("Updating YouTube support…", ytdlp_update,
                            lambda v: self.yt_info.config(
                                text=f"✓ YouTube support is up to date (yt-dlp {v})" +
                                     (f", was {old}." if old and old != v else ".") +
                                     " Restart running YouTube streams to use it.", foreground="green"))

    # ---------- animation panel ----------
    def on_source_change(self):
        if self.source_var.get() == "youtube":
            self.yt_frame.grid()
        else:
            self.yt_frame.grid_remove()
        if self.source_var.get() == "bluesky":
            self.bsky_frame.grid()
        else:
            self.bsky_frame.grid_remove()
        if self.source_var.get() == "folder":
            self.folder_frame.grid()
        else:
            self.folder_frame.grid_remove()
        if hasattr(self, "info_summary"):
            self.update_info_summary()
        if self.source_var.get() in ("info", "bluesky", "folder"):
            self.file_frame.grid_remove()
            self.anim_frame.grid_remove()
            self.anim_panel.grid_remove()
            self.stop_preview()
        elif self.source_var.get() == "youtube":
            self.file_frame.grid_remove()
            self.anim_frame.grid_remove()
            self.anim_panel.grid_remove()
            self.stop_preview()
        elif self.source_var.get() == "animation":
            self.file_frame.grid_remove()
            self.anim_frame.grid()
            self.anim_panel.grid()
            if self.anim_available:
                self.on_animation_change(keep_name=True)
        else:
            self.anim_frame.grid_remove()
            self.file_frame.grid()
            self.anim_panel.grid_remove()
            self.stop_preview()

    def on_animation_change(self, keep_name=False):
        if not keep_name:
            labels = [label for label, _ in self.anim_choices]
            if self.anim_choice.get() in labels:
                self.anim_name = self.anim_choices[labels.index(self.anim_choice.get())][1]
        try:
            info = animation_info(self.anim_name)
        except Exception as err:
            self.anim_about.config(text=str(err), foreground="red")
            return
        self.anim_about.config(text=info.get("about") or "", foreground="gray")
        self.anim_panel.config(text=f"{info['title']} – settings")
        self.build_param_widgets(info.get("params") or {})
        self.restart_preview()

    def current_values(self):
        return self.all_params.setdefault(self.anim_name, {})

    def build_param_widgets(self, params):
        for w in self.params_frame.winfo_children():
            w.destroy()
        self.param_vars = {}
        values = self.current_values()
        if not params:
            ttk.Label(self.params_frame, text="This animation has no settings.",
                      foreground="gray").grid(row=0, column=0, padx=4, pady=4, sticky="w")
        for i, (key, p) in enumerate(params.items()):
            label = getattr(p, "label", None) or key.replace("_", " ").capitalize()
            ttk.Label(self.params_frame, text=label + ":").grid(row=i, column=0, sticky="w", padx=4, pady=3)
            cell = ttk.Frame(self.params_frame)
            cell.grid(row=i, column=1, sticky="w", padx=4, pady=3)
            current = values.get(key)
            if p.kind == "slider":
                v = p.value(current)
                var = tk.DoubleVar(value=v)
                fmt = (lambda x: f"{int(round(x))}") if p.step == 1 else (lambda x: f"{x:.2f}")
                lbl = ttk.Label(cell, text=fmt(v), width=6)

                def on_slide(val, key=key, p=p, lbl=lbl, fmt=fmt):
                    x = float(val)
                    if p.step == 1:
                        x = int(round(x))
                    lbl.config(text=fmt(x))
                    self.set_param(key, x)
                ttk.Scale(cell, from_=p.lo, to=p.hi, variable=var, length=130, command=on_slide).pack(side="left")
                lbl.pack(side="left", padx=(4, 0))
            elif p.kind == "color":
                hexval = current if isinstance(current, str) else p.default
                swatch = tk.Label(cell, width=4, bg=hexval, relief="sunken")
                swatch.pack(side="left")

                def pick(key=key, swatch=swatch):
                    res = colorchooser.askcolor(color=swatch.cget("bg"), parent=self, title="Choose a colour")
                    if res and res[1]:
                        swatch.config(bg=res[1])
                        self.set_param(key, res[1])
                ttk.Button(cell, text="Choose…", command=pick).pack(side="left", padx=(6, 0))
                var = swatch
            elif p.kind == "dropdown":
                var = tk.StringVar(value=p.value(current))
                cb = ttk.Combobox(cell, textvariable=var, values=p.choices, state="readonly", width=14)
                cb.pack(side="left")
                cb.bind("<<ComboboxSelected>>", lambda e, key=key, var=var: self.set_param(key, var.get()))
            elif p.kind == "checkbox":
                var = tk.BooleanVar(value=p.value(current))
                ttk.Checkbutton(cell, variable=var,
                                command=lambda key=key, var=var: self.set_param(key, var.get())).pack(side="left")
            else:                                      # text
                var = tk.StringVar(value=p.value(current))
                ttk.Entry(cell, textvariable=var, width=20,
                          show="*" if getattr(p, "secret", False) else "").pack(side="left")
                var.trace_add("write", lambda *a, key=key, var=var: self.set_param(key, var.get()))
            self.param_vars[key] = var

    def set_param(self, key, value):
        self.current_values()[key] = value
        # rebuild the preview a moment after the last change (sliders fire a lot)
        if self._rebuild_job:
            self.after_cancel(self._rebuild_job)
        self._rebuild_job = self.after(250, self.restart_preview)

    def set_param_refresh(self):
        """Re-run the preview shortly after the matrix size is edited."""
        if self._rebuild_job:
            self.after_cancel(self._rebuild_job)
        self._rebuild_job = self.after(400, self.restart_preview)

    def reset_params(self):
        self.all_params[self.anim_name] = {}
        self.on_animation_change(keep_name=True)

    # ---------- device / layout ----------
    def device_key(self):
        return {v: k for k, v in self.DEVICES.items()}.get(self.device_var.get(), "wled")

    def layout_key(self):
        return {v: k for k, v in self.LAYOUTS.items()}.get(self.layout_var.get(), "matrix")

    def tri_panels(self):
        return [[TRI_FACES.index(fv.get()), TRI_ROTATIONS.index(rv.get())] for fv, rv in self.tri_vars]

    def tri_pitch(self):
        return {v: k for k, v in self.PITCHES.items()}.get(self.pitch_var.get(), "2")

    def tri_layout(self):
        """Just the cube / row settings, as a receiver dict (for previews)."""
        return normalize_receiver({"layout": "triumvirate", "tri_panels": self.tri_panels(),
                                   "tri_pitch": self.tri_pitch(), "tri_row": self.tri_row})

    def _row_summary(self):
        n = len(self.tri_row)
        self.row_info.config(text=f"This cube + {n} more, streamed as one canvas" if n else "Just this cube")

    def edit_row(self):
        dlg = CubeRowDialog(self, self.tri_row, self.tri_panels(), self.device_key(), self.tri_pitch(),
                            self.ml_stream_var.get().strip() or "Stream")
        self.wait_window(dlg)
        if dlg.result is not None:
            self.tri_row = dlg.result
            self._row_summary()
            self.on_layout_change()

    def on_device_change(self):
        if self.device_key() == "moonlight":
            self.ml_frame.grid()
        else:
            self.ml_frame.grid_remove()

    def on_layout_change(self, quiet=False):
        cube = self.layout_key() == "triumvirate"
        if cube:
            self.tri_frame.grid()
            w, h = canvas_size(self.tri_layout())
            self.size_var.set(f"{w}x{h}")
            self.size_entry.state(["disabled"])
        else:
            self.tri_frame.grid_remove()
            self.size_entry.state(["!disabled"])
        if cube and len({f for f, _ in self.tri_panels()}) < 3:
            self.dev_info.config(text="Each chain panel needs a different face.", foreground="red")
        elif self.dev_info.cget("text") == "Each chain panel needs a different face.":
            self.dev_info.config(text="")
        if not quiet and self.source_var.get() == "animation" and self.anim_available:
            self.set_param_refresh()                      # redraw the preview with the new mask

    def preview_mapper(self):
        if self.layout_key() != "triumvirate":
            return None
        try:
            return get_mapper(self.tri_layout())
        except Exception:
            return None

    def setup_moonlight(self):
        host = self.host_var.get().strip()
        layer = self.ml_stream_var.get().strip() or "Stream"
        if not host:
            self.ml_info.config(text="Enter the IP address first.", foreground="red")
            return
        mapped_by = "sender" if self.layout_key() == "triumvirate" else "receiver"
        if not messagebox.askyesno(APP_NAME, f"Create (or fix) a layer called “{layer}” on {host}?\n\n"
                                   f"It holds MoonLight's Network Receive effect (mapped by: {mapped_by}) and "
                                   "stays switched off until you start streaming. Your own layers aren't changed.",
                                   parent=self):
            return
        self.ml_info.config(text="Setting up…", foreground="gray")
        self._ml_result = None

        def work():
            try:
                ml_setup_stream_layer(host, layer, mapped_by)
                layers = ml_layers(host) or []
                self._ml_result = ("ok", (layers, ml_receive_modes(host, layers)))
            except Exception as err:
                self._ml_result = ("err", str(err))

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self._poll_ml_setup)

    def _poll_ml_setup(self):
        if not self.winfo_exists():
            return
        if self._ml_result is None:
            self.after(100, self._poll_ml_setup)
            return
        kind, val = self._ml_result
        if kind == "err":
            self.ml_info.config(text=f"✗ Couldn't set it up: {val}", foreground="red")
            return
        self.show_layers(*val)

    def show_layers(self, layers, receive=None):
        """Fill in the effects-layer choices and check the stream layer, from MoonLight's layer list."""
        stream = self.ml_stream_var.get().strip() or "Stream"
        names = [n for n, _, _ in layers]
        others = [n for n in names if n != stream]
        self.ml_effects_cb["values"] = others
        if self.ml_effects_var.get() not in others and others:
            self.ml_effects_var.set(others[0])
        found = [kids for n, _, kids in layers if n == stream]
        if not found:
            note, color = f"No layer called “{stream}” yet - press Set up on device.", "#b06000"
        elif not any(t == "NetworkReceiveEffect" for _, t in found[0]):
            note, color = f"“{stream}” has no Network Receive effect - press Set up on device.", "#b06000"
        else:
            want = "sender" if self.layout_key() == "triumvirate" else "receiver"
            have = (receive or {}).get(stream, (None, None))[1]
            if have and have not in (want, "?"):
                note, color = (f"“{stream}” is mapped by {have}, but this pixel layout needs {want} - "
                               "press Set up on device to fix it."), "#b06000"
            else:
                note, color = f"✓ “{stream}” is ready. Layers: {', '.join(names)}.", "green"
        self.ml_info.config(text=note, foreground=color)

    def preview_size(self):
        if self.layout_key() == "triumvirate":
            return canvas_size(self.tri_layout())
        try:
            return parse_size(self.size_var.get())
        except ValueError:
            return (128, 128)

    def restart_preview(self):
        self._rebuild_job = None
        self.stop_preview()
        try:
            w, h = self.preview_size()
            self.preview_gen = scripting().ScriptGen(
                {"file": self.anim_name, "params": dict(self.current_values())}, w, h)
            self.anim_error.config(text=self.preview_gen.error if self.preview_gen.ns is None else "")
        except Exception as err:
            self.preview_gen = None
            self.anim_error.config(text=str(err))
            return
        self.preview_t0 = time.monotonic()
        self._preview_tick()

    def _preview_tick(self):
        if not self.preview_gen or not self.winfo_exists():
            return
        try:
            bgr = self.preview_gen.frame(time.monotonic() - self.preview_t0)
            h, w = bgr.shape[:2]
            rgb = bgr[:, :, ::-1].tobytes()
            mapper = self.preview_mapper()
            if mapper is not None and (w, h) == self.preview_size():
                rgb = mapper.masked(rgb)
            img = render_preview(rgb, (w, h), self.PREVIEW_PX)
            photo = ImageTk.PhotoImage(img)
            self.anim_preview.configure(image=photo)
            self.anim_preview.image = photo
            if self.preview_gen.error:
                self.anim_error.config(text=self.preview_gen.error)
        except Exception as err:
            self.anim_error.config(text=str(err))
        self._preview_job = self.after(40, self._preview_tick)

    def stop_preview(self):
        if self._preview_job:
            try:
                self.after_cancel(self._preview_job)
            except tk.TclError:
                pass
        self._preview_job = None
        self.preview_gen = None

    def destroy(self):
        self.stop_preview()
        if self._rebuild_job:
            try:
                self.after_cancel(self._rebuild_job)
            except tk.TclError:
                pass
        super().destroy()

    def browse_folder(self):
        start = self.folder_var.get() if os.path.isdir(self.folder_var.get()) else None
        path = filedialog.askdirectory(parent=self, title="Choose a folder of GIFs and videos", initialdir=start)
        if path:
            self.folder_var.set(os.path.normpath(path))

    def count_folder(self):
        if not hasattr(self, "folder_info"):
            return
        folder = self.folder_var.get().strip().strip('"')
        if not folder:
            self.folder_info.config(text="Choose a folder of GIFs, videos or pictures.", foreground="gray")
            return
        if not os.path.isdir(folder):
            self.folder_info.config(text="That folder doesn't exist.", foreground="red")
            return
        files = folder_files(folder, self.folder_sub_var.get())
        gifs = sum(1 for f in files if f.lower().endswith(".gif"))
        if files:
            self.folder_info.config(foreground="green", text=(
                f"✓ {len(files)} file{'s' if len(files) != 1 else ''} to rotate ({gifs} GIF{'s' if gifs != 1 else ''}, "
                f"{len(files) - gifs} other) - first: {os.path.basename(files[0])}"))
        else:
            self.folder_info.config(text="No GIFs, videos or pictures in that folder"
                                    + ("" if self.folder_sub_var.get() else " (try Include subfolders)") + ".",
                                    foreground="#b06000")

    def browse(self):
        types = [("Media", " ".join("*" + e for e in sorted(IMAGE_EXTS | VIDEO_EXTS))),
                 ("GIF / images", " ".join("*" + e for e in sorted(IMAGE_EXTS))),
                 ("Video", " ".join("*" + e for e in sorted(VIDEO_EXTS))),
                 ("All files", "*.*")]
        start_dir = os.path.dirname(self.file_var.get()) or os.path.expanduser("~")
        path = filedialog.askopenfilename(parent=self, title="Choose a GIF or video",
                                          filetypes=types, initialdir=start_dir)
        if path:
            self.file_var.set(os.path.normpath(path))

    def test_connection(self):
        host = self.host_var.get().strip()
        if not host:
            self.dev_info.config(text="Enter the IP address first.", foreground="red")
            return
        self.dev_info.config(text="Connecting…", foreground="gray")
        self._test_result = None

        def work():
            try:
                info = wled_get_info(host)
                matrix = (info.get("leds") or {}).get("matrix") or {}
                layers = ml_layers(host) if info.get("product") == "MoonModules" else None
                layout = None
                if layers is not None:
                    try:
                        layout = ml_module(host, "Layouts").get("status")
                    except Exception:
                        pass
                receive = ml_receive_modes(host, layers) if layers is not None else {}
                self._test_result = ("ok", info.get("name", "WLED"), info.get("ver", "?"),
                                     matrix.get("w"), matrix.get("h"), (info.get("leds") or {}).get("count"),
                                     layers, layout, receive)
            except Exception as err:
                self._test_result = ("err", f"Can't reach {host}: {err}")

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self._poll_test)

    def _poll_test(self):
        if not self.winfo_exists():
            return
        res = self._test_result
        if res is None:
            self.after(100, self._poll_test)
            return
        if res[0] == "err":
            self.dev_info.config(text="✗ " + res[1], foreground="red")
            return
        _, name, ver, mw, mh, count, layers, layout, receive = res
        name = name.lstrip("💫 ").strip() or name
        if layers is not None:                               # MoonLight
            self.device_var.set(self.DEVICES["moonlight"])
            self.on_device_change()
            msg = f"✓ {name}  (MoonLight, {count} lights)"
            if layout:
                msg += f" · {layout}"
            size = ml_layout_size(layout)
            if count == TRI_CHAIN[0] * TRI_CHAIN[1] and size == TRI_CHAIN \
                    and self.layout_key() != "triumvirate" and not getattr(self, "_layout_picked", False):
                self.layout_var.set(self.LAYOUTS["triumvirate"])
                self.on_layout_change()
                msg += "\nA 192×64 chain of three panels: layout set to LED Triumvirate cube."
            elif size and self.layout_key() == "matrix":
                self.size_var.set(f"{size[0]}x{size[1]}")
                msg += f"\nMatrix size set to {size[0]}x{size[1]} from MoonLight's layout."
            self.show_layers(layers, receive)
        else:
            self.device_var.set(self.DEVICES["wled"])
            self.on_device_change()
            msg = f"✓ {name}  (WLED {ver})"
            if mw and mh and self.layout_key() == "matrix":
                msg += f"  matrix {mw}x{mh}"
                self.size_var.set(f"{mw}x{mh}")
        if not self.name_var.get().strip() or self.name_var.get().startswith("Receiver "):
            self.name_var.set(name)
        self.dev_info.config(text=msg, foreground="green")

    def ok(self):
        res = self.collect()
        if res is not None:
            self.result = res
            self.destroy()

    def start_here(self):
        """Apply what's in this window to the receiver and start streaming it."""
        res = self.collect()
        if res is None or self.app is None:
            return
        self.rid = self.app.apply_dialog_result(self.rid, res)
        err = self.app.start(self.rid, quiet=True)
        if err:
            messagebox.showerror(APP_NAME, f"Couldn't start: {err}", parent=self)
        self.title(f"Edit – {res['name']}")
        self._poll_running()

    def stop_here(self):
        if self.app is not None and self.rid:
            self.app.stop(self.rid)
        self._poll_running()

    def _poll_running(self):
        if not self.winfo_exists():
            return
        rt = self.app.runtime.get(self.rid) if (self.app is not None and self.rid) else None
        running = bool(rt and rt.streamer)
        if self.app is not None:
            # while streaming, Start becomes Apply: send this window's changes to the panel now
            self.dlg_start_btn.config(text="↻  Apply" if running else "▶  Start")
            self.dlg_stop_btn.state(["!disabled"] if running else ["disabled"])
        if running:
            self.dlg_status.config(text="Streaming", foreground="#0a7d22")
        elif rt and rt.status.startswith(("Can't", "Network")):
            self.dlg_status.config(text="Error", foreground="#b00020")
        else:
            self.dlg_status.config(text="Stopped" if rt else "", foreground="gray")
        if self._poll_job_ok():
            self.after(300, self._poll_running)

    def _poll_job_ok(self):
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def collect(self):
        """Check the form; returns the settings dict, or None (after explaining why)."""
        try:
            host = self.host_var.get().strip()
            if not host:
                raise ValueError("Enter the receiver's IP address or hostname.")
            path = self.file_var.get().strip()
            source = self.source_var.get()
            if source == "file" and not path:
                raise ValueError("Choose a GIF or video file.")
            if source == "animation" and not self.anim_available:
                raise ValueError("Animations aren't available - see the message in the Content box.")
            try:
                fps = max(5, min(60, int(self.fps_var.get())))
            except (tk.TclError, ValueError):
                raise ValueError("Frame rate must be a number between 5 and 60.")
            layout = self.layout_key()
            # a cube (or row of cubes) works out its own canvas; keep a valid matrix size on file
            size = TRI_CANVAS if layout == "triumvirate" else parse_size(self.size_var.get())
            if layout == "triumvirate" and len({f for f, _ in self.tri_panels()}) < 3:
                raise ValueError("Each chain panel needs a different cube face (top, left and right).")
            device = self.device_key()
            if device == "moonlight" and not self.ml_stream_var.get().strip():
                raise ValueError("Enter the name of the MoonLight layer to stream into (e.g. Stream).")
            if self.sched_var.get():
                try:
                    parse_hhmm(self.on_var.get())
                    parse_hhmm(self.off_var.get())
                except ValueError:
                    raise ValueError("Schedule times must be HH:MM (24-hour), e.g. 18:30.")
                if not any(v.get() for v in self.day_vars):
                    raise ValueError("Tick at least one day for the schedule.")
        except ValueError as err:
            messagebox.showerror(APP_NAME, str(err), parent=self)
            return None
        yt_url = self.yt_var.get().strip()
        folder = self.folder_var.get().strip().strip('"')
        try:
            folder_min = float(self.folder_min_var.get())
        except ValueError:
            folder_min = 0
        if source == "folder":
            if not os.path.isdir(folder):
                messagebox.showerror(APP_NAME, "Choose a folder of GIFs or videos (Browse…).", parent=self)
                return None
            if not 0.1 <= folder_min <= 1440:
                messagebox.showerror(APP_NAME, "Change every: enter minutes between 0.1 and 1440.", parent=self)
                return None
        if source == "bluesky" and not clean_handle(self.bsky_var.get()):
            messagebox.showerror(APP_NAME, "Enter a Bluesky handle, e.g. weratedogs.com", parent=self)
            return None
        try:
            bsky_count, bsky_secs = int(self.bsky_count_var.get()), int(self.bsky_secs_var.get())
        except (tk.TclError, ValueError):
            bsky_count, bsky_secs = 5, 10
        if source == "youtube" and not re.match(r"https?://", yt_url):
            messagebox.showerror(APP_NAME, "Paste a YouTube link (starting with https://).", parent=self)
            return None
        if source == "file" and not os.path.isfile(path):
            if not messagebox.askyesno(APP_NAME, f"This file doesn't exist right now:\n{path}\n\nSave anyway?",
                                       parent=self):
                return None
        return {
            "name": self.name_var.get().strip() or host,
            "host": host,
            "file": path,
            "youtube_url": yt_url,
            "info": dict(self.info_settings),
            "folder": folder, "folder_minutes": folder_min or 5.0,
            "folder_order": self.folder_order_var.get(), "folder_subfolders": self.folder_sub_var.get(),
            "bsky_handle": clean_handle(self.bsky_var.get()),
            "bsky_count": bsky_count, "bsky_seconds": bsky_secs,
            "bsky_today": self.bsky_today_var.get(), "bsky_captions": self.bsky_cap_var.get(),
            "bsky_videos": self.bsky_vid_var.get(),
            "size": f"{size[0]}x{size[1]}",
            "fit": self.fit_var.get(),
            "brightness": int(self.bri_var.get()),
            "stop_action": self.stop_var.get(),
            "stream_on_launch": self.launch_var.get(),
            "schedule_enabled": self.sched_var.get(),
            "on_time": self.on_var.get().strip(),
            "off_time": self.off_var.get().strip(),
            "days": [v.get() for v in self.day_vars],
            "source": source,
            "animation": self.anim_name,
            "anim_params": {k: dict(v) for k, v in self.all_params.items() if v},
            "anim_fps": fps,
            "device": device,
            "layout": layout,
            "tri_panels": self.tri_panels(),
            "tri_pitch": self.tri_pitch(),
            "tri_row": self.tri_row,
            "ml_stream_layer": self.ml_stream_var.get().strip(),
            "ml_effects_layer": self.ml_effects_var.get().strip(),
        }


class CubeRowDialog(tk.Toplevel):
    """More LED Triumvirate cubes to the right of this one, corners facing you. They're
    all streamed as one wide canvas laid out where each LED really is."""
    DEVICES = {"wled": "WLED", "moonlight": "MoonLight"}
    PITCHES = {"2": "P2", "2.5": "P2.5"}

    def __init__(self, parent, row, first_panels, first_device, first_pitch, stream_layer):
        super().__init__(parent)
        self.title("Cubes in a row")
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        self.first = {"tri_panels": first_panels, "device": first_device, "pitch": first_pitch}
        self.stream_layer = stream_layer
        self.cubes = [dict(c, tri_panels=[list(p) for p in c["tri_panels"]]) for c in row]
        outer = ttk.Frame(self, padding=10)
        outer.grid(sticky="nsew")
        ttk.Label(outer, text="Cube 1 is the receiver you're editing (the left-most). Add the others left to right.\n"
                              "Space = the gap between a cube's panels and the cube to its left, measured from the front.",
                  foreground="gray", justify="left").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.list = ttk.Frame(outer)
        self.list.grid(row=1, column=0, sticky="ew")
        bar = ttk.Frame(outer)
        bar.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(bar, text="+ Add a cube to the right", command=self.add).pack(side="left")
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="OK", command=self.ok).pack(side="right", padx=6)
        self.draw()
        self.grab_set()

    def draw(self):
        for w in self.list.winfo_children():
            w.destroy()
        self.vars = []
        if not self.cubes:
            ttk.Label(self.list, text="No other cubes yet.").grid(row=0, column=0, sticky="w")
        for i, c in enumerate(self.cubes):
            f = ttk.LabelFrame(self.list, text=f"Cube {i + 2}")
            f.grid(row=i, column=0, sticky="ew", pady=3)
            v = {"host": tk.StringVar(value=c["host"]), "device": tk.StringVar(value=self.DEVICES[c["device"]]),
                 "pitch": tk.StringVar(value=self.PITCHES[c["pitch"]]), "gap": tk.StringVar(value=f"{c['gap_mm']:g}"),
                 "panels": [(tk.StringVar(value=TRI_FACES[fc]), tk.StringVar(value=TRI_ROTATIONS[rt]))
                            for fc, rt in c["tri_panels"]]}
            ttk.Label(f, text="IP:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
            ttk.Entry(f, textvariable=v["host"], width=16).grid(row=0, column=1, padx=4, pady=2)
            ttk.Combobox(f, textvariable=v["device"], values=list(self.DEVICES.values()), state="readonly",
                         width=10).grid(row=0, column=2, padx=4)
            ttk.Combobox(f, textvariable=v["pitch"], values=list(self.PITCHES.values()), state="readonly",
                         width=5).grid(row=0, column=3, padx=4)
            ttk.Label(f, text="Space (mm):").grid(row=0, column=4, padx=(8, 2))
            ttk.Entry(f, textvariable=v["gap"], width=6).grid(row=0, column=5, padx=4)
            ttk.Button(f, text="Remove", command=lambda i=i: self.remove(i)).grid(row=0, column=6, padx=4)
            wf = ttk.Frame(f)
            wf.grid(row=1, column=0, columnspan=7, sticky="w", padx=4, pady=(0, 4))
            ttk.Label(wf, text="Wiring:").pack(side="left")
            for j, (fv, rv) in enumerate(v["panels"]):
                ttk.Label(wf, text=f"  panel {j + 1}").pack(side="left")
                ttk.Combobox(wf, textvariable=fv, values=TRI_FACES, state="readonly", width=6).pack(side="left", padx=2)
                ttk.Combobox(wf, textvariable=rv, values=TRI_ROTATIONS, state="readonly", width=4).pack(side="left")
            ttk.Button(wf, text="Set up MoonLight layer",
                       command=lambda v=v: self.setup_ml(v)).pack(side="left", padx=(10, 0))
            self.vars.append(v)

    def read(self):
        out = []
        for i, v in enumerate(self.vars):
            host = v["host"].get().strip()
            if not host:
                raise ValueError(f"Enter the IP address of cube {i + 2}, or remove it.")
            try:
                gap = float(v["gap"].get() or 0)
                if gap < 0:
                    raise ValueError
            except ValueError:
                raise ValueError(f"Cube {i + 2}: the space must be a number of millimetres (0 or more).")
            panels = [[TRI_FACES.index(fv.get()), TRI_ROTATIONS.index(rv.get())] for fv, rv in v["panels"]]
            if len({fc for fc, _ in panels}) < 3:
                raise ValueError(f"Cube {i + 2}: each chain panel needs a different face.")
            out.append({"host": host, "gap_mm": gap, "tri_panels": panels,
                        "device": {t: k for k, t in self.DEVICES.items()}[v["device"].get()],
                        "pitch": {t: k for k, t in self.PITCHES.items()}[v["pitch"].get()]})
        return out

    def _keep(self):
        try:
            self.cubes = self.read()
        except ValueError:
            pass

    def add(self):
        self._keep()
        if len(self.cubes) >= 7:
            messagebox.showinfo(APP_NAME, "Up to 8 cubes in a row.", parent=self)
            return
        prev = self.cubes[-1] if self.cubes else self.first
        self.cubes.append({"host": "", "device": prev["device"], "pitch": prev["pitch"], "gap_mm": 0.0,
                           "tri_panels": [list(p) for p in prev["tri_panels"]]})
        self.draw()

    def remove(self, i):
        self._keep()
        if i < len(self.cubes):
            del self.cubes[i]
        self.draw()

    def setup_ml(self, v):
        host = v["host"].get().strip()
        if not host:
            messagebox.showerror(APP_NAME, "Enter this cube's IP address first.", parent=self)
            return
        if not messagebox.askyesno(APP_NAME, f"Create (or fix) a layer called “{self.stream_layer}” on {host}?",
                                   parent=self):
            return
        try:
            ml_setup_stream_layer(host, self.stream_layer, "sender")
            messagebox.showinfo(APP_NAME, f"“{self.stream_layer}” is ready on {host}.", parent=self)
        except Exception as err:
            messagebox.showerror(APP_NAME, f"MoonLight setup failed: {err}", parent=self)

    def ok(self):
        try:
            self.result = self.read()
        except ValueError as err:
            messagebox.showerror(APP_NAME, str(err), parent=self)
            return
        self.destroy()


class InfoDialog(tk.Toplevel):
    """Settings for the clock / weather / stocks screen and the strip over other content,
    with a live preview at the receiver's size."""
    PREVIEW_MAX = 320

    def __init__(self, parent, info, size, info_screen=True, cube=False):
        super().__init__(parent)
        self.title("Clock, weather, calendar, stocks & scores")
        self.resizable(False, False)
        self.transient(parent)
        self.result, self.size, self.info_screen, self.cube = None, size, info_screen, cube
        i = normalize_info(info)
        pad = {"padx": 6, "pady": 3}
        body = ttk.Frame(self, padding=10)
        body.grid(row=0, column=0, sticky="n")

        nb = ttk.Notebook(body)
        nb.grid(row=0, column=0, sticky="nsew")
        self.nb = nb

        def tab(title):
            f = ttk.Frame(nb, padding=8)
            nb.add(f, text=title)
            return f

        show = tab("Screen")
        ttk.Label(show, text="Show (on the clock screen and in the strip):").grid(row=5, column=0, sticky="w", **pad)
        self.v = {}
        row = ttk.Frame(show)
        row.grid(row=6, column=0, sticky="w", **pad)
        for key, text in (("show_clock", "Clock"), ("show_date", "Date"), ("show_weather", "Weather"),
                          ("show_agenda", "Calendar"), ("show_sports", "Scores"), ("show_stocks", "Stocks")):
            self.v[key] = tk.BooleanVar(value=i[key])
            ttk.Checkbutton(row, text=text, variable=self.v[key]).pack(side="left", padx=(0, 10))
        row = ttk.Frame(show)
        row.grid(row=7, column=0, sticky="w", **pad)
        self.v["hour24"] = tk.BooleanVar(value=i["hour24"])
        self.v["seconds"] = tk.BooleanVar(value=i["seconds"])
        ttk.Checkbutton(row, text="24-hour clock", variable=self.v["hour24"]).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(row, text="Show seconds", variable=self.v["seconds"]).pack(side="left")

        wx = tab("Weather")
        ttk.Label(wx, text="ZIP code or town:").grid(row=0, column=0, sticky="w", **pad)
        self.zip_var = tk.StringVar(value=i["zip"])
        ttk.Entry(wx, textvariable=self.zip_var, width=14).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(wx, text="Country:").grid(row=0, column=2, sticky="e", **pad)
        self.country_var = tk.StringVar(value=i["country"])
        ttk.Entry(wx, textvariable=self.country_var, width=4).grid(row=0, column=3, sticky="w", **pad)
        row = ttk.Frame(wx)
        row.grid(row=1, column=0, columnspan=4, sticky="w", **pad)
        self.units_var = tk.StringVar(value=i["units"])
        ttk.Radiobutton(row, text="°F", value="F", variable=self.units_var).pack(side="left")
        ttk.Radiobutton(row, text="°C", value="C", variable=self.units_var).pack(side="left", padx=(8, 16))
        ttk.Button(row, text="Check weather", command=self.check_weather).pack(side="left")
        self.wx_info = ttk.Label(wx, text="Free weather from Open-Meteo, updated every 10 minutes.",
                                 foreground="gray", wraplength=360, justify="left")
        self.wx_info.grid(row=2, column=0, columnspan=4, sticky="w", padx=8, pady=(0, 4))

        st = tab("Stocks")
        self.stocks_var = tk.StringVar(value=i["stocks"])
        ttk.Entry(st, textvariable=self.stocks_var, width=44).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(st, text="Check prices", command=self.check_stocks).grid(row=0, column=2, **pad)
        self.st_info = ttk.Label(st, text="Symbols separated by commas, e.g. AAPL, MSFT, ^GSPC (S&P 500), "
                                          "BTC-USD. Prices from Yahoo, refreshed about every 20 seconds; a "
                                          "price flashes green or red when it changes.",
                                 foreground="gray", wraplength=360, justify="left")
        self.st_info.grid(row=1, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))
        ttk.Label(st, text="Quick lists (US market, from Yahoo):").grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        row = ttk.Frame(st)
        row.grid(row=3, column=0, columnspan=3, sticky="w", **pad)
        picked = set(i["movers"].split(","))
        self.mover_vars = {}
        for key, (name, _, _) in MOVER_LISTS.items():
            v = tk.BooleanVar(value=key in picked)
            self.mover_vars[key] = v
            ttk.Checkbutton(row, text=name, variable=v).pack(side="left", padx=(0, 8))
        row = ttk.Frame(st)
        row.grid(row=4, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(row, text="Stocks in each list:").pack(side="left")
        self.movers_n_var = tk.IntVar(value=i["movers_count"])
        ttk.Spinbox(row, from_=1, to=15, width=3, textvariable=self.movers_n_var).pack(side="left", padx=4)
        ttk.Label(st, text="Biggest movers = the largest moves up or down. Lists refresh every 2 minutes "
                           "and scroll after your own symbols (you can leave those empty).",
                  foreground="gray", wraplength=380, justify="left").grid(row=5, column=0, columnspan=3,
                                                                          sticky="w", padx=8, pady=(0, 4))
        ttk.Label(st, text="Scroll speed:").grid(row=6, column=0, sticky="w", **pad)
        self.speed_var = tk.IntVar(value=i["speed"])
        ttk.Scale(st, from_=5, to=80, variable=self.speed_var, length=200).grid(row=6, column=1, columnspan=2,
                                                                               sticky="w", **pad)

        ca = tab("Calendar")
        ttk.Label(ca, text="Calendar links (iCal / ICS), one per line:").grid(row=0, column=0, columnspan=3,
                                                                              sticky="w", **pad)
        self.cal_text = tk.Text(ca, width=52, height=4, wrap="none", font=("TkDefaultFont", 9))
        self.cal_text.grid(row=1, column=0, columnspan=3, sticky="w", **pad)
        self.cal_text.insert("1.0", i["calendars"])
        row = ttk.Frame(ca)
        row.grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        self.agenda_var = tk.StringVar(value=i["agenda_mode"])
        ttk.Radiobutton(row, text="Rest of today's events", value="today",
                        variable=self.agenda_var).pack(side="left")
        ttk.Radiobutton(row, text="Next event only", value="next",
                        variable=self.agenda_var).pack(side="left", padx=(10, 16))
        ttk.Button(row, text="Check calendars", command=self.check_calendars).pack(side="left")
        self.cal_info = ttk.Label(ca, foreground="gray", wraplength=380, justify="left", text=(
            "Google Calendar: Settings → your calendar → Integrate calendar → Secret address in iCal format.\n"
            "Outlook: Settings → Calendar → Shared calendars → Publish a calendar → ICS link.\n"
            "Re-read every 10 minutes. Anyone who has a link can read that calendar - keep them private."))
        self.cal_info.grid(row=3, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        sp = tab("Sports")
        ttk.Label(sp, text="Show scores for:").grid(row=0, column=0, columnspan=3, sticky="w", **pad)
        picked = set(i["sports"].split(","))
        self.sport_vars = {}
        for n, (key, (name, _, _)) in enumerate(SPORTS.items()):
            v = tk.BooleanVar(value=key in picked)
            self.sport_vars[key] = v
            ttk.Checkbutton(sp, text=name, variable=v).grid(row=1 + n // 3, column=n % 3, sticky="w", padx=6)
        r0 = 2 + (len(SPORTS) - 1) // 3
        row = ttk.Frame(sp)
        row.grid(row=r0, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(row, text="Only these teams:").pack(side="left")
        self.teams_var = tk.StringVar(value=i["sports_teams"])
        ttk.Entry(row, textvariable=self.teams_var, width=34).pack(side="left", padx=6)
        row = ttk.Frame(sp)
        row.grid(row=r0 + 1, column=0, columnspan=3, sticky="w", **pad)
        self.v["sports_upcoming"] = tk.BooleanVar(value=i["sports_upcoming"])
        self.v["sports_finals"] = tk.BooleanVar(value=i["sports_finals"])
        ttk.Checkbutton(row, text="Upcoming games", variable=self.v["sports_upcoming"]).pack(side="left")
        ttk.Checkbutton(row, text="Final scores", variable=self.v["sports_finals"]).pack(side="left", padx=(10, 16))
        ttk.Button(row, text="Check scores", command=self.check_sports).pack(side="left")
        self.sp_info = ttk.Label(sp, foreground="gray", wraplength=380, justify="left", text=(
            "Teams: names or abbreviations, e.g. Seahawks, LAL, Arsenal - leave empty for every game. "
            "Today's games from ESPN; refreshed every 30 seconds while a game is on. Live games come "
            "first and a score flashes when it changes. Turn the strip on in the Strip tab."))
        self.sp_info.grid(row=r0 + 2, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        self.colors = {}
        ttk.Label(show, text="Colours (click to change):").grid(row=8, column=0, sticky="w", **pad)
        row = ttk.Frame(show)
        row.grid(row=9, column=0, sticky="w", **pad)
        for key, text in (("clock_color", "Clock"), ("date_color", "Date"), ("weather_color", "Weather"),
                          ("agenda_color", "Calendar")):
            ttk.Label(row, text=text + ":").pack(side="left")
            sw = tk.Label(row, width=3, bg=i[key], relief="ridge", cursor="hand2")
            sw.pack(side="left", padx=(4, 14))
            sw.bind("<Button-1>", lambda e, k=key, w=sw: self.pick_color(k, w))
            self.colors[key] = (sw, i[key])

        ov = tab("Strip")
        ttk.Label(ov, text="A strip over other content (GIFs, videos, YouTube, animations):",
                  ).grid(row=5, column=0, sticky="w", **pad)
        row = ttk.Frame(ov)
        row.grid(row=0, column=0, sticky="w", **pad)
        row.grid(row=6, column=0, sticky="w", **pad)
        self.overlay_var = tk.StringVar(value=i["overlay"])
        for val, text in (("none", "Off"), ("top", "Top"), ("bottom", "Bottom")):
            ttk.Radiobutton(row, text=text, value=val, variable=self.overlay_var).pack(side="left", padx=(0, 10))
        ttk.Label(ov, text="The strip shows what's ticked on the Screen tab: clock, temperature, next "
                           "calendar event, scores and stocks.", foreground="gray", wraplength=380,
                  justify="left").grid(row=7, column=0, sticky="w", padx=8)
        row = ttk.Frame(ov)
        row.grid(row=8, column=0, sticky="w", **pad)
        ttk.Label(row, text="New Bluesky posts from:").pack(side="left")
        self.alert_var = tk.StringVar(value=i["bsky_alert"])
        ttk.Entry(row, textvariable=self.alert_var, width=22).pack(side="left", padx=6)
        ttk.Label(ov, text="e.g. weratedogs.com - a post from the last 3 hours scrolls by in the strip. "
                           "Leave empty for none.", foreground="gray", wraplength=380,
                  justify="left").grid(row=9, column=0, sticky="w", padx=8)

        self.cube_vars = {}
        if cube:
            cf = tab("Cube faces")
            names = list(CUBE_CHOICES.values())
            for r_, (key, text, opts) in enumerate((
                    ("cube_left", "Left face:", names),
                    ("cube_right", "Right face:", names[1:]),
                    ("cube_top", "Top face:", names[1:]))):
                ttk.Label(cf, text=text).grid(row=r_, column=0, sticky="w", **pad)
                var = tk.StringVar(value=CUBE_CHOICES[i[key]])
                cb = ttk.Combobox(cf, textvariable=var, values=opts, state="readonly", width=24)
                cb.grid(row=r_, column=1, sticky="w", **pad)
                cb.bind("<<ComboboxSelected>>", lambda e: self.on_cube_change())
                self.cube_vars[key] = (var, cb)
            ttk.Label(cf, text="Turn top text:").grid(row=3, column=0, sticky="w", **pad)
            self.rot_var = tk.StringVar(value=f"{i['cube_top_rot'] * 90}°")
            ttk.Combobox(cf, textvariable=self.rot_var, values=["0°", "90°", "180°", "270°"], state="readonly",
                         width=6).grid(row=3, column=1, sticky="w", **pad)
            ttk.Label(cf, text="Text is drawn upright on each panel. The strip over other content wraps "
                               "around both side faces.", foreground="gray", wraplength=380,
                      justify="left").grid(row=4, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))
            self.on_cube_change()

        right = ttk.Frame(self, padding=(0, 10, 10, 10))
        right.grid(row=0, column=1, sticky="n")
        w, h = size
        self.px = max(1, min(self.PREVIEW_MAX // max(w, h), 8)) if not cube else 2
        self.preview_mode = tk.StringVar(value="screen" if info_screen or i["overlay"] == "none" else "strip")
        row = ttk.Frame(right)
        row.pack(anchor="w")
        ttk.Radiobutton(row, text="Screen", value="screen", variable=self.preview_mode).pack(side="left")
        ttk.Radiobutton(row, text="Strip", value="strip", variable=self.preview_mode).pack(side="left", padx=(8, 0))
        self.preview = ttk.Label(right)
        self.preview.pack(anchor="w", pady=(4, 0))
        ttk.Label(right, text="Cube faces, unfolded:  left  |  right  |  top" if cube else f"Preview at {w}×{h}",
                  foreground="gray").pack(anchor="w")

        btns = ttk.Frame(self, padding=(10, 0, 10, 10))
        btns.grid(row=1, column=0, columnspan=2, sticky="e")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="OK", command=self.ok).pack(side="right", padx=(0, 6))
        self.bind("<Escape>", lambda e: self.destroy())
        self._t0, self._key, self._renderer = time.monotonic(), None, None
        self.grab_set()
        self.after(50, self.tick)

    def on_cube_change(self):
        wide = self.cube_vars["cube_left"][0].get() == CUBE_CHOICES["wide"]
        self.cube_vars["cube_right"][1].state(["disabled"] if wide else ["!disabled", "readonly"])

    def current(self):
        d = {k: v.get() for k, v in self.v.items()}
        back = {v: k for k, v in CUBE_CHOICES.items()}
        for key, (var, _) in self.cube_vars.items():
            d[key] = back.get(var.get(), INFO_DEFAULTS[key])
        if self.cube_vars:
            d["cube_top_rot"] = int(self.rot_var.get().rstrip("°") or 0) // 90
        d.update(calendars=self.cal_text.get("1.0", "end"), agenda_mode=self.agenda_var.get(),
                 bsky_alert=self.alert_var.get(), sports_teams=self.teams_var.get(),
                 movers=",".join(k for k, v in self.mover_vars.items() if v.get()),
                 movers_count=self._int(self.movers_n_var, 5),
                 sports=",".join(k for k, v in self.sport_vars.items() if v.get()))
        d.update(zip=self.zip_var.get(), country=self.country_var.get(), units=self.units_var.get(),
                 stocks=self.stocks_var.get(), speed=int(self.speed_var.get()), overlay=self.overlay_var.get(),
                 **{k: c for k, (_, c) in self.colors.items()})
        return normalize_info(d)

    def tick(self):
        if not self.winfo_exists():
            return
        try:
            info = self.current()
            key = json.dumps(info, sort_keys=True) + self.preview_mode.get()
            t = time.monotonic() - self._t0
            if key != self._key:
                self._key = key
                if self.preview_mode.get() == "strip":
                    info = dict(info, overlay=info["overlay"] if info["overlay"] != "none" else "bottom")
                    self._renderer = (CubeOverlayStrip if self.cube else OverlayStrip)(info, self.size)
                else:
                    self._renderer = (CubeInfoRenderer if self.cube else InfoRenderer)(info, self.size)
            w, h = self.size
            if isinstance(self._renderer, (OverlayStrip, CubeOverlayStrip)):
                yy, xx = np.mgrid[0:h, 0:w]
                bg = np.dstack([(xx * 180 // max(1, w)), (yy * 120 // max(1, h)) + 40,
                                np.full((h, w), 140)]).astype(np.uint8)
                img = self._renderer.apply(bg, t)
            else:
                img = self._renderer.render(t)
            if self.cube:                                 # unfolded: left | right | top, each upright
                idx = cube_face_index()
                gap = np.full((64, 3, 3), 40, np.uint8)
                img = np.concatenate([img[idx["left"]], gap, img[idx["right"]], gap, gap, img[idx["top"]]], 1)
                h, w = img.shape[:2]
            pic = Image.fromarray(img).resize((w * self.px, h * self.px), Image.NEAREST)
            self._photo = ImageTk.PhotoImage(pic)
            self.preview.config(image=self._photo)
        except Exception as err:
            self.preview.config(text=f"Preview error: {err}", image="")
        self.after(50, self.tick)

    def pick_color(self, key, swatch):
        res = colorchooser.askcolor(color=self.colors[key][1], parent=self, title="Choose a colour")
        if res and res[1]:
            swatch.config(bg=res[1])
            self.colors[key] = (swatch, res[1])

    def _background(self, label, work, done):
        label.config(text="Checking…", foreground="gray")
        box = {}

        def poll():
            if not self.winfo_exists():
                return
            if "ok" in box or "err" in box:
                if "err" in box:
                    label.config(text="✗ " + box["err"], foreground="red")
                else:
                    done(box["ok"])
            else:
                self.after(150, poll)

        def work_safe():
            try:
                box["ok"] = work()
            except Exception as err:
                box["err"] = str(err)
        threading.Thread(target=work_safe, daemon=True).start()
        self.after(150, poll)

    def check_weather(self):
        i = self.current()
        if not i["zip"]:
            self.wx_info.config(text="Enter a ZIP code (or a town name) first.", foreground="red")
            return

        def done(d):
            u = "°" + d["units"]
            hilo = f", high {round(d['hi'])}{u} / low {round(d['lo'])}{u}" if d.get("hi") is not None else ""
            self.wx_info.config(text=f"✓ {d['place']}: {round(d['temp'])}{u}, {d['desc']}{hilo}", foreground="green")
        self._background(self.wx_info, lambda: fetch_weather(i["zip"], i["country"], i["units"]), done)

    @staticmethod
    def _int(var, default):
        try:
            return int(var.get())
        except (tk.TclError, ValueError):
            return default

    def check_stocks(self):
        syms = parse_symbols(self.stocks_var.get())
        kinds = [k for k, v in self.mover_vars.items() if v.get()]
        if not syms and not kinds:
            self.st_info.config(text="Enter a stock symbol (e.g. AAPL) or tick a quick list.", foreground="red")
            return
        self.stocks_var.set(", ".join(syms))
        n = self._int(self.movers_n_var, 5)

        def work():
            res = STOCKS.fetch_now(syms) if syms else {}
            lists, errs = {}, []
            scr = {"gainers": "day_gainers", "losers": "day_losers", "active": "most_actives"}
            rows = {}
            for k in kinds:
                for sid in (("day_gainers", "day_losers") if k == "movers" else (scr[k],)):
                    if sid not in rows:
                        try:
                            rows[sid] = fetch_screener(sid)
                        except Exception as err:
                            rows[sid] = []
                            errs.append(str(err))
                both = rows.get("day_gainers", []) + rows.get("day_losers", [])
                lists[k] = sorted(both, key=lambda x: -abs(x[2]))[:n] if k == "movers" else rows[scr[k]][:n]
            return res, lists, errs

        def done(out):
            res, lists, errs = out
            good = [f"{s} {fmt_price(q['price'])}" for s, q in res.items() if not q.get("error")]
            bad = [s for s, q in res.items() if q.get("error") == "unknown symbol"]
            other = [q["error"] for q in res.values() if q.get("error") and q["error"] != "unknown symbol"] + errs
            text = ("✓ " + ", ".join(good) if good else "") + (f"\nNot found: {', '.join(bad)}" if bad else "")
            for k, rows in lists.items():
                if rows:
                    text += f"\n✓ {MOVER_LISTS[k][0]}: " + ", ".join(f"{sym} {pct:+.1f}%" for sym, _, pct in rows)
            if other:
                text += f"\n{other[0]}"
            self.st_info.config(text=text.strip(), foreground="#b06000" if bad or other else "green")
        self._background(self.st_info, work, done)

    def check_sports(self):
        leagues = [k for k, v in self.sport_vars.items() if v.get()]
        if not leagues:
            self.sp_info.config(text="Tick at least one sport first.", foreground="red")
            return
        wanted = [w.strip().lower() for w in self.teams_var.get().split(",") if w.strip()]

        def work():
            out = []
            for lg in leagues:
                try:
                    games = [g for g in fetch_scores(lg) if _team_match(g, wanted)]
                    n = {s: sum(1 for g in games if g["state"] == s) for s in ("in", "pre", "post")}
                    out.append((True, f"✓ {SPORTS[lg][0]}: {n['in']} live, {n['pre']} upcoming, {n['post']} final"))
                except Exception as err:
                    out.append((False, f"✗ {SPORTS[lg][0]}: {err}"))
            return out

        def done(lines):
            ok = all(good for good, _ in lines)
            self.sp_info.config(text="\n".join(t for _, t in lines), foreground="green" if ok else "#b06000")
        self._background(self.sp_info, work, done)

    def check_calendars(self):
        urls = parse_cal_urls(self.cal_text.get("1.0", "end"))
        if not urls:
            self.cal_info.config(text="Paste a calendar link first (it starts with https:// or webcal://).",
                                 foreground="red")
            return

        def work():
            import datetime
            out = []
            now = datetime.datetime.now().astimezone()
            tonight = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            for n, u in enumerate(urls, 1):
                try:
                    name, events = fetch_calendar(u)
                    today = [e for e in events if e["start"] < tonight and e["end"] > now]
                    nxt = next((e for e in today if not e["all_day"]), None)
                    line = f"✓ {name}: {len(today)} event{'s' if len(today) != 1 else ''} left today"
                    if nxt:
                        line += f" (next: {nxt['start'].strftime('%H:%M')} {nxt['title']})"
                    out.append((True, line))
                    with CALENDARS.lock:                       # use it straight away
                        CALENDARS.data[u] = (time.time(), name, events)
                        CALENDARS.errors.pop(u, None)
                except Exception as err:
                    out.append((False, f"✗ Link {n}: {err}"))
            return out

        def done(lines):
            ok = all(good for good, _ in lines)
            self.cal_info.config(text="\n".join(t for _, t in lines), foreground="green" if ok else "#b06000")
        self._background(self.cal_info, work, done)

    def ok(self):
        self.result = self.current()
        self.destroy()


# --------------------------------------------------------------------------- #
class App:
    PREVIEW_PX = 256
    RESTART_KEYS = ("host", "file", "youtube_url", "folder", "folder_minutes", "folder_order", "folder_subfolders", "info", "bsky_handle", "bsky_count", "bsky_seconds", "bsky_today",
                    "bsky_captions", "bsky_videos", "size", "fit", "source", "animation", "anim_params", "anim_fps",
                    "device", "layout", "tri_panels", "tri_pitch", "tri_row", "ml_stream_layer", "ml_effects_layer")

    def __init__(self, root, instance_sock=None, start_minimized=False):
        self.root = root
        self.settings = load_settings()
        self.receivers = self.settings["receivers"]          # list of dicts (saved)
        self.runtime = {r["id"]: Runtime() for r in self.receivers}
        self.commands = queue.Queue()                        # work handed to the Tk thread
        self.tray = None
        self.quitting = False
        self._tick = 0
        self._tray_hint_shown = False
        self._release_threads = []

        root.title(APP_NAME)
        root.resizable(False, False)
        try:
            self._icon_photo = ImageTk.PhotoImage(make_tray_image(True))
            root.iconphoto(True, self._icon_photo)
        except tk.TclError:
            pass

        self.build_ui()
        self.refresh_tree()
        if self.receivers:
            idx = min(max(0, self.settings.get("selected", 0)), len(self.receivers) - 1)
            self.tree.selection_set(self.receivers[idx]["id"])
            self.tree.see(self.receivers[idx]["id"])
        self.on_select()
        self.setup_tray()
        if instance_sock is not None:
            threading.Thread(target=self._instance_listener, args=(instance_sock,), daemon=True).start()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(100, self.poll_ui)
        self.root.after(1000, self.check_schedules)
        if start_minimized and self.tray:
            self.root.withdraw()
        self.root.after(1500, self.start_on_launch)

    # ---------- helpers ----------
    def save(self):
        sel = self.selected()
        self.settings["selected"] = self.receivers.index(sel) if sel else 0
        self.settings["receivers"] = self.receivers
        write_settings(self.settings)

    def by_id(self, rid):
        for r in self.receivers:
            if r["id"] == rid:
                return r
        return None

    def selected(self):
        sel = self.tree.selection()
        return self.by_id(sel[0]) if sel else None

    def any_streaming(self):
        return any(rt.streamer for rt in self.runtime.values())

    # ---------- layout ----------
    def build_ui(self):
        main = ttk.Frame(self.root, padding=10)
        main.grid(sticky="nsew")
        left = ttk.Frame(main)
        left.grid(row=0, column=0, sticky="n")
        right = ttk.Frame(main)
        right.grid(row=0, column=1, sticky="n", padx=(12, 0))

        lst = ttk.LabelFrame(left, text="Receivers")
        lst.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        cols = ("name", "host", "file", "schedule", "status")
        self.tree = ttk.Treeview(lst, columns=cols, show="headings", height=9, selectmode="browse")
        for col, text, width in (("name", "Name", 110), ("host", "IP", 100), ("file", "Content", 110),
                                 ("schedule", "Schedule", 130), ("status", "Status", 150)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, stretch=False)
        self.tree.tag_configure("live", foreground="#0a7d22")
        self.tree.tag_configure("error", foreground="#b00020")
        sb = ttk.Scrollbar(lst, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, padx=(8, 0), pady=8)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 8), pady=8)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.on_select())
        self.tree.bind("<Double-1>", lambda e: self.edit_receiver())

        row = ttk.Frame(lst)
        row.grid(row=1, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))
        ttk.Button(row, text="Add…", command=self.add_receiver).pack(side="left")
        self.edit_btn = ttk.Button(row, text="Edit…", command=self.edit_receiver)
        self.edit_btn.pack(side="left", padx=(6, 0))
        self.dup_btn = ttk.Button(row, text="Duplicate", command=self.duplicate_receiver)
        self.dup_btn.pack(side="left", padx=(6, 0))
        self.remove_btn = ttk.Button(row, text="Remove", command=self.remove_receiver)
        self.remove_btn.pack(side="left", padx=(6, 0))

        row = ttk.Frame(lst)
        row.grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(4, 8))
        self.start_btn = ttk.Button(row, text="▶  Start", command=lambda: self.start_selected())
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(row, text="■  Stop", command=lambda: self.stop_selected())
        self.stop_btn.pack(side="left", padx=(6, 0))
        ttk.Separator(row, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Button(row, text="Start all", command=self.start_all).pack(side="left")
        ttk.Button(row, text="Stop all", command=self.stop_all).pack(side="left", padx=(6, 0))

        sup = ttk.LabelFrame(left, text="Startup")
        sup.grid(row=1, column=0, sticky="ew")
        self.autostart_var = tk.BooleanVar(value=get_autostart())
        cb = ttk.Checkbutton(sup, text="Start with Windows (minimized to tray)",
                             variable=self.autostart_var, command=self.on_autostart_toggle)
        cb.grid(row=0, column=0, sticky="w", padx=8, pady=6)
        if not autostart_supported():
            cb.state(["disabled"])

        self.preview_title = ttk.Label(right, text="Preview")
        self.preview_title.pack(anchor="w")
        self.preview = tk.Label(right, bg="black", width=self.PREVIEW_PX, height=self.PREVIEW_PX)
        self._blank = ImageTk.PhotoImage(Image.new("RGB", (self.PREVIEW_PX, self.PREVIEW_PX)))
        self.preview.configure(image=self._blank)
        self.preview.pack()
        bri = ttk.Frame(right)
        bri.pack(anchor="w", pady=(8, 0))
        ttk.Label(bri, text="Brightness").pack(side="left")
        self.bri_var = tk.IntVar(value=100)
        self.bri_scale = ttk.Scale(bri, from_=1, to=100, variable=self.bri_var, length=140,
                                   command=self.on_brightness)
        self.bri_scale.pack(side="left", padx=6)
        self.bri_scale.bind("<ButtonRelease-1>", lambda e: self.save())
        self.bri_lbl = ttk.Label(bri, text="100%", width=5)
        self.bri_lbl.pack(side="left")
        self.status = ttk.Label(right, text="", wraplength=self.PREVIEW_PX, foreground="gray")
        self.status.pack(anchor="w", pady=(6, 0))

    def status_for(self, r):
        rt = self.runtime[r["id"]]
        if rt.streamer:
            problem = rt.status.startswith(("Network", "MoonLight")) or \
                (rt.status.startswith("YouTube") and "retrying" in rt.status)
            busy = rt.status.startswith("YouTube") and not problem
            text = rt.status if problem or busy else "Streaming"
            if rt.started_by_schedule and not problem:
                text += " (auto)"
            return text, ("error" if problem else "live")
        if rt.status.startswith(("Can't", "Schedule couldn't")):
            return rt.status, "error"
        if r["schedule_enabled"]:
            return f"Waiting for {r['on_time']}", ""
        return rt.status, ""

    def refresh_tree(self):
        existing = set(self.tree.get_children())
        wanted = [r["id"] for r in self.receivers]
        for iid in existing - set(wanted):
            self.tree.delete(iid)
        for i, r in enumerate(self.receivers):
            status, tag = self.status_for(r)
            values = (r["name"], r["host"], content_label(r), schedule_summary(r), status)
            if r["id"] in existing:
                if self.tree.item(r["id"], "values") != values:
                    self.tree.item(r["id"], values=values, tags=(tag,) if tag else ())
                else:
                    self.tree.item(r["id"], tags=(tag,) if tag else ())
            else:
                self.tree.insert("", "end", iid=r["id"], values=values, tags=(tag,) if tag else ())
            if self.tree.index(r["id"]) != i:
                self.tree.move(r["id"], "", i)

    def on_select(self):
        r = self.selected()
        state = ["!disabled"] if r else ["disabled"]
        for b in (self.edit_btn, self.dup_btn, self.remove_btn, self.bri_scale):
            b.state(state)
        if r:
            rt = self.runtime[r["id"]]
            self.preview_title.config(text=f"Preview – {r['name']}")
            self.bri_var.set(r["brightness"])
            self.bri_lbl.config(text=f"{r['brightness']}%")
            self.start_btn.state(["disabled"] if rt.streamer else ["!disabled"])
            self.stop_btn.state(["!disabled"] if rt.streamer else ["disabled"])
            if not rt.streamer:
                self.preview.configure(image=self._blank)
        else:
            self.preview_title.config(text="Preview")
            self.start_btn.state(["disabled"])
            self.stop_btn.state(["disabled"])
            self.preview.configure(image=self._blank)
            self.status.config(text="Click Add… to set up your first receiver." if not self.receivers else "")

    def on_brightness(self, value):
        r = self.selected()
        v = int(float(value))
        self.bri_lbl.config(text=f"{v}%")
        if r:
            r["brightness"] = v                              # the streamer reads this live

    # ---------- receiver list actions ----------
    def add_receiver(self):
        base = normalize_receiver({}, len(self.receivers))
        if self.receivers:                                   # sensible defaults from the last one
            last = self.receivers[-1]
            base["size"], base["fit"] = last["size"], last["fit"]
        dlg = ReceiverDialog(self.root, base, "Add receiver", app=self)
        self.root.wait_window(dlg)
        if dlg.result:
            self.apply_dialog_result(dlg.rid, dlg.result)

    def edit_receiver(self):
        r = self.selected()
        if not r:
            return
        dlg = ReceiverDialog(self.root, r, f"Edit – {r['name']}", app=self, rid=r["id"])
        self.root.wait_window(dlg)
        if dlg.result:
            self.apply_dialog_result(r["id"], dlg.result)

    def apply_dialog_result(self, rid, result):
        """Save an edit window's settings (adding the receiver if it's new).
        A running stream restarts if its content or address changed. Returns the id."""
        r = self.by_id(rid) if rid else None
        if r is None:
            r = normalize_receiver(dict(result), len(self.receivers))
            self.receivers.append(r)
            self.runtime[r["id"]] = Runtime()
            self.refresh_tree()
            self.tree.selection_set(r["id"])
            self.on_select()
            self.save()
            return r["id"]
        rt = self.runtime[r["id"]]
        restart = rt.streamer and any(result[k] != r[k] for k in self.RESTART_KEYS)
        sched_changed = any(result[k] != r[k] for k in ("schedule_enabled", "on_time", "off_time", "days"))
        r.update(result)                                 # in place: the streamer keeps its reference
        if sched_changed:
            rt.schedule_was_active = None
        if restart:
            by_sched = rt.started_by_schedule
            self.stop(r["id"], release=False)
            self.start(r["id"], from_schedule=by_sched)
        self.refresh_tree()
        self.on_select()
        self.save()
        self.check_schedules(reschedule=False)
        return r["id"]

    def duplicate_receiver(self):
        r = self.selected()
        if not r:
            return
        copy = dict(r)
        copy.pop("id")
        copy["name"] = r["name"] + " copy"
        copy["days"] = list(r["days"])
        copy["anim_params"] = {k: dict(v) for k, v in r.get("anim_params", {}).items()}
        new = normalize_receiver(copy, len(self.receivers))
        self.receivers.insert(self.receivers.index(r) + 1, new)
        self.runtime[new["id"]] = Runtime()
        self.refresh_tree()
        self.tree.selection_set(new["id"])
        self.save()
        self.edit_receiver()

    def remove_receiver(self):
        r = self.selected()
        if not r:
            return
        if not messagebox.askyesno(APP_NAME, f"Remove “{r['name']}”?"):
            return
        self.stop(r["id"])
        idx = self.receivers.index(r)
        self.receivers.remove(r)
        self.runtime.pop(r["id"], None)
        self.refresh_tree()
        if self.receivers:
            self.tree.selection_set(self.receivers[min(idx, len(self.receivers) - 1)]["id"])
        self.on_select()
        self.save()

    # ---------- streaming ----------
    def start_selected(self):
        r = self.selected()
        if r:
            self.start(r["id"])

    def stop_selected(self):
        r = self.selected()
        if r:
            self.stop(r["id"])

    def start_all(self, quiet=False):
        problems = []
        for r in self.receivers:
            if not self.runtime[r["id"]].streamer:
                err = self.start(r["id"], quiet=True)
                if err:
                    problems.append(f"{r['name']}: {err}")
        if problems and not quiet:
            messagebox.showwarning(APP_NAME, "Some receivers couldn't start:\n\n" + "\n".join(problems))

    def stop_all(self):
        for r in self.receivers:
            self.stop(r["id"])

    def start(self, rid, from_schedule=False, quiet=False):
        """Start one receiver. Returns None on success or an error message."""
        r = self.by_id(rid)
        rt = self.runtime.get(rid)
        if not r or not rt or rt.streamer:
            return None
        try:
            targets = stream_targets(r)
            if not all(h for h, _, _ in targets):
                raise ValueError("No IP address set" + (" for every cube." if len(targets) > 1 else "."))
            size = canvas_size(r)
            source = open_receiver_source(r, size)
            mapper = get_mapper(r)
        except Exception as err:
            msg = str(err)
            rt.status = ("Schedule couldn't start: " if from_schedule else "Can't start: ") + msg
            if not (from_schedule or quiet):
                messagebox.showerror(APP_NAME, f"{r['name']}: {msg}")
            self.refresh_tree()
            return msg

        stream_layer, effects_layer = r["ml_stream_layer"], r["ml_effects_layer"]

        def turn_on(host, device):
            try:
                device_turn_on(host, device, stream_layer, effects_layer)
            except RuntimeError as err:
                rt.status = str(err)
        for host, device, _ in targets:
            threading.Thread(target=turn_on, args=(host, device), daemon=True).start()

        rt.frame_size = size
        rt.status = "Starting…"
        rt.started_by_schedule = from_schedule
        rt.streamer = Streamer(targets[0][0], source,
                               get_brightness=lambda r=r: r["brightness"],
                               on_frame=lambda data, rt=rt: setattr(rt, "latest_frame", data),
                               on_status=lambda text, rt=rt: (None if text.startswith("Streaming")
                                                              and rt.status.startswith("MoonLight")
                                                              else setattr(rt, "status", text)),
                               targets=[(h, m) for h, _, m in targets], preview=mapper)
        rt.streamer.start()
        self.refresh_tree()
        self.on_select()
        self.update_tray()
        return None

    def stop(self, rid, release=True):
        r = self.by_id(rid)
        rt = self.runtime.get(rid)
        if not r or not rt or not rt.streamer:
            return
        streamer = rt.streamer
        streamer.stop()
        rt.streamer = None
        rt.started_by_schedule = False
        rt.status = "Stopped"
        rt.latest_frame = None
        turn_off = r["stop_action"] == "off"
        targets = [(h, d) for h, d, _ in stream_targets(r) if h]
        stream_layer, effects_layer = r["ml_stream_layer"], r["ml_effects_layer"]
        if release and targets:
            def do_release():
                streamer.join(timeout=2)                    # make sure no frame is still in flight
                threads = [threading.Thread(target=device_release, daemon=True,
                                            args=(h, d, turn_off, stream_layer, effects_layer))
                           for h, d in targets]
                for x in threads:
                    x.start()
                for x in threads:
                    x.join()
            t = threading.Thread(target=do_release, daemon=True)
            t.start()
            self._release_threads = [x for x in self._release_threads if x.is_alive()] + [t]
        elif not release:
            streamer.join(timeout=2)
        self.refresh_tree()
        self.on_select()
        self.update_tray()

    def start_on_launch(self):
        for r in self.receivers:
            if r["stream_on_launch"] and not r["schedule_enabled"]:
                self.start(r["id"], from_schedule=True)

    # ---------- periodic work ----------
    def poll_ui(self):
        if self.quitting:
            return
        while True:
            try:
                self.run_command(self.commands.get_nowait())
            except queue.Empty:
                break
        if self.quitting:
            return
        visible = self.root.winfo_viewable()
        sel = self.selected()
        for r in self.receivers:
            rt = self.runtime[r["id"]]
            frame, rt.latest_frame = rt.latest_frame, None
            if visible and sel is r and frame is not None and rt.frame_size:
                try:
                    photo = ImageTk.PhotoImage(render_preview(frame, rt.frame_size, self.PREVIEW_PX))
                    self.preview.configure(image=photo)
                    self.preview.image = photo
                except ValueError:
                    pass
        self._tick += 1
        if visible and self._tick % 4 == 0:
            self.refresh_tree()
            if sel:
                rt = self.runtime[sel["id"]]
                self.status.config(text=rt.status)
        self.root.after(80, self.poll_ui)

    def check_schedules(self, reschedule=True):
        now = dt.datetime.now()
        for r in list(self.receivers):
            rt = self.runtime[r["id"]]
            if not r["schedule_enabled"]:
                rt.schedule_was_active = None
                continue
            try:
                active = in_schedule(now, parse_hhmm(r["on_time"]), parse_hhmm(r["off_time"]), r["days"])
            except ValueError:
                continue
            # Act only when the window opens or closes, so a manual Stop/Start in
            # the middle of a window is respected until the next change.
            if active != rt.schedule_was_active:
                if active:
                    self.start(r["id"], from_schedule=True)
                elif rt.schedule_was_active:
                    self.stop(r["id"])
                rt.schedule_was_active = active
        if reschedule:
            self.root.after(5000, self.check_schedules)

    # ---------- tray / single instance ----------
    def setup_tray(self):
        try:
            import pystray
        except ImportError:
            self.status.config(text="Tray icon off: run  pip install pystray")
            return
        except Exception as err:                         # backend problem on this system
            self.status.config(text=f"Tray icon unavailable: {err}")
            return
        Item = pystray.MenuItem
        cmd = lambda name: (lambda icon, item: self.commands.put(name))
        menu = pystray.Menu(
            Item("Show window", cmd("show"), default=True),
            Item("Start all", cmd("start_all")),
            Item("Stop all", cmd("stop_all"), enabled=lambda item: self.any_streaming()),
            pystray.Menu.SEPARATOR,
            Item("Quit", cmd("quit")),
        )
        try:
            self.tray = pystray.Icon(RUN_VALUE, make_tray_image(False), f"{APP_NAME} - idle", menu)
            self.tray.run_detached()
        except Exception as err:
            self.tray = None
            self.status.config(text=f"Tray icon unavailable: {err}")

    def update_tray(self):
        if not self.tray:
            return
        n = sum(1 for rt in self.runtime.values() if rt.streamer)
        try:
            self.tray.icon = make_tray_image(n > 0)
            self.tray.title = f"{APP_NAME} - " + (f"streaming to {n}" if n else "idle")
            self.tray.update_menu()
        except Exception:
            pass

    def _instance_listener(self, srv):
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                try:
                    if conn.recv(16).startswith(b"show"):
                        self.commands.put("show")
                except OSError:
                    pass

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def run_command(self, name):
        if name == "show":
            self.show_window()
        elif name == "start_all":
            self.start_all(quiet=not self.root.winfo_viewable())
        elif name == "stop_all":
            self.stop_all()
        elif name == "quit":
            self.quit_app()

    def on_autostart_toggle(self):
        try:
            set_autostart(self.autostart_var.get())
        except Exception as err:
            self.autostart_var.set(get_autostart())
            messagebox.showerror(APP_NAME, f"Couldn't change the startup setting:\n{err}")

    def on_close(self):
        self.save()
        if self.tray:
            self.root.withdraw()                         # keep running in the tray
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                try:
                    self.tray.notify("Still running in the tray. Right-click the icon to quit.", APP_NAME)
                except Exception:
                    pass
            return
        if self.any_streaming() and any(r["schedule_enabled"] for r in self.receivers):
            if not messagebox.askyesno(APP_NAME, "Schedules only work while this app is running.\n\nQuit anyway?"):
                return
        self.quit_app()

    def quit_app(self):
        if self.quitting:
            return
        self.quitting = True
        self.save()
        self.stop_all()
        deadline = time.monotonic() + 4                  # let WLED be told the streams ended
        for t in self._release_threads:
            t.join(timeout=max(0, deadline - time.monotonic()))
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.after(400, self.root.destroy)


def main():
    instance_sock = claim_single_instance()
    if instance_sock is None:
        return                                           # another copy is running; it was told to show itself
    try:
        from ctypes import windll                        # crisp text on high-DPI Windows screens
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    app = App(root, instance_sock, start_minimized="--minimized" in sys.argv)
    if app.autostart_var.get():                          # keep the startup entry pointing here
        try:
            set_autostart(True)
        except Exception:
            pass
    root.mainloop()


if __name__ == "__main__":
    main()
