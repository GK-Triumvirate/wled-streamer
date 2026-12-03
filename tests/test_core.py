"""Unit and integration tests for wled_core and animations/scripting."""
import datetime as dt
import json
import os
import socket
import struct
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import wled_core as core


# --------------------------------------------------------------------------- #
# Hosts, sizes, normalization, schedules
# --------------------------------------------------------------------------- #
def test_http_host_and_ddp_host():
    assert core.http_host("192.168.40.86") == "192.168.40.86"
    assert core.http_host("192.168.40.106:8080") == "192.168.40.106:8080"
    assert core.http_host("http://192.168.40.106:8080/") == "192.168.40.106:8080"
    assert core.http_host("https://panel.local:8080/api/state") == "panel.local:8080"
    assert core.ddp_host("http://192.168.40.106:8080/") == "192.168.40.106"
    assert core.ddp_host("192.168.40.94:8080") == "192.168.40.94"
    with pytest.raises(ValueError):
        core.http_host("user@192.168.40.86")
    with pytest.raises(ValueError):
        core.http_host("192.168.40.86 bad")


def test_parse_size():
    assert core.parse_size("128x128") == (128, 128)
    assert core.parse_size(" 64 X 32 ") == (64, 32)
    assert core.parse_size("256x256") == (256, 256)
    for bad in ("0x10", "-5x10", "300x300", "128", "abc"):
        with pytest.raises(ValueError):
            core.parse_size(bad)


def test_normalize_receiver():
    r = core.normalize_receiver({
        "host": "http://192.168.40.106:8080/",
        "brightness": 250,
        "source": "bluesky",
        "device": "moonlight",
        "layout": "triumvirate",
    }, index=2)
    assert r["host"] == "192.168.40.106:8080"
    assert r["brightness"] == 100
    assert r["source"] == "info"
    assert r["name"] == "Receiver 3"
    assert len(r["days"]) == 7
    assert core.canvas_size(r) == core.TRI_CANVAS


def test_in_schedule_day_overnight_and_allday():
    # Monday = 0, Tuesday = 1
    mon_20 = dt.datetime(2026, 12, 7, 20, 0)
    mon_23 = dt.datetime(2026, 12, 7, 23, 30)
    tue_01 = dt.datetime(2026, 12, 8, 1, 0)
    tue_03 = dt.datetime(2026, 12, 8, 3, 0)
    only_mon = [True, False, False, False, False, False, False]

    assert core.in_schedule(mon_20, dt.time(18, 0), dt.time(23, 0), only_mon)
    assert not core.in_schedule(mon_23, dt.time(18, 0), dt.time(23, 0), only_mon)

    # Overnight 22:00 -> 02:00 starting Monday covers Tuesday 01:00 but not 03:00
    assert core.in_schedule(mon_23, dt.time(22, 0), dt.time(2, 0), only_mon)
    assert core.in_schedule(tue_01, dt.time(22, 0), dt.time(2, 0), only_mon)
    assert not core.in_schedule(tue_03, dt.time(22, 0), dt.time(2, 0), only_mon)

    # All-day (on == off)
    assert core.in_schedule(mon_20, dt.time(0, 0), dt.time(0, 0), only_mon)
    assert not core.in_schedule(tue_01, dt.time(0, 0), dt.time(0, 0), only_mon)


# --------------------------------------------------------------------------- #
# DDP packetization & Triumvirate cube mapping
# --------------------------------------------------------------------------- #
def test_ddp_packets_offsets_push_and_per_datagram_sequence():
    frame = bytes(128 * 128 * 3)  # 49,152 bytes -> 35 DDP packets
    pkts = list(core.ddp_packets(frame, seq=1))
    assert len(pkts) == 35

    expected_offset = 0
    expected_seq = 1
    for idx, pkt in enumerate(pkts):
        flags, seq, dtype, did, offset, length = struct.unpack("!BBBBLH", pkt[:10])
        assert offset == expected_offset
        assert length == len(pkt) - 10
        assert seq == expected_seq
        assert dtype == core.DDP_TYPE_RGB8
        assert did == core.DDP_ID_DISPLAY
        is_last = idx == len(pkts) - 1
        assert bool(flags & core.DDP_FLAG_PUSH) is is_last
        expected_offset += length
        expected_seq = expected_seq % 15 + 1

    assert expected_offset == len(frame)


