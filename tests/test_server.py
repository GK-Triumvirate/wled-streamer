"""HTTP API, security, and controller lifecycle tests for wled_server and web/index.html."""
import base64
import http.client
import json
import os
import re
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

import wled_core as core
import wled_server as srv_mod


@pytest.fixture()
def server_env(tmp_path, monkeypatch):
    """Run an isolated wled_server instance on an ephemeral localhost port."""
    data_dir = tmp_path / "data"
    media_dir = data_dir / "media"
    allowed_file = data_dir / "allowed_folders.txt"
    data_dir.mkdir()
    media_dir.mkdir()

    monkeypatch.setattr(core, "SETTINGS_DIR", str(data_dir))
    monkeypatch.setattr(core, "SETTINGS_FILE", str(data_dir / "settings.json"))
    monkeypatch.setattr(srv_mod, "MEDIA_DIR", str(media_dir))
    monkeypatch.setattr(core, "FOLDER_DEFAULT", str(media_dir))
    monkeypatch.setattr(srv_mod, "ALLOWED_FILE", str(allowed_file))
    monkeypatch.setattr(srv_mod, "_allowed", {"mtime": None, "roots": []})
    monkeypatch.setattr(srv_mod, "_thumbs", {})
    monkeypatch.setattr(srv_mod, "PASSWORD", None)
    monkeypatch.setattr(srv_mod, "PREVIEWS", srv_mod.PreviewSessions())

    ctrl = srv_mod.Controller()
    monkeypatch.setattr(srv_mod, "CTRL", ctrl)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv_mod.Handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield {"port": port, "ctrl": ctrl, "data_dir": data_dir, "media_dir": media_dir, "tmp_path": tmp_path}
    finally:
        ctrl.shutdown()
        httpd.shutdown()
        httpd.server_close()


def _req(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = dict(headers or {})
    if isinstance(body, (dict, list)):
        raw = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        raw = body.encode("utf-8")
    else:
        raw = body
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    status, resp_headers = resp.status, dict(resp.getheaders())
    conn.close()
    return status, resp_headers, data


def _make_gif_bytes():
    import io
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (0, 200, 100)).save(buf, format="GIF")
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# P1 RCE Regression: uploaded fake GIF must NEVER execute as Python
# --------------------------------------------------------------------------- #
def test_rce_fake_gif_upload_blocked_in_preview_and_receiver(server_env):
    port = server_env["port"]
    marker = server_env["tmp_path"] / "rce_executed.txt"
    payload = f"open({str(marker)!r}, 'w').write('owned')\n".encode("utf-8")

    st, _, raw = _req(port, "POST", "/api/media?name=evil.gif", body=payload)
    assert st == 200
    uploaded_path = json.loads(raw)["path"]
    assert os.path.isfile(uploaded_path)

    # 1) Attempting to preview the uploaded file as an animation must be rejected.
    st, _, raw = _req(port, "POST", "/api/preview", body={"animation": uploaded_path, "size": "16x16"})
    assert st == 400
    assert not marker.exists()

    # 2) Attempting to save a receiver pointing animation at the uploaded path must be rejected.
    st, _, raw = _req(port, "POST", "/api/receivers", body={
        "name": "Evil", "host": "127.0.0.1", "source": "animation", "animation": uploaded_path,
    })
    assert st == 400
    assert not marker.exists()

    # 3) A legitimate built-in animation preview still works end-to-end.
    st, _, raw = _req(port, "POST", "/api/preview", body={"animation": "plasma.py", "size": "16x16"})
    assert st == 200
    sid = json.loads(raw)["id"]
    st, hdrs, png = _req(port, "GET", f"/api/preview/{sid}.png")
    assert st == 200
    assert png.startswith(b"\x89PNG")
    st, _, _ = _req(port, "DELETE", f"/api/preview/{sid}")
    assert st == 200
    st, _, _ = _req(port, "GET", f"/api/preview/{sid}.png")
    assert st == 404


