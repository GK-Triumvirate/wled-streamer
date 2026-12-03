"""
wled_core - the shared engine of WLED Streamer: receivers and settings, GIF /
video / animation sources, DDP streaming, the WLED JSON API and schedules.
Used by the Windows app (wled_streamer.pyw) and the web server (wled_server.py).

Requirements: pip install pillow opencv-python   (numpy comes with opencv)

Copyright (C) 2026 the WLED Streamer authors. Free software under the GNU General
Public License version 3 - see LICENSE. No warranty.
"""
from collections import deque
import datetime as dt
import json
import math
import os
import re
import socket
import struct
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageFile, ImageSequence

ImageFile.LOAD_TRUNCATED_IMAGES = True  # many web GIFs are slightly truncated

APP_NAME = "WLED Streamer"
DDP_PORT = 4048
DDP_MAX_DATA = 1440           # 480 RGB pixels per packet
DDP_FLAGS_VER1 = 0x40
DDP_FLAG_PUSH = 0x01
DDP_TYPE_RGB8 = 0x01
DDP_ID_DISPLAY = 0x01
IMAGE_EXTS = {".gif", ".png", ".webp", ".apng", ".jpg", ".jpeg", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".mpg", ".mpeg"}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

SETTINGS_DIR = (os.environ.get("WLEDSTREAMER_DATA")
                or os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "WLEDStreamer"))
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")

RECEIVER_DEFAULTS = {
    "name": "",
    "host": "",
    "file": "",
    "size": "128x128",
    "fit": "contain",
    "brightness": 100,
    "stop_action": "effects",     # "effects" = back to WLED's own effects, "off" = turn WLED off
    "schedule_enabled": False,
    "on_time": "18:00",
    "off_time": "23:00",
    "days": [True] * 7,
    "stream_on_launch": False,
    "source": "file",             # "file", "animation" or "youtube"
    "youtube_url": "",
    "folder": "",                 # folder playlist content (server: empty = uploaded media)
    "folder_minutes": 5.0, "folder_order": "order", "folder_subfolders": False,
    "info": {},                   # clock / weather / stocks settings (see INFO_DEFAULTS)
    "animation": "plasma.py",
    "anim_params": {},            # {animation file name: {setting: value}}
    "anim_fps": 30,
    "max_fps": 0,                 # 0 = uncapped (source native); 1..60 = cap sent FPS
    "ddp_pace_us": 200,           # target microseconds between DDP packets (0 = off)
    "device": "wled",             # "wled" or "moonlight"
    "layout": "matrix",           # "matrix" (plain W x H) or "triumvirate" (LED Triumvirate cube)
    "tri_panels": [[1, 3], [0, 0], [2, 2]],   # per chain panel: [face, rotation]; faces top/left/right
    "ml_stream_layer": "Stream",  # MoonLight layer holding Network Receive
    "ml_effects_layer": "Layer",  # MoonLight layer with your own effects, switched off while streaming
}

APP_DEFAULTS = {
    "receivers": [],
    "selected": 0,
}