def test_triumvirate_mapper_geometry_and_mask():
    mapper = core.TriumvirateMapper([[1, 3], [0, 0], [2, 2]])
    assert mapper.leds == 192 * 64
    canvas = np.full((128, 128, 3), 200, dtype=np.uint8).tobytes()
    wired = mapper.to_wiring(canvas)
    assert len(wired) == 192 * 64 * 3

    masked = np.frombuffer(mapper.masked(canvas), dtype=np.uint8).reshape(128, 128, 3)
    # Corners of the 128x128 square lie outside the cube's hexagon and stay black.
    assert tuple(masked[0, 0]) == (0, 0, 0)
    assert tuple(masked[0, 127]) == (0, 0, 0)
    assert tuple(masked[127, 0]) == (0, 0, 0)
    assert tuple(masked[127, 127]) == (0, 0, 0)
    # Center pixel lies inside the hexagon.
    assert tuple(masked[64, 64]) == (200, 200, 200)


# --------------------------------------------------------------------------- #
# Path containment & thumbnails
# --------------------------------------------------------------------------- #
def test_path_allowed_blocks_traversal_and_symlink_escape(tmp_path, monkeypatch):
    approved = tmp_path / "approved"
    outside = tmp_path / "outside"
    approved.mkdir()
    outside.mkdir()
    good = approved / "ok.gif"
    secret = outside / "secret.gif"
    good.write_bytes(b"GIF89a")
    secret.write_bytes(b"GIF89a")
    escape = approved / "escape.gif"
    escape.symlink_to(secret)

    monkeypatch.setattr(core, "FOLDER_ROOTS", lambda: [str(approved)])
    assert core.path_allowed(str(good))
    assert not core.path_allowed(str(secret))
    assert not core.path_allowed(str(approved / ".." / "outside" / "secret.gif"))
    assert not core.path_allowed(str(escape))


def test_load_first_frame_reads_only_first_frame_of_gif(tmp_path):
    gif = tmp_path / "anim.gif"
    f0 = Image.new("RGB", (16, 16), (255, 0, 0))
    f1 = Image.new("RGB", (16, 16), (0, 255, 0))
    f0.save(gif, save_all=True, append_images=[f1], duration=100, loop=0)

    raw = core.load_first_frame(str(gif), (8, 8), "contain")
    assert len(raw) == 8 * 8 * 3
    px = np.frombuffer(raw, dtype=np.uint8).reshape(8, 8, 3)
    assert int(px[4, 4, 0]) > 200 and int(px[4, 4, 1]) < 20


# --------------------------------------------------------------------------- #
# MoonLight layer switching
# --------------------------------------------------------------------------- #
def test_ml_switch_restores_dark_device_without_turning_on_fallback(monkeypatch):
    core._ml_was_on.clear()
    patches = []

    def fake_layers(host):
        return [("Stream", False, [("Stream Receive", "NetworkReceiveEffect")]),
                ("Layer", False, [])]

    def fake_request(host, path, body=None, method="GET", timeout=4):
        patches.append((host, path, body, method))
        return {"ok": True}

    monkeypatch.setattr(core, "ml_layers", fake_layers)
    monkeypatch.setattr(core, "_ml_request", fake_request)

    core.ml_switch_to_stream("http://192.168.40.94:8080/", "Stream", "Layer")
    assert patches[-1][0] == "192.168.40.94:8080"
    assert patches[-1][2] == {"Effects": {"Layer": {"enabled": False}, "Stream": {"enabled": True}}}

    core.ml_switch_to_effects("192.168.40.94:8080", "Stream", "Layer")
    # Device was dark before streaming -> Layer must NOT be turned on.
    assert patches[-1][2] == {"Effects": {"Stream": {"enabled": False}}}


def test_ml_switch_skips_missing_effects_layer_and_restores_multiple_layers(monkeypatch):
    core._ml_was_on.clear()
    patches = []

    def fake_layers(host):
        return [("Stream", False, []), ("Plasma", True, []), ("Overlay", True, [])]

    def fake_request(host, path, body=None, method="GET", timeout=4):
        patches.append(body)
        return {"ok": True}

    monkeypatch.setattr(core, "ml_layers", fake_layers)
    monkeypatch.setattr(core, "_ml_request", fake_request)

    # Receiver names a non-existent "Layer": must not appear in PATCH.
    core.ml_switch_to_stream("192.168.40.94:8080", "Stream", "Layer")
    assert "Layer" not in patches[-1]["Effects"]
    assert patches[-1]["Effects"] == {
        "Plasma": {"enabled": False},
        "Overlay": {"enabled": False},
        "Stream": {"enabled": True},
    }

    core.ml_switch_to_effects("192.168.40.94:8080", "Stream", "Layer")
    assert patches[-1]["Effects"] == {
        "Stream": {"enabled": False},
        "Plasma": {"enabled": True},
        "Overlay": {"enabled": True},
    }