# --------------------------------------------------------------------------- #
# Auth (ASCII & UTF-8), CSRF Origin checks, negative Content-Length
# --------------------------------------------------------------------------- #
def test_basic_auth_utf8_and_password_file(server_env, monkeypatch):
    port = server_env["port"]
    pw = "pässwörd-🔥"
    pw_file = server_env["data_dir"] / "password.txt"
    pw_file.write_text(pw + "\n", encoding="utf-8")
    assert srv_mod._read_password_file(str(pw_file)) == pw

    monkeypatch.setattr(srv_mod, "PASSWORD", pw)
    st, _, _ = _req(port, "GET", "/api/state")
    assert st == 401

    bad_hdr = {"Authorization": "Basic " + base64.b64encode("admin:wrong".encode("utf-8")).decode("ascii")}
    st, _, _ = _req(port, "GET", "/api/state", headers=bad_hdr)
    assert st == 401

    ok_hdr = {"Authorization": "Basic " + base64.b64encode(f"admin:{pw}".encode("utf-8")).decode("ascii")}
    st, _, raw = _req(port, "GET", "/api/state", headers=ok_hdr)
    assert st == 200
    assert "receivers" in json.loads(raw)


def test_csrf_origin_and_sec_fetch_site_block_cross_origin_writes(server_env):
    port = server_env["port"]

    st, _, _ = _req(port, "POST", "/api/receivers",
                    body={"name": "Bad", "host": "127.0.0.1"},
                    headers={"Origin": "http://evil.example"})
    assert st == 403

    st, _, _ = _req(port, "POST", "/api/receivers",
                    body={"name": "Bad2", "host": "127.0.0.1"},
                    headers={"Sec-Fetch-Site": "cross-site"})
    assert st == 403

    # Same-origin browser request succeeds.
    st, _, _ = _req(port, "POST", "/api/receivers",
                    body={"name": "Good", "host": "127.0.0.1"},
                    headers={"Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"})
    assert st == 200


def test_negative_content_length_rejected(server_env):
    port = server_env["port"]
    st, _, _ = _req(port, "POST", "/api/receivers", body=b"", headers={"Content-Length": "-5"})
    assert st == 400