# --------------------------------------------------------------------------- #
# Frame sources
# --------------------------------------------------------------------------- #
def fit_frame(img, size, fit):
    """Scale a PIL image to the matrix and return raw RGB bytes (full brightness)."""
    w, h = size
    rgba = img.convert("RGBA")
    if fit == "stretch":
        out = rgba.resize((w, h), Image.LANCZOS)
    else:
        scale = (min if fit == "contain" else max)(w / rgba.width, h / rgba.height)
        nw, nh = max(1, round(rgba.width * scale)), max(1, round(rgba.height * scale))
        scaled = rgba.resize((nw, nh), Image.LANCZOS)
        out = Image.new("RGBA", (w, h), (0, 0, 0, 255))
        out.paste(scaled, ((w - nw) // 2, (h - nh) // 2), scaled)
    rgb = Image.new("RGB", (w, h), (0, 0, 0))
    rgb.paste(out, mask=out.split()[3])          # transparent -> black (LEDs off)
    return rgb.tobytes()


def load_image_frames(path, size, fit):
    """Decode every frame of a GIF / image up front. Returns [(rgb_bytes, seconds)]."""
    frames = []
    with Image.open(path) as im:
        it = ImageSequence.Iterator(im)
        while True:
            try:
                frame = next(it)
                duration = frame.info.get("duration", 100) or 100
                data = fit_frame(frame, size, fit)
            except StopIteration:
                break
            except (OSError, EOFError, ValueError):
                break                             # damaged tail: keep what decoded
            frames.append((data, duration / 1000.0))
    if not frames:
        raise ValueError("No frames could be read from this file.")
    if len(frames) == 1:                          # still image: resend once a second
        frames = [(frames[0][0], 1.0)]
    return frames


def load_first_frame(path, size, fit):
    """Decode only the first frame of an image or video (fast thumbnail generation)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        with Image.open(path) as im:
            im.seek(0)
            return fit_frame(im, size, fit)
    try:
        import cv2
    except ImportError:
        raise RuntimeError("Video files need OpenCV.\n\nRun:  pip install opencv-python")
    cap = cv2.VideoCapture(path)
    try:
        if not cap.isOpened():
            raise ValueError("Could not open this video file.")
        ok, bgr = cap.read()
        if not ok:
            raise ValueError("No frames could be read from this video.")
        img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        return fit_frame(img, size, fit)
    finally:
        cap.release()


class VideoSource:
    """Decodes a video on the fly so long files don't fill memory."""

    def __init__(self, path, size, fit):
        try:
            import cv2
        except ImportError:
            raise RuntimeError("Video files need OpenCV.\n\nRun:  pip install opencv-python")
        self.cv2, self.path, self.size, self.fit = cv2, path, size, fit
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            raise ValueError("Could not open this video file.")
        fps = cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps if fps and 1 <= fps <= 240 else 30.0
        cap.release()

    def __iter__(self):
        cv2 = self.cv2
        cap = cv2.VideoCapture(self.path)
        delay = 1.0 / self.fps
        try:
            while True:
                ok, bgr = cap.read()
                if not ok:
                    break
                img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                yield fit_frame(img, self.size, self.fit), delay
        finally:
            cap.release()


APP_DIR = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
_scripting = None


def scripting():
    """The animation engine (animations/scripting.py), imported on first use."""
    global _scripting
    if _scripting is None:
        anim_dir = os.path.join(APP_DIR, "animations")
        if not os.path.isfile(os.path.join(anim_dir, "scripting.py")):
            raise RuntimeError("The 'animations' folder is missing - keep it next to wled_streamer.pyw.")
        if anim_dir not in sys.path:
            sys.path.insert(0, anim_dir)
        user_dir = os.path.join(SETTINGS_DIR, "animations")     # add-on packs keep their *_lib.py here
        if user_dir not in sys.path:
            sys.path.append(user_dir)
        try:
            import scripting as mod
        except ImportError as err:
            raise RuntimeError(f"Animations need numpy and OpenCV: pip install opencv-python  ({err})")
        _scripting = mod
    return _scripting


_anim_info_cache = {}


def validate_animation(name):
    """Return canonical basename if `name` is a listed animation script, else raise ValueError."""
    sc = scripting()
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Unknown animation.")
    name = name.strip()
    if "/" in name or "\\" in name or os.sep in name or name in (".", ".."):
        raise ValueError("Animation must be a listed script name.")
    path = sc.resolve_listed(name)
    if not path:
        raise ValueError(f"Unknown animation: {name}")
    return os.path.basename(path)


def animation_list():
    """[(title, file name, group)] for the animation picker."""
    out = []
    for group, path in scripting().list_scripts():
        out.append((animation_info(path)["title"], os.path.basename(path),
                    "My animations" if group != "Examples" else "Built-in"))
    return out


def animation_info(name):
    """title / about / params for an animation (cached by file and modified time)."""
    sc = scripting()
    path = sc.resolve_listed(name)
    if not path:
        base = os.path.basename(str(name or ""))
        return {"title": os.path.splitext(base)[0].replace("_", " ").capitalize() or "Animation",
                "about": "", "params": {}, "error": f"Unknown animation: {base}"}
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        key = (path, None)
    if key not in _anim_info_cache:
        _anim_info_cache[key] = sc.info(path)
    return _anim_info_cache[key]


def animation_title(name):
    try:
        return animation_info(name)["title"]
    except Exception:
        return os.path.splitext(os.path.basename(name))[0].replace("_", " ").capitalize()


class AnimationSource:
    """Endless frames from an animation script, at a steady frame rate."""
    realtime_source = True

    def __init__(self, name, params, size, fps):
        safe_name = validate_animation(name)
        self.gen = scripting().ScriptGen({"file": safe_name, "params": dict(params or {})}, size[0], size[1])
        if self.gen.ns is None:
            raise ValueError(self.gen.error or f"Couldn't load animation {safe_name}")
        self.fps = max(1, min(60, int(fps or 30)))

    def __iter__(self):
        t0 = time.monotonic()
        delay = 1.0 / self.fps
        while True:
            bgr = self.gen.frame(time.monotonic() - t0)
            yield bgr[:, :, ::-1].tobytes(), delay


# --------------------------------------------------------------------------- #
# YouTube links (via yt-dlp)
# --------------------------------------------------------------------------- #
# yt-dlp is kept in the data folder so "Update YouTube support" can replace it
# without rebuilding the app - YouTube changes often and old copies stop working.
YTDLP_DIR = os.path.join(SETTINGS_DIR, "yt-dlp")
YOUTUBE_CACHE = os.path.join(SETTINGS_DIR, "youtube")
YOUTUBE_CACHE_KEEP = 25                     # downloaded videos kept (oldest-used deleted)
# Small, video-only, H.264 first (every OpenCV build decodes it), then VP9, then anything.
YT_FORMAT_FILE = ("bv*[height<=360][vcodec^=avc1][protocol^=http]/bv*[height<=480][vcodec^=avc1][protocol^=http]/"
                  "bv*[height<=480][vcodec^=vp][protocol^=http]/b[height<=480][protocol^=http]/"
                  "bv*[protocol^=http]/b")
YT_FORMAT_LIVE = "b[height<=480]/bv*[height<=480]/b/bv*"
_ytdlp_lock = threading.Lock()


def ytdlp_update():
    """Download the newest yt-dlp from PyPI into the data folder. Returns its version."""
    import zipfile, shutil, io
    with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=20) as resp:
        meta = json.loads(resp.read())
    wheel = next((f for f in meta["urls"] if f["filename"].endswith("-py3-none-any.whl")), None)
    if not wheel:
        raise RuntimeError("PyPI has no yt-dlp wheel right now - try again later.")
    with urllib.request.urlopen(wheel["url"], timeout=120) as resp:
        data = resp.read()
    import hashlib
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        raise RuntimeError("The yt-dlp download was damaged - try again.")
    tmp = YTDLP_DIR + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if name.startswith("yt_dlp/"):
                z.extract(name, tmp)
    with _ytdlp_lock:
        shutil.rmtree(YTDLP_DIR, ignore_errors=True)
        os.replace(tmp, YTDLP_DIR)
        for mod in [m for m in sys.modules if m == "yt_dlp" or m.startswith("yt_dlp.")]:
            del sys.modules[mod]              # next use loads the new copy
        import importlib
        importlib.invalidate_caches()
    return meta["info"]["version"]


def ytdlp(install=True):
    """The yt-dlp module: the data-folder copy if there is one, else an installed one,
    else (first use) download it."""
    with _ytdlp_lock:
        if os.path.isdir(os.path.join(YTDLP_DIR, "yt_dlp")) and YTDLP_DIR not in sys.path:
            sys.path.insert(0, YTDLP_DIR)
        try:
            import yt_dlp
            return yt_dlp
        except ImportError:
            if not install:
                return None
    ytdlp_update()
    with _ytdlp_lock:
        if YTDLP_DIR not in sys.path:
            sys.path.insert(0, YTDLP_DIR)
        import yt_dlp
        return yt_dlp


def ytdlp_version():
    try:
        mod = ytdlp(install=False)
        return mod.version.__version__ if mod else None
    except Exception:
        return None


class _Cancelled(Exception):
    pass


class _QuietLog:
    """yt-dlp logger that prints nothing (the windowed app has no console)."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


YT_BASE_OPTS = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _QuietLog(),
                "noplaylist": True, "playlist_items": "1", "socket_timeout": 20}


def _yt_error(err):
    text = str(err).replace("ERROR: ", "").strip()
    text = text.split("\n")[0].split(" (caused by")[0]
    text = re.sub(r"^\[\w+\] [\w-]+: ", "", text)          # "[youtube] abc123: " prefix
    if "Sign in to confirm" in text or "not a bot" in text:
        text += " (YouTube is blocking this PC for now - try again later, or press Update YouTube support)"
    return text[:300]


def youtube_lookup(url):
    """Title, length and live flag for a link, without downloading."""
    yt = ytdlp()
    with yt.YoutubeDL(dict(YT_BASE_OPTS, skip_download=True)) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("entries"):
        info = next(iter(info["entries"]))
    return {"id": info.get("id"), "title": info.get("title") or url,
            "duration": info.get("duration"), "live": bool(info.get("is_live"))}


def youtube_prepare(url, on_status, stop_evt):
    """("file", path) for a normal video (downloaded once, then cached), or
    ("stream", direct url) for a live stream."""
    yt = ytdlp()
    on_status("YouTube: looking up the link…")
    opts = YT_BASE_OPTS
    with yt.YoutubeDL(dict(opts, format=YT_FORMAT_LIVE)) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("entries"):
        info = next(iter(info["entries"]))
    if info.get("is_live"):
        if not info.get("url"):
            raise RuntimeError("no playable format for this live stream")
        return "stream", info["url"]
    vid = re.sub(r"[^A-Za-z0-9_-]", "_", str(info.get("id") or "video"))
    os.makedirs(YOUTUBE_CACHE, exist_ok=True)
    for name in os.listdir(YOUTUBE_CACHE):
        if name.startswith(vid + ".") and not name.endswith((".part", ".ytdl")):
            path = os.path.join(YOUTUBE_CACHE, name)
            os.utime(path)                    # mark as recently used
            return "file", path

    def hook(d):
        if stop_evt.is_set():
            raise _Cancelled()
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            on_status(f"YouTube: downloading {done * 100 // total}%" if total else
                      f"YouTube: downloading {done // 1048576} MB")

    dl = dict(opts, format=YT_FORMAT_FILE, progress_hooks=[hook], overwrites=True,
              outtmpl=os.path.join(YOUTUBE_CACHE, vid + ".%(ext)s"))
    try:
        with yt.YoutubeDL(dl) as ydl:
            info = ydl.extract_info(url, download=True)
            if info.get("entries"):
                info = next(iter(info["entries"]))
            path = (info.get("requested_downloads") or [{}])[0].get("filepath") or ydl.prepare_filename(info)
    except BaseException:
        for name in os.listdir(YOUTUBE_CACHE):        # stopped or failed: no half files left behind
            if name.startswith(vid + ".") and name.endswith((".part", ".ytdl")):
                try:
                    os.remove(os.path.join(YOUTUBE_CACHE, name))
                except OSError:
                    pass
        raise
    if not os.path.isfile(path):
        raise RuntimeError("the download didn't produce a video file")
    # keep the cache small: delete the least recently used videos
    files = sorted((os.path.join(YOUTUBE_CACHE, n) for n in os.listdir(YOUTUBE_CACHE)), key=os.path.getmtime)
    for old in files[:-YOUTUBE_CACHE_KEEP]:
        try:
            os.remove(old)
        except OSError:
            pass
    return "file", path


class YouTubeSource:
    """Plays a YouTube link: normal videos are downloaded once and looped; live
    streams are played directly (and looked up again if they drop)."""

    def __init__(self, url, size, fit):
        if not re.match(r"https?://", url or ""):
            raise ValueError("Enter a YouTube link (https://…).")
        self.url, self.size, self.fit = url, size, fit
        self.stop_evt, self.on_status = threading.Event(), (lambda text: None)
        self.prepared = None

    def attach(self, stop_evt, on_status):
        self.stop_evt, self.on_status = stop_evt, on_status

    def __iter__(self):
        try:
            if self.prepared is None or self.prepared[0] == "stream" or not os.path.isfile(self.prepared[1]):
                self.prepared = youtube_prepare(self.url, self.on_status, self.stop_evt)
            self.on_status("YouTube: starting playback…")
            video = VideoSource(self.prepared[1], self.size, self.fit)
        except _Cancelled:
            return
        except Exception as err:
            self.prepared = None
            self.on_status(f"YouTube: {_yt_error(err)} - retrying in 60 s")
            self.stop_evt.wait(60)
            return
        frames = 0
        for item in video:
            frames += 1
            if frames == 1:
                self.on_status("Streaming")
            yield item
        if frames == 0:                       # couldn't decode anything: don't spin
            self.prepared = None
            self.on_status("YouTube: couldn't play this video - retrying in 60 s")
            self.stop_evt.wait(60)


# --------------------------------------------------------------------------- #
# Clock, date, weather and stock tickers
# --------------------------------------------------------------------------- #
# Pixel fonts drawn for LED matrices (no blur): a 5x7 font with lowercase and a
# tiny 3x5 font for small panels. Weather comes from Open-Meteo (free, no key),
# stock prices from Yahoo Finance's chart feed (no key, unofficial).
import numpy as np

_F5 = {
    "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": ["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["###..", "#..#.", "#...#", "#...#", "#...#", "#..#.", "###.."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": ["###", ".#.", ".#.", ".#.", ".#.", ".#.", "###"],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "a": [".....", ".....", ".###.", "....#", ".####", "#...#", ".####", "....."],
    "b": ["#....", "#....", "####.", "#...#", "#...#", "#...#", "####.", "....."],
    "c": [".....", ".....", ".###.", "#....", "#....", "#....", ".###.", "....."],
    "d": ["....#", "....#", ".####", "#...#", "#...#", "#...#", ".####", "....."],
    "e": [".....", ".....", ".###.", "#...#", "#####", "#....", ".###.", "....."],
    "f": ["..##", ".#..", "####", ".#..", ".#..", ".#..", ".#..", "...."],
    "g": [".....", ".....", ".####", "#...#", "#...#", ".####", "....#", ".###."],
    "h": ["#....", "#....", "####.", "#...#", "#...#", "#...#", "#...#", "....."],
    "i": [".#.", "...", "##.", ".#.", ".#.", ".#.", "###", "..."],
    "j": ["...#", "....", "..##", "...#", "...#", "...#", "#..#", ".##."],
    "k": ["#...", "#...", "#..#", "#.#.", "##..", "#.#.", "#..#", "...."],
    "l": ["##.", ".#.", ".#.", ".#.", ".#.", ".#.", "###", "..."],
    "m": [".....", ".....", "##.#.", "#.#.#", "#.#.#", "#.#.#", "#.#.#", "....."],
    "n": [".....", ".....", "####.", "#...#", "#...#", "#...#", "#...#", "....."],
    "o": [".....", ".....", ".###.", "#...#", "#...#", "#...#", ".###.", "....."],
    "p": [".....", ".....", "####.", "#...#", "#...#", "####.", "#....", "#...."],
    "q": [".....", ".....", ".####", "#...#", "#...#", ".####", "....#", "....#"],
    "r": [".....", ".....", "#.##.", "##..#", "#....", "#....", "#....", "....."],
    "s": [".....", ".....", ".####", "#....", ".###.", "....#", "####.", "....."],
    "t": [".#..", ".#..", "####", ".#..", ".#..", ".#..", "..##", "...."],
    "u": [".....", ".....", "#...#", "#...#", "#...#", "#..##", ".##.#", "....."],
    "v": [".....", ".....", "#...#", "#...#", "#...#", ".#.#.", "..#..", "....."],
    "w": [".....", ".....", "#...#", "#...#", "#.#.#", "#.#.#", ".#.#.", "....."],
    "x": [".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "....."],
    "y": [".....", ".....", "#...#", "#...#", "#...#", ".####", "....#", ".###."],
    "z": [".....", ".....", "#####", "...#.", "..#..", ".#...", "#####", "....."],
    " ": ["...", "...", "...", "...", "...", "...", "..."],
    ".": [".", ".", ".", ".", ".", ".", "#"],
    ",": ["..", "..", "..", "..", "..", ".#", "#."],
    ":": [".", ".", "#", ".", ".", "#", "."],
    ";": ["..", "..", ".#", "..", "..", ".#", "#."],
    "-": ["....", "....", "....", "####", "....", "....", "...."],
    "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    "=": ["....", "....", "####", "....", "####", "....", "...."],
    "%": ["##...", "##..#", "...#.", "..#..", ".#...", "#..##", "...##"],
    "$": ["..#..", ".####", "#.#..", ".###.", "..#.#", "####.", "..#.."],
    "/": ["....#", "...#.", "...#.", "..#..", ".#...", ".#...", "#...."],
    "°": [".#.", "#.#", ".#.", "...", "...", "...", "..."],
    "▲": [".....", ".....", "..#..", ".###.", "#####", ".....", "....."],
    "▼": [".....", ".....", "#####", ".###.", "..#..", ".....", "....."],
    "(": ["..#", ".#.", "#..", "#..", "#..", ".#.", "..#"],
    ")": ["#..", ".#.", "..#", "..#", "..#", ".#.", "#.."],
    "!": ["#", "#", "#", "#", "#", ".", "#"],
    "?": [".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."],
    "'": ["#", "#", ".", ".", ".", ".", "."],
    "&": [".##..", "#..#.", "#.#..", ".#...", "#.#.#", "#..#.", ".##.#"],
    "#": [".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."],
    "*": [".....", "..#..", "#.#.#", ".###.", "#.#.#", "..#..", "....."],
    "_": [".....", ".....", ".....", ".....", ".....", ".....", "#####"],
    "…": [".....", ".....", ".....", ".....", ".....", ".....", "#.#.#"],
    '"': ["#.#", "#.#", "...", "...", "...", "...", "..."],
    "@": [".###.", "#...#", "#.###", "#.#.#", "#.###", "#....", ".####"],
    "[": ["##", "#.", "#.", "#.", "#.", "#.", "##"], "]": ["##", ".#", ".#", ".#", ".#", ".#", "##"],
    "<": ["...#", "..#.", ".#..", "#...", ".#..", "..#.", "...#"], ">": ["#...", ".#..", "..#.", "...#", "..#.", ".#..", "#..."],
}
_F3 = {
    "0": ["###", "#.#", "#.#", "#.#", "###"], "1": [".#.", "##.", ".#.", ".#.", "###"],
    "2": ["###", "..#", "###", "#..", "###"], "3": ["###", "..#", ".##", "..#", "###"],
    "4": ["#.#", "#.#", "###", "..#", "..#"], "5": ["###", "#..", "###", "..#", "###"],
    "6": ["###", "#..", "###", "#.#", "###"], "7": ["###", "..#", "..#", ".#.", ".#."],
    "8": ["###", "#.#", "###", "#.#", "###"], "9": ["###", "#.#", "###", "..#", "###"],
    "A": [".#.", "#.#", "###", "#.#", "#.#"], "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": [".##", "#..", "#..", "#..", ".##"], "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"], "F": ["###", "#..", "##.", "#..", "#.."],
    "G": [".##", "#..", "#.#", "#.#", ".##"], "H": ["#.#", "#.#", "###", "#.#", "#.#"],
    "I": ["###", ".#.", ".#.", ".#.", "###"], "J": ["..#", "..#", "..#", "#.#", ".#."],
    "K": ["#.#", "#.#", "##.", "#.#", "#.#"], "L": ["#..", "#..", "#..", "#..", "###"],
    "M": ["#...#", "##.##", "#.#.#", "#...#", "#...#"], "N": ["#..#", "##.#", "#.##", "#..#", "#..#"],
    "O": [".#.", "#.#", "#.#", "#.#", ".#."], "P": ["##.", "#.#", "##.", "#..", "#.."],
    "Q": [".#.", "#.#", "#.#", "##.", ".##"], "R": ["##.", "#.#", "##.", "#.#", "#.#"],
    "S": [".##", "#..", ".#.", "..#", "##."], "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "U": ["#.#", "#.#", "#.#", "#.#", "###"], "V": ["#.#", "#.#", "#.#", "#.#", ".#."],
    "W": ["#...#", "#...#", "#.#.#", "#.#.#", ".#.#."], "X": ["#.#", "#.#", ".#.", "#.#", "#.#"],
    "Y": ["#.#", "#.#", ".#.", ".#.", ".#."], "Z": ["###", "..#", ".#.", "#..", "###"],
    " ": ["..", "..", "..", "..", ".."], ".": [".", ".", ".", ".", "#"],
    ",": ["..", "..", "..", ".#", "#."], ":": [".", "#", ".", "#", "."],
    "-": ["...", "...", "###", "...", "..."], "+": ["...", ".#.", "###", ".#.", "..."],
    "=": ["...", "###", "...", "###", "..."], "%": ["#.#", "..#", ".#.", "#..", "#.#"],
    "$": [".##", "##.", ".#.", ".##", "##."], "/": ["..#", "..#", ".#.", "#..", "#.."],
    "°": ["##", "##", "..", "..", ".."], "▲": ["...", ".#.", "###", "...", "..."],
    "▼": ["...", "###", ".#.", "...", "..."], "(": [".#", "#.", "#.", "#.", ".#"],
    ")": ["#.", ".#", ".#", ".#", "#."], "!": ["#", "#", "#", ".", "#"],
    "?": ["##.", "..#", ".#.", "...", ".#."], "'": ["#", "#", ".", ".", "."],
    "&": [".#.", "#.#", ".#.", "#.#", ".##"], "#": ["#.#", "###", "#.#", "###", "#.#"],
    "*": ["#.#", ".#.", "#.#", "...", "..."], "_": ["...", "...", "...", "...", "###"],
    "…": ["...", "...", "...", "...", "#.#"],
    '"': ["#.#", "#.#", "...", "...", "..."], "@": ["###", "#.#", "#..", "###", "..."],
    "[": ["##", "#.", "#.", "#.", "##"], "]": ["##", ".#", ".#", ".#", "##"],
}


class PixelFont:
    def __init__(self, glyphs, cap, line, upper_only=False):
        self.cap, self.line, self.upper_only = cap, line, upper_only
        self.glyphs = {}
        for ch, rows in glyphs.items():
            g = np.zeros((line, len(rows[0])), bool)
            for y, row in enumerate(rows):
                g[y] = [c == "#" for c in row]
            self.glyphs[ch] = g
        self._cache = {}

    def mask(self, text, scale=1):
        """Bool array (line*scale, width*scale) for text; 1 px gap between letters."""
        key = (text, scale)
        m = self._cache.get(key)
        if m is None:
            if self.upper_only:
                text = text.upper()
            parts = []
            for ch in text:
                g = self.glyphs.get(ch)
                if g is None:
                    g = self.glyphs.get(ch.upper(), self.glyphs["?"])
                parts.append(g)
                parts.append(np.zeros((self.line, 1), bool))
            m = np.concatenate(parts[:-1], axis=1) if parts else np.zeros((self.line, 0), bool)
            if scale > 1:
                m = m.repeat(scale, 0).repeat(scale, 1)
            if len(self._cache) > 3000:
                self._cache.clear()
            self._cache[key] = m
        return m

    def width(self, text, scale=1):
        return self.mask(text, scale).shape[1]


FONT5 = PixelFont(_F5, cap=7, line=8)
FONT3 = PixelFont(_F3, cap=5, line=5, upper_only=True)

_ICON_COLORS = {"Y": (255, 196, 0), "W": (205, 210, 220), "B": (70, 150, 255), "S": (225, 245, 255),
                "M": (235, 230, 190), "G": (130, 135, 150)}
_ICONS = {
    "sun": ["...Y...", ".Y...Y.", "..YYY..", "Y.YYY.Y", "..YYY..", ".Y...Y.", "...Y..."],
    "moon": ["..MMM..", ".MM....", "MM.....", "MM.....", "MM.....", ".MM....", "..MMM.."],
    "partly": ["Y.Y....", ".YYY...", "YYYWW..", ".YWWWW.", "WWWWWWW", "WWWWWWW", "......."],
    "partly_night": ["MM.....", "M......", "M..WW..", ".MWWWW.", "WWWWWWW", "WWWWWWW", "......."],
    "cloud": [".......", "..WW...", ".WWWW..", ".WWWWW.", "WWWWWWW", "WWWWWWW", "......."],
    "rain": ["..WW...", ".WWWW..", "WWWWWWW", "WWWWWWW", ".......", "B.B.B..", ".B.B.B."],
    "snow": ["..WW...", ".WWWW..", "WWWWWWW", "WWWWWWW", ".......", "S.S.S..", ".S.S.S."],
    "storm": ["..WW...", ".WWWW..", "WWWWWWW", "WWWWWWW", "...Y...", "..Y....", "...Y..."],
    "fog": [".......", "GGGGGG.", ".......", ".GGGGGG", ".......", "GGGGGG.", "......."],
}
_ICON_ARR = {}


def weather_icon(name, scale=1):
    key = (name, scale)
    if key not in _ICON_ARR:
        rows = _ICONS.get(name, _ICONS["cloud"])
        rgb = np.zeros((7, 7, 3), np.uint8)
        alpha = np.zeros((7, 7), bool)
        for y, row in enumerate(rows):
            for x, c in enumerate(row):
                if c in _ICON_COLORS:
                    rgb[y, x], alpha[y, x] = _ICON_COLORS[c], True
        if scale > 1:
            rgb = rgb.repeat(scale, 0).repeat(scale, 1)
            alpha = alpha.repeat(scale, 0).repeat(scale, 1)
        _ICON_ARR[key] = (rgb, alpha)
    return _ICON_ARR[key]


# WMO weather codes -> (short description, icon)
def describe_weather(code, is_day=True):
    code = int(code or 0)
    if code == 0:
        return ("Sunny" if is_day else "Clear"), ("sun" if is_day else "moon")
    if code == 1:
        return "Mostly clear", ("sun" if is_day else "moon")
    if code == 2:
        return "Partly cloudy", ("partly" if is_day else "partly_night")
    if code == 3:
        return "Cloudy", "cloud"
    if code in (45, 48):
        return "Fog", "fog"
    if 51 <= code <= 57:
        return "Drizzle", "rain"
    if code in (66, 67):
        return "Freezing rain", "rain"
    if 61 <= code <= 65:
        return ("Light rain" if code == 61 else "Heavy rain" if code == 65 else "Rain"), "rain"
    if 71 <= code <= 77:
        return "Snow", "snow"
    if 80 <= code <= 82:
        return "Showers", "rain"
    if code in (85, 86):
        return "Snow showers", "snow"
    if code >= 95:
        return "Thunderstorms", "storm"
    return "Cloudy", "cloud"


def hex_rgb(value, default=(255, 255, 255)):
    try:
        v = str(value).lstrip("#")
        return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return default


# ---------- settings ----------
INFO_DEFAULTS = {
    "show_clock": True, "show_date": True, "show_weather": True, "show_stocks": True,
    "show_agenda": True,               # only shown once a calendar link is entered
    "show_sports": True,               # only shown once a league is picked
    "sports": "",                      # league keys, comma separated (see SPORTS)
    "sports_teams": "",                # favourite teams only (names or abbreviations); empty = all games
    "sports_upcoming": True, "sports_finals": True,
    "calendars": "",                   # iCal links, one per line (Google secret address, Outlook published ICS)
    "agenda_mode": "today",            # "today" = the rest of today's events, "next" = just the next one
    "agenda_color": "#7dffb0",
    "hour24": False, "seconds": False,
    "zip": "", "country": "US", "units": "F",
    "stocks": "",
    "movers": "",                      # quick lists: gainers, losers, movers, active (comma separated)
    "movers_count": 5,                 # how many stocks in each quick list
    "speed": 20,                       # ticker scroll, pixels per second
    "clock_color": "#ffffff", "date_color": "#7fb2ff", "weather_color": "#ffd25e",
    "overlay": "none",                 # put a strip on top of other content: none / top / bottom
    "ov_clock": True, "ov_weather": True, "ov_stocks": True, "ov_agenda": True, "ov_sports": True,
    # LED Triumvirate cube: what each face shows (text is drawn upright on each panel)
    "cube_left": "wide",               # "wide" = one 128x64 screen around both side faces
    "cube_right": "weather",
    "cube_top": "weather",
    "cube_top_rot": 0,                 # turn the top face's text 0/90/180/270 degrees
}
CUBE_CHOICES = {"wide": "Wide across both sides", "all": "Everything ticked above", "clock": "Clock",
                "clockdate": "Clock & date", "weather": "Weather", "stocks": "Stocks", "agenda": "Calendar",
                "sports": "Scores",
                "none": "Nothing"}


def normalize_info(d):
    out = dict(INFO_DEFAULTS)
    if isinstance(d, dict):
        out.update({k: v for k, v in d.items() if k in INFO_DEFAULTS})
    for k, v in INFO_DEFAULTS.items():
        if isinstance(v, bool):
            out[k] = bool(out[k])
    out["zip"] = str(out["zip"]).strip()[:40]
    out["country"] = (str(out["country"]).strip().upper() or "US")[:2]
    out["units"] = "C" if str(out["units"]).upper().startswith("C") else "F"
    out["stocks"] = ", ".join(parse_symbols(out["stocks"]))
    out["movers"] = ",".join(k for k in MOVER_LISTS if k in re.split(r"[\s,]+", str(out["movers"]).lower()))
    try:
        out["movers_count"] = max(1, min(15, int(out["movers_count"])))
    except (TypeError, ValueError):
        out["movers_count"] = 5
    try:
        out["speed"] = max(5, min(80, int(out["speed"])))
    except (TypeError, ValueError):
        out["speed"] = INFO_DEFAULTS["speed"]
    out["calendars"] = "\n".join(parse_cal_urls(out["calendars"]))
    out["sports"] = ",".join(k for k in re.split(r"[\s,]+", str(out["sports"]).lower()) if k in SPORTS)
    out["sports_teams"] = ", ".join(t.strip() for t in re.split(r"[,;]+", str(out["sports_teams"])) if t.strip())[:200]
    if out["agenda_mode"] not in ("today", "next"):
        out["agenda_mode"] = "today"
    for k in ("clock_color", "date_color", "weather_color", "agenda_color"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(out[k])):
            out[k] = INFO_DEFAULTS[k]
    if out["overlay"] not in ("none", "top", "bottom"):
        out["overlay"] = "none"
    for k in ("cube_left", "cube_right", "cube_top"):
        if out[k] not in CUBE_CHOICES or (out[k] == "wide" and k != "cube_left"):
            out[k] = INFO_DEFAULTS[k]
    try:
        out["cube_top_rot"] = int(out["cube_top_rot"]) % 4
    except (TypeError, ValueError):
        out["cube_top_rot"] = 0
    return out


def parse_symbols(text):
    syms = []
    for s in re.split(r"[\s,;]+", str(text or "").upper()):
        s = re.sub(r"[^A-Z0-9.^=\-]", "", s)
        if s and s not in syms:
            syms.append(s)
    return syms[:30]


# ---------- data services ----------
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
INFO_HOSTS = {"yahoo_cookie": "https://fc.yahoo.com",
              "geocode": "https://geocoding-api.open-meteo.com", "forecast": "https://api.open-meteo.com",
              "zippo": "https://api.zippopotam.us",
              "yahoo": ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]}


def _get_json(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


_geo_cache = {}


def geocode(place, country="US"):
    """ZIP / postal code or town -> (lat, lon, label)."""
    key = (place.lower(), country)
    if key in _geo_cache:
        return _geo_cache[key]
    q = urllib.parse.urlencode({"name": place, "count": 1, "language": "en", "format": "json",
                                **({"countryCode": country} if country else {})})
    res = (_get_json(f"{INFO_HOSTS['geocode']}/v1/search?{q}").get("results") or [None])[0]
    if res:
        label = res.get("name", place)
        if res.get("admin1") and country == "US":
            label += ", " + _US_STATES.get(res["admin1"], res["admin1"])
        out = (float(res["latitude"]), float(res["longitude"]), label)
    elif re.fullmatch(r"[A-Za-z0-9 -]{3,10}", place):
        # fallback for postal codes Open-Meteo doesn't know
        try:
            d = _get_json(f"{INFO_HOSTS['zippo']}/{country.lower()}/{urllib.parse.quote(place)}")
            p = d["places"][0]
        except Exception:
            raise ValueError(f"Couldn't find “{place}” - check the ZIP code and country")
        out = (float(p["latitude"]), float(p["longitude"]),
               f"{p['place name']}, {p.get('state abbreviation') or p.get('state', '')}".strip(", "))
    else:
        raise ValueError(f"Couldn't find “{place}”")
    _geo_cache[key] = out
    return out


_US_STATES = {"Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
              "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA",
              "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
              "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA",
              "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
              "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM",
              "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
              "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
              "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT",
              "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
              "District of Columbia": "DC"}


def fetch_weather(place, country="US", units="F"):
    lat, lon, label = geocode(place, country)
    q = urllib.parse.urlencode({
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
        "current": "temperature_2m,weather_code,is_day,relative_humidity_2m,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min", "forecast_days": 1, "timezone": "auto",
        "temperature_unit": "celsius" if units == "C" else "fahrenheit",
        "wind_speed_unit": "kmh" if units == "C" else "mph"})
    d = _get_json(f"{INFO_HOSTS['forecast']}/v1/forecast?{q}")
    cur, daily = d.get("current") or {}, d.get("daily") or {}
    desc, icon = describe_weather(cur.get("weather_code"), bool(cur.get("is_day", 1)))

    def first(key):
        v = daily.get(key) or [None]
        return v[0]
    return {"place": label, "temp": cur.get("temperature_2m"), "desc": desc, "icon": icon,
            "hi": first("temperature_2m_max"), "lo": first("temperature_2m_min"),
            "humidity": cur.get("relative_humidity_2m"), "wind": cur.get("wind_speed_10m"),
            "units": units, "time": time.time()}


class _WeatherService:
    """Keeps weather for each place fresh in the background (every 10 minutes)."""
    REFRESH, RETRY = 600, 60

    def __init__(self):
        self.data, self.errors, self.busy, self.next_try = {}, {}, set(), {}
        self.lock = threading.Lock()

    def get(self, place, country, units):
        if not place:
            return None, None
        key = (place, country, units)
        now = time.time()
        with self.lock:
            d = self.data.get(key)
            stale = d is None or now - d["time"] > self.REFRESH
            if stale and key not in self.busy and now >= self.next_try.get(key, 0):
                self.busy.add(key)
                threading.Thread(target=self._fetch, args=(key,), daemon=True).start()
            return d, self.errors.get(key)

    def _fetch(self, key):
        try:
            d = fetch_weather(*key)
            with self.lock:
                self.data[key] = d
                self.errors.pop(key, None)
        except Exception as err:
            with self.lock:
                self.errors[key] = str(err)
                self.next_try[key] = time.time() + self.RETRY
        finally:
            with self.lock:
                self.busy.discard(key)


WEATHER = _WeatherService()


def fetch_quote(sym):
    """(price, previous close) from Yahoo's chart feed."""
    err = None
    for host in INFO_HOSTS["yahoo"]:
        try:
            d = _get_json(f"{host}/v8/finance/chart/{urllib.parse.quote(sym)}?range=1d&interval=1d")
            res = ((d.get("chart") or {}).get("result") or [None])[0]
            if not res:
                raise KeyError("unknown symbol")
            meta = res["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("previousClose") or meta.get("chartPreviousClose")
            if price is None:
                raise KeyError("no price")
            return float(price), (float(prev) if prev else None)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise KeyError("unknown symbol")
            err = e
        except KeyError:
            raise
        except Exception as e:
            err = e
    raise err


class _StockService:
    """One background poller for all tickers in use, spaced out so Yahoo doesn't
    block this PC. A price that changes is flagged so the ticker can flash it."""
    MIN_CYCLE = 20                     # seconds to go round all symbols (more symbols -> longer)
    FLASH = 2.0

    def __init__(self):
        self.quotes, self.wanted = {}, {}
        self.blocked_until, self.status = 0, ""
        self.lock = threading.Lock()
        self.thread = None

    def get(self, symbols):
        now = time.time()
        with self.lock:
            for s in symbols:
                self.wanted[s] = now
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            return {s: self.quotes.get(s) for s in symbols}

    def _update(self, sym, price, prev):
        with self.lock:
            q = self.quotes.get(sym) or {}
            old = q.get("price")
            q = {"price": price, "prev": prev, "time": time.time(), "error": None,
                 "flash_until": q.get("flash_until", 0), "dir": q.get("dir", 0)}
            if old is not None and abs(price - old) > 1e-9:
                q["flash_until"], q["dir"] = time.time() + self.FLASH, (1 if price > old else -1)
            self.quotes[sym] = q

    def fetch_now(self, symbols):
        """Blocking refresh (for the Check button). Returns {sym: quote or error}."""
        out = {}
        for s in symbols:
            try:
                self._update(s, *fetch_quote(s))
                out[s] = self.quotes[s]
            except Exception as err:
                out[s] = {"error": "unknown symbol" if isinstance(err, KeyError) else str(err)}
        return out

    def _run(self):
        while True:
            now = time.time()
            with self.lock:
                syms = [s for s, t in self.wanted.items() if now - t < 30]
                for s in [s for s, t in self.wanted.items() if now - t >= 30]:
                    del self.wanted[s]
                # least recently refreshed first
                syms.sort(key=lambda s: (self.quotes.get(s) or {}).get("time", 0))
            if not syms:
                time.sleep(1)
                continue
            if now < self.blocked_until:
                time.sleep(1)
                continue
            gap = max(self.MIN_CYCLE, 2 * len(syms)) / len(syms)
            sym = syms[0]
            try:
                self._update(sym, *fetch_quote(sym))
                self.status = ""
            except KeyError:
                with self.lock:
                    self.quotes[sym] = {"error": "unknown symbol", "time": time.time()}
            except urllib.error.HTTPError as err:
                if err.code in (401, 403, 429):
                    self.blocked_until = time.time() + 120
                    self.status = "Yahoo is limiting requests - waiting 2 minutes"
                with self.lock:
                    q = self.quotes.setdefault(sym, {})
                    q["time"] = time.time()
            except Exception as err:
                self.status = f"Stock prices unavailable ({err})"
                with self.lock:
                    q = self.quotes.setdefault(sym, {})
                    q["time"] = time.time()
            time.sleep(gap)


STOCKS = _StockService()

# ---------- quick lists: top gainers / losers / biggest movers / most active ----------
MOVER_LISTS = {   # key: (name in settings, label on the matrix, label colour)
    "gainers": ("Top gainers", "GAINERS", (60, 220, 110)),
    "losers": ("Top losers", "LOSERS", (255, 90, 80)),
    "movers": ("Biggest movers", "MOVERS", (255, 200, 60)),
    "active": ("Most active", "ACTIVE", (120, 170, 255)),
}
_yahoo = {"opener": None, "crumb": None}


def _yahoo_get(path):
    """GET a Yahoo Finance JSON path; if Yahoo wants a session (cookie + crumb), get one and retry."""
    import http.cookiejar
    if _yahoo["opener"] is None:
        _yahoo["opener"] = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    op = _yahoo["opener"]

    def get(url):
        req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
        with op.open(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    host = INFO_HOSTS["yahoo"][0]
    sep = "&" if "?" in path else "?"
    try:
        return get(host + path + (f"{sep}crumb={urllib.parse.quote(_yahoo['crumb'])}" if _yahoo["crumb"] else ""))
    except urllib.error.HTTPError as err:
        if err.code not in (401, 403):
            raise
    try:                                               # sets Yahoo's session cookie (the page itself 404s)
        op.open(urllib.request.Request(INFO_HOSTS["yahoo_cookie"], headers={"User-Agent": _UA}), timeout=15)
    except urllib.error.HTTPError:
        pass
    req = urllib.request.Request(host + "/v1/test/getcrumb", headers={"User-Agent": _UA})
    with op.open(req, timeout=15) as resp:
        _yahoo["crumb"] = resp.read().decode().strip()
    return get(f"{host}{path}{sep}crumb={urllib.parse.quote(_yahoo['crumb'])}")


def _num(v):
    if isinstance(v, dict):
        v = v.get("raw")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_screener(scr_id, count=25):
    """Yahoo's ready-made list (day_gainers, day_losers, most_actives): [(symbol, price, % change)]."""
    d = _yahoo_get(f"/v1/finance/screener/predefined/saved?scrIds={scr_id}&count={count}&formatted=false")
    res = ((d.get("finance") or {}).get("result") or [{}])[0] or {}
    out = []
    for q in res.get("quotes") or []:
        sym, price, pct = q.get("symbol"), _num(q.get("regularMarketPrice")), _num(q.get("regularMarketChangePercent"))
        if sym and price is not None and pct is not None:
            out.append((str(sym).upper(), price, pct))
    return out


class _MoversService:
    """Refreshes the quick lists every 2 minutes and feeds their prices into the ticker."""
    REFRESH, RETRY = 120, 180

    def __init__(self):
        self.lists, self.errors, self.next_due, self.busy = {}, {}, {}, set()
        self.quotes, self.lock = {}, threading.Lock()

    def get(self, kinds, count):
        """{kind: [symbols]} for the lists asked for (whatever has loaded so far)."""
        now = time.time()
        needed = {"gainers": ("day_gainers",), "losers": ("day_losers",), "movers": ("day_gainers", "day_losers"),
                  "active": ("most_actives",)}
        out = {}
        with self.lock:
            for k in kinds:
                for scr in needed[k]:
                    if now >= self.next_due.get(scr, 0) and scr not in self.busy:
                        self.busy.add(scr)
                        threading.Thread(target=self._fetch, args=(scr,), daemon=True).start()
                if k == "movers":
                    both = self.lists.get("day_gainers", []) + self.lists.get("day_losers", [])
                    out[k] = [sym for sym, _, pct in sorted(both, key=lambda x: -abs(x[2]))[:count]]
                else:
                    out[k] = [sym for sym, _, _ in self.lists.get(needed[k][0], [])[:count]]
        return out

    def _fetch(self, scr):
        try:
            rows = fetch_screener(scr)
            now = time.time()
            with self.lock:
                self.lists[scr] = rows
                self.errors.pop(scr, None)
                self.next_due[scr] = now + self.REFRESH
                for sym, price, pct in rows:          # same shape as the stock ticker's quotes
                    q = self.quotes.get(sym) or {}
                    old = q.get("price")
                    q.update(price=price, prev=price / (1 + pct / 100) if pct > -100 else None, time=now)
                    if old is not None and abs(old - price) > 1e-9:
                        q["flash_until"], q["dir"] = now + _StockService.FLASH, (1 if price > old else -1)
                    self.quotes[sym] = q
        except Exception as err:
            with self.lock:
                self.errors[scr] = str(err)
                self.next_due[scr] = time.time() + self.RETRY
        finally:
            with self.lock:
                self.busy.discard(scr)


MOVERS = _MoversService()


# ---------- calendars (iCal links) ----------
def parse_cal_urls(text):
    urls = []
    for u in re.split(r"[\s,]+", str(text or "")):
        u = u.strip()
        if u.lower().startswith("webcal://"):
            u = "https://" + u[9:]
        if re.match(r"https?://", u, re.I) and u not in urls:
            urls.append(u)
    return urls[:8]


def _cal_libs():
    try:
        import icalendar
        import recurring_ical_events
        return icalendar, recurring_ical_events
    except ImportError:
        raise RuntimeError("Calendar support needs two add-ons: run  pip install icalendar recurring-ical-events  "
                           "then restart the app")


def clean_text(text):
    """Event titles in letters the LED fonts have (accents dropped, emoji removed)."""
    import unicodedata
    t = str(text).translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-",
                             0x2026: "...", 0x2764: "", 0xA0: " "})
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip()


def fetch_calendar(url):
    """(calendar name, events today and tomorrow) for an iCal link. Times are local."""
    import datetime
    ical, rie = _cal_libs()
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "text/calendar, */*"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read()
    if not data.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"BEGIN:VCALENDAR"):
        raise ValueError("that link isn't a calendar (iCal/ICS) file")
    cal = ical.Calendar.from_ical(data)
    name = clean_text(cal.get("X-WR-CALNAME") or "") or "Calendar"
    now = datetime.datetime.now().astimezone()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = []
    for ev in rie.of(cal).between(day0, day0 + datetime.timedelta(days=2)):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        start = ev["DTSTART"].dt
        end = ev["DTEND"].dt if ev.get("DTEND") else None
        all_day = not isinstance(start, datetime.datetime)
        if all_day:
            s_local = datetime.datetime.combine(start, datetime.time()).astimezone()
            e_day = end if isinstance(end, datetime.date) and not isinstance(end, datetime.datetime) \
                else start + datetime.timedelta(days=1)
            e_local = datetime.datetime.combine(e_day, datetime.time()).astimezone()
        else:
            s_local = start.astimezone()                 # floating times count as local
            if isinstance(end, datetime.datetime):
                e_local = end.astimezone()
            elif ev.get("DURATION"):
                e_local = s_local + ev["DURATION"].dt
            else:
                e_local = s_local
        events.append({"start": s_local, "end": e_local, "all_day": all_day,
                       "title": clean_text(ev.get("SUMMARY") or "") or "Busy"})
    events.sort(key=lambda e: (e["start"], not e["all_day"]))
    return name, events


