"""
wled_core - the shared engine of WLED Streamer: receivers and settings, GIF /
video / animation sources, DDP streaming, the WLED JSON API and schedules.
Used by the Windows app (wled_streamer.pyw) and the web server (wled_server.py).

Requirements: pip install pillow opencv-python   (numpy comes with opencv)

Copyright (C) 2026 the WLED Streamer authors. Free software under the GNU General
Public License version 3 - see LICENSE. No warranty.
"""
import datetime as dt
import json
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
    "bsky_handle": "",            # Bluesky feed content (any public account)
    "bsky_count": 5, "bsky_seconds": 10, "bsky_today": True, "bsky_captions": True, "bsky_videos": True,
    "animation": "plasma.py",
    "anim_params": {},            # {animation file name: {setting: value}}
    "anim_fps": 30,
    "device": "wled",             # "wled" or "moonlight"
    "layout": "matrix",           # "matrix" (plain W x H) or "triumvirate" (LED Triumvirate cube)
    "tri_panels": [[1, 3], [0, 0], [2, 2]],   # per chain panel: [face, rotation]; faces top/left/right
    "tri_pitch": "2",             # cube panel pitch in mm: "2" (P2, 128 mm faces) or "2.5" (P2.5, 160 mm)
    "tri_row": [],                # more cubes to the right, corners facing you, streamed as one canvas:
                                  # [{"host", "device", "tri_panels", "pitch", "gap_mm"}, ...]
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
    path = sc.resolve(name)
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

    def __init__(self, name, params, size, fps):
        self.gen = scripting().ScriptGen({"file": name, "params": dict(params or {})}, size[0], size[1])
        if self.gen.ns is None:
            raise ValueError(self.gen.error or f"Couldn't load animation {name}")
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
    "bsky_alert": "",                  # Bluesky handle: new posts (last 3 hours) appear in the strip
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
    out["bsky_alert"] = clean_handle(out["bsky_alert"])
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


# ---------- Bluesky feeds (public, no account needed) ----------
BSKY_API = "https://public.api.bsky.app"
BSKY_CACHE = os.path.join(SETTINGS_DIR, "bluesky")
BSKY_CACHE_KEEP = 80


def clean_handle(text):
    h = str(text or "").strip()
    h = re.sub(r"^https?://(www\.)?bsky\.app/profile/", "", h, flags=re.I).split("/")[0]
    return h.lstrip("@").strip().lower()


def fetch_bluesky(handle, limit=30):
    """(display name, posts newest first) - only the account's own posts that have a photo or video."""
    import datetime
    q = urllib.parse.urlencode({"actor": handle, "limit": limit, "filter": "posts_no_replies"})
    try:
        d = _get_json(f"{BSKY_API}/xrpc/app.bsky.feed.getAuthorFeed?{q}", timeout=15)
    except urllib.error.HTTPError as err:
        if err.code == 400:
            raise ValueError(f"Bluesky doesn't know “{handle}” - check the handle")
        raise
    name, posts = handle, []
    for item in d.get("feed") or []:
        post = item.get("post") or {}
        rec = post.get("record") or {}
        author = post.get("author") or {}
        if item.get("reason") or rec.get("reply") or author.get("handle", "").lower() not in (handle, ""):
            continue                                   # reposts, replies, other people's posts
        name = author.get("displayName") or name
        emb = post.get("embed") or {}
        if emb.get("$type", "").startswith("app.bsky.embed.recordWithMedia"):
            emb = emb.get("media") or {}
        images, video = [], None
        if emb.get("$type", "").startswith("app.bsky.embed.images"):
            images = [i.get("thumb") or i.get("fullsize") for i in emb.get("images") or [] if i.get("thumb") or i.get("fullsize")]
        elif emb.get("$type", "").startswith("app.bsky.embed.video"):
            video = {"thumb": emb.get("thumbnail"), "playlist": emb.get("playlist")}
        if not images and not (video and (video["thumb"] or video["playlist"])):
            continue
        rkey = post.get("uri", "").rsplit("/", 1)[-1]
        try:
            created = datetime.datetime.fromisoformat(rec.get("createdAt", "").replace("Z", "+00:00")).astimezone()
        except ValueError:
            created = None
        posts.append({"id": post.get("cid") or rkey, "text": clean_text(rec.get("text", "")),
                      "images": images, "video": video, "created": created,
                      "likes": post.get("likeCount") or 0,
                      "url": f"https://bsky.app/profile/{handle}/post/{rkey}"})
    return clean_text(name) or handle, posts