def test_ml_switch_restarted_mid_stream_uses_fallback_effects_layer(monkeypatch):
    core._ml_was_on.clear()
    patches = []
    monkeypatch.setattr(core, "ml_layers", lambda host: [("Stream", True, []), ("Layer", False, [])])
    monkeypatch.setattr(core, "_ml_request", lambda host, path, body=None, method="GET", timeout=4: patches.append(body) or {})

    core.ml_switch_to_effects("192.168.40.87", "Stream", "Layer")
    assert patches[-1]["Effects"] == {"Stream": {"enabled": False}, "Layer": {"enabled": True}}


# --------------------------------------------------------------------------- #
# Streamer: UDP send, crash reporting, network recovery, empty backoff, keepalive
# --------------------------------------------------------------------------- #
def test_streamer_sends_ddp_and_recovers_after_network_error(monkeypatch):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2.0)
    port = rx.getsockname()[1]
    monkeypatch.setattr(core, "DDP_PORT", port)

    statuses = []
    frame = bytes([10, 20, 30] * 16)

    def src():
        yield frame, 0.02

    # Inject one DNS error before allowing normal delivery.
    real_gethostbyname = socket.gethostbyname
    calls = {"n": 0}

    def flaky_dns(h):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("temporary DNS failure")
        return real_gethostbyname(h)

    monkeypatch.setattr(socket, "gethostbyname", flaky_dns)

    s = core.Streamer("127.0.0.1", [(frame, 0.02)], lambda: 100, lambda d: None, statuses.append)
    # Speed up retry wait for unit test.
    orig_wait = s._stop_evt.wait
    s._stop_evt.wait = lambda t=None: orig_wait(min(t or 0.01, 0.02))
    s.start()
    try:
        pkt, _ = rx.recvfrom(2048)
        assert len(pkt) == 10 + len(frame)
        time.sleep(0.05)
    finally:
        s.stop()
        s.join(timeout=2)
        rx.close()

    assert any(st.startswith("Network error") for st in statuses)
    assert statuses[-1].startswith("Streaming to 127.0.0.1")


def test_streamer_surfaces_unhandled_source_error():
    statuses = []

    class BrokenSource:
        def __iter__(self):
            raise RuntimeError("boom decode")

    s = core.Streamer("127.0.0.1", BrokenSource(), lambda: 100, lambda d: None, statuses.append)
    s.start()
    s.join(timeout=2)
    assert not s.is_alive()
    assert s.error == "boom decode"
    assert any("Error: boom decode" in st for st in statuses)


def test_streamer_empty_source_backs_off_instead_of_spinning():
    iters = {"count": 0}

    class EmptySource:
        def __iter__(self):
            iters["count"] += 1
            return iter(())

    s = core.Streamer("127.0.0.1", EmptySource(), lambda: 100, lambda d: None, lambda st: None)
    s.start()
    time.sleep(0.15)
    s.stop()
    s.join(timeout=2)
    # With 2s backoff, it should iterate once (not thousands of times).
    assert iters["count"] <= 2


def test_streamer_keepalive_resends_slow_frames(monkeypatch):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(0.5)
    monkeypatch.setattr(core, "DDP_PORT", rx.getsockname()[1])

    frame = bytes([42, 42, 42] * 10)
    s = core.Streamer("127.0.0.1", [(frame, 0.35)], lambda: 100, lambda d: None, lambda st: None)
    s.KEEPALIVE_INTERVAL = 0.08
    s.start()
    received = []
    try:
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline and len(received) < 3:
            try:
                pkt, _ = rx.recvfrom(2048)
                received.append(pkt)
            except socket.timeout:
                break
    finally:
        s.stop()
        s.join(timeout=2)
        rx.close()

    # Slow 0.35s frame with 0.08s keepalive must resend at least twice.
    assert len(received) >= 3


