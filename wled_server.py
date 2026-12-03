#!/usr/bin/env python3
r"""
WLED Streamer web server - runs the streamer on an always-on machine (a
Windows server, a PC...) and serves a phone-friendly control page.

    python wled_server.py                    then open http://<server>:8080 on your phone
    python wled_server.py --port 8080 --password secret --data C:\ProgramData\WLEDStreamer --log
    WLEDStreamerServer.exe --port 8080 --data C:\ProgramData\WLEDStreamer --log

Needs Pillow and OpenCV (pip install pillow opencv-python), or nothing at all
when built into WLEDStreamerServer.exe. The web server itself is Python's own.
On a Windows server, install_server.ps1 sets it up to run at boot.

Settings, uploaded media, your own animations and server.log live in the data
folder (--data; default %APPDATA%\WLEDStreamer, or ~/WLEDStreamer elsewhere).

Copyright (C) 2026 the WLED Streamer authors. Free software under the GNU General
Public License version 3 - see LICENSE. No warranty.
"""
import argparse
import base64
import hashlib
import hmac
import io
import json
import os
import re
import signal
import socket
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLE = getattr(sys, "_MEIPASS", HERE)          # where web/ and animations/ are when built into an .exe


def _early_data_dir():
    """--data must be known before wled_core is imported (it reads the env var)."""
    for i, a in enumerate(sys.argv):
        if a == "--data" and i + 1 < len(sys.argv):
            os.environ["WLEDSTREAMER_DATA"] = os.path.abspath(os.path.expanduser(sys.argv[i + 1]))
        elif a.startswith("--data="):
            os.environ["WLEDSTREAMER_DATA"] = os.path.abspath(os.path.expanduser(a.split("=", 1)[1]))


_early_data_dir()
sys.path.insert(0, HERE)

from PIL import Image  # noqa: E402
import numpy as np  # noqa: E402

import wled_core as core  # noqa: E402

WEB_DIR = os.path.join(BUNDLE, "web")
MEDIA_DIR = os.path.join(core.SETTINGS_DIR, "media")
core.FOLDER_DEFAULT = MEDIA_DIR           # a "Folder" receiver with no folder set rotates the uploads
ALLOWED_FILE = os.path.join(core.SETTINGS_DIR, "allowed_folders.txt")
_allowed = {"mtime": None, "roots": []}


def approved_roots():
    """Folders the server may read media from: the uploads folder, plus the folders listed
    (one per line) in allowed_folders.txt in the data folder. Only someone who can edit that
    file on the server can approve a folder - the phone page can't."""
    try:
        mtime = os.path.getmtime(ALLOWED_FILE)
    except OSError:
        mtime = None
    if mtime != _allowed["mtime"]:
        roots = []
        if mtime is not None:
            try:
                with open(ALLOWED_FILE, encoding="utf-8-sig") as f:
                    for line in f:
                        line = line.strip().strip('"')
                        if line and not line.startswith("#") and os.path.isabs(line):
                            roots.append(line)
            except (OSError, UnicodeDecodeError):
                pass
        _allowed.update(mtime=mtime, roots=roots)
    return [MEDIA_DIR] + _allowed["roots"]


core.FOLDER_ROOTS = approved_roots
NOT_APPROVED = ("{0} isn't an approved folder. On the server, add it as a line in " + ALLOWED_FILE +
                " (uploaded files never need this).")


# ---- calendar links are secrets: browsers only ever get a stand-in for a saved link ----
def _cal_token(url):
    host = urllib.parse.urlsplit(url).hostname or "calendar"
    return f"saved:{hashlib.sha256(url.encode()).hexdigest()[:16]} ({host})"


def public_receiver(r):
    """A receiver as sent to browsers - saved calendar links replaced by stand-ins."""
    d = dict(r)
    info = dict(d.get("info") or {})
    urls = core.parse_cal_urls(info.get("calendars", ""))
    if urls:
        info["calendars"] = "\n".join(_cal_token(u) for u in urls)
    d["info"] = info
    return d


def resolve_calendars(info):
    """Turn the stand-ins a browser sent back into the saved links (new links pass through)."""
    if not isinstance(info, dict) or "saved:" not in str(info.get("calendars", "")):
        return info
    known = {}
    with CTRL.lock:
        for r in CTRL.receivers:
            for u in core.parse_cal_urls((r.get("info") or {}).get("calendars", "")):
                known[_cal_token(u).split(" ")[0]] = u
    lines = []
    for line in str(info["calendars"]).splitlines():
        line = line.strip()
        if line.startswith("saved:"):
            url = known.get(line.split(" ")[0])
            if url:
                lines.append(url)
        elif line:
            lines.append(line)
    return dict(info, calendars="\n".join(lines))
MAX_UPLOAD = 1024 * 1024 * 1024          # 1 GB
RESTART_KEYS = ("host", "file", "youtube_url", "folder", "folder_minutes", "folder_order", "folder_subfolders", "info",
                "size", "fit", "source", "animation", "anim_params", "anim_fps",
                "device", "layout", "tri_panels", "ml_stream_layer", "ml_effects_layer")
SAFE_NAME = re.compile(r"[^A-Za-z0-9._ ()\-]+")