# --------------------------------------------------------------------------- #
# Concurrent uploads & symlink containment
# --------------------------------------------------------------------------- #
def test_concurrent_same_name_uploads_leave_no_part_files(server_env):
    port = server_env["port"]
    gif = _make_gif_bytes()
    results = []

    def upload():
        st, _, _ = _req(port, "POST", "/api/media?name=shared.gif", body=gif)
        results.append(st)

    threads = [threading.Thread(target=upload) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert results == [200, 200, 200, 200]
    assert (server_env["media_dir"] / "shared.gif").read_bytes() == gif
    assert list(server_env["media_dir"].glob("*.part")) == []


def test_browse_and_thumbs_block_symlinks_outside_approved_roots(server_env):
    outside = server_env["tmp_path"] / "outside"
    outside.mkdir()
    secret = outside / "secret.gif"
    secret.write_bytes(_make_gif_bytes())
    link = server_env["media_dir"] / "link.gif"
    link.symlink_to(secret)

    listing = srv_mod.browse()
    assert all(f["name"] != "link.gif" for f in listing["files"])
    assert srv_mod.media_thumb("link.gif") is None
    assert srv_mod.path_thumb(str(link)) is None


# --------------------------------------------------------------------------- #
# Brightness race, lifecycle ordering, and schedule retry
# --------------------------------------------------------------------------- #
def test_live_brightness_update_does_not_kill_streamer(server_env, monkeypatch):
    ctrl = server_env["ctrl"]
    r = ctrl.add({"name": "Panel", "host": "127.0.0.1", "source": "animation", "animation": "plasma.py", "size": "16x16"})
    monkeypatch.setattr(core, "wled_post_state", lambda *a, **kw: None)

    assert ctrl.start(r["id"]) is None
    try:
        for b in range(10, 100, 5):
            ctrl.update(r["id"], {"brightness": b})
        rt = ctrl.runtime[r["id"]]
        assert rt.streamer is not None and rt.streamer.is_alive()
        assert rt.streamer.error is None
    finally:
        ctrl.stop(r["id"], release=False)


def test_update_host_and_stream_layer_release_old_device_and_avoid_stale_stop(server_env, monkeypatch):
    ctrl = server_env["ctrl"]
    events = []
    monkeypatch.setattr(core, "wled_post_state", lambda host, state, **kw: events.append(("wled", host, state)))
    monkeypatch.setattr(core, "ml_switch_to_stream", lambda host, s, e: events.append(("ml_on", host, s, e)))
    monkeypatch.setattr(core, "ml_switch_to_effects", lambda host, s, e: events.append(("ml_off", host, s, e)))

    r = ctrl.add({
        "name": "Cube", "host": "127.0.0.1:8080", "device": "moonlight",
        "ml_stream_layer": "StreamA", "ml_effects_layer": "Layer",
        "source": "animation", "animation": "plasma.py", "size": "16x16",
    })
    assert ctrl.start(r["id"]) is None
    time.sleep(0.1)

    # Change ml_stream_layer on the SAME host: StreamA must be released BEFORE StreamB starts.
    ctrl.update(r["id"], {"ml_stream_layer": "StreamB"})
    time.sleep(0.1)
    off_idx = next(i for i, ev in enumerate(events) if ev == ("ml_off", "127.0.0.1:8080", "StreamA", "Layer"))
    on_b_idx = next(i for i, ev in enumerate(events) if ev == ("ml_on", "127.0.0.1:8080", "StreamB", "Layer"))
    assert off_idx < on_b_idx

    # Change host: old host must be released.
    ctrl.update(r["id"], {"host": "127.0.0.2:8080"})
    time.sleep(0.15)
    assert ("ml_off", "127.0.0.1:8080", "StreamB", "Layer") in events

    ctrl.stop(r["id"], release=False)


def test_failed_scheduled_start_retries(server_env, monkeypatch):
    ctrl = server_env["ctrl"]
    r = ctrl.add({
        "name": "Sched", "host": "", "source": "animation", "animation": "plasma.py", "size": "16x16",
        "schedule_enabled": True, "on_time": "00:00", "off_time": "00:00", "days": [True] * 7,
    })
    # First check fails because host is empty -> schedule_was_active stays None and retry is scheduled.
    ctrl.check_schedules()
    rt = ctrl.runtime[r["id"]]
    assert rt.schedule_was_active is None
    assert rt.schedule_retry_at > 0

    # Fix host and advance retry deadline -> next schedule check starts cleanly.
    r["host"] = "127.0.0.1"
    rt.schedule_retry_at = 0.0
    monkeypatch.setattr(core, "wled_post_state", lambda *a, **kw: None)
    ctrl.check_schedules()
    try:
        assert rt.schedule_was_active is True
        assert rt.streamer is not None and rt.streamer.is_alive()
    finally:
        ctrl.stop(r["id"], release=False)


def test_web_index_has_no_raw_slider_innerhtml_and_counts_calendars_by_line():
    html = Path("web/index.html").read_text(encoding="utf-8")
    assert 'value="${v}"' not in html
    assert 'value="${inf[k]}"' not in html
    assert r'split(/\r?\n/)' in html


def test_csrf_rejection_closes_connection_preventing_request_smuggling(server_env, monkeypatch):
    import socket as sock_mod
    port = server_env["port"]
    stopped = []
    monkeypatch.setattr(server_env["ctrl"], "stop_all", lambda: stopped.append(True))

    smuggled = b"POST /api/stop_all HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n"
    raw_req = (
        f"POST /api/receivers HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Origin: http://evil.example\r\n"
        f"Content-Length: {len(smuggled)}\r\n"
        f"\r\n"
    ).encode("ascii") + smuggled

    with sock_mod.create_connection(("127.0.0.1", port), timeout=3) as s:
        s.sendall(raw_req)
        chunks = []
        while True:
            b = s.recv(4096)
            if not b:
                break
            chunks.append(b)
    resp = b"".join(chunks)
    assert resp.startswith(b"HTTP/1.1 403 ")
    assert b"Connection: close" in resp
    assert stopped == []


def test_empty_password_file_rejected_and_spaces_preserved(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_text("\r\n", encoding="utf-8")
    with pytest.raises(ValueError):
        srv_mod._read_password_file(str(empty))

    spaced = tmp_path / "spaced.txt"
    spaced.write_text("  my secret  \n", encoding="utf-8")
    assert srv_mod._read_password_file(str(spaced)) == "  my secret  "


def test_stop_cancels_pending_start_during_slow_source_open(server_env, monkeypatch):
    ctrl = server_env["ctrl"]
    r = ctrl.add({"name": "Slow", "host": "127.0.0.1", "source": "animation", "animation": "plasma.py", "size": "16x16"})
    entered = threading.Event()
    proceed = threading.Event()

    def slow_open(rec, size):
        entered.set()
        proceed.wait(timeout=3)
        return [(bytes(16 * 16 * 3), 0.1)]

    monkeypatch.setattr(core, "open_receiver_source", slow_open)
    monkeypatch.setattr(core, "wled_post_state", lambda *a, **kw: None)

    t = threading.Thread(target=ctrl.start, args=(r["id"],), daemon=True)
    t.start()
    assert entered.wait(timeout=2)

    # Stop while source is still opening -> must invalidate pending start.
    ctrl.stop(r["id"])
    proceed.set()
    t.join(timeout=2)
    rt = ctrl.runtime[r["id"]]
    assert rt.streamer is None
    assert not rt.starting


def test_crashed_worker_triggers_device_release(server_env, monkeypatch):
    ctrl = server_env["ctrl"]
    released = []
    monkeypatch.setattr(core, "wled_post_state", lambda *a, **kw: None)
    monkeypatch.setattr(core, "ml_switch_to_stream", lambda *a, **kw: None)
    monkeypatch.setattr(core, "ml_switch_to_effects", lambda h, s, e: released.append((h, s, e)))

    class CrashSource:
        def __iter__(self):
            raise RuntimeError("codec crash")

    monkeypatch.setattr(core, "open_receiver_source", lambda rec, size: CrashSource())
    r = ctrl.add({
        "name": "Cube", "host": "127.0.0.1:8080", "device": "moonlight",
        "ml_stream_layer": "Stream", "ml_effects_layer": "Layer",
    })
    assert ctrl.start(r["id"]) is None
    time.sleep(0.15)
    st = ctrl.status_of(r)
    time.sleep(0.15)
    assert st["state"] == "error"
    assert "codec crash" in st["text"]
    assert ("127.0.0.1:8080", "Stream", "Layer") in released


def test_failed_save_does_not_stop_live_receiver_or_add_duplicate(server_env, monkeypatch):
    ctrl = server_env["ctrl"]
    monkeypatch.setattr(core, "wled_post_state", lambda *a, **kw: None)
    r = ctrl.add({"name": "Panel", "host": "127.0.0.1", "source": "animation", "animation": "plasma.py", "size": "16x16"})
    assert ctrl.start(r["id"]) is None
    try:
        def fail_write(s, raise_error=False):
            if raise_error:
                raise OSError("disk full")
            return False

        monkeypatch.setattr(core, "write_settings", fail_write)
        with pytest.raises(OSError):
            ctrl.add({"name": "Dup", "host": "127.0.0.2"})
        assert len(ctrl.receivers) == 1

        with pytest.raises(OSError):
            ctrl.update(r["id"], {"host": "127.0.0.9"})
        # Live stream must still be running on the original host.
        assert r["host"] == "127.0.0.1"
        assert ctrl.runtime[r["id"]].streamer is not None and ctrl.runtime[r["id"]].streamer.is_alive()
    finally:
        ctrl.stop(r["id"], release=False)


def test_edit_brightness_allowed_when_saved_animation_missing(server_env):
    ctrl = server_env["ctrl"]
    # Simulate a receiver loaded from settings.json referencing an optional pack script not installed here.
    rec = core.normalize_receiver({
        "name": "Cube", "host": "127.0.0.1", "source": "animation", "animation": "animartrix_demo.py",
    })
    ctrl.receivers.append(rec)
    ctrl.runtime[rec["id"]] = core.Runtime()

    updated = ctrl.update(rec["id"], {"brightness": 55})
    assert updated["brightness"] == 55


def test_api_state_exposes_live_stats_and_pacing_updates_apply_live(server_env, monkeypatch):
    port = server_env["port"]
    ctrl = server_env["ctrl"]
    monkeypatch.setattr(core, "wled_post_state", lambda *a, **kw: None)

    r = ctrl.add({
        "name": "Test Cube", "host": "127.0.0.1", "source": "animation",
        "animation": "plasma.py", "size": "32x32", "max_fps": 20, "ddp_pace_us": 200,
    })
    assert ctrl.start(r["id"]) is None
    try:
        orig_streamer = ctrl.runtime[r["id"]].streamer
        time.sleep(0.18)
        st_code, _, raw = _req(port, "GET", "/api/state")
        assert st_code == 200
        rec = json.loads(raw)["receivers"][0]
        assert rec["stats"] is not None
        assert rec["stats"]["fps"] > 0
        assert rec["stats"]["kbps"] > 0
        assert rec["stats"]["pps"] > 0

        # Updating max_fps and ddp_pace_us must apply live without restarting the Streamer.
        st_code, _, raw = _req(port, "PUT", f"/api/receivers/{r['id']}",
                               body={"max_fps": 12, "ddp_pace_us": 500})
        assert st_code == 200
        upd = json.loads(raw)
        assert upd["max_fps"] == 12
        assert upd["ddp_pace_us"] == 500
        assert ctrl.runtime[r["id"]].streamer is orig_streamer
        assert orig_streamer.is_alive()
    finally:
        ctrl.stop(r["id"], release=False)