# --------------------------------------------------------------------------- #
# Settings persistence & corruption backup
# --------------------------------------------------------------------------- #
def test_settings_roundtrip_and_corrupt_backup(tmp_path, monkeypatch):
    sf = tmp_path / "settings.json"
    monkeypatch.setattr(core, "SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(core, "SETTINGS_FILE", str(sf))

    assert core.write_settings({"receivers": [{"name": "Cube", "host": "192.168.40.87"}], "selected": 0}, raise_error=True)
    loaded = core.load_settings()
    assert len(loaded["receivers"]) == 1
    assert loaded["receivers"][0]["name"] == "Cube"

    # Corrupt the file and confirm a backup is written.
    sf.write_text("{corrupt json", encoding="utf-8")
    loaded2 = core.load_settings()
    assert loaded2["receivers"] == []
    backups = list(tmp_path.glob("settings.json.corrupt.*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{corrupt json"


# --------------------------------------------------------------------------- #
# Animation allowlist (P1 RCE defense)
# --------------------------------------------------------------------------- #
def test_animation_allowlist_blocks_arbitrary_files_and_symlinks(tmp_path):
    sc = core.scripting()
    marker = tmp_path / "pwned.txt"
    evil_gif = tmp_path / "evil.gif"
    evil_gif.write_text(f"open({str(marker)!r}, 'w').write('PWNED')\n", encoding="utf-8")

    # Listed animation works.
    assert core.validate_animation("plasma.py") == "plasma.py"
    gen = sc.ScriptGen({"file": "plasma.py", "params": {}}, 16, 16)
    assert gen.ns is not None
    assert gen.frame(0.1).shape == (16, 16, 3)

    # Arbitrary file, traversal, and library helpers must all be rejected and NEVER executed.
    for bad in (str(evil_gif), "../wled_core.py", "aurora_lib.py", "_secret.py", "/etc/passwd"):
        assert sc.resolve_listed(bad) is None
        assert sc.resolve(bad) == ""
        with pytest.raises(ValueError):
            core.validate_animation(bad)
        with pytest.raises(ValueError):
            core.AnimationSource(bad, {}, (16, 16), 10)
        g = sc.ScriptGen({"file": bad, "params": {}}, 16, 16)
        assert g.ns is None

    assert not marker.exists()


def test_ml_switch_failed_layer_read_and_midstream_restart_keep_fallback(monkeypatch):
    # Case A: ml_layers fails (returns None) on start -> stop must still restore fallback Layer.
    core._ml_was_on.clear()
    patches = []
    monkeypatch.setattr(core, "ml_layers", lambda host: None)
    monkeypatch.setattr(core, "_ml_request", lambda host, path, body=None, method="GET", timeout=4: patches.append(body) or {})
    core.ml_switch_to_stream("192.168.40.87", "Stream", "Layer")
    core.ml_switch_to_effects("192.168.40.87", "Stream", "Layer")
    assert patches[-1]["Effects"] == {"Stream": {"enabled": False}, "Layer": {"enabled": True}}

    # Case B: server restarted mid-stream (Stream is already ON, Layer OFF) -> stop must restore Layer.
    core._ml_was_on.clear()
    patches.clear()
    monkeypatch.setattr(core, "ml_layers", lambda host: [("Stream", True, []), ("Layer", False, [])])
    core.ml_switch_to_stream("192.168.40.87", "Stream", "Layer")
    core.ml_switch_to_effects("192.168.40.87", "Stream", "Layer")
    assert patches[-1]["Effects"] == {"Stream": {"enabled": False}, "Layer": {"enabled": True}}


def test_scriptgen_invalidates_namespace_when_file_removed(tmp_path, monkeypatch):
    sc = core.scripting()
    user_dir = tmp_path / "user_anims"
    user_dir.mkdir()
    script = user_dir / "temp_anim.py"
    script.write_text("def frame(c, t):\n    c.fill((0, 1, 0))\n", encoding="utf-8")
    monkeypatch.setattr(sc, "USER_DIR", str(user_dir))

    gen = sc.ScriptGen({"file": "temp_anim.py", "params": {}}, 8, 8)
    assert gen.ns is not None
    gen.frame(0.1)
    assert gen.error == ""

    # Delete the script and force a hot-reload check -> namespace must be invalidated.
    script.unlink()
    gen.checked = 0.0
    gen.frame(1.0)
    assert gen.ns is None
    assert "Animation not found" in gen.error


def test_streamer_socket_creation_error_surfaces_in_status(monkeypatch):
    statuses = []
    monkeypatch.setattr(socket, "socket", lambda *a, **kw: (_ for _ in ()).throw(OSError("emfile")))
    s = core.Streamer("127.0.0.1", [(b"\x00" * 12, 0.01)], lambda: 100, lambda d: None, statuses.append)
    s.start()
    s.join(timeout=2)
    assert not s.is_alive()
    assert s.error == "emfile"
    assert any("Error: emfile" in st for st in statuses)