# --------------------------------------------------------------------------- #
# Controller: the receivers, their streams and schedules (no UI)
# --------------------------------------------------------------------------- #
class Controller:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = core.load_settings()
        self.receivers = self.settings["receivers"]
        self.runtime = {r["id"]: core.Runtime() for r in self.receivers}
        self._release_threads = []
        self._stop_evt = threading.Event()

    # ---- persistence ----
    def save(self, raise_error=True, receivers=None):
        with self.lock:
            doc = dict(self.settings, receivers=self.receivers if receivers is None else receivers)
            core.write_settings(doc, raise_error=raise_error)
            if receivers is None:
                self.settings["receivers"] = self.receivers

    def by_id(self, rid):
        for r in self.receivers:
            if r["id"] == rid:
                return r
        return None

    # ---- state for the page ----
    def _queue_release(self, host, moonlight, stream_layer, effects_layer, turn_off, token,
                       streamer=None, sync=False):
        if not host:
            return
        def do_release():
            if streamer is not None:
                streamer.join(timeout=2)
            with core.host_lock(host):
                if not core.host_owned_by(host, token):
                    return
                if moonlight:
                    # MoonLight holds the last frame, so switch back to its own effects layer
                    for _ in range(3):
                        if not core.host_owned_by(host, token):
                            return
                        try:
                            core.ml_switch_to_effects(host, stream_layer, effects_layer)
                            if turn_off and core.host_owned_by(host, token):
                                core.wled_post_state(host, {"on": False})
                            break
                        except Exception:
                            time.sleep(1)
                    return
                state = {"live": False}
                if turn_off:
                    state["on"] = False
                for _ in range(3):
                    if not core.host_owned_by(host, token):
                        return
                    try:
                        core.wled_post_state(host, state)
                        break
                    except Exception:
                        time.sleep(1)
        if sync:
            do_release()
        else:
            t = threading.Thread(target=do_release, daemon=True)
            t.start()
            self._release_threads = [x for x in self._release_threads if x.is_alive()] + [t]

    def _alive(self, rt, r=None):
        if rt.streamer is None:
            return False
        if rt.streamer.is_alive():
            return True
        # Worker exited unexpectedly (e.g. unhandled source/script error): surface real error
        # and release the device so MoonLight doesn't stay stuck on the last frame.
        if getattr(rt.streamer, "error", None) and not rt.status.startswith("Error:"):
            rt.status = f"Error: {rt.streamer.error}"
        rt.streamer = None
        rt.started_by_schedule = False
        rt.latest_frame = None
        if r is not None and rt.needs_release and r.get("host"):
            rt.needs_release = False
            rt.gen += 1
            tok = (r["id"], rt.gen, "crash")
            core.claim_host(r["host"], tok)
            self._queue_release(r["host"], r["device"] == "moonlight",
                                r["ml_stream_layer"], r["ml_effects_layer"],
                                r["stop_action"] == "off", tok)
        return False

    def status_of(self, r):
        rt = self.runtime[r["id"]]
        alive = self._alive(rt, r)
        out = self._status_of(r, alive)
        out["running"] = alive or rt.starting
        return out

    def _status_of(self, r, alive=None):
        rt = self.runtime[r["id"]]
        if alive is None:
            alive = self._alive(rt, r)
        if alive or rt.starting:
            net = rt.status.startswith(("Network", "MoonLight", "Error:", "Folder:")) or \
                (rt.status.startswith("YouTube") and "retrying" in rt.status)
            if rt.status.startswith("YouTube") and not net:     # looking up / downloading
                return {"state": "streaming", "text": rt.status[len("YouTube: "):].capitalize()}
            return {"state": "error" if net else "streaming",
                    "text": rt.status if net else ("Streaming (schedule)" if rt.started_by_schedule else "Streaming")}
        if rt.status.startswith(("Can't", "Schedule couldn't", "Error:")):
            return {"state": "error", "text": rt.status}
        if r["schedule_enabled"]:
            return {"state": "waiting", "text": f"Waiting for {r['on_time']}"}
        return {"state": "stopped", "text": rt.status if rt.status != "Idle" else "Stopped"}

    def state(self):
        with self.lock:
            out = []
            streaming = 0
            for r in self.receivers:
                d = public_receiver(r)
                st = self.status_of(r)
                if st["running"]:
                    streaming += 1
                d["status"] = st
                rt = self.runtime[r["id"]]
                d["stats"] = rt.streamer.stats() if (st["running"] and rt.streamer) else None
                d["content"] = core.content_label(r)
                d["schedule_text"] = core.schedule_summary(r)
                d["file_name"] = os.path.basename(r["file"]) if r["file"] else ""
                out.append(d)
            return {"receivers": out, "streaming": streaming}

    # ---- editing ----
    def add(self, data):
        with self.lock:
            r = core.normalize_receiver(self._clean(data), len(self.receivers))   # gets a new id
            if r.get("source") == "animation":
                r["animation"] = core.validate_animation(r.get("animation"))
            # Persist before mutating in-memory state so a disk error doesn't leave unsaved duplicates.
            self.save(receivers=self.receivers + [r])
            self.receivers.append(r)
            self.settings["receivers"] = self.receivers
            self.runtime[r["id"]] = core.Runtime()
            return r

    def update(self, rid, data):
        """Change some or all settings. A running stream restarts if its address
        or content changed; brightness and the like apply live."""
        release_info = None
        with self.lock:
            r = self.by_id(rid)
            if r is None:
                raise KeyError(rid)
            merged = dict(r)
            merged.update(self._clean(data))
            new = core.normalize_receiver(merged, self.receivers.index(r))
            new["id"] = rid
            # Only require the script to exist when animation or source is actually being changed,
            # so receivers referencing a removed optional pack can still edit name/brightness.
            if new.get("source") == "animation" and ("animation" in data or "source" in data):
                new["animation"] = core.validate_animation(new.get("animation"))
            # Persist before stopping/mutating live state so a failed write never breaks a stream.
            proposed = [new if x is r else x for x in self.receivers]
            self.save(receivers=proposed)
            rt = self.runtime[rid]
            alive = self._alive(rt, r)
            active = alive or rt.starting
            restart = active and any(new[k] != r[k] for k in RESTART_KEYS)
            device_changed = active and any(new[k] != r[k] for k in ("host", "device", "ml_stream_layer"))
            same_host_layer_change = (device_changed and new["host"] == r["host"]
                                      and new["device"] == "moonlight" and r["device"] == "moonlight")
            sched_changed = any(new[k] != r[k] for k in ("schedule_enabled", "on_time", "off_time", "days"))
            by_sched = rt.started_by_schedule
            if restart:
                # Stop using the OLD receiver config first so an old host / MoonLight stream layer
                # is cleanly released before we switch to the new target.
                old_host, old_ml = r["host"], r["device"] == "moonlight"
                old_stream, old_effects = r["ml_stream_layer"], r["ml_effects_layer"]
                was_streaming = alive or rt.needs_release
                self.stop(rid, release=False)
                if device_changed and was_streaming and old_host:
                    old_tok = (rid, rt.gen, "edit_old")
                    core.claim_host(old_host, old_tok)
                    release_info = (old_host, old_ml, old_stream, old_effects, old_tok, same_host_layer_change)
            # Never r.clear(): a running Streamer reads r["brightness"] concurrently.
            r.update(new)
            for stale in [k for k in list(r) if k not in new]:
                del r[stale]
            self.settings["receivers"] = self.receivers
            if sched_changed:
                rt.sched_ver += 1
                rt.schedule_was_active = None
                rt.schedule_retry_at = 0.0
        if release_info is not None:
            oh, oml, os_l, oe_l, otok, sync = release_info
            self._queue_release(oh, oml, os_l, oe_l, False, otok, sync=sync)
        if restart:
            self.start(rid, from_schedule=by_sched)
        if sched_changed:
            self.check_schedules()
        with self.lock:
            return dict(r)

    def delete(self, rid):
        with self.lock:
            r = self.by_id(rid)
            if r is None:
                raise KeyError(rid)
            self.stop(rid)
            self.receivers.remove(r)
            self.runtime.pop(rid, None)
            self.save()

    @staticmethod
    def _clean(data):
        """Only known settings, with the right types."""
        out = {}
        for k, default in core.RECEIVER_DEFAULTS.items():
            if k not in data:
                continue
            v = data[k]
            if isinstance(default, bool):
                v = bool(v)
            elif isinstance(default, int) and not isinstance(default, bool):
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    continue
            elif isinstance(default, str):
                v = str(v)
            out[k] = v
        if "host" in out and out["host"]:
            out["host"] = core.http_host(out["host"])
        if "animation" in out and out["animation"]:
            anim = out["animation"].strip()
            if "/" in anim or "\\" in anim or os.sep in anim or anim in (".", "..") or not anim.endswith(".py"):
                raise ValueError("Animation must be a listed .py script name.")
            if out.get("source") == "animation":
                anim = core.validate_animation(anim)
            out["animation"] = anim
        if "file" in out and out["file"] and not os.path.isabs(out["file"]):
            out["file"] = os.path.join(MEDIA_DIR, os.path.basename(out["file"]))
        if out.get("file") and not core.path_allowed(out["file"]):
            raise ValueError(NOT_APPROVED.format(os.path.dirname(out["file"])))
        if out.get("folder") and not core.path_allowed(out["folder"].strip().strip('"')):
            raise ValueError(NOT_APPROVED.format(out["folder"]))
        if isinstance(data.get("info"), dict):
            out["info"] = resolve_calendars(data["info"])
        if "size" in out:
            try:
                w, h = core.parse_size(out["size"])
                out["size"] = f"{w}x{h}"
            except ValueError:
                raise ValueError("Matrix size must look like 128x128.")
        for k in ("on_time", "off_time"):
            if k in out:
                core.parse_hhmm(out[k])           # raises ValueError if bad
        return out

    # ---- streaming ----
    def start(self, rid, from_schedule=False):
        """Returns None on success, or an error message."""
        with self.lock:
            r = self.by_id(rid)
            rt = self.runtime.get(rid)
            if not r or not rt:
                return "No such receiver."
            if self._alive(rt, r) or rt.starting:
                return None
            if not r["host"]:
                msg = "No IP address set."
                rt.status = ("Schedule couldn't start: " if from_schedule else "Can't start: ") + msg
                return msg
            snap = dict(r)
            rt.gen += 1
            start_gen = rt.gen
            rt.starting = True
            rt.started_by_schedule = from_schedule
            rt.status = "Starting…"
        # Open/decode source outside the controller lock so large GIFs don't block the server.
        try:
            size = core.canvas_size(snap)
            mapper = core.get_mapper(snap)
            source = core.open_receiver_source(snap, size)
        except Exception as err:
            msg = str(err)
            with self.lock:
                rt2 = self.runtime.get(rid)
                if rt2 and rt2.gen == start_gen:
                    rt2.starting = False
                    rt2.started_by_schedule = False
                    rt2.status = ("Schedule couldn't start: " if from_schedule else "Can't start: ") + msg
            return msg

        with self.lock:
            r = self.by_id(rid)
            rt = self.runtime.get(rid)
            if not r or not rt or rt.gen != start_gen or self._alive(rt, r):
                if rt and rt.gen == start_gen:
                    rt.starting = False
                return None
            rt.starting = False
            rt.needs_release = True
            host = snap["host"]
            moonlight = snap["device"] == "moonlight"
            stream_layer, effects_layer = snap["ml_stream_layer"], snap["ml_effects_layer"]
            start_tok = (rid, start_gen, "start")
            core.claim_host(host, start_tok)

            def turn_on():
                with core.host_lock(host):
                    if rt.gen != start_gen or not core.host_owned_by(host, start_tok):
                        return
                    try:
                        # lor 0 = make sure a leftover "live override" doesn't hide the stream
                        core.wled_post_state(host, {"on": True} if moonlight else {"on": True, "lor": 0})
                    except Exception:
                        pass
                    if moonlight and rt.gen == start_gen and core.host_owned_by(host, start_tok):
                        # MoonLight: show the stream layer alone (live only - nothing saved on the device)
                        try:
                            core.ml_switch_to_stream(host, stream_layer, effects_layer)
                        except Exception as err:
                            if rt.gen == start_gen:
                                rt.status = (f"MoonLight didn't switch layers ({err}) - check the layer names "
                                             f"“{stream_layer}” / “{effects_layer}” in Edit")
            threading.Thread(target=turn_on, daemon=True).start()
            rt.frame_size = size
            rt.status = "Starting…"
            rt.started_by_schedule = from_schedule
            rt.streamer = core.Streamer(host, source,
                                        get_brightness=lambda r=r: r.get("brightness", 100),
                                        on_frame=lambda data, rt=rt, g=start_gen: (
                                            setattr(rt, "latest_frame", data) if rt.gen == g else None),
                                        on_status=lambda text, rt=rt, g=start_gen: (
                                            None if rt.gen != g or (text.startswith("Streaming")
                                                                    and rt.status.startswith("MoonLight"))
                                            else setattr(rt, "status", text)),
                                        mapper=mapper,
                                        get_max_fps=lambda r=r: r.get("max_fps", 0),
                                        get_pace_us=lambda r=r: r.get("ddp_pace_us", 200))
            rt.streamer.start()
            return None

    def stop(self, rid, release=True):
        with self.lock:
            r = self.by_id(rid)
            rt = self.runtime.get(rid)
            if not r or not rt or not (rt.streamer or rt.starting or rt.needs_release):
                return
            streamer = rt.streamer
            if streamer:
                streamer.stop()
            was_started = streamer is not None or rt.needs_release
            rt.gen += 1
            stop_gen = rt.gen
            rt.streamer = None
            rt.starting = False
            rt.needs_release = False
            rt.started_by_schedule = False
            rt.status = "Stopped"
            rt.latest_frame = None
            host, turn_off = r["host"], r["stop_action"] == "off"
            moonlight = r["device"] == "moonlight"
            stream_layer, effects_layer = r["ml_stream_layer"], r["ml_effects_layer"]
            stop_tok = (rid, stop_gen, "stop")
            if release and was_started and host:
                core.claim_host(host, stop_tok)
        if release and was_started and host:
            self._queue_release(host, moonlight, stream_layer, effects_layer, turn_off, stop_tok,
                                streamer=streamer)
        elif streamer is not None:
            streamer.join(timeout=2)

    def start_all(self):
        errors = {}
        for r in list(self.receivers):
            err = self.start(r["id"])
            if err:
                errors[r["name"]] = err
        return errors

    def stop_all(self):
        for r in list(self.receivers):
            self.stop(r["id"])

    # ---- schedules ----
    def check_schedules(self):
        now = core.dt.datetime.now()
        mono = time.monotonic()
        with self.lock:
            items = [(r["id"], dict(r), self.runtime[r["id"]], self.runtime[r["id"]].sched_ver)
                     for r in list(self.receivers)]
        for rid, r, rt, ver in items:
            if not r["schedule_enabled"]:
                with self.lock:
                    if rt.sched_ver == ver:
                        rt.schedule_was_active = None
                        rt.schedule_retry_at = 0.0
                continue
            try:
                active = core.in_schedule(now, core.parse_hhmm(r["on_time"]), core.parse_hhmm(r["off_time"]),
                                          r["days"])
            except ValueError:
                continue
            action = None
            with self.lock:
                if rt.sched_ver != ver:
                    continue
                if active != rt.schedule_was_active:
                    if active and mono >= rt.schedule_retry_at:
                        action = "start"
                    elif not active:
                        if rt.schedule_was_active:
                            action = "stop"
                        rt.schedule_was_active = False
                        rt.schedule_retry_at = 0.0
            if action == "start":
                err = self.start(rid, from_schedule=True)
                with self.lock:
                    if rt.sched_ver == ver:
                        if err:
                            rt.schedule_retry_at = mono + 30.0     # retry failed scheduled start
                        else:
                            rt.schedule_was_active = True
                            rt.schedule_retry_at = 0.0
            elif action == "stop":
                self.stop(rid)

    def run_background(self):
        """Start-on-launch receivers, then check the schedules every 5 seconds."""
        def loop():
            time.sleep(1.0)
            with self.lock:
                launch_ids = [r["id"] for r in self.receivers if r["stream_on_launch"] and not r["schedule_enabled"]]
            for rid in launch_ids:
                self.start(rid, from_schedule=True)
            while not self._stop_evt.is_set():
                try:
                    self.check_schedules()
                except Exception as err:            # never let the scheduler die
                    print("schedule check failed:", err, flush=True)
                self._stop_evt.wait(5)
        threading.Thread(target=loop, daemon=True).start()

    def shutdown(self):
        self._stop_evt.set()
        self.stop_all()
        deadline = time.monotonic() + 4
        for t in self._release_threads:
            t.join(timeout=max(0, deadline - time.monotonic()))
        self.save(raise_error=False)