class _CalendarService:
    """Re-reads each calendar link every 10 minutes in the background."""
    REFRESH, RETRY = 600, 120

    def __init__(self):
        self.data, self.errors, self.busy, self.next_try = {}, {}, set(), {}
        self.lock = threading.Lock()

    def get(self, urls):
        """(events from all links, merged and sorted; list of error texts)."""
        now = time.time()
        events, errors = [], []
        with self.lock:
            for u in urls:
                d = self.data.get(u)
                if (d is None or now - d[0] > self.REFRESH) and u not in self.busy \
                        and now >= self.next_try.get(u, 0):
                    self.busy.add(u)
                    threading.Thread(target=self._fetch, args=(u,), daemon=True).start()
                if d:
                    events.extend(d[2])
                if u in self.errors:
                    errors.append(self.errors[u])
        events.sort(key=lambda e: (e["start"], not e["all_day"]))
        return events, errors

    def _fetch(self, url):
        try:
            name, events = fetch_calendar(url)
            with self.lock:
                self.data[url] = (time.time(), name, events)
                self.errors.pop(url, None)
        except Exception as err:
            with self.lock:
                self.errors[url] = str(err)
                self.next_try[url] = time.time() + self.RETRY
        finally:
            with self.lock:
                self.busy.discard(url)