class _BlueskyService:
    """Checks each followed account every 5 minutes in the background."""
    REFRESH, RETRY = 300, 120

    def __init__(self):
        self.data, self.errors, self.busy, self.next_try = {}, {}, set(), {}
        self.lock = threading.Lock()

    def get(self, handle):
        """(name, posts) or None while the first load runs; plus the last error text."""
        if not handle:
            return None, None
        now = time.time()
        with self.lock:
            d = self.data.get(handle)
            if (d is None or now - d[0] > self.REFRESH) and handle not in self.busy \
                    and now >= self.next_try.get(handle, 0):
                self.busy.add(handle)
                threading.Thread(target=self._fetch, args=(handle,), daemon=True).start()
            return (d[1:] if d else None), self.errors.get(handle)

    def _fetch(self, handle):
        try:
            name, posts = fetch_bluesky(handle)
            with self.lock:
                self.data[handle] = (time.time(), name, posts)
                self.errors.pop(handle, None)
        except Exception as err:
            with self.lock:
                self.errors[handle] = str(err)
                self.next_try[handle] = time.time() + self.RETRY
        finally:
            with self.lock:
                self.busy.discard(handle)


BLUESKY = _BlueskyService()


def bsky_image(url):
    """Download (once) and open a post's picture."""
    import hashlib
    os.makedirs(BSKY_CACHE, exist_ok=True)
    path = os.path.join(BSKY_CACHE, hashlib.sha1(url.encode()).hexdigest()[:20] + ".img")
    if not os.path.isfile(path):
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
        files = sorted((os.path.join(BSKY_CACHE, n) for n in os.listdir(BSKY_CACHE)), key=os.path.getmtime)
        for old in files[:-BSKY_CACHE_KEEP]:
            try:
                os.remove(old)
            except OSError:
                pass
    else:
        os.utime(path)
    img = Image.open(path)
    img.load()
    return img


def caption_pieces(text, color=(235, 235, 245), rating_color=(255, 205, 60)):
    """Caption as text pieces, with ratings like 13/10 picked out."""
    pieces, pos = [], 0
    for m in re.finditer(r"\b\d{1,2}/10\b", text):
        if m.start() > pos:
            pieces.append(("text", text[pos:m.start()], color))
        pieces.append(("text", m.group(0), rating_color))
        pos = m.end()
    if pos < len(text):
        pieces.append(("text", text[pos:], color))
    return pieces or [("text", " ", None)]


def find_rating(text):
    m = re.findall(r"\b(\d{1,2})/10\b", text or "")
    return f"{m[-1]}/10" if m else ""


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


def cube_sides(canvas, geo=None):
    """The side faces as one picture, 64 rows tall: left face, then right face (of every
    cube in a row, left to right)."""
    if geo is not None:
        return geo.sides(canvas)
    idx = cube_face_index()
    return np.concatenate([canvas[idx["left"]], canvas[idx["right"]]], axis=1)


def cube_put(canvas, face, img, geo=None):
    """Draw a 64x64 picture on a face (on every cube of a row)."""
    if geo is not None:
        geo.put(canvas, face, img)
    else:
        canvas[cube_face_index()[face]] = img


def cube_put_sides(canvas, img, geo=None):
    """Inverse of cube_sides: a (64 x 128*cubes) picture wrapped around the side faces."""
    if geo is not None:
        geo.put_sides(canvas, img)
    else:
        cube_put(canvas, "left", img[:, :64])
        cube_put(canvas, "right", img[:, 64:128])


class CubeInfoRenderer:
    """Clock / weather / stocks laid out per cube face instead of on the flat canvas.
    With a row of cubes (geo), "wide" runs across the sides of all of them and the
    per-face choices repeat on every cube."""

    def __init__(self, info, size=(128, 128), geo=None):
        self.info = i = normalize_info(info)
        self.w, self.h = size
        self.geo = geo
        n = geo.n if geo is not None else 1
        self.parts = []
        if i["cube_left"] == "wide":
            self.parts.append(("sides", InfoRenderer(i, (128 * n, 64))))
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
                cube_put_sides(canvas, img, self.geo)
            elif where == "top":
                cube_put(canvas, "top", np.rot90(img, -self.info["cube_top_rot"]), self.geo)
            else:
                cube_put(canvas, where, img, self.geo)
        return canvas


class CubeOverlayStrip:
    """The strip as a band around the side faces of the cube (or of every cube in a row)."""

    def __init__(self, info, size=(128, 128), geo=None):
        self.geo = geo
        self.strip = OverlayStrip(info, (128 * (geo.n if geo is not None else 1), 64))

    def apply(self, frame, t):
        sides = self.strip.apply(cube_sides(frame, self.geo), t)
        out = frame.copy()
        cube_put_sides(out, sides, self.geo)
        return out