# --------------------------------------------------------------------------- #
# Animation list + preview sessions
# --------------------------------------------------------------------------- #
_anim_cache = {"key": None, "list": None}


def animations_json():
    sc = core.scripting()
    scripts = sc.list_scripts()
    key = tuple((p, os.path.getmtime(p)) if os.path.isfile(p) else (p, None) for _, p in scripts)
    if _anim_cache["key"] == key:
        return _anim_cache["list"]
    names = core.animation_list()
    out = []
    for title, name, group in names:
        try:
            info = core.animation_info(name)
        except Exception as err:
            out.append({"name": name, "title": title, "group": group, "about": str(err), "params": []})
            continue
        params = []
        for key_, p in (info.get("params") or {}).items():
            d = {"key": key_, "kind": p.kind, "label": getattr(p, "label", None) or key_.replace("_", " ").capitalize(),
                 "default": p.default}
            if p.kind == "slider":
                d.update(lo=p.lo, hi=p.hi, step=p.step)
            elif p.kind == "dropdown":
                d["choices"] = p.choices
            elif p.kind == "text":
                d["secret"] = bool(getattr(p, "secret", False))
            params.append(d)
        family = "AnimARTrix" if name.startswith("animartrix_") else "Aurora" if name.startswith("aurora_") else \
            ("Mine" if group != "Built-in" else "Classic")
        out.append({"name": name, "title": title, "group": family, "about": info.get("about") or "",
                    "params": params})
    _anim_cache.update(key=key, list=out)
    return out