CALENDARS = _CalendarService()


# ---------- sports scores (ESPN's public scoreboard feed, no key) ----------
SPORTS = {   # key: (name in settings, ESPN path, short label on the matrix)
    "nfl": ("NFL", "football/nfl", "NFL"),
    "cfb": ("College football", "football/college-football", "NCAAF"),
    "nba": ("NBA", "basketball/nba", "NBA"),
    "wnba": ("WNBA", "basketball/wnba", "WNBA"),
    "ncaam": ("Men's college basketball", "basketball/mens-college-basketball", "NCAAM"),
    "ncaaw": ("Women's college basketball", "basketball/womens-college-basketball", "NCAAW"),
    "mlb": ("MLB", "baseball/mlb", "MLB"),
    "nhl": ("NHL", "hockey/nhl", "NHL"),
    "mls": ("MLS", "soccer/usa.1", "MLS"),
    "nwsl": ("NWSL", "soccer/usa.nwsl", "NWSL"),
    "epl": ("Premier League", "soccer/eng.1", "EPL"),
    "laliga": ("La Liga", "soccer/esp.1", "LIGA"),
    "bundesliga": ("Bundesliga", "soccer/ger.1", "BUN"),
    "seriea": ("Serie A", "soccer/ita.1", "SERA"),
    "ligue1": ("Ligue 1", "soccer/fra.1", "L1"),
    "ucl": ("Champions League", "soccer/uefa.champions", "UCL"),
}
ESPN_API = "https://site.api.espn.com"


def fetch_scores(league):
    """Today's games for a league: list of dicts, times local."""
    import datetime
    d = _get_json(f"{ESPN_API}/apis/site/v2/sports/{SPORTS[league][1]}/scoreboard", timeout=15)
    games = []
    for ev in d.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        st = (comp.get("status") or ev.get("status") or {}).get("type") or {}
        teams = {}
        for c in comp.get("competitors") or []:
            t = c.get("team") or {}
            teams[c.get("homeAway", "home")] = {
                "abbr": clean_text(t.get("abbreviation") or t.get("shortDisplayName") or "?"),
                "name": clean_text(t.get("displayName") or ""), "short": clean_text(t.get("shortDisplayName") or ""),
                "score": str(c.get("score") or "0"), "winner": bool(c.get("winner"))}
        if "home" not in teams or "away" not in teams:
            continue
        try:
            start = datetime.datetime.fromisoformat(str(ev.get("date", "")).replace("Z", "+00:00")).astimezone()
        except ValueError:
            start = None
        games.append({"id": str(ev.get("id")), "league": league, "state": st.get("state", "pre"),
                      "detail": clean_text(st.get("shortDetail") or st.get("detail") or ""),
                      "start": start, "home": teams["home"], "away": teams["away"]})
    return games


class _ScoreService:
    """Keeps each league's scoreboard fresh: every 30 s while a game is on (or about
    to start), otherwise every 5 minutes. Notes score changes so they can flash."""
    LIVE, IDLE, RETRY, FLASH = 30, 300, 120, 5.0

    def __init__(self):
        self.data, self.errors, self.busy, self.next_due, self.flash = {}, {}, set(), {}, {}
        self.lock = threading.Lock()

    def get(self, leagues):
        now = time.time()
        games, errors = [], []
        with self.lock:
            for lg in leagues:
                if now >= self.next_due.get(lg, 0) and lg not in self.busy:
                    self.busy.add(lg)
                    threading.Thread(target=self._fetch, args=(lg,), daemon=True).start()
                games.extend(self.data.get(lg, []))
                if lg in self.errors:
                    errors.append(f"{SPORTS[lg][0]}: {self.errors[lg]}")
        return games, errors

    def flashing(self, game_id, side):
        return self.flash.get((game_id, side), 0) > time.time()

    def _fetch(self, lg):
        try:
            games = fetch_scores(lg)
            now = time.time()
            with self.lock:
                old = {g["id"]: g for g in self.data.get(lg, [])}
                for g in games:
                    for side in ("away", "home"):              # flash only the team that scored
                        if g["id"] in old and old[g["id"]][side]["score"] != g[side]["score"]:
                            self.flash[(g["id"], side)] = now + self.FLASH
                self.data[lg] = games
                self.errors.pop(lg, None)
                soon = any(g["state"] == "in" or (g["state"] == "pre" and g["start"]
                                                  and g["start"].timestamp() - now < 900) for g in games)
                self.next_due[lg] = now + (self.LIVE if soon else self.IDLE)
        except Exception as err:
            with self.lock:
                self.errors[lg] = str(err)
                self.next_due[lg] = time.time() + self.RETRY
        finally:
            with self.lock:
                self.busy.discard(lg)


SCORES = _ScoreService()


def _team_match(game, wanted):
    if not wanted:
        return True
    for t in (game["home"], game["away"]):
        for w in wanted:
            if w == t["abbr"].lower() or (len(w) > 2 and (w in t["name"].lower() or w in t["short"].lower())):
                return True
    return False


def score_pieces(info, hour24=False):
    """Scores as coloured text pieces: live games first, then upcoming, then finals."""
    import datetime
    leagues = [k for k in info["sports"].split(",") if k]
    if not leagues:
        return [("text", "Pick some sports", DIM)]
    games, errors = SCORES.get(leagues)
    wanted = [w.strip().lower() for w in info["sports_teams"].split(",") if w.strip()]
    games = [g for g in games if _team_match(g, wanted)]
    order = {"in": 0, "pre": 1, "post": 2}
    far = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)
    games.sort(key=lambda g: (order.get(g["state"], 1), leagues.index(g["league"]),
                              g["start"] or far))
    WHITE, LOSE, LIVE, LABEL = (240, 240, 245), (130, 130, 140), (90, 230, 120), (120, 170, 255)
    pieces, last_league = [], None
    for g in games:
        if g["state"] == "pre" and not info["sports_upcoming"]:
            continue
        if g["state"] == "post" and not info["sports_finals"]:
            continue
        if pieces:
            pieces.append(("text", "   ", None))
        if g["league"] != last_league and len(leagues) > 1:
            pieces.append(("text", SPORTS[g["league"]][2] + " ", LABEL))
        last_league = g["league"]
        a, h = g["away"], g["home"]
        if g["state"] == "pre":
            when = g["detail"]
            if g["start"]:
                st = g["start"]
                when = st.strftime("%H:%M") if hour24 else f"{st.hour % 12 or 12}:{st.minute:02d}{'a' if st.hour < 12 else 'p'}"
                if st.date() != datetime.date.today():
                    when = st.strftime("%a ") + when
            pieces += [("text", f"{a['abbr']} @ {h['abbr']}", (200, 200, 210)), ("text", " " + when, DIM)]
            continue
        if g["state"] == "in":
            ca = (255, 230, 80) if SCORES.flashing(g["id"], "away") else WHITE
            cb = (255, 230, 80) if SCORES.flashing(g["id"], "home") else WHITE
            det = LIVE
        else:
            ca = WHITE if a["winner"] or not h["winner"] else LOSE
            cb = WHITE if h["winner"] or not a["winner"] else LOSE
            det = DIM
        pieces += [("text", f"{a['abbr']} {a['score']}", ca), ("text", f" {h['abbr']} {h['score']}", cb),
                   ("text", " " + (g["detail"] or ""), det)]
    if not pieces:
        if errors and not games:
            return [("text", "Scores?", DIM)]
        return [("text", "No games today" if not wanted else "No games today for your teams", DIM)]
    return pieces


def fmt_price(p):
    if p is None:
        return "…"
    if p >= 10000:
        return f"{p:,.0f}"
    if p >= 1:
        return f"{p:,.2f}"
    return f"{p:.4f}"


# ---------- drawing ----------
class _Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.img = np.zeros((h, w, 3), np.uint8)

    def blit_mask(self, mask, x, y, color, clip=None):
        """Draw a bool mask at (x, y) in a colour, clipped to the canvas (or clip=(x0, x1))."""
        x0c, x1c = clip if clip else (0, self.w)
        mh, mw = mask.shape
        sx0, sy0 = max(0, x0c - x), max(0, -y)
        sx1, sy1 = min(mw, x1c - x), min(mh, self.h - y)
        if sx1 <= sx0 or sy1 <= sy0:
            return
        region = self.img[y + sy0:y + sy1, x + sx0:x + sx1]
        region[mask[sy0:sy1, sx0:sx1]] = color

    def blit_rgb(self, rgb, alpha, x, y, clip=None):
        x0c, x1c = clip if clip else (0, self.w)
        mh, mw = alpha.shape
        sx0, sy0 = max(0, x0c - x), max(0, -y)
        sx1, sy1 = min(mw, x1c - x), min(mh, self.h - y)
        if sx1 <= sx0 or sy1 <= sy0:
            return
        a = alpha[sy0:sy1, sx0:sx1]
        self.img[y + sy0:y + sy1, x + sx0:x + sx1][a] = rgb[sy0:sy1, sx0:sx1][a]