class BlueskySource:
    """Content type "Bluesky feed": each recent post's photo (or video) with its caption
    scrolling underneath, one after another. On the cube: photo and caption around the
    sides, the rating (e.g. 13/10) big on the top face."""
    FPS = 25

    def __init__(self, r, size, cube=False):
        self.handle = clean_handle(r.get("bsky_handle"))
        self.count = max(1, min(20, int(r.get("bsky_count") or 5)))
        self.seconds = max(3, min(120, int(r.get("bsky_seconds") or 10)))
        self.today_only = bool(r.get("bsky_today", True))
        self.captions = bool(r.get("bsky_captions", True))
        self.videos = bool(r.get("bsky_videos", True))
        self.fit = r.get("fit", "contain")
        self.size, self.cube = size, cube
        self.geo = cube if isinstance(cube, TriGeometry) else None
        self.speed = max(5, min(80, int((r.get("info") or {}).get("speed") or 20)))
        self.view = (64, 64) if cube else size                      # the picture's frame
        self.font = FONT3 if self.view[1] < 40 or self.view[0] < 48 else FONT5
        self.band = self.font.cap + 2 if self.captions and not cube else 0   # caption strip below the photo
        self.pic_size = (self.view[0], self.view[1] - self.band)
        self.stop_evt, self.on_status = threading.Event(), (lambda text: None)

    def attach(self, stop_evt, on_status):
        self.stop_evt, self.on_status = stop_evt, on_status

    def pick(self, posts):
        import datetime
        today = datetime.datetime.now().astimezone().date()
        todays = [p for p in posts if p["created"] and p["created"].date() == today]
        chosen = todays if self.today_only and todays else posts
        return list(reversed(chosen[:self.count]))                 # oldest first, newest last

    def _wrapped(self, text):
        """Caption word-wrapped for a 64-pixel cube face: (image, height)."""
        lines, cur = [], ""
        for word in text.split():
            trial = (cur + " " + word).strip()
            if FONT5.width(trial) <= 62 or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        cv = _Canvas(64, max(64, len(lines) * 9 + 2))
        for n, line in enumerate(lines):
            run = _Run(FONT5, 1, caption_pieces(line))
            run.draw(cv, max(0, (64 - run.width) // 2), 1 + n * 9)
        return cv.img

    def _compose(self, pic, post_run, rating, t, wrapped=None):
        """pic: picture at self.pic_size -> full frame bytes."""
        if not self.cube:
            f = np.zeros((self.view[1], self.view[0], 3), np.uint8)
            f[:pic.shape[0]] = pic
            if self.band and post_run is not None:
                cv = _Canvas(self.view[0], self.view[1])
                cv.img = f
                _marquee_run(cv, post_run, self.view[1] - self.band + 1, t, 0, self.view[0], self.speed)
            return f.tobytes()
        canvas = np.zeros((self.size[1], self.size[0], 3), np.uint8)
        cube_put(canvas, "left", pic, self.geo)
        if wrapped is not None and self.captions:
            extra = wrapped.shape[0] - 64                 # long caption: pause, scroll up, pause
            if extra > 0:
                period = extra / 6 + 6
                k = t % period
                off = int(min(extra, max(0, (k - 3) * 6)))
            else:
                off = 0
            cube_put(canvas, "right", wrapped[off:off + 64], self.geo)
        if rating:
            top = _Canvas(64, 64)
            run = _Run(FONT5, 2 if FONT5.width(rating, 2) <= 62 else 1, [("text", rating, (255, 205, 60))])
            run.draw(top, (64 - run.width) // 2, (64 - run.height) // 2)
            cube_put(canvas, "top", top.img, self.geo)
        return canvas.tobytes()

    def _waiting(self, text, secs=2.0):
        """Show a short message for a moment (start-up / errors)."""
        cv = _Canvas(*self.pic_size)
        run = _Run(self.font, 1, [("text", text, DIM)])
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs and not self.stop_evt.is_set():
            img = cv.img.copy()
            c2 = _Canvas(*self.pic_size)
            c2.img = img
            if run.width <= self.pic_size[0]:
                run.draw(c2, (self.pic_size[0] - run.width) // 2, (self.pic_size[1] - run.height) // 2)
            else:
                _marquee_run(c2, run, (self.pic_size[1] - run.height) // 2, time.monotonic() - t0, 0,
                             self.pic_size[0], 25)
            yield self._compose(img[:self.pic_size[1]], None, "", 0), 1 / self.FPS

    def __iter__(self):
        if not self.handle:
            yield from self._waiting("Enter a Bluesky handle", 5)
            return
        got, err = BLUESKY.get(self.handle)
        t_start = time.monotonic()
        while got is None and not self.stop_evt.is_set():
            if err and time.monotonic() - t_start > 3:
                self.on_status(f"Bluesky: {err}")
                yield from self._waiting("Bluesky?", 5)
                return
            yield from self._waiting("Loading…", 0.5)
            got, err = BLUESKY.get(self.handle)
        if got is None:
            return
        name, posts = got
        chosen = self.pick(posts)
        if not chosen:
            yield from self._waiting(f"No photos from {self.handle} yet", 5)
            return
        self.on_status("Streaming")
        for post in chosen:
            if self.stop_evt.is_set():
                return
            run = _Run(self.font, 1, caption_pieces(post["text"])) if self.captions and post["text"] else None
            wrapped = self._wrapped(post["text"]) if self.cube and post["text"] else None
            rating = find_rating(post["text"])
            played = False
            if post["video"] and self.videos:
                played = yield from self._play_video(post, run, rating, wrapped)
            if not played:
                pics = post["images"] or ([post["video"]["thumb"]] if post["video"] and post["video"]["thumb"] else [])
                yield from self._show_pictures(pics, run, rating, wrapped)

    def _show_pictures(self, urls, run, rating, wrapped=None):
        frames = []
        w, h = self.pic_size
        for u in urls[:4]:
            try:
                frames.append(np.frombuffer(fit_frame(bsky_image(u), self.pic_size, self.fit), np.uint8)
                              .reshape(h, w, 3))
            except Exception:
                continue
        if not frames:
            return
        # long enough for the caption to scroll past once, at least the set time
        need = self.seconds
        if self.band and run is not None and run.width > w:
            need = max(need, (run.width + w) / self.speed + 1)
        if wrapped is not None and wrapped.shape[0] > 64:
            need = max(need, (wrapped.shape[0] - 64) / 6 + 6)
        t0 = time.monotonic()
        while not self.stop_evt.is_set():
            t = time.monotonic() - t0
            if t >= need:
                return
            pic = frames[min(len(frames) - 1, int(t / need * len(frames)))]
            yield self._compose(pic, run, rating, t, wrapped), 1 / self.FPS

    def _play_video(self, post, run, rating, wrapped=None):
        """Download the post's video (once, via yt-dlp) and play it with the caption. False if it can't."""
        try:
            self.on_status("Bluesky: getting video…")
            kind, path = youtube_prepare(post["url"], lambda s: None, self.stop_evt)
            if kind != "file":
                return False
            video = VideoSource(path, self.pic_size, self.fit)
        except Exception:
            self.on_status("Streaming")
            return False
        self.on_status("Streaming")
        t0, frames = time.monotonic(), 0
        limit = max(self.seconds, 60)
        for data, delay in video:
            if self.stop_evt.is_set() or time.monotonic() - t0 > limit:
                break
            frames += 1
            base = np.frombuffer(data, np.uint8).reshape(self.pic_size[1], self.pic_size[0], 3)
            n = max(1, int(round(delay / 0.04)))
            for _ in range(n):
                yield self._compose(base, run, rating, time.monotonic() - t0, wrapped), delay / n
        return frames > 0


def _marquee_run(cv, run, y, t, x0, x1, speed):
    span = x1 - x0
    gap = max(span // 3, 8 * run.scale)
    period = run.width + gap
    off = int(t * speed * run.scale) % period
    x = x0 + span - off
    while x > x0 - period:
        x -= period
    while x < x1:
        run.draw(cv, x, y, clip=(x0, x1))
        x += period


class InfoSource:
    """Content type "Info screen": clock / date / weather / tickers, 25 frames a second."""
    FPS = 25

    def __init__(self, info, size, cube=False):
        geo = cube if isinstance(cube, TriGeometry) else None
        self.renderer = CubeInfoRenderer(info, size, geo) if cube else InfoRenderer(info, size)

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
        if i["bsky_alert"]:
            got, _ = BLUESKY.get(i["bsky_alert"])
            if got:
                fresh = [p for p in got[1] if p["created"] and time.time() - p["created"].timestamp() < 3 * 3600]
                if fresh:
                    moving += ([("text", "   ", None)] if moving else []) + [("text", "New: ", (120, 190, 255))] + \
                        caption_pieces(fresh[0]["text"][:120] or "new post")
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
        self.t0 = time.monotonic()          # one clock for the ticker, even when a GIF loops
        geo = cube if isinstance(cube, TriGeometry) else None
        self.strip = CubeOverlayStrip(info, size, geo) if cube else OverlayStrip(info, size)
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
    if cube and tri_row_cubes(r)[1:]:
        cube = get_geometry(r)                  # a row of cubes: per-face content repeats on each
    if r.get("source") == "info":
        return InfoSource(info, size, cube)
    if r.get("source") == "bluesky":
        src = BlueskySource(r, size, cube)
        return src if (info.get("overlay") or "none") == "none" or cube else OverlaySource(src, info, size, cube)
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
            tried = 0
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
                self.on_status("Streaming")


def _open_base_source(r, size):
    if r.get("source") == "folder":
        return FolderSource(r, size)
    if r.get("source") == "youtube":
        return YouTubeSource(r.get("youtube_url", ""), size, r["fit"])
    if r.get("source") == "animation":
        return AnimationSource(r["animation"], (r.get("anim_params") or {}).get(r["animation"], {}),
                               size, r.get("anim_fps", 30))
    if not r["file"] or not os.path.isfile(r["file"]):
        raise ValueError(f"File not found: {r['file'] or '(none)'}")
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
    if r.get("source") == "bluesky":
        return "◆ Bluesky @" + (r.get("bsky_handle") or "—")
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
    total = len(data)
    for offset in range(0, total, DDP_MAX_DATA):
        chunk = data[offset:offset + DDP_MAX_DATA]
        flags = DDP_FLAGS_VER1 | (DDP_FLAG_PUSH if offset + len(chunk) >= total else 0)
        yield struct.pack("!BBBBLH", flags, seq & 0x0F, DDP_TYPE_RGB8,
                          DDP_ID_DISPLAY, offset, len(chunk)) + chunk


class Streamer(threading.Thread):
    """Background thread that loops a source to WLED until stop() is called."""

    def __init__(self, host, source, get_brightness, on_frame, on_status, mapper=None, targets=None,
                 preview=None):
        """targets: [(host, mapper)] to send each frame to several devices at once (a row
        of cubes sharing one canvas); preview: mapper whose masked() makes the preview."""
        super().__init__(daemon=True)
        self.host, self.source, self.mapper = host, source, mapper
        self.targets = targets or [(host, mapper)]
        self.preview = preview if preview is not None else (mapper if len(self.targets) == 1 else None)
        self.get_brightness, self.on_frame, self.on_status = get_brightness, on_frame, on_status
        self._stop_evt = threading.Event()
        self._tables = {}
        if hasattr(source, "attach"):         # sources that report progress / can be cancelled
            source.attach(self._stop_evt, on_status)

    def stop(self):
        self._stop_evt.set()

    def _dim(self, data):
        b = self.get_brightness()
        if b >= 100:
            return data
        table = self._tables.get(b)
        if table is None:
            table = self._tables[b] = bytes(v * b // 100 for v in range(256))
        return data.translate(table)

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        addrs, seq, sent = None, 1, 0
        next_time = time.monotonic()
        try:
            while not self._stop_evt.is_set():
                for data, delay in self.source:
                    if self._stop_evt.is_set():
                        break
                    try:
                        if addrs is None:
                            addrs = [(socket.gethostbyname(h), DDP_PORT) for h, _ in self.targets]
                        # Build every device's frame first, then send them back to back, so a
                        # row of cubes shows each frame within a few milliseconds of each other.
                        outs = [self._dim(m.to_wiring(data) if m else data) for _, m in self.targets]
                        for addr, out in zip(addrs, outs):
                            for pkt in ddp_packets(out, seq):
                                sock.sendto(pkt, addr)
                        sent += 1
                        if sent == 1:
                            self.on_status("Streaming to " + ", ".join(a[0] for a in addrs))
                    except OSError as err:
                        # Network hiccup (Wi-Fi drop, DNS): wait and retry, don't die.
                        addrs = None
                        self.on_status(f"Network error, retrying: {err}")
                        if self._stop_evt.wait(3):
                            break
                        next_time = time.monotonic()
                        continue
                    seq = seq % 15 + 1
                    self.on_frame(self._dim(self.preview.masked(data)) if self.preview
                                  else (outs[0] if len(outs) == 1 else self._dim(data)))
                    next_time += delay
                    wait = next_time - time.monotonic()
                    if wait > 0:
                        if self._stop_evt.wait(wait):
                            break
                    else:
                        next_time = time.monotonic()
        finally:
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


TRI_PITCHES = {"2": 1.0, "2.5": 1.25}   # canvas pixels per LED, relative to a P2 (2 mm) cube
TRI_MM_PER_PX = 2.0 * 0.7071            # a face is at 45 degrees: one canvas column = 1.41 mm across the row


def _tri_place(cx, cy, scale, x0, y0):
    """Single-cube canvas coordinates -> the shared canvas (cube scaled, then moved)."""
    if scale == 1 and not x0 and not y0:
        return cx, cy
    return (x0 + np.floor((cx + 0.5) * scale)).astype(np.int64), (y0 + np.floor((cy + 0.5) * scale)).astype(np.int64)


class TriumvirateMapper:
    """One cube: which canvas pixel each of its 12,288 LEDs shows. canvas/x0/y0/scale
    place the cube on a bigger canvas shared by a row of cubes."""

    def __init__(self, panels, canvas=TRI_CANVAS, x0=0, y0=0, scale=1.0):
        import numpy as np
        self.np = np
        self.canvas = canvas
        yy, xx = np.mgrid[0:TRI_CHAIN[1], 0:TRI_CHAIN[0]]
        p, u, v = xx // 64, xx % 64, yy
        face = np.choose(p, [panels[0][0], panels[1][0], panels[2][0]])
        rot = np.choose(p, [panels[0][1], panels[1][1], panels[2][1]])
        # a, b: column and row on the face, after the panel's rotation
        a = np.select([rot == 1, rot == 2, rot == 3], [63 - v, 63 - u, v], u)
        b = np.select([rot == 1, rot == 2, rot == 3], [u, 63 - v, 63 - u], v)
        cx = np.select([face == 0, face == 1], [63 + a - b, a], 64 + a)
        cy = np.select([face == 0, face == 1], [(a + b) // 2, 32 + a // 2 + b], 63 - a // 2 + b)
        cx, cy = _tri_place(cx, cy, scale, x0, y0)
        cx = np.clip(cx, 0, canvas[0] - 1)
        cy = np.clip(cy, 0, canvas[1] - 1)
        self.index = (cy * canvas[0] + cx).ravel().astype(np.int64)           # LED -> canvas pixel
        covered = np.zeros(canvas[0] * canvas[1], bool)
        covered[self.index] = True
        self.covered = covered                                                # canvas pixels some LED shows
        self.leds = self.index.size

    def to_wiring(self, canvas):
        """RGB canvas bytes -> 12,288 LEDs in chain order."""
        px = self.np.frombuffer(canvas, self.np.uint8).reshape(-1, 3)
        return px[self.index].tobytes()

    def masked(self, canvas):
        """The canvas as the cube shows it: black outside the hexagon (for previews)."""
        px = self.np.frombuffer(canvas, self.np.uint8).reshape(-1, 3).copy()
        px[~self.covered] = 0
        return px.tobytes()


class TriGeometry:
    """A row of LED Triumvirate cubes side by side, corners facing you, as one canvas.

    Every cube is drawn the way you see it from the front - the same hexagon a single
    cube uses - and the hexagons are placed left to right at their real spacing, so a
    picture or effect drawn on the wide canvas lands on each LED where it really is:
    things moving across the canvas travel from cube to cube, and the parts of the
    canvas that fall between the cubes (the V-shaped gaps above and below where two
    cubes meet, and any space you leave between them) simply aren't shown. Bigger P2.5
    cubes are drawn bigger. Cubes stand on the same surface (bottoms lined up)."""

    def __init__(self, cubes):
        """cubes: [{"tri_panels", "pitch", "gap_mm"}, ...] left to right; gap_mm = space
        between this cube and the one before it, seen from the front."""
        scales = [TRI_PITCHES.get(str(c.get("pitch")), 1.0) for c in cubes]
        h = max(int(round(TRI_CANVAS[1] * s)) for s in scales)
        x, places = 0.0, []
        for i, (c, sc) in enumerate(zip(cubes, scales)):
            if i:
                x += max(0.0, float(c.get("gap_mm") or 0)) / TRI_MM_PER_PX
            x0 = int(round(x))
            places.append((x0, h - int(round(TRI_CANVAS[1] * sc)), sc))
            x += TRI_CANVAS[0] * sc
        self.size = (int(round(x)), h)
        self.n = len(cubes)
        self.mappers = [TriumvirateMapper(c["tri_panels"], self.size, x0, y0, sc)
                        for c, (x0, y0, sc) in zip(cubes, places)]
        self.faces = []
        for x0, y0, sc in places:
            faces = {}
            for name, (cy, cx) in cube_face_index().items():
                px, py = _tri_place(cx, cy, sc, x0, y0)
                faces[name] = (np.clip(py, 0, self.size[1] - 1), np.clip(px, 0, self.size[0] - 1))
            self.faces.append(faces)
        self.covered = np.logical_or.reduce([m.covered for m in self.mappers])

    def put(self, canvas, face, img):
        for f in self.faces:
            canvas[f[face]] = img

    def sides(self, canvas):
        return np.concatenate([canvas[f[side]] for f in self.faces for side in ("left", "right")], axis=1)

    def put_sides(self, canvas, img):
        for i, f in enumerate(self.faces):
            canvas[f["left"]] = img[:, 128 * i:128 * i + 64]
            canvas[f["right"]] = img[:, 128 * i + 64:128 * i + 128]

    def masked(self, canvas):
        """The wide canvas as the row shows it (for previews)."""
        px = np.frombuffer(canvas, np.uint8).reshape(-1, 3).copy()
        px[~self.covered] = 0
        return px.tobytes()


_geo_cache = {}


def tri_row_cubes(r):
    """Every cube of a Triumvirate receiver, left to right: the receiver's own device
    first, then the extra cubes in tri_row. Each: host, device, tri_panels, pitch, gap_mm."""
    first = {"host": r.get("host", ""), "device": r.get("device", "wled"),
             "tri_panels": r.get("tri_panels") or RECEIVER_DEFAULTS["tri_panels"],
             "pitch": r.get("tri_pitch", "2"), "gap_mm": 0}
    if r.get("layout") != "triumvirate":
        return [first]
    return [first] + [c for c in (r.get("tri_row") or []) if isinstance(c, dict)]


def get_geometry(r):
    cubes = tri_row_cubes(r)
    key = tuple((tuple(tuple(p) for p in c["tri_panels"]), str(c.get("pitch")), float(c.get("gap_mm") or 0))
                for c in cubes)
    if key not in _geo_cache:
        _geo_cache[key] = TriGeometry(cubes)
    return _geo_cache[key]


def get_mapper(r):
    """What turns this receiver's canvas into LEDs (also used for the preview): None for a
    plain matrix, a TriumvirateMapper for one cube, a TriGeometry for a row of cubes."""
    if r.get("layout") != "triumvirate":
        return None
    if tri_row_cubes(r)[1:]:
        return get_geometry(r)
    key = tuple(tuple(p) for p in r["tri_panels"])
    if key not in _tri_cache:
        _tri_cache[key] = TriumvirateMapper(r["tri_panels"])
    return _tri_cache[key]


def stream_targets(r):
    """[(host, device, mapper)] - every device this receiver streams to."""
    mapper = get_mapper(r)
    if isinstance(mapper, TriGeometry):
        return [(c["host"], c.get("device", "wled"), m) for c, m in zip(tri_row_cubes(r), mapper.mappers)]
    return [(r["host"], r.get("device", "wled"), mapper)]


def canvas_size(r):
    """What the content is drawn at: the cube's canvas (a row of cubes: the whole row),
    or the matrix size."""
    if r.get("layout") != "triumvirate":
        return parse_size(r["size"])
    return get_geometry(r).size if tri_row_cubes(r)[1:] else TRI_CANVAS


def device_turn_on(host, device, stream_layer, effects_layer):
    """Get a device ready for a stream. Raises RuntimeError if MoonLight didn't switch layers."""
    moonlight = device == "moonlight"
    try:
        # lor 0 = make sure a leftover "live override" doesn't hide the stream
        wled_post_state(host, {"on": True} if moonlight else {"on": True, "lor": 0})
    except Exception:
        pass
    if moonlight:
        # MoonLight: show the stream layer alone, so the frame goes to the panels untouched
        try:
            ml_switch_to_stream(host, stream_layer, effects_layer)
        except Exception as err:
            raise RuntimeError(f"MoonLight {host} didn't switch layers ({err}) - check the layer names "
                               f"“{stream_layer}” / “{effects_layer}” in Edit") from None


def device_release(host, device, turn_off, stream_layer, effects_layer):
    """Hand a device back after a stream (tries 3 times)."""
    if device == "moonlight":
        # MoonLight holds the last frame, so switch back to its own effects layer
        # (also when turning it off, so they're there when it's switched back on).
        for _ in range(3):
            try:
                ml_switch_to_effects(host, stream_layer, effects_layer)
                if turn_off:
                    wled_post_state(host, {"on": False})
                return
            except Exception:
                time.sleep(1)
        return
    # {"live": false} tells WLED the stream has ended, so it goes straight
    # back to its own effects instead of staying in realtime mode.
    state = {"live": False}
    if turn_off:
        state["on"] = False
    for _ in range(3):
        try:
            wled_post_state(host, state)
            return
        except Exception:
            time.sleep(1)


# --------------------------------------------------------------------------- #
# MoonLight (MoonModules) HTTP API
# --------------------------------------------------------------------------- #
# MoonLight answers WLED's /json/info and /json/state too, so on/off works the
# same. Streaming uses a layer of its own: Network Receive set to "mapped by:
# sender" takes the frame in wiring order, and when that layer is the only one
# enabled MoonLight sends it to the panels untouched.
def _ml_request(host, path, body=None, method="GET", timeout=4):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://{host}{path}", data=data, method=method,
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


def ml_switch(host, stream_layer, effects_layer, streaming):
    """Show the stream layer alone (streaming=True) or your effects layer again.
    Applied with live=1, so it isn't saved: if the PC or the app stops mid-stream,
    a reboot of the device brings back your own effects."""
    layers = {stream_layer: {"enabled": bool(streaming)}}
    if effects_layer and effects_layer != stream_layer:
        layers[effects_layer] = {"enabled": not streaming}
    try:
        return _ml_request(host, "/api/state?live=1", {"Effects": layers}, "PATCH")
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
    with urllib.request.urlopen(f"http://{host}/json/info", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wled_post_state(host, state, timeout=3):
    body = json.dumps(state).encode()
    req = urllib.request.Request(f"http://{host}/json/state", data=body,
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
    if out["source"] not in ("file", "animation", "youtube", "info", "bluesky", "folder"):
        out["source"] = "file"
    out["folder"] = str(out.get("folder") or "").strip().strip('"')
    try:
        out["folder_minutes"] = round(max(0.1, min(1440.0, float(out["folder_minutes"]))), 2)
    except (TypeError, ValueError):
        out["folder_minutes"] = 5.0
    if out["folder_order"] not in ("order", "shuffle"):
        out["folder_order"] = "order"
    out["folder_subfolders"] = bool(out.get("folder_subfolders"))
    out["bsky_handle"] = clean_handle(out.get("bsky_handle"))
    for k, lo, hi in (("bsky_count", 1, 20), ("bsky_seconds", 3, 120)):
        try:
            out[k] = max(lo, min(hi, int(out[k])))
        except (TypeError, ValueError):
            out[k] = RECEIVER_DEFAULTS[k]
    for k in ("bsky_today", "bsky_captions", "bsky_videos"):
        out[k] = bool(out.get(k))
    out["info"] = normalize_info(out.get("info"))
    out["youtube_url"] = str(out.get("youtube_url") or "").strip()
    if not isinstance(out["anim_params"], dict):
        out["anim_params"] = {}
    out["anim_params"] = {k: dict(v) for k, v in out["anim_params"].items() if isinstance(v, dict)}
    try:
        out["anim_fps"] = max(5, min(60, int(out["anim_fps"])))
    except (TypeError, ValueError):
        out["anim_fps"] = 30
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
    if str(out["tri_pitch"]) not in TRI_PITCHES:
        out["tri_pitch"] = "2"
    out["tri_pitch"] = str(out["tri_pitch"])
    out["tri_row"] = normalize_tri_row(out.get("tri_row"))
    out["ml_stream_layer"] = str(out["ml_stream_layer"] or "Stream").strip() or "Stream"
    out["ml_effects_layer"] = str(out["ml_effects_layer"] or "").strip()
    if not out["name"]:
        out["name"] = f"Receiver {index + 1}"
    return out


def normalize_tri_row(row):
    """The extra cubes of a row (up to 7), cleaned up."""
    out = []
    for c in (row if isinstance(row, list) else [])[:7]:
        if not isinstance(c, dict):
            continue
        cube = {"host": str(c.get("host") or "").strip(),
                "device": c.get("device") if c.get("device") in ("wled", "moonlight") else "wled",
                "pitch": str(c.get("pitch")) if str(c.get("pitch")) in TRI_PITCHES else "2"}
        try:
            cube["gap_mm"] = round(max(0.0, min(2000.0, float(c.get("gap_mm") or 0))), 1)
        except (TypeError, ValueError):
            cube["gap_mm"] = 0.0
        try:
            panels = [[int(f), int(rt)] for f, rt in c.get("tri_panels")]
            if len(panels) != 3 or not all(0 <= f <= 2 and 0 <= rt <= 3 for f, rt in panels):
                raise ValueError
        except (TypeError, ValueError):
            panels = [list(p) for p in RECEIVER_DEFAULTS["tri_panels"]]
        cube["tri_panels"] = panels
        out.append(cube)
    return out


def load_settings():
    data = {}
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    if not isinstance(data, dict):
        data = {}
    s = dict(APP_DEFAULTS)
    if isinstance(data.get("receivers"), list):
        s["receivers"] = [normalize_receiver(r, i) for i, r in enumerate(data["receivers"]) if isinstance(r, dict)]
    elif data.get("host") or data.get("file"):
        # Settings from the single-receiver version: becomes the first receiver.
        s["receivers"] = [normalize_receiver(data, 0)]
    if isinstance(data.get("selected"), int):
        s["selected"] = data["selected"]
    return s


def write_settings(s):
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)
    except OSError:
        pass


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
        self.started_by_schedule = False


def render_preview(frame, frame_size, px):
    img = Image.frombytes("RGB", frame_size, frame)
    scale = min(px / max(1, img.width), px / max(1, img.height))
    img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.NEAREST)
    canvas = Image.new("RGB", (px, px))
    canvas.paste(img, ((px - img.width) // 2, (px - img.height) // 2))
    return canvas