class PreviewSessions:
    """Short-lived animation renderers for the editor's live preview."""

    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}

    def create(self, name, params, size, mapper=None, gen=None):
        w, h = size
        if gen is None:
            safe_name = core.validate_animation(name)
            gen = core.scripting().ScriptGen({"file": safe_name, "params": dict(params or {})}, w, h)
            if gen.ns is None:
                raise ValueError(gen.error or "Couldn't load that animation")
        sid = os.urandom(6).hex()
        with self.lock:
            now = time.monotonic()
            for k in [k for k, s in self.sessions.items() if now - s["used"] > 30]:
                self.sessions.pop(k)
            while len(self.sessions) >= 6:
                self.sessions.pop(min(self.sessions, key=lambda k: self.sessions[k]["used"]))
            self.sessions[sid] = {"gen": gen, "t0": now, "used": now, "lock": threading.Lock(), "mapper": mapper}
        return sid

    def frame(self, sid):
        with self.lock:
            s = self.sessions.get(sid)
        if not s:
            return None
        with s["lock"]:
            s["used"] = time.monotonic()
            bgr = s["gen"].frame(s["used"] - s["t0"])
            err = getattr(s["gen"], "error", "") or ""
        data = bgr[:, :, ::-1].tobytes()
        if s["mapper"]:
            data = s["mapper"].masked(data)          # what the cube can show (corners stay dark)
        return data, (bgr.shape[1], bgr.shape[0]), err

    def drop(self, sid):
        with self.lock:
            self.sessions.pop(sid, None)