class _Run:
    """A line of coloured text pieces (and icons), measured once."""

    def __init__(self, font, scale, pieces):
        self.font, self.scale = font, scale
        self.items, x = [], 0
        gap = scale                                      # 1 px (scaled) between pieces
        for kind, val, color in pieces:
            if kind == "icon":
                rgb, alpha = weather_icon(val, scale)
                self.items.append(("icon", x, (rgb, alpha), None))
                x += alpha.shape[1] + gap * 2
            elif val:
                m = font.mask(val, scale)
                self.items.append(("text", x, m, color))
                x += m.shape[1] + gap
        self.width = max(0, x - gap)
        self.height = font.cap * scale
        if any(k == "text" and m.shape[0] > self.height and m[self.height:].any() for k, _, m, _ in self.items):
            self.height = font.line * scale              # descenders in use

    def draw(self, cv, x, y, clip=None):
        for kind, dx, m, color in self.items:
            if kind == "icon":
                rgb, alpha = m
                cv.blit_rgb(rgb, alpha, x + dx, y + (self.font.cap * self.scale - alpha.shape[0]) // 2, clip)
            elif color is not None:                      # None = spacing only
                cv.blit_mask(m, x + dx, y, color, clip)


_LADDER = [(FONT5, 5), (FONT5, 4), (FONT5, 3), (FONT5, 2), (FONT3, 2), (FONT5, 1), (FONT3, 1)]
DIM = (110, 110, 120)
UP, DOWN, FLASH = (40, 220, 90), (255, 70, 60), (255, 230, 80)


class InfoRenderer:
    """Draws clock / date / weather / tickers for a W x H matrix, laid out to fit."""

    def __init__(self, info, size):
        self.info = normalize_info(info)
        self.w, self.h = size
        self.symbols = parse_symbols(self.info["stocks"])
        self.cal_urls = parse_cal_urls(self.info["calendars"])
        self._cal = ([], [])
        self._layout_key, self._layout = None, None
        self._snap_t, self._snap = 0, None

    # ----- data snapshot (refreshed a few times a second) -----
    def snapshot(self, want_weather=True, want_stocks=True):
        now = time.time()
        if self._snap is None or now - self._snap_t > 0.25:
            i = self.info
            wx = err = None
            if want_weather and i["zip"]:
                wx, err = WEATHER.get(i["zip"], i["country"], i["units"])
            quotes = STOCKS.get(self.symbols) if want_stocks and self.symbols else {}
            self._cal = CALENDARS.get(self.cal_urls) if self.cal_urls else ([], [])
            self._snap, self._snap_t = (wx, err, quotes), now
        return self._snap

    def agenda_pieces(self, now, mode=None):
        """Today's remaining events (or just the next one) as coloured text pieces."""
        import datetime
        mode = mode or self.info["agenda_mode"]
        if not self.cal_urls:
            return [("text", "Add a calendar link", DIM)]
        self.snapshot()
        events, errors = self._cal
        col, txt = hex_rgb(self.info["agenda_color"]), (225, 225, 235)
        now = now.astimezone()
        tonight = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        left = [e for e in events if e["end"] > now]
        today = [e for e in left if e["start"] < tonight]
        if mode == "next":
            timed = [e for e in today if not e["all_day"]]
            today = timed[:1] or today[:1]

        def when(e):
            if e["all_day"]:
                return "Today"
            if e["start"] <= now:
                return "Now"
            if self.info["hour24"]:
                return e["start"].strftime("%H:%M")
            h = e["start"].hour
            return f"{h % 12 or 12}:{e['start'].minute:02d}{'a' if h < 12 else 'p'}"
        pieces = []
        for e in today:
            if pieces:
                pieces.append(("text", "  ", None))
            pieces += [("text", when(e), col), ("text", " " + e["title"], txt)]
        if not pieces:
            tomorrow = [e for e in left if e["start"] >= tonight]
            if tomorrow:
                e = next((x for x in tomorrow if not x["all_day"]), tomorrow[0])
                label = "Tomorrow" if e["all_day"] else "Tomorrow " + when(e)
                pieces = [("text", label, DIM), ("text", " " + e["title"], (170, 170, 180))]
            elif errors and not events:
                pieces = [("text", "Calendar?", DIM)]
            else:
                pieces = [("text", "No more events today", DIM)]
        return pieces

    # ----- text for each row -----
    def clock_text(self, now):
        i = self.info
        if i["hour24"]:
            t = now.strftime("%H:%M")
        else:
            t = f"{now.hour % 12 or 12}:{now.minute:02d}"
        if i["seconds"]:
            t += f":{now.second:02d}"
        return t, ("" if i["hour24"] else ("AM" if now.hour < 12 else "PM"))

    @staticmethod
    def date_variants(now):
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        months = ["January", "February", "March", "April", "May", "June", "July", "August",
                  "September", "October", "November", "December"]
        d, m = days[now.weekday()], months[now.month - 1]
        return [f"{d}, {m} {now.day}", f"{d[:3]} {m[:3]} {now.day}", f"{m[:3]} {now.day}", f"{now.month}/{now.day}"]

    def weather_variants(self, wx, err):
        if not self.info["zip"]:
            return [[("text", "Set a ZIP code", DIM)], [("text", "No ZIP", DIM)]]
        if wx is None:
            return ([[("text", "Weather?", DIM)]] if err else [[("text", "Weather…", DIM)]])
        c = hex_rgb(self.info["weather_color"])
        temp = "--" if wx["temp"] is None else f"{round(wx['temp'])}°"
        hilo = (f"H{round(wx['hi'])} L{round(wx['lo'])}" if wx.get("hi") is not None and wx.get("lo") is not None
                else "")
        ic = ("icon", wx["icon"], None)
        T = lambda s, col=c: ("text", s, col)
        return [[ic, T(temp + wx["units"]), T(" " + wx["desc"], (220, 220, 230)), T(" " + hilo, DIM)],
                [ic, T(temp), T(" " + wx["desc"], (220, 220, 230))],
                [ic, T(temp), T(" " + hilo, DIM)],
                [ic, T(temp)],
                [T(temp)]]

    def stock_pieces(self, quotes, now):
        pieces = []
        groups = [(None, self.symbols, quotes)]
        kinds = [k for k in self.info.get("movers", "").split(",") if k]
        if kinds:
            lists = MOVERS.get(kinds, self.info.get("movers_count", 5))
            for k in kinds:
                groups.append((k, lists.get(k) or [], MOVERS.quotes))
        for kind, symbols, qsrc in groups:
            if kind:
                if pieces:
                    pieces.append(("text", "   ", None))
                name, label, color = MOVER_LISTS[kind]
                pieces.append(("text", label + ":", color))
                if not symbols:
                    pieces.append(("text", " …", DIM))
            for s in symbols:
                q = qsrc.get(s) or {}
                pieces += self._one_stock(s, q, now, bool(pieces) and not (kind and s == symbols[0]))
        return pieces or [("text", "Add stock symbols", DIM)]

    def _one_stock(self, s, q, now, gap):
        pieces = []
        if True:
            label = s.lstrip("^").replace("-USD", "").replace("=X", "")
            pieces.append(("text", "  " if gap else " ", None))
            pieces.append(("text", label, (235, 235, 245)))
            if q.get("error"):
                pieces.append(("text", " ?", DIM))
                return pieces
            price = q.get("price")
            flashing = price is not None and q.get("flash_until", 0) > now
            pieces.append(("text", " " + fmt_price(price),
                           (UP if q.get("dir", 0) > 0 else DOWN) if flashing else (200, 200, 210)))
            prev = q.get("prev")
            if price is not None and prev:
                pct = (price - prev) / prev * 100
                arrow = "▲" if pct >= 0 else "▼"
                pieces.append(("text", f" {arrow}{abs(pct):.2f}%", UP if pct >= 0 else DOWN))
        return pieces

    # ----- layout -----
    def _rows_now(self, now):
        i = self.info
        wx, err, quotes = self.snapshot(i["show_weather"], i["show_stocks"])
        rows = []
        if i["show_clock"]:
            t, ampm = self.clock_text(now)
            col = hex_rgb(i["clock_color"])
            rows.append(("clock", ([[("text", t, col), ("text", " " + ampm, col)]] if ampm else []) +
                         [[("text", t, col)]], False))
        if i["show_date"]:
            col = hex_rgb(i["date_color"])
            rows.append(("date", [[("text", v, col)] for v in self.date_variants(now)], False))
        if i["show_weather"]:
            rows.append(("weather", self.weather_variants(wx, err), False))
        if i["show_agenda"] and self.cal_urls:
            rows.append(("agenda", [self.agenda_pieces(now)], True))
        if i["show_sports"] and i["sports"]:
            rows.append(("sports", [score_pieces(i, i["hour24"])], True))
        if i["show_stocks"] and (self.symbols or i["movers"]):
            rows.append(("stocks", [self.stock_pieces(quotes, time.time())], True))
        return rows

    def _fit(self, rows):
        """Pick a font size per row so everything fits; returns [(name, run, scroll)]."""
        W, H = self.w, self.h
        if not rows:
            return []
        caps = {"clock": 0, "date": 3, "weather": 3, "agenda": 3, "sports": 3, "stocks": 3}  # 3 = 5x7 doubled
        if H < 40:
            caps.update(date=5, weather=5, agenda=5, sports=5, stocks=5)                     # 5 = 5x7 font

        def best(variants, lvl, scroll):
            font, scale = _LADDER[lvl]
            if scroll:
                return _Run(font, scale, variants[0]), True
            for v in variants:
                run = _Run(font, scale, v)
                if run.width <= W:
                    return run, False
            return None, False

        levels = {}
        for name, variants, scroll in rows:
            lvl = caps[name]
            while lvl < len(_LADDER) - 1 and best(variants, lvl, scroll)[0] is None:
                lvl += 1
            levels[name] = lvl
        if "clock" in levels:                          # other rows stay smaller than the clock
            for n in levels:
                if n != "clock":
                    levels[n] = max(levels[n], min(levels["clock"] + 1, len(_LADDER) - 1))
        active = list(rows)
        while True:
            built = []
            for name, variants, scroll in active:
                run, scr = best(variants, levels[name], scroll)
                if run is None:                        # even the smallest doesn't fit: scroll it
                    run, scr = _Run(*_LADDER[levels[name]], variants[-1]), True
                built.append((name, run, scr))
            gap = 1 if H < 40 else 2 if H < 80 else 4
            total = sum(r.height for _, r, _ in built) + gap * (len(built) - 1)
            if total <= H:
                return built, gap
            # shrink the tallest row that can still shrink, else drop a row
            shrinkable = [(r.height, n != "clock", n) for n, r, _ in built if levels[n] < len(_LADDER) - 1]
            if shrinkable:
                levels[max(shrinkable)[2]] += 1
                continue
            for drop in ("date", "weather", "agenda", "stocks", "sports", "clock"):
                if any(n == drop for n, _, _ in active) and len(active) > 1:
                    active = [r for r in active if r[0] != drop]
                    break
            else:
                return built, gap

    def render(self, t):
        import datetime
        now = datetime.datetime.now()
        rows = self._rows_now(now)
        key = (now.replace(microsecond=0), tuple(len(str(v)) for _, v, _ in rows))
        if key != self._layout_key:
            self._layout_key = key
            self._layout = self._fit(rows)
        built, gap = self._layout if self._layout else ([], 0)
        cv = _Canvas(self.w, self.h)
        if not built:
            return cv.img
        total = sum(r.height for _, r, _ in built) + gap * (len(built) - 1)
        spare = self.h - total
        pad = spare // (len(built) + 1)
        y = pad + (spare - pad * (len(built) + 1)) // 2
        for name, run, scroll in built:
            if name == "stocks":                       # live colours: rebuild every frame (cheap, cached masks)
                run = _Run(run.font, run.scale, self.stock_pieces(self.snapshot()[2], time.time()))
            elif name == "sports":                     # score flashes
                run = _Run(run.font, run.scale, score_pieces(self.info, self.info["hour24"]))
            if scroll:
                scroll = run.width > self.w            # scrolling rows sit still when they fit
            if scroll:
                self._marquee(cv, run, y, t, 0, self.w)
            else:
                run.draw(cv, (self.w - run.width) // 2, y)
            y += run.height + gap + pad
        return cv.img

    def _marquee(self, cv, run, y, t, x0, x1):
        span = x1 - x0
        gap = max(span // 3, 8 * run.scale)
        period = run.width + gap
        off = int(t * self.info["speed"] * run.scale) % period
        x = x0 + span - off
        while x > x0 - period:
            x -= period
        while x < x1:
            run.draw(cv, x, y, clip=(x0, x1))
            x += period


# ---------- LED Triumvirate cube ----------
_cube_idx = None


def cube_face_index():
    """Where each face pixel (row b, column a, upright on that panel) lands on the cube's
    128x128 canvas - the same geometry the cube mapper uses."""
    global _cube_idx
    if _cube_idx is None:
        b, a = np.mgrid[0:64, 0:64]
        _cube_idx = {"top": ((a + b) // 2, 63 + a - b),
                     "left": (32 + a // 2 + b, a),
                     "right": (63 - a // 2 + b, 64 + a)}
    return _cube_idx


def _face_info(info, choice):
    if choice == "all":
        return info
    keep = {"clock": ("show_clock",), "clockdate": ("show_clock", "show_date"), "weather": ("show_weather",),
            "stocks": ("show_stocks",), "agenda": ("show_agenda",), "sports": ("show_sports",)}[choice]
    return dict(info, **{k: k in keep for k in ("show_clock", "show_date", "show_weather", "show_stocks",
                                                 "show_agenda", "show_sports")})


def cube_sides(canvas):
    """The two side faces as one 128x64 picture (left face, then right face)."""
    idx = cube_face_index()
    return np.concatenate([canvas[idx["left"]], canvas[idx["right"]]], axis=1)


def cube_put(canvas, face, img):
    canvas[cube_face_index()[face]] = img


class CubeInfoRenderer:
    """Clock / weather / stocks laid out per cube face instead of on the flat canvas."""

    def __init__(self, info, size=(128, 128)):
        self.info = i = normalize_info(info)
        self.w, self.h = size
        self.parts = []
        if i["cube_left"] == "wide":
            self.parts.append(("sides", InfoRenderer(i, (128, 64))))
        else:
            for face in ("left", "right"):
                if i["cube_" + face] != "none":
                    self.parts.append((face, InfoRenderer(_face_info(i, i["cube_" + face]), (64, 64))))
        if i["cube_top"] not in ("none", "wide"):
            self.parts.append(("top", InfoRenderer(_face_info(i, i["cube_top"]), (64, 64))))

    def render(self, t):
        canvas = np.zeros((self.h, self.w, 3), np.uint8)
        for where, r in self.parts:
            img = r.render(t)
            if where == "sides":
                cube_put(canvas, "left", img[:, :64])
                cube_put(canvas, "right", img[:, 64:])
            elif where == "top":
                cube_put(canvas, "top", np.rot90(img, -self.info["cube_top_rot"]))
            else:
                cube_put(canvas, where, img)
        return canvas


class CubeOverlayStrip:
    """The strip as a band around both side faces of the cube."""

    def __init__(self, info, size=(128, 128)):
        self.strip = OverlayStrip(info, (128, 64))

    def apply(self, frame, t):
        sides = self.strip.apply(cube_sides(frame), t)
        out = frame.copy()
        cube_put(out, "left", sides[:, :64])
        cube_put(out, "right", sides[:, 64:])
        return out


class InfoSource:
    """Content type "Info screen": clock / date / weather / tickers, 25 frames a second."""
    FPS = 25
    realtime_source = True

    def __init__(self, info, size, cube=False):
        self.renderer = CubeInfoRenderer(info, size) if cube else InfoRenderer(info, size)

    def __iter__(self):
        t0 = time.monotonic()
        delay = 1.0 / self.FPS
        while True:
            yield self.renderer.render(time.monotonic() - t0).tobytes(), delay


class OverlayStrip:
    """A one-line strip (clock, weather, scrolling tickers) drawn over other content."""

    def __init__(self, info, size):
        self.info = normalize_info(info)
        self.r = InfoRenderer(self.info, size)
        self.w, self.h = size
        self.font = FONT3 if self.h < 40 or self.w < 48 else FONT5
        self.pad = 1

    def strip_height(self):
        return self.font.cap + 2 * self.pad

    def apply(self, frame, t):
        """frame: H x W x 3 uint8 (modified copy returned)."""
        import datetime
        i = self.info
        sh = self.strip_height()
        y0 = 0 if i["overlay"] == "top" else self.h - sh
        out = frame.copy()
        out[y0:y0 + sh] = (out[y0:y0 + sh].astype(np.uint16) * 45 // 255).astype(np.uint8)   # darken behind text
        cv = _Canvas(self.w, self.h)
        cv.img = out
        now = datetime.datetime.now()
        wx, err, quotes = self.r.snapshot(i["show_weather"], i["show_stocks"])
        left = []
        if i["show_clock"]:
            t_txt, ampm = self.r.clock_text(now)
            left.append(("text", t_txt if i["hour24"] or self.w < 96 else t_txt + ampm.lower()[:1],
                         hex_rgb(i["clock_color"])))
        if i["show_weather"] and wx is not None and wx.get("temp") is not None:
            if self.font is FONT5:
                left.append(("text", " ", None))
                left.append(("icon", wx["icon"], None))
            left.append(("text", ("" if self.font is FONT5 or not left else " ") + f"{round(wx['temp'])}°",
                         hex_rgb(i["weather_color"])))
        x = 1
        if left:
            run = _Run(self.font, 1, left)
            run.draw(cv, x, y0 + self.pad)
            x += run.width + 3
        moving = []
        if i["show_agenda"] and self.r.cal_urls:
            moving += self.r.agenda_pieces(now, "next")
        if i["show_sports"] and i["sports"]:
            moving += ([("text", "   ", None)] if moving else []) + score_pieces(i, i["hour24"])
        if i["show_stocks"] and (self.r.symbols or i["movers"]):
            moving += ([("text", "   ", None)] if moving else []) + self.r.stock_pieces(quotes, time.time())
        if moving and x < self.w - 8:
            run = _Run(self.font, 1, moving)
            self.r._marquee(cv, run, y0 + self.pad, t, x, self.w)
        return out


class OverlaySource:
    """Wraps any content and draws the strip on every frame. Slow content (a GIF at
    10 fps) is repeated so the ticker still scrolls smoothly (about 25 fps)."""
    STEP = 0.04

    def __init__(self, source, info, size, cube=False):
        self.source = source
        self.realtime_source = bool(getattr(source, "realtime_source", False))
        self.t0 = time.monotonic()          # one clock for the ticker, even when a GIF loops
        self.strip = CubeOverlayStrip(info, size) if cube else OverlayStrip(info, size)
        self.w, self.h = size

    def attach(self, stop_evt, on_status):          # pass through to sources that report progress
        if hasattr(self.source, "attach"):
            self.source.attach(stop_evt, on_status)

    def __iter__(self):
        for data, delay in self.source:
            base = np.frombuffer(data, np.uint8).reshape(self.h, self.w, 3)
            n = max(1, int(round(delay / self.STEP)))
            for _ in range(n):
                yield self.strip.apply(base, time.monotonic() - self.t0).tobytes(), delay / n


def open_receiver_source(r, size):
    """The content for a receiver, with the clock/weather/stocks strip on top if one is set."""
    info = r.get("info") or {}
    cube = r.get("layout") == "triumvirate"
    if r.get("source") == "info":
        return InfoSource(info, size, cube)
    src = _open_base_source(r, size)
    if (info.get("overlay") or "none") != "none":
        src = OverlaySource(src, info, size, cube)
    return src


# --------------------------------------------------------------------------- #
# Folder playlist: rotate through the GIFs / videos / pictures in a folder
# --------------------------------------------------------------------------- #
PLAYLIST_EXTS = {".gif", ".png", ".jpg", ".jpeg", ".webp", ".bmp",
                 ".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
FOLDER_DEFAULT = None          # the server points this at its uploaded-media folder
FOLDER_ROOTS = None            # None = any folder (desktop app). The web server sets a function that
                               # returns the folders it may read, so the phone page can't browse the disk.


def path_allowed(path):
    """True if a file or folder may be read: always in the desktop app; on the server only
    inside the uploaded-media folder or a folder approved in allowed_folders.txt."""
    if FOLDER_ROOTS is None:
        return True
    real = os.path.normcase(os.path.realpath(path))
    for root in FOLDER_ROOTS():
        r = os.path.normcase(os.path.realpath(root)).rstrip("\\/")
        if r and (real == r or real.startswith(r + os.sep)):
            return True
    return False


def folder_files(folder, subfolders=False):
    """The playable files in a folder, sorted by name (case-insensitive)."""
    folder = folder or FOLDER_DEFAULT or ""
    if not folder or not path_allowed(folder) or not os.path.isdir(folder):
        return []
    out = []
    if subfolders:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            out += [os.path.join(root, f) for f in files]
    else:
        out = [os.path.join(folder, f) for f in os.listdir(folder)]
    out = [p for p in out if os.path.isfile(p) and os.path.splitext(p)[1].lower() in PLAYLIST_EXTS
           and not os.path.basename(p).startswith(".")]
    if FOLDER_ROOTS is not None:                       # a link inside must not lead outside
        out = [p for p in out if path_allowed(p)]
    return sorted(out, key=lambda p: os.path.relpath(p, folder).lower())


class FolderSource:
    """Content type "Folder": each file plays for N minutes (a GIF loops for its whole
    turn, a long video is cut off), then the next one - in name order or shuffled.
    The folder is re-read every round, so new files join in."""

    def __init__(self, r, size):
        self.folder = r.get("folder") or FOLDER_DEFAULT or ""
        self.subfolders = bool(r.get("folder_subfolders"))
        self.shuffle = r.get("folder_order") == "shuffle"
        self.seconds = max(6.0, float(r.get("folder_minutes") or 5) * 60)
        self.size, self.fit = size, r.get("fit", "contain")
        self.stop_evt, self.on_status = threading.Event(), (lambda text: None)
        self.queue, self.last = [], None
        self.current = None

    def attach(self, stop_evt, on_status):
        self.stop_evt, self.on_status = stop_evt, on_status

    def _next_file(self):
        if not self.queue:
            files = folder_files(self.folder, self.subfolders)
            if not files:
                return None
            if self.shuffle:
                import random
                random.shuffle(files)
                if len(files) > 1 and files[0] == self.last:     # no repeat across rounds
                    files.append(files.pop(0))
            elif self.last in files:                              # carry on after the last one played
                k = files.index(self.last) + 1
                files = files[k:] + files[:k]
            self.queue = files
        return self.queue.pop(0)

    def __iter__(self):
        tried = 0
        while not self.stop_evt.is_set():
            path = self._next_file()
            if path is None and self.folder and not path_allowed(self.folder):
                self.on_status(f"Folder: {self.folder} isn't an approved folder on the server "
                               f"(add it to allowed_folders.txt)")
                self.stop_evt.wait(10)
                return
            if path is None:
                where = self.folder or "the folder"
                self.on_status(f"Folder: no GIFs or videos in {where}")
                self.stop_evt.wait(10)
                return
            if not path_allowed(path):
                tried += 1
                if tried > 50:
                    self.on_status("Folder: no approved files could be opened")
                    self.stop_evt.wait(10)
                    return
                continue
            self.last = path
            try:
                src = open_source(path, self.size, self.fit)
            except Exception:
                tried += 1
                if tried > 50:                                     # nothing in there opens
                    self.on_status("Folder: none of the files could be opened")
                    self.stop_evt.wait(10)
                    return
                continue
            self.current = os.path.basename(path)
            t0, frames = time.monotonic(), 0
            while time.monotonic() - t0 < self.seconds and not self.stop_evt.is_set():
                got = 0
                for data, delay in src:                            # one pass of the GIF / video
                    got += 1
                    yield data, delay
                    if time.monotonic() - t0 >= self.seconds or self.stop_evt.is_set():
                        break
                frames += got
                if got == 0:
                    break                                          # unreadable file: move on
            if frames:
                tried = 0
                self.on_status("Streaming")
            else:
                tried += 1
                if tried > 50:
                    self.on_status("Folder: none of the files could be opened")
                    self.stop_evt.wait(10)
                    return


def _open_base_source(r, size):
    if r.get("source") == "folder":
        return FolderSource(r, size)
    if r.get("source") == "youtube":
        return YouTubeSource(r.get("youtube_url", ""), size, r["fit"])
    if r.get("source") == "animation":
        return AnimationSource(r["animation"], (r.get("anim_params") or {}).get(r["animation"], {}),
                               size, r.get("anim_fps", 30))
    if not r["file"]:
        raise ValueError("File not found: (none)")
    if not path_allowed(r["file"]):
        raise ValueError(f"File is not in an approved folder: {r['file']}")
    if not os.path.isfile(r["file"]):
        raise ValueError(f"File not found: {r['file']}")
    return open_source(r["file"], size, r["fit"])


def content_label(r):
    strip = "" if (r.get("info") or {}).get("overlay", "none") == "none" else " + ticker strip"
    if r.get("source") == "info":
        return "◷ Clock, weather & stocks"
    return _content_label(r) + strip


def _content_label(r):
    if r.get("source") == "folder":
        f = (r.get("folder") or "").rstrip("/\\")
        name = re.split(r"[/\\]", f)[-1] if f else "uploaded media"
        m = r.get("folder_minutes", 5)
        every = f"{m:g} min" if m >= 1 else f"{round(m * 60)} s"
        return f"▣ Folder {name} ({'shuffled' if r.get('folder_order') == 'shuffle' else 'in order'}, every {every})"
    if r.get("source") == "youtube":
        url = r.get("youtube_url") or "—"
        return "▶ YouTube " + re.sub(r"^https?://(www\.)?", "", url)[:40]
    if r.get("source") == "animation":
        return "✦ " + animation_title(r["animation"])
    return os.path.basename(r["file"]) or "—"


def open_source(path, size, fit):
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return load_image_frames(path, size, fit)
    return VideoSource(path, size, fit)


# --------------------------------------------------------------------------- #
# DDP streaming
# --------------------------------------------------------------------------- #
def ddp_packets(data, seq):
    """Split an RGB frame into DDP datagrams, advancing sequence (1..15) per datagram."""
    total = len(data)
    cur = ((int(seq) - 1) % 15) + 1 if seq else 1
    for offset in range(0, total, DDP_MAX_DATA):
        chunk = data[offset:offset + DDP_MAX_DATA]
        flags = DDP_FLAGS_VER1 | (DDP_FLAG_PUSH if offset + len(chunk) >= total else 0)
        yield struct.pack("!BBBBLH", flags, cur & 0x0F, DDP_TYPE_RGB8,
                          DDP_ID_DISPLAY, offset, len(chunk)) + chunk
        cur = cur % 15 + 1


class _WindowsHiResTimer:
    """Request 1 ms Windows timer resolution while streaming with packet pacing."""

    def __init__(self):
        self._active = False

    def __enter__(self):
        if os.name == "nt":
            try:
                import ctypes
                if ctypes.windll.winmm.timeBeginPeriod(1) == 0:
                    self._active = True
            except Exception:
                pass
        return self

    def __exit__(self, *_):
        if self._active:
            self._active = False
            try:
                import ctypes
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass


def ddp_effective_pace_us(n_pkts, pace_us, frame_budget_s):
    """Effective inter-packet spacing in microseconds, capped at 60% of the frame budget
    so packet pacing smooths Wi-Fi bursts without reducing frame rate."""
    if n_pkts <= 1 or pace_us <= 0:
        return 0.0
    gap_s = pace_us * 1e-6
    if frame_budget_s and frame_budget_s > 0:
        max_spread = frame_budget_s * 0.6
        max_gap = max_spread / (n_pkts - 1)
        if gap_s > max_gap:
            gap_s = max_gap
    return gap_s * 1e6


def format_stats(st):
    """Compact human-readable telemetry string for desktop & diagnostics."""
    if not st:
        return ""
    kbps = st.get("kbps", 0.0)
    rate = f"{kbps / 1024:.2f} MB/s" if kbps >= 1024 else f"{kbps:.0f} KB/s"
    parts = [f"{st.get('fps', 0.0):.1f} fps", rate, f"{st.get('pps', 0)} pkt/s"]
    if st.get("pace_us", 0) > 0:
        parts.append(f"{st['pace_us']} µs pace")
    if st.get("skipped", 0) > 0:
        parts.append(f"{st['skipped']} skipped")
    if st.get("errors", 0) > 0:
        parts.append(f"{st['errors']} net err")
    return " · ".join(parts)


class Streamer(threading.Thread):
    """Background thread that loops a source to WLED until stop() is called."""

    KEEPALIVE_INTERVAL = 1.0          # resend slow frames before WLED's ~2.5 s DDP timeout
    STATS_WINDOW = 1.5                # rolling seconds for live FPS / KB/s / pkt/s readout
    UDP_SNDBUF = 262144               # 256 KB OS send buffer to avoid local burst drops

    def __init__(self, host, source, get_brightness, on_frame, on_status, mapper=None,
                 get_max_fps=None, get_pace_us=None):
        super().__init__(daemon=True)
        self.host, self.source, self.mapper = host, source, mapper
        self.get_brightness, self.on_frame, self.on_status = get_brightness, on_frame, on_status
        self.get_max_fps = get_max_fps or (lambda: 0)
        self.get_pace_us = get_pace_us or (lambda: 0)
        self._stop_evt = threading.Event()
        self._tables = {}
        self._stats_lock = threading.Lock()
        self._samples = deque()       # (monotonic_ts, n_pkts, wire_bytes)
        self._started_at = None
        self._skipped_total = 0
        self._errors_total = 0
        self._last_pace_us = 0
        self.error = None
        if hasattr(source, "attach"):         # sources that report progress / can be cancelled
            source.attach(self._stop_evt, on_status)

    def stop(self):
        self._stop_evt.set()

    def _record_sent(self, n_pkts, wire_bytes, pace_us, completed=True):
        now = time.monotonic()
        cutoff = now - self.STATS_WINDOW
        with self._stats_lock:
            if self._started_at is None:
                self._started_at = now
            self._samples.append((now, 1 if completed else 0, n_pkts, wire_bytes))
            while self._samples and self._samples[0][0] < cutoff:
                self._samples.popleft()
            self._last_pace_us = int(round(pace_us))

    def _record_skip(self):
        with self._stats_lock:
            self._skipped_total += 1

    def _record_error(self):
        with self._stats_lock:
            self._errors_total += 1

    def stats(self):
        """Snapshot of live throughput, pacing, skipped frames, and network errors."""
        now = time.monotonic()
        cutoff = now - self.STATS_WINDOW
        with self._stats_lock:
            while self._samples and self._samples[0][0] < cutoff:
                self._samples.popleft()
            n_frames = sum(f for _, f, _, _ in self._samples)
            total_pkts = sum(p for _, _, p, _ in self._samples)
            total_bytes = sum(b for _, _, _, b in self._samples)
            started = self._started_at
            skipped = self._skipped_total
            errors = self._errors_total
            pace_us = self._last_pace_us
        if started is None or total_pkts == 0:
            return {"fps": 0.0, "kbps": 0.0, "pps": 0,
                    "skipped": skipped, "errors": errors, "pace_us": pace_us}
        span = min(self.STATS_WINDOW, max(0.25, now - started))
        return {
            "fps": round(n_frames / span, 1),
            "kbps": round(total_bytes / span / 1024.0, 1),
            "pps": int(round(total_pkts / span)),
            "skipped": skipped,
            "errors": errors,
            "pace_us": pace_us,
        }

    def _dim(self, data):
        b = max(1, min(100, int(self.get_brightness())))
        if b >= 100:
            return data
        table = self._tables.get(b)
        if table is None:
            table = self._tables[b] = bytes(v * b // 100 for v in range(256))
        return data.translate(table)

    def _pace_wait(self, wait_s):
        """Blocking wait for inter-packet pacing (releases the GIL, wakes immediately on stop)."""
        if wait_s <= 0:
            return not self._stop_evt.is_set()
        return not self._stop_evt.wait(wait_s)

    def _send_frame(self, sock, addr, wire, seq, frame_budget_s=0.0):
        out = self._dim(wire)
        try:
            req_pace_us = max(0, min(2000, int(self.get_pace_us())))
        except (TypeError, ValueError):
            req_pace_us = 0
        n_pkts = (len(out) + DDP_MAX_DATA - 1) // DDP_MAX_DATA if out else 0
        eff_pace_us = ddp_effective_pace_us(n_pkts, req_pace_us, frame_budget_s)
        gap_s = eff_pace_us * 1e-6
        # On Windows, kernel sleeps round up to integer ~1 ms ticks even with timeBeginPeriod(1).
        # Batch packets and account for 1 ms ceiling rounding so pacing stays within 60% of the
        # frame budget instead of silently throttling high-FPS / large-matrix streams.
        if os.name == "nt" and gap_s > 0 and n_pkts > 1:
            tick_s = 0.001
            max_total_s = (frame_budget_s * 0.6) if (frame_budget_s and frame_budget_s > 0) else None
            if gap_s < tick_s:
                batch = max(1, math.ceil(tick_s / gap_s - 1e-9))
                batch_gap_s = tick_s
            else:
                batch = 1
                batch_gap_s = gap_s
                if max_total_s is not None:
                    rounded = math.ceil(batch_gap_s / tick_s - 1e-9) * tick_s
                    if (n_pkts - 1) * rounded > max_total_s + 1e-9:
                        batch_gap_s = max(tick_s, math.floor(gap_s / tick_s + 1e-9) * tick_s)
            if max_total_s is not None:
                rounded = max(tick_s, math.ceil(batch_gap_s / tick_s - 1e-9) * tick_s)
                while ((n_pkts - 1) // batch) * rounded > max_total_s + 1e-9 and batch < n_pkts:
                    batch += 1
        else:
            batch = 1
            batch_gap_s = gap_s
        n = 0
        wire_bytes = 0
        completed = False
        try:
            for pkt in ddp_packets(out, seq):
                if n > 0 and batch_gap_s > 0 and (n % batch == 0):
                    # Wait a full gap after the previous send so a mid-frame OS stall never
                    # compresses the remaining packets into a back-to-back burst.
                    if not self._pace_wait(batch_gap_s):
                        break
                sock.sendto(pkt, addr)
                n += 1
                wire_bytes += len(pkt)
                if pkt[0] & DDP_FLAG_PUSH:
                    completed = True
        finally:
            if n:
                self._record_sent(n, wire_bytes, eff_pace_us, completed=completed)
        next_seq = ((seq - 1 + n) % 15) + 1 if n else seq
        return out, next_seq

    def _wait_until(self, deadline, sock, addr, wire, seq, had_net_error):
        """Wait until monotonic deadline, sending keepalive frames if the wait exceeds KEEPALIVE_INTERVAL."""
        while not self._stop_evt.is_set():
            wait = deadline - time.monotonic()
            if wait <= 0:
                break
            if wait <= self.KEEPALIVE_INTERVAL or wire is None:
                self._stop_evt.wait(wait)
                break
            if self._stop_evt.wait(self.KEEPALIVE_INTERVAL):
                break
            try:
                if addr is None:
                    addr = (socket.gethostbyname(ddp_host(self.host)), DDP_PORT)
                _, seq = self._send_frame(sock, addr, wire, seq,
                                          frame_budget_s=self.KEEPALIVE_INTERVAL)
                if had_net_error:
                    had_net_error = False
                    self.on_status(f"Streaming to {addr[0]}")
            except OSError as err:
                addr = None
                had_net_error = True
                self._record_error()
                self.on_status(f"Network error, retrying: {err}")
        return addr, seq, had_net_error

    def run(self):
        sock = None
        addr, seq, sent, had_net_error = None, 1, 0, False
        next_send_due = None
        last_wire = None
        realtime = bool(getattr(self.source, "realtime_source", False))
        next_time = None
        with _WindowsHiResTimer():
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, self.UDP_SNDBUF)
                except OSError:
                    pass
                while not self._stop_evt.is_set():
                    yielded = 0
                    for data, delay in self.source:
                        if self._stop_evt.is_set():
                            break
                        yielded += 1
                        if next_time is None:
                            next_time = time.monotonic()
                        try:
                            max_fps = max(0, min(60, int(self.get_max_fps())))
                        except (TypeError, ValueError):
                            max_fps = 0
                        min_interval = (1.0 / max_fps) if max_fps > 0 else 0.0
                        frame_delay = max(delay, min_interval) if realtime else delay
                        frame_end = next_time + frame_delay

                        if not realtime:
                            if min_interval <= 0:
                                next_send_due = None
                            else:
                                if next_send_due is None:
                                    next_send_due = next_time
                                # Skip only if this frame finishes before the next allowed send slot.
                                # Long hold frames (e.g. 5 s GIF frame) span past next_send_due, so
                                # wait until next_send_due and send them instead of dropping them.
                                if frame_end <= next_send_due + 0.0005:
                                    self._record_skip()
                                    next_time = frame_end
                                    addr, seq, had_net_error = self._wait_until(
                                        next_time, sock, addr, last_wire, seq, had_net_error)
                                    lag_limit = max(0.5, 4.0 * max(delay, min_interval))
                                    if time.monotonic() - next_time > lag_limit:
                                        next_time = time.monotonic()
                                    continue
                                if next_send_due > next_time + 0.0005:
                                    addr, seq, had_net_error = self._wait_until(
                                        next_send_due, sock, addr, last_wire, seq, had_net_error)
                                    if self._stop_evt.is_set():
                                        break

                        wire = self.mapper.to_wiring(data) if self.mapper else data
                        budget = max(frame_delay, min_interval)
                        send_start = time.monotonic()
                        try:
                            if addr is None:
                                addr = (socket.gethostbyname(ddp_host(self.host)), DDP_PORT)
                            out, seq = self._send_frame(sock, addr, wire, seq, frame_budget_s=budget)
                            last_wire = wire
                            sent += 1
                            if sent == 1 or had_net_error:
                                had_net_error = False
                                self.on_status(f"Streaming to {addr[0]}")
                        except OSError as err:
                            # Network hiccup (Wi-Fi drop, DNS): wait and retry, don't die.
                            addr = None
                            had_net_error = True
                            self._record_error()
                            self.on_status(f"Network error, retrying: {err}")
                            if self._stop_evt.wait(3):
                                break
                            next_time = None
                            next_send_due = None
                            continue
                        self.on_frame(self._dim(self.mapper.masked(data)) if self.mapper else out)

                        if realtime:
                            # After a late render, enforce min_interval from the actual send start
                            # so capped realtime animations never emit catch-up bursts.
                            next_time = max(frame_end, send_start + min_interval)
                            if next_time < time.monotonic() - frame_delay:
                                next_time = time.monotonic()
                        else:
                            if min_interval > 0:
                                # Fractional accumulator: keeps exact capped FPS (e.g. 30 -> 20 fps)
                                # without charging packet pacing against the media frame interval,
                                # while enforcing min_interval from send_start after any late decode.
                                base_due = next_send_due if next_send_due is not None else next_time
                                next_send_due = max(base_due + min_interval,
                                                    next_time + min_interval,
                                                    send_start + min_interval)
                            next_time = frame_end
                            lag_limit = max(0.5, 4.0 * max(delay, min_interval))
                            if time.monotonic() - next_time > lag_limit:
                                next_time = time.monotonic()

                        addr, seq, had_net_error = self._wait_until(
                            next_time, sock, addr, last_wire, seq, had_net_error)
                    if yielded == 0 and not self._stop_evt.is_set():
                        if self._stop_evt.wait(2.0):
                            break
                        next_time = None
                        next_send_due = None
            except Exception as err:
                self.error = str(err) or type(err).__name__
                self.on_status(f"Error: {self.error}")
            finally:
                if sock is not None:
                    sock.close()


# --------------------------------------------------------------------------- #
# LED Triumvirate: three chained 64x64 HUB75 panels on three faces of a cube
# --------------------------------------------------------------------------- #
# Content is drawn on a 128x128 canvas. The cube's three faces fill a hexagon on
# it (the corners stay black), the same picture the WLED ledmap and the MoonLight
# triumvirate.mlm modifier make, but at full resolution. Each LED takes its pixel
# from the hexagon and the frame is sent in the chain's wiring order: a 192x64
# grid, row by row, x fastest (MoonLight's Grid layout order).
TRI_FACES = ["top", "left", "right"]
TRI_ROTATIONS = ["0", "90", "180", "270"]
TRI_CANVAS = (128, 128)
TRI_CHAIN = (192, 64)
_tri_cache = {}


class TriumvirateMapper:
    def __init__(self, panels):
        import numpy as np
        self.np = np
        yy, xx = np.mgrid[0:TRI_CHAIN[1], 0:TRI_CHAIN[0]]
        p, u, v = xx // 64, xx % 64, yy
        face = np.choose(p, [panels[0][0], panels[1][0], panels[2][0]])
        rot = np.choose(p, [panels[0][1], panels[1][1], panels[2][1]])
        # a, b: column and row on the face, after the panel's rotation
        a = np.select([rot == 1, rot == 2, rot == 3], [63 - v, 63 - u, v], u)
        b = np.select([rot == 1, rot == 2, rot == 3], [u, 63 - v, 63 - u], v)
        cx = np.select([face == 0, face == 1], [63 + a - b, a], 64 + a)
        cy = np.select([face == 0, face == 1], [(a + b) // 2, 32 + a // 2 + b], 63 - a // 2 + b)
        cx = np.clip(cx, 0, TRI_CANVAS[0] - 1)
        cy = np.clip(cy, 0, TRI_CANVAS[1] - 1)
        self.index = (cy * TRI_CANVAS[0] + cx).ravel().astype(np.int64)       # LED -> canvas pixel
        covered = np.zeros(TRI_CANVAS[0] * TRI_CANVAS[1], bool)
        covered[self.index] = True
        self.covered = covered                                                # canvas pixels some LED shows
        self.leds = self.index.size

    def to_wiring(self, canvas):
        """128x128 RGB canvas bytes -> 12,288 LEDs in chain order."""
        px = self.np.frombuffer(canvas, self.np.uint8).reshape(-1, 3)
        return px[self.index].tobytes()

    def masked(self, canvas):
        """The canvas as the cube shows it: black outside the hexagon (for previews)."""
        px = self.np.frombuffer(canvas, self.np.uint8).reshape(-1, 3).copy()
        px[~self.covered] = 0
        return px.tobytes()


def get_mapper(r):
    if r.get("layout") != "triumvirate":
        return None
    key = tuple(tuple(p) for p in r["tri_panels"])
    if key not in _tri_cache:
        _tri_cache[key] = TriumvirateMapper(r["tri_panels"])
    return _tri_cache[key]


def canvas_size(r):
    """What the content is drawn at: the cube's canvas, or the matrix size."""
    return TRI_CANVAS if r.get("layout") == "triumvirate" else parse_size(r["size"])


# --------------------------------------------------------------------------- #
# MoonLight (MoonModules) HTTP API
# --------------------------------------------------------------------------- #
# MoonLight answers WLED's /json/info and /json/state too, so on/off works the
# same. Streaming uses a layer of its own: Network Receive set to "mapped by:
# sender" takes the frame in wiring order, and when that layer is the only one
# enabled MoonLight sends it to the panels untouched.
def http_host(host):
    """Normalized host[:port] for HTTP calls (strips http(s):// and any path/trailing slash)."""
    h = str(host or "").strip()
    for scheme in ("http://", "https://"):
        if h.lower().startswith(scheme):
            h = h[len(scheme):]
    h = h.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
    if any(c in h for c in (" ", "\t", "\r", "\n", "@")):
        raise ValueError("Invalid host address.")
    return h


def _ml_request(host, path, body=None, method="GET", timeout=4):
    h = http_host(host)
    if not h:
        raise ValueError("No host address set.")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://{h}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8") or "{}"
    return json.loads(raw)


def ml_module(host, name):
    return _ml_request(host, "/api/modules/" + urllib.parse.quote(name))


def ml_layers(host):
    """[(layer name, enabled, [child names and types])] if the device is MoonLight, else None."""
    try:
        eff = ml_module(host, "Effects")
    except Exception:
        return None
    if not isinstance(eff, dict) or "children" not in eff:
        return None
    return [(c.get("name"), bool(c.get("enabled")), [(k.get("name"), k.get("type")) for k in c.get("children", [])])
            for c in eff["children"] if c.get("role") == "layer" or c.get("type") == "Layer"]


def ml_set_enabled(host, module, enabled):
    _ml_request(host, "/api/control", {"module": module, "control": "enabled", "value": bool(enabled)}, "POST")


def receive_mapping(r):
    """How MoonLight's Network Receive should read this receiver's frames: the cube
    is sent in wiring order ("sender"); a plain matrix row by row, and MoonLight
    applies its own wiring - serpentine, panel tiling - ("receiver")."""
    return "sender" if r.get("layout") == "triumvirate" else "receiver"


def ml_setup_stream_layer(host, layer, mapped_by="sender"):
    """Create (or fix) the streaming layer: disabled until a stream starts, holding Network Receive."""
    doc = {"Effects": {layer: {"type": "Layer", "enabled": False,
                               layer + " Receive": {"type": "NetworkReceiveEffect", "mapped_by": mapped_by}}}}
    return _ml_request(host, "/api/state", doc, "PATCH")


def ml_layout_size(status):
    """'16384 lights · 128×128×1' -> (128, 128), or None."""
    import re
    m = re.search(r"(\d+)\s*[×x]\s*(\d+)(?:\s*[×x]\s*(\d+))?", status or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def ml_receive_modes(host, layers):
    """{layer name: (Network Receive effect name, "receiver"/"sender")} for layers that have one."""
    out = {}
    for name, _, kids in layers:
        for kid, typ in kids:
            if typ == "NetworkReceiveEffect":
                try:
                    ctl = {c["name"]: c for c in ml_module(host, kid).get("controls", [])}
                    mb = ctl.get("mapped_by", {})
                    val = mb.get("value")
                    opts = mb.get("options") or ["receiver", "sender"]
                    out[name] = (kid, opts[val] if isinstance(val, int) and val < len(opts) else str(val))
                except Exception:
                    out[name] = (kid, "?")
    return out


def probe_device(host):
    """What's at this address: WLED or MoonLight, its name, size and (MoonLight) layers."""
    info = wled_get_info(host)
    leds = info.get("leds") or {}
    matrix = leds.get("matrix") or {}
    res = {"ok": True, "kind": "wled", "name": (info.get("name") or "WLED").replace("💫", "").strip(),
           "version": info.get("ver", "?"), "count": leds.get("count"),
           "width": matrix.get("w"), "height": matrix.get("h")}
    layers = ml_layers(host) if info.get("product") == "MoonModules" else None
    if layers is not None:
        res["kind"] = "moonlight"
        res["layers"] = [{"name": n, "enabled": e, "children": [{"name": k, "type": t} for k, t in kids]}
                         for n, e, kids in layers]
        try:
            res["layout"] = ml_module(host, "Layouts").get("status")
        except Exception:
            res["layout"] = None
        size = ml_layout_size(res["layout"])
        res["width"], res["height"] = size if size else (None, None)
        res["cube"] = (res["count"] == TRI_CHAIN[0] * TRI_CHAIN[1] and size == TRI_CHAIN)
        res["receive"] = {k: {"effect": v[0], "mapped_by": v[1]} for k, v in ml_receive_modes(host, layers).items()}
    return res


_ml_was_on = {}        # normalized host -> list of effect layers that were on when its stream started
_ml_lock = threading.Lock()
_host_locks = {}
_host_owners = {}
_host_locks_guard = threading.Lock()


def host_lock(host):
    """Per-device lock to serialize start/stop/release HTTP commands for the same target."""
    key = http_host(host).lower() if host else ""
    with _host_locks_guard:
        lk = _host_locks.get(key)
        if lk is None:
            lk = _host_locks[key] = threading.Lock()
        return lk


def claim_host(host, token):
    """Record that `token` is the latest lifecycle owner for `host`."""
    key = http_host(host).lower() if host else ""
    with _host_locks_guard:
        _host_owners[key] = token


def host_owned_by(host, token):
    """True if no newer start/stop has superseded `token` on `host`."""
    key = http_host(host).lower() if host else ""
    with _host_locks_guard:
        return _host_owners.get(key) == token


def ml_switch(host, stream_layer, effects_layer, streaming):
    """Show the stream layer alone (streaming=True), or bring back the layers that were
    on before the stream (if the app doesn't know them - it was restarted mid-stream -
    your effects layer). Every other layer is switched off while streaming, so nothing
    is drawn over or blended with the stream.
    Applied with live=1, so it isn't saved: if the PC or the app stops mid-stream,
    a reboot of the device brings back your own effects."""
    key = http_host(host)
    try:
        raw_layers = ml_layers(key)
    except Exception:
        raw_layers = None
    names = [(n, on) for n, on, _ in (raw_layers or []) if n]
    name_map = dict(names)
    layers = {}
    if streaming:
        if raw_layers is not None:
            was_on = [n for n, on in names if on and n != stream_layer]
            stream_already_on = bool(name_map.get(stream_layer, False))
            with _ml_lock:
                if was_on:
                    if key not in _ml_was_on or not _ml_was_on[key]:
                        _ml_was_on[key] = was_on
                elif key not in _ml_was_on and not stream_already_on:
                    # Only treat empty as "device was genuinely dark" when we read the layers
                    # cleanly and weren't already mid-stream (e.g. after a server restart).
                    _ml_was_on[key] = []
        for n, _ in names:
            if n != stream_layer:
                layers[n] = {"enabled": False}
        # the effects layer named in Edit, only if the device has it (or its layers couldn't be read):
        # naming a layer it doesn't have makes MoonLight refuse the whole change
        if effects_layer and effects_layer != stream_layer and (not names or effects_layer in name_map):
            layers[effects_layer] = {"enabled": False}
        layers[stream_layer] = {"enabled": True}
    else:
        with _ml_lock:
            saved = list(_ml_was_on[key]) if key in _ml_was_on else None
        if saved is not None:
            back = [n for n in saved if not names or n in name_map]
        else:
            back = [effects_layer] if (effects_layer and effects_layer != stream_layer
                                       and (not names or effects_layer in name_map)) else []
        layers[stream_layer] = {"enabled": False}
        for n in back:
            if n != stream_layer:
                layers[n] = {"enabled": True}
    try:
        res = _ml_request(key, "/api/state?live=1", {"Effects": layers}, "PATCH")
        if not streaming:
            with _ml_lock:
                _ml_was_on.pop(key, None)          # only once they're really back on (release retries)
        return res
    except urllib.error.HTTPError as err:
        try:
            reason = json.loads(err.read().decode() or "{}").get("error") or str(err)
        except Exception:
            reason = str(err)
        raise RuntimeError(reason) from None


def ml_switch_to_stream(host, stream_layer, effects_layer):
    ml_switch(host, stream_layer, effects_layer, True)


def ml_switch_to_effects(host, stream_layer, effects_layer):
    ml_switch(host, stream_layer, effects_layer, False)


# --------------------------------------------------------------------------- #
# WLED JSON API helpers
# --------------------------------------------------------------------------- #
def wled_get_info(host, timeout=3):
    h = http_host(host)
    if not h:
        raise ValueError("No host address set.")
    with urllib.request.urlopen(f"http://{h}/json/info", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wled_post_state(host, state, timeout=3):
    h = http_host(host)
    if not h:
        raise ValueError("No host address set.")
    body = json.dumps(state).encode()
    req = urllib.request.Request(f"http://{h}/json/state", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()


# --------------------------------------------------------------------------- #
# Schedule logic
# --------------------------------------------------------------------------- #
def parse_hhmm(text):
    h, m = text.strip().split(":")
    h, m = int(h), int(m)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError
    return dt.time(h, m)


def in_schedule(now, on_t, off_t, days):
    """True if `now` falls inside the on/off window. `days` = 7 bools, Mon..Sun,
    for the day the window *starts*. Handles windows that cross midnight."""
    t = now.time()
    today = now.weekday()
    yesterday = (today - 1) % 7
    if on_t == off_t:
        return days[today]                                   # all day
    if on_t < off_t:
        return days[today] and on_t <= t < off_t
    # overnight, e.g. 22:00 -> 02:00
    return (days[today] and t >= on_t) or (days[yesterday] and t < off_t)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def ddp_host(host):
    """The address to send DDP to: the host without a web port (MoonLight on a Raspberry Pi
    serves its page on e.g. 192.168.1.50:8080, but DDP always goes to UDP port 4048)."""
    h = str(host or "").strip()
    for scheme in ("http://", "https://"):
        if h.lower().startswith(scheme):
            h = h[len(scheme):]
    h = h.split("/")[0]
    if h.count(":") == 1:                      # name:port (an IPv6 address has more colons)
        h = h.split(":")[0]
    return h.strip("[]")


def parse_size(text):
    try:
        w, h = (int(v) for v in str(text).lower().replace(" ", "").split("x"))
        if w < 1 or h < 1 or w * h > 65536:
            raise ValueError
        return w, h
    except ValueError:
        raise ValueError("Matrix size must look like 128x128.")


def normalize_receiver(r, index=0):
    out = dict(RECEIVER_DEFAULTS)
    out["days"] = list(RECEIVER_DEFAULTS["days"])
    for k in RECEIVER_DEFAULTS:
        if k in r:
            out[k] = r[k]
    out["id"] = r.get("id") or uuid.uuid4().hex[:12]
    try:
        out["host"] = http_host(out.get("host"))
    except ValueError:
        out["host"] = str(out.get("host") or "").strip()
    if not isinstance(out["days"], list) or len(out["days"]) != 7:
        out["days"] = [True] * 7
    out["days"] = [bool(d) for d in out["days"]]
    try:
        out["brightness"] = max(1, min(100, int(out["brightness"])))
    except (TypeError, ValueError):
        out["brightness"] = 100
    if out["fit"] not in ("contain", "cover", "stretch"):
        out["fit"] = "contain"
    if out["stop_action"] not in ("effects", "off"):
        out["stop_action"] = "effects"
    if out["source"] == "bluesky":                # Bluesky feeds were removed: show the info screen instead
        out["source"] = "info"
    if out["source"] not in ("file", "animation", "youtube", "info", "folder"):
        out["source"] = "file"
    out["folder"] = str(out.get("folder") or "").strip().strip('"')
    try:
        out["folder_minutes"] = round(max(0.1, min(1440.0, float(out["folder_minutes"]))), 2)
    except (TypeError, ValueError):
        out["folder_minutes"] = 5.0
    if out["folder_order"] not in ("order", "shuffle"):
        out["folder_order"] = "order"
    out["folder_subfolders"] = bool(out.get("folder_subfolders"))
    out["info"] = normalize_info(out.get("info"))
    out["youtube_url"] = str(out.get("youtube_url") or "").strip()
    if not isinstance(out["anim_params"], dict):
        out["anim_params"] = {}
    out["anim_params"] = {k: dict(v) for k, v in out["anim_params"].items() if isinstance(v, dict)}
    try:
        out["anim_fps"] = max(5, min(60, int(out["anim_fps"])))
    except (TypeError, ValueError):
        out["anim_fps"] = 30
    try:
        out["max_fps"] = max(0, min(60, int(out["max_fps"])))
    except (TypeError, ValueError):
        out["max_fps"] = 0
    try:
        out["ddp_pace_us"] = max(0, min(2000, int(out["ddp_pace_us"])))
    except (TypeError, ValueError):
        out["ddp_pace_us"] = 200
    if out["device"] not in ("wled", "moonlight"):
        out["device"] = "wled"
    if out["layout"] not in ("matrix", "triumvirate"):
        out["layout"] = "matrix"
    try:
        panels = [[int(f), int(rt)] for f, rt in out["tri_panels"]]
        if len(panels) != 3 or not all(0 <= f <= 2 and 0 <= rt <= 3 for f, rt in panels):
            raise ValueError
        out["tri_panels"] = panels
    except (TypeError, ValueError):
        out["tri_panels"] = [list(p) for p in RECEIVER_DEFAULTS["tri_panels"]]
    out["ml_stream_layer"] = str(out["ml_stream_layer"] or "Stream").strip() or "Stream"
    out["ml_effects_layer"] = str(out["ml_effects_layer"] or "").strip()
    if not out["name"]:
        out["name"] = f"Receiver {index + 1}"
    return out


def load_settings():
    data = {}
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as err:
        # Back up a corrupt settings file before the next save can overwrite it.
        if os.path.isfile(SETTINGS_FILE):
            bak = f"{SETTINGS_FILE}.corrupt.{int(time.time())}"
            try:
                import shutil
                shutil.copy2(SETTINGS_FILE, bak)
                print(f"Warning: couldn't read {SETTINGS_FILE} ({err}); backed up to {bak}", flush=True)
            except OSError:
                pass
    if not isinstance(data, dict):
        data = {}
    s = dict(APP_DEFAULTS)
    s["receivers"] = []
    if isinstance(data.get("receivers"), list):
        s["receivers"] = [normalize_receiver(r, i) for i, r in enumerate(data["receivers"]) if isinstance(r, dict)]
    elif data.get("host") or data.get("file"):
        # Settings from the single-receiver version: becomes the first receiver.
        s["receivers"] = [normalize_receiver(data, 0)]
    if isinstance(data.get("selected"), int):
        s["selected"] = data["selected"]
    if isinstance(data.get("close_to_tray"), bool):
        s["close_to_tray"] = data["close_to_tray"]       # desktop app: X hides to the tray, or quits
    return s


def write_settings(s, raise_error=False):
    tmp = f"{SETTINGS_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)
        return True
    except OSError as err:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        print(f"Warning: couldn't save {SETTINGS_FILE}: {err}", flush=True)
        if raise_error:
            raise
        return False


def schedule_summary(r):
    if not r["schedule_enabled"]:
        return "—"
    d = r["days"]
    if all(d):
        days = "daily"
    elif d == [True] * 5 + [False] * 2:
        days = "Mon–Fri"
    elif d == [False] * 5 + [True] * 2:
        days = "Sat–Sun"
    elif not any(d):
        days = "no days"
    else:
        days = " ".join(DAYS[i][:2] for i in range(7) if d[i])
    return f'{r["on_time"]}–{r["off_time"]} {days}'


class Runtime:
    """Live state for one receiver (not saved)."""

    def __init__(self):
        self.streamer = None
        self.latest_frame = None
        self.frame_size = None
        self.status = "Idle"
        self.schedule_was_active = None
        self.schedule_retry_at = 0.0
        self.started_by_schedule = False
        self.starting = False
        self.needs_release = False
        self.sched_ver = 0
        self.gen = 0


def render_preview(frame, frame_size, px):
    img = Image.frombytes("RGB", frame_size, frame)
    scale = min(px / max(1, img.width), px / max(1, img.height))
    img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.NEAREST)
    canvas = Image.new("RGB", (px, px))
    canvas.paste(img, ((px - img.width) // 2, (px - img.height) // 2))
    return canvas