class InfoPreview:
    """Clock / weather / stocks screen or strip for the phone's preview (frames as BGR like ScriptGen).
    The cube is shown unfolded: left | right | top face, each upright."""

    def __init__(self, info, size, cube=False, strip=False):
        info = core.normalize_info(info)
        self.cube, self.strip, self.size = cube, strip, size
        if strip:
            info = dict(info, overlay=info["overlay"] if info["overlay"] != "none" else "bottom")
            self.r = (core.CubeOverlayStrip if cube else core.OverlayStrip)(info, size)
        else:
            self.r = (core.CubeInfoRenderer if cube else core.InfoRenderer)(info, size)

    def frame(self, t):
        w, h = self.size
        if self.strip:
            yy, xx = np.mgrid[0:h, 0:w]
            bg = np.dstack([(xx * 180 // max(1, w)), (yy * 120 // max(1, h)) + 40,
                            np.full((h, w), 140)]).astype(np.uint8)
            img = self.r.apply(bg, t)
        else:
            img = self.r.render(t)
        if self.cube:
            idx = core.cube_face_index()
            gap = np.full((64, 3, 3), 40, np.uint8)
            img = np.concatenate([img[idx["left"]], gap, img[idx["right"]], gap, gap, img[idx["top"]]], 1)
        return np.ascontiguousarray(img[:, :, ::-1])


def check_info(what, info):
    """The phone page's Check buttons: (ok, text)."""
    import datetime
    i = core.normalize_info(info)
    if what == "weather":
        if not i["zip"]:
            return False, "Enter a ZIP code (or a town name) first."
        d = core.fetch_weather(i["zip"], i["country"], i["units"])
        u = "°" + d["units"]
        hilo = f", high {round(d['hi'])}{u} / low {round(d['lo'])}{u}" if d.get("hi") is not None else ""
        return True, f"✓ {d['place']}: {round(d['temp'])}{u}, {d['desc']}{hilo}"
    if what == "stocks":
        syms = core.parse_symbols(i["stocks"])
        kinds = [k for k in i["movers"].split(",") if k]
        if not syms and not kinds:
            return False, "Enter a stock symbol (e.g. AAPL) or tick a quick list."
        lines, ok = [], True
        if syms:
            res = core.STOCKS.fetch_now(syms)
            good = [f"{s} {core.fmt_price(q['price'])}" for s, q in res.items() if not q.get("error")]
            bad = [s for s, q in res.items() if q.get("error") == "unknown symbol"]
            other = [q["error"] for q in res.values() if q.get("error") and q["error"] != "unknown symbol"]
            if good:
                lines.append("✓ " + ", ".join(good))
            if bad:
                lines.append("Not found: " + ", ".join(bad))
            if other:
                lines.append(other[0])
            ok = not bad and not other
        scr = {"gainers": "day_gainers", "losers": "day_losers", "active": "most_actives"}
        rows = {}
        for k in kinds:
            try:
                for sid in (("day_gainers", "day_losers") if k == "movers" else (scr[k],)):
                    if sid not in rows:
                        rows[sid] = core.fetch_screener(sid)
                both = rows.get("day_gainers", []) + rows.get("day_losers", [])
                pick = sorted(both, key=lambda x: -abs(x[2]))[:i["movers_count"]] if k == "movers" \
                    else rows[scr[k]][:i["movers_count"]]
                lines.append(f"✓ {core.MOVER_LISTS[k][0]}: " + ", ".join(f"{s} {p:+.1f}%" for s, _, p in pick))
            except Exception as err:
                ok = False
                lines.append(f"✗ {core.MOVER_LISTS[k][0]}: {err}")
        return ok, "\n".join(lines)
    if what == "calendars":
        urls = core.parse_cal_urls(i["calendars"])
        if not urls:
            return False, "Paste a calendar link first (it starts with https:// or webcal://)."
        now = datetime.datetime.now().astimezone()
        tonight = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        lines, ok = [], True
        for n, u in enumerate(urls, 1):
            try:
                name, events = core.fetch_calendar(u)
                today = [e for e in events if e["start"] < tonight and e["end"] > now]
                nxt = next((e for e in today if not e["all_day"]), None)
                line = f"✓ {name}: {len(today)} event{'s' if len(today) != 1 else ''} left today"
                if nxt:
                    line += f" (next: {nxt['start'].strftime('%H:%M')} {nxt['title']})"
                lines.append(line)
                with core.CALENDARS.lock:
                    core.CALENDARS.data[u] = (time.time(), name, events)
                    core.CALENDARS.errors.pop(u, None)
            except Exception as err:
                ok = False
                lines.append(f"✗ Link {n}: {err}")
        return ok, "\n".join(lines)
    if what == "sports":
        leagues = [k for k in i["sports"].split(",") if k]
        if not leagues:
            return False, "Tick at least one sport first."
        wanted = [w.strip().lower() for w in i["sports_teams"].split(",") if w.strip()]
        lines, ok = [], True
        for lg in leagues:
            try:
                games = [g for g in core.fetch_scores(lg) if core._team_match(g, wanted)]
                n = {st: sum(1 for g in games if g["state"] == st) for st in ("in", "pre", "post")}
                lines.append(f"✓ {core.SPORTS[lg][0]}: {n['in']} live, {n['pre']} upcoming, {n['post']} final")
            except Exception as err:
                ok = False
                lines.append(f"✗ {core.SPORTS[lg][0]}: {err}")
        return ok, "\n".join(lines)
    raise ValueError("unknown check")


def png_of(frame, size, max_px=320):
    img = Image.frombytes("RGB", size, frame)
    scale = max(1, min(max_px // max(1, size[0]), max_px // max(1, size[1])))
    if scale > 1:
        img = img.resize((size[0] * scale, size[1] * scale), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def media_list():
    os.makedirs(MEDIA_DIR, exist_ok=True)
    out = []
    for f in sorted(os.listdir(MEDIA_DIR), key=str.lower):
        p = os.path.join(MEDIA_DIR, f)
        ext = os.path.splitext(f)[1].lower()
        if os.path.isfile(p) and ext in core.IMAGE_EXTS | core.VIDEO_EXTS:
            out.append({"name": f, "size": os.path.getsize(p), "kind": "video" if ext in core.VIDEO_EXTS else "image"})
    return out


MAX_LIST = 1000
_thumbs = {}                                  # (path, mtime) -> png, small cache for folder browsing


def browse(folder="", file=""):
    """A folder's GIFs / videos / pictures and subfolders, for picking one file to stream.
    Only the uploads folder and approved folders (and folders inside them) can be listed."""
    roots = approved_roots()
    os.makedirs(MEDIA_DIR, exist_ok=True)
    if not folder and file and os.path.isabs(file):
        folder = os.path.dirname(file)
    folder = (folder or MEDIA_DIR).strip().strip('"')
    if not core.path_allowed(folder) or not os.path.isdir(folder):
        folder = MEDIA_DIR
    folder = os.path.realpath(folder)
    real_roots = [os.path.realpath(r) for r in roots]
    parent = os.path.dirname(folder)
    up = parent if (os.path.normcase(folder) not in {os.path.normcase(r) for r in real_roots}
                    and core.path_allowed(parent)) else ""
    folders, files = [], []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except OSError:
        entries = []
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if not core.path_allowed(e.path):
                continue
            if e.is_dir():
                folders.append({"name": e.name, "path": e.path})
            elif e.is_file():
                ext = os.path.splitext(e.name)[1].lower()
                if ext in core.IMAGE_EXTS | core.VIDEO_EXTS and not e.name.endswith(".part"):
                    files.append({"name": e.name, "path": e.path,
                                  "kind": "video" if ext in core.VIDEO_EXTS else "image"})
        except OSError:
            pass
    root = next((r for r in real_roots if os.path.normcase(folder) == os.path.normcase(r)
                 or os.path.normcase(folder).startswith(os.path.normcase(r).rstrip("\\/") + os.sep)), real_roots[0])
    return {"dir": folder, "up": up, "root": root, "uploads": os.path.normcase(folder) == os.path.normcase(os.path.realpath(MEDIA_DIR)),
            "roots": [{"path": r, "label": "Uploaded files" if i == 0 else r} for i, r in enumerate(real_roots)],
            "folders": folders[:MAX_LIST], "files": files[:MAX_LIST],
            "more": max(0, len(files) - MAX_LIST)}


def path_thumb(path):
    if not path or not core.path_allowed(path) or not os.path.isfile(path):
        return None
    key = (path, os.path.getmtime(path))
    if key not in _thumbs:
        if len(_thumbs) > 600:
            _thumbs.clear()
        try:
            data = core.load_first_frame(path, (96, 96), "contain")
            _thumbs[key] = png_of(data, (96, 96), 96)
        except Exception:
            _thumbs[key] = None
    return _thumbs[key]


def media_thumb(name):
    p = os.path.join(MEDIA_DIR, os.path.basename(name))
    if not core.path_allowed(p) or not os.path.isfile(p):
        return None
    try:
        data = core.load_first_frame(p, (96, 96), "contain")
    except Exception:
        return None
    return png_of(data, (96, 96), 96)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
CTRL = None
PREVIEWS = PreviewSessions()
PASSWORD = None


class Handler(BaseHTTPRequestHandler):
    server_version = "WLEDStreamer"
    protocol_version = "HTTP/1.1"
    SOCKET_TIMEOUT = 30

    def setup(self):
        super().setup()
        try:
            self.connection.settimeout(self.SOCKET_TIMEOUT)
        except OSError:
            pass

    def log_message(self, fmt, *args):            # quiet; errors still print
        pass

    # ---- helpers ----
    def _send(self, code, body=b"", ctype="application/json", headers=None, close=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        if close:
            self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json_body(self):
        raw_len = self.headers.get("Content-Length")
        try:
            n = int(raw_len) if raw_len is not None else 0
        except ValueError:
            raise ValueError("Invalid Content-Length")
        if n < 0 or n > 1024 * 1024:
            raise ValueError("Request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode() or "{}")

    def _authorized(self):
        if not PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                user_pw = base64.b64decode(h[6:]).decode("utf-8")
                pw = user_pw.split(":", 1)[-1]
                return hmac.compare_digest(pw.encode("utf-8"), PASSWORD.encode("utf-8"))
            except Exception:
                return False
        return False

    def _origin_ok(self, method):
        if method in ("GET", "HEAD"):
            return True
        sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sfs == "cross-site":
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            if origin == "null":
                return False
            host = (self.headers.get("Host") or "").strip().lower()
            parsed = urllib.parse.urlsplit(origin)
            if not host or (parsed.netloc or "").lower() != host:
                return False
        return True

    def _route(self, method):
        if not self._authorized():
            self._send(401, {"error": "password needed"},
                       headers={"WWW-Authenticate": 'Basic realm="WLED Streamer"'}, close=True)
            return
        if not self._origin_ok(method):
            self._send(403, {"error": "cross-origin request blocked"}, close=True)
            return
        url = urllib.parse.urlparse(self.path)
        path, query = url.path, urllib.parse.parse_qs(url.query)
        try:
            for pattern, m_name, fn in ROUTES:
                if m_name != method:
                    continue
                m = re.fullmatch(pattern, path)
                if m:
                    return fn(self, query, *m.groups())
            self._send(404, {"error": "not found"}, close=True)
        except KeyError:
            self._send(404, {"error": "no such receiver"}, close=True)
        except ValueError as err:
            self._send(400, {"error": str(err)}, close=True)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as err:
            import traceback
            traceback.print_exc()
            try:
                self._send(500, {"error": f"{type(err).__name__}: {err}"}, close=True)
            except Exception:
                self.close_connection = True

    def do_GET(self):
        self._route("GET")

    def do_HEAD(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_PATCH(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")

    # ---- pages ----
    def page(self, q):
        with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
            self._send(200, f.read(), "text/html; charset=utf-8")

    def manifest(self, q):
        self._send(200, {"name": "WLED Streamer", "short_name": "Streamer", "start_url": "/", "display": "standalone",
                         "background_color": "#101014", "theme_color": "#101014",
                         "icons": [{"src": "/icon.png", "sizes": "192x192", "type": "image/png"}]},
                   "application/manifest+json")

    def icon(self, q):
        img = make_icon(192)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        self._send(200, buf.getvalue(), "image/png", {"Cache-Control": "max-age=86400"})

    # ---- API: receivers ----
    def api_state(self, q):
        self._send(200, CTRL.state())

    def api_add(self, q):
        r = CTRL.add(self._json_body())
        self._send(200, public_receiver(r))

    def api_update(self, q, rid):
        r = CTRL.update(rid, self._json_body())
        self._send(200, public_receiver(r))

    def api_delete(self, q, rid):
        CTRL.delete(rid)
        self._send(200, {"ok": True})

    def api_start(self, q, rid):
        if CTRL.by_id(rid) is None:
            raise KeyError(rid)
        err = CTRL.start(rid)
        self._send(200 if not err else 400, {"ok": not err, "error": err})

    def api_stop(self, q, rid):
        if CTRL.by_id(rid) is None:
            raise KeyError(rid)
        CTRL.stop(rid)
        self._send(200, {"ok": True})

    def api_start_all(self, q):
        errors = CTRL.start_all()
        self._send(200, {"ok": not errors, "errors": errors})

    def api_stop_all(self, q):
        CTRL.stop_all()
        self._send(200, {"ok": True})

    def api_frame(self, q, rid):
        rt = CTRL.runtime.get(rid)
        if rt is None:
            raise KeyError(rid)
        frame, size = rt.latest_frame, rt.frame_size
        if not rt.streamer or frame is None or not size:
            self._send(204)
            return
        self._send(200, png_of(frame, size), "image/png")

    def api_wled_info(self, q):
        host = (q.get("host") or [""])[0].strip()
        if not host:
            raise ValueError("Enter an IP address first.")
        try:
            res = core.probe_device(host)
        except Exception as err:
            self._send(200, {"ok": False, "error": f"Can't reach {host}: {err}"})
            return
        self._send(200, res)

    def api_youtube_check(self, q):
        """Title / length / live for a YouTube link (fetches yt-dlp the first time)."""
        url = str(self._json_body().get("url") or "").strip()
        if not re.match(r"https?://", url):
            self._send(200, {"ok": False, "error": "Paste a link starting with https://"})
            return
        try:
            info = core.youtube_lookup(url)
        except Exception as err:
            self._send(200, {"ok": False, "error": core._yt_error(err)})
            return
        self._send(200, dict(info, ok=True, ytdlp=core.ytdlp_version()))

    def api_youtube_update(self, q):
        """Download the newest yt-dlp into the data folder."""
        old = core.ytdlp_version()
        try:
            new = core.ytdlp_update()
        except Exception as err:
            self._send(200, {"ok": False, "error": f"Update failed: {err}"})
            return
        self._send(200, {"ok": True, "version": new, "previous": old})

    def api_info_options(self, q):
        """What the phone page needs to draw the clock / weather / stocks settings."""
        self._send(200, {"defaults": core.INFO_DEFAULTS,
                         "sports": [{"key": k, "name": v[0]} for k, v in core.SPORTS.items()],
                         "movers": [{"key": k, "name": v[0]} for k, v in core.MOVER_LISTS.items()],
                         "cube": core.CUBE_CHOICES})

    def api_info_check(self, q):
        d = self._json_body()
        try:
            ok, text = check_info(str(d.get("what")), resolve_calendars(d.get("info") or {}))
        except Exception as err:
            ok, text = False, f"✗ {err}"
        self._send(200, {"ok": ok, "text": text})

    def api_info_preview(self, q):
        d = self._json_body()
        cube = d.get("layout") == "triumvirate"
        size = core.TRI_CANVAS if cube else core.parse_size(d.get("size") or "64x32")
        gen = InfoPreview(resolve_calendars(d.get("info") or {}), size, cube, d.get("mode") == "strip")
        sid = PREVIEWS.create(None, None, size, gen=gen)
        self._send(200, {"id": sid})

    def api_folder_check(self, q):
        d = self._json_body()
        folder = str(d.get("folder") or "").strip().strip('"') or MEDIA_DIR
        if not core.path_allowed(folder):               # says nothing about whether it exists
            self._send(200, {"ok": False, "error": NOT_APPROVED.format(folder)})
            return
        if not os.path.isdir(folder):
            self._send(200, {"ok": False, "error": f"The server can't find the folder {folder}"})
            return
        files = core.folder_files(folder, bool(d.get("subfolders")))
        self._send(200, {"ok": bool(files), "folder": folder, "count": len(files),
                         "gifs": sum(1 for f in files if f.lower().endswith(".gif")),
                         "first": [os.path.basename(f) for f in files[:5]]})

    def api_moonlight_setup(self, q):
        """Create/fix the stream layer on a MoonLight device (saved there, left switched off)."""
        d = self._json_body()
        host = str(d.get("host") or "").strip()
        layer = str(d.get("layer") or "").strip()
        if not host or not layer:
            raise ValueError("Enter the IP address and the stream layer name first.")
        mapped_by = core.receive_mapping({"layout": d.get("layout")})
        try:
            core.ml_setup_stream_layer(host, layer, mapped_by)
            res = core.probe_device(host)
        except Exception as err:
            self._send(200, {"ok": False, "error": f"MoonLight setup failed: {err}"})
            return
        res["mapped_by"] = mapped_by
        self._send(200, res)

    # ---- API: animations ----
    def api_animations(self, q):
        self._send(200, animations_json())

    def api_preview_new(self, q):
        d = self._json_body()
        mapper = None
        if d.get("layout") == "triumvirate":
            r = core.normalize_receiver({"layout": "triumvirate", "tri_panels": d.get("tri_panels")})
            size, mapper = core.TRI_CANVAS, core.get_mapper(r)
        else:
            size = core.parse_size(d.get("size") or "128x128")
        sid = PREVIEWS.create(d.get("animation") or "plasma.py", d.get("params") or {}, size, mapper)
        self._send(200, {"id": sid})

    def api_preview_frame(self, q, sid):
        res = PREVIEWS.frame(sid)
        if res is None:
            self._send(404, {"error": "preview expired"})
            return
        data, size, err = res
        headers = {"X-Preview-Error": urllib.parse.quote(err[:300])} if err else None
        self._send(200, png_of(data, size), "image/png", headers=headers)

    def api_preview_drop(self, q, sid):
        PREVIEWS.drop(sid)
        self._send(200, {"ok": True})

    # ---- API: media ----
    def api_media(self, q):
        self._send(200, media_list())

    def api_browse(self, q):
        self._send(200, browse((q.get("dir") or [""])[0], (q.get("file") or [""])[0]))

    def api_thumb(self, q):
        png = path_thumb((q.get("path") or [""])[0])
        if png is None:
            self._send(404, {"error": "no preview"})
        else:
            self._send(200, png, "image/png", {"Cache-Control": "max-age=300"})

    def api_media_upload(self, q):
        name = os.path.basename((q.get("name") or [""])[0])
        name = SAFE_NAME.sub("_", name).strip(" .")
        ext = os.path.splitext(name)[1].lower()
        if not name or ext not in core.IMAGE_EXTS | core.VIDEO_EXTS:
            raise ValueError("Upload a GIF, image or video file.")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Invalid Content-Length.")
        if n <= 0 or n > MAX_UPLOAD:
            raise ValueError("File is empty or too big (1 GB max).")
        os.makedirs(MEDIA_DIR, exist_ok=True)
        dest = os.path.join(MEDIA_DIR, name)
        tmp = f"{dest}.{uuid.uuid4().hex[:8]}.part"
        left = n
        try:
            with open(tmp, "wb") as f:
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:
                raise ValueError("Upload was cut off.")
            os.replace(tmp, dest)
        except BaseException:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise
        self._send(200, {"ok": True, "name": name, "path": dest})

    def api_media_thumb(self, q, name):
        png = media_thumb(urllib.parse.unquote(name))
        if png is None:
            self._send(404, {"error": "no preview"})
        else:
            self._send(200, png, "image/png", {"Cache-Control": "max-age=300"})

    def api_media_delete(self, q, name):
        name = os.path.basename(urllib.parse.unquote(name))
        p = os.path.join(MEDIA_DIR, name)
        in_use = [r["name"] for r in CTRL.receivers if os.path.abspath(r["file"] or "") == os.path.abspath(p)]
        if in_use:
            raise ValueError("In use by: " + ", ".join(in_use))
        if os.path.isfile(p):
            os.remove(p)
        self._send(200, {"ok": True})


ID = r"([0-9a-f]{6,32})"
ROUTES = [
    (r"/", "GET", Handler.page),
    (r"/index\.html", "GET", Handler.page),
    (r"/manifest\.json", "GET", Handler.manifest),
    (r"/icon\.png", "GET", Handler.icon),
    (r"/api/state", "GET", Handler.api_state),
    (r"/api/receivers", "POST", Handler.api_add),
    (r"/api/receivers/" + ID, "PUT", Handler.api_update),
    (r"/api/receivers/" + ID, "DELETE", Handler.api_delete),
    (r"/api/receivers/" + ID + r"/start", "POST", Handler.api_start),
    (r"/api/receivers/" + ID + r"/stop", "POST", Handler.api_stop),
    (r"/api/receivers/" + ID + r"/frame\.png", "GET", Handler.api_frame),
    (r"/api/start_all", "POST", Handler.api_start_all),
    (r"/api/stop_all", "POST", Handler.api_stop_all),
    (r"/api/wled_info", "GET", Handler.api_wled_info),
    (r"/api/moonlight_setup", "POST", Handler.api_moonlight_setup),
    (r"/api/youtube/check", "POST", Handler.api_youtube_check),
    (r"/api/info/options", "GET", Handler.api_info_options),
    (r"/api/info/check", "POST", Handler.api_info_check),
    (r"/api/info/preview", "POST", Handler.api_info_preview),
    (r"/api/folder/check", "POST", Handler.api_folder_check),
    (r"/api/youtube/update", "POST", Handler.api_youtube_update),
    (r"/api/animations", "GET", Handler.api_animations),
    (r"/api/preview", "POST", Handler.api_preview_new),
    (r"/api/preview/([0-9a-f]+)\.png", "GET", Handler.api_preview_frame),
    (r"/api/preview/([0-9a-f]+)", "DELETE", Handler.api_preview_drop),
    (r"/api/media", "GET", Handler.api_media),
    (r"/api/browse", "GET", Handler.api_browse),
    (r"/api/thumb\.png", "GET", Handler.api_thumb),
    (r"/api/media", "POST", Handler.api_media_upload),
    (r"/api/media/([^/]+)/thumb\.png", "GET", Handler.api_media_thumb),
    (r"/api/media/([^/]+)", "DELETE", Handler.api_media_delete),
]


def make_icon(px):
    """The LED-grid icon, for the phone's home screen."""
    from PIL import ImageDraw
    img = Image.new("RGB", (px, px), (16, 16, 20))
    d = ImageDraw.Draw(img)
    lit = [(255, 60, 60), (255, 160, 0), (255, 230, 0), (60, 220, 80),
           (0, 200, 255), (70, 110, 255), (170, 80, 255), (255, 80, 200)]
    step = px / 5
    r = step * 0.36
    for row in range(4):
        for col in range(4):
            cx, cy = step * (col + 1), step * (row + 1)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=lit[(row + col) % len(lit)])
    return img


def lan_addresses():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def _popup(text, error=False):
    """A Windows message box - the only way a windowless .exe can say anything when double-clicked."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "WLED Streamer server", 0x10 if error else 0x40)
    except Exception:
        pass


def main():
    # double-clicked windowless .exe (the installed service runs with --log and never shows boxes)
    interactive = sys.stdout is None and "--log" not in sys.argv
    try:
        return _main(interactive)
    except SystemExit:
        raise
    except Exception:
        import traceback
        text = traceback.format_exc()
        print(text, flush=True)
        if interactive:
            _popup("The server couldn't start:\n\n" + text[-1500:], error=True)
        return 1


def _read_password_file(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        pw = f.read().rstrip("\r\n")
    if not pw:
        raise ValueError(f"Password file is empty: {path}")
    return pw


def _main(interactive):
    global CTRL, PASSWORD
    ap = argparse.ArgumentParser(description="WLED Streamer web server")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")
    ap.add_argument("--password", default=os.environ.get("WLEDSTREAMER_PASSWORD") or None,
                    help="ask for this password in the browser (user name: anything)")
    ap.add_argument("--password-file", default=None,
                    help="read the browser password from a protected file instead of the command line")
    ap.add_argument("--data", help="folder for settings, media and your animations")
    ap.add_argument("--log", action="store_true", help="write messages to server.log in the data folder "
                                                     "(for running in the background with no console)")
    args = ap.parse_args()
    PASSWORD = _read_password_file(args.password_file) if args.password_file else args.password
    if args.log or sys.stdout is None:          # pythonw / a windowless .exe has no console at all
        os.makedirs(core.SETTINGS_DIR, exist_ok=True)
        log_path = os.path.join(core.SETTINGS_DIR, "server.log")
        try:
            if os.path.getsize(log_path) > 2 * 1024 * 1024:     # keep it small
                os.replace(log_path, log_path + ".old")
        except OSError:
            pass
        sys.stdout = sys.stderr = open(log_path, "a", buffering=1, encoding="utf-8")
        print(f"\n--- started {time.strftime('%Y-%m-%d %H:%M:%S')} ---", flush=True)

    os.makedirs(MEDIA_DIR, exist_ok=True)
    ips = lan_addresses() or ["<this-computer's-IP>"]
    try:
        srv = ThreadingHTTPServer((args.bind, args.port), Handler)
    except OSError as err:
        msg = (f"Can't start: port {args.port} is already in use ({err.strerror or err}).\n\n"
               f"If you installed the server with install_server.ps1, it's already running - "
               f"open http://{ips[0]}:{args.port} on your phone.\n\n"
               f"To run a second copy, start it with another port, e.g.  WLEDStreamerServer.exe --port 8081")
        print(msg, flush=True)
        if interactive:
            _popup(msg, error=True)
        return 1
    srv.daemon_threads = True
    CTRL = Controller()
    CTRL.run_background()

    def shutdown(*_):
        print("Stopping streams…", flush=True)
        threading.Thread(target=srv.shutdown, daemon=True).start()
    for sig in (signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGBREAK", None)):
        if sig is not None:
            try:
                signal.signal(sig, shutdown)
            except (ValueError, OSError):
                pass

    print(f"WLED Streamer server - data in {core.SETTINGS_DIR}", flush=True)
    for ip in ips:
        print(f"  Open  http://{ip}:{args.port}  on your phone", flush=True)
    if interactive:
        threading.Thread(target=_popup, daemon=True, args=(
            f"WLED Streamer server is running.\n\nOpen  http://{ips[0]}:{args.port}  on your phone "
            f"(or http://localhost:{args.port} on this PC).\n\n"
            f"It has no window - it keeps running in the background until you sign out or end "
            f"\"WLEDStreamerServer.exe\" in Task Manager. Settings are in {core.SETTINGS_DIR}.\n\n"
            f"For an always-on server that starts with Windows, use install_server.ps1 instead.",)).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        CTRL.shutdown()
        srv.server_close()
        print("Stopped.", flush=True)


if __name__ == "__main__":
    sys.exit(main())
