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


def test_ddp_effective_pace_us_clamps_to_frame_budget():
    assert core.ddp_effective_pace_us(1, 200, 0.033) == 0.0
    assert core.ddp_effective_pace_us(35, 0, 0.033) == 0.0
    # 34 gaps * 200 us = 6.8 ms <= 20 ms (60% of 33.3 ms) -> full 200 us
    assert core.ddp_effective_pace_us(35, 200, 1.0 / 30.0) == pytest.approx(200.0)
    # 34 gaps * 1500 us = 51 ms > 20 ms -> clamped to 20 ms / 34 ~= 588.2 us
    eff = core.ddp_effective_pace_us(35, 1500, 1.0 / 30.0)
    assert eff == pytest.approx((1.0 / 30.0) * 0.6 / 34 * 1e6)


def test_normalize_receiver_max_fps_and_ddp_pace_us():
    r = core.normalize_receiver({"max_fps": 120, "ddp_pace_us": 5000})
    assert r["max_fps"] == 60
    assert r["ddp_pace_us"] == 2000
    r2 = core.normalize_receiver({"max_fps": -5, "ddp_pace_us": -10})
    assert r2["max_fps"] == 0
    assert r2["ddp_pace_us"] == 0
    r3 = core.normalize_receiver({"max_fps": "bad", "ddp_pace_us": "bad"})
    assert r3["max_fps"] == 0
    assert r3["ddp_pace_us"] == 200


def test_streamer_paces_multi_packet_frame_and_reports_live_stats(monkeypatch):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2.0)
    monkeypatch.setattr(core, "DDP_PORT", rx.getsockname()[1])

    # 6000 bytes -> 5 DDP packets (4 gaps * 1500 us = 6.0 ms spread)
    frame = bytes([7, 8, 9] * 2000)
    send_times = []
    orig_send_frame = core.Streamer._send_frame

    def spy_send_frame(self, sock, addr, wire, seq, frame_budget_s=0.0):
        orig_sendto = sock.sendto

        def timed_sendto(pkt, target):
            send_times.append(time.perf_counter())
            return orig_sendto(pkt, target)

        class ProxySock:
            sendto = staticmethod(timed_sendto)

        return orig_send_frame(self, ProxySock(), addr, wire, seq, frame_budget_s)

    monkeypatch.setattr(core.Streamer, "_send_frame", spy_send_frame)
    s = core.Streamer("127.0.0.1", [(frame, 0.2)], lambda: 100, lambda d: None, lambda st: None,
                      get_pace_us=lambda: 1500)
    s.start()
    pkts = []
    try:
        for _ in range(5):
            pkt, _ = rx.recvfrom(2048)
            pkts.append(pkt)
        # Wait briefly for _record_sent() right after packet 5.
        deadline = time.monotonic() + 1.0
        st = s.stats()
        while st["fps"] == 0.0 and time.monotonic() < deadline:
            time.sleep(0.005)
            st = s.stats()
    finally:
        s.stop()
        s.join(timeout=2)
        rx.close()

    assert len(pkts) == 5
    assert len(send_times) >= 5
    assert (send_times[4] - send_times[0]) >= 0.004
    assert st["fps"] > 0
    assert st["kbps"] > 0
    assert st["pps"] > 0
    assert st["pace_us"] == 1500
    assert st["errors"] == 0
    formatted = core.format_stats(st)
    assert "fps" in formatted and "pkt/s" in formatted and "1500 µs pace" in formatted


def test_streamer_max_fps_skips_pretimed_frames_and_paces_realtime_sources(monkeypatch):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(0.5)
    monkeypatch.setattr(core, "DDP_PORT", rx.getsockname()[1])
    frame = bytes(30)

    # 1) Pre-timed 50 fps source capped to 10 fps -> excess frames are skipped, not slowed down.
    s1 = core.Streamer("127.0.0.1", [(frame, 0.02)] * 50, lambda: 100, lambda d: None, lambda st: None,
                       get_max_fps=lambda: 10)
    s1.start()
    time.sleep(0.28)
    st1 = s1.stats()
    s1.stop()
    s1.join(timeout=2)
    assert st1["skipped"] >= 3

    # 2) Realtime 100 fps generator capped to 10 fps -> paced cleanly with 0 skipped frames.
    class FastRealtime:
        realtime_source = True
        def __iter__(self):
            while True:
                yield frame, 0.01

    s2 = core.Streamer("127.0.0.1", FastRealtime(), lambda: 100, lambda d: None, lambda st: None,
                       get_max_fps=lambda: 10)
    s2.start()
    time.sleep(0.25)
    st2 = s2.stats()
    s2.stop()
    s2.join(timeout=2)
    rx.close()
    assert st2["skipped"] == 0
    assert st2["fps"] <= 16.0


def _run_sim_streamer(monkeypatch, source, max_fps=0, pace_us=0, stop_after=None, stall_on_pkt=None):
    """Deterministic virtual-clock Streamer harness (reproduces exact timing without wall-clock jitter)."""
    clk = {"t": 0.0}
    sent_frames = []   # (start_t, payload_byte0, pkt_times)

    class FakeEvent:
        def __init__(self):
            self._set = False
        def set(self):
            self._set = True
        def is_set(self):
            return self._set
        def wait(self, d=None):
            if d and d > 0:
                clk["t"] += d
            return self._set

    ev = FakeEvent()
    cur_pkts = []
    pkt_counter = {"n": 0}

    class FakeSocket:
        def setsockopt(self, *_): pass
        def close(self): pass
        def sendto(self, pkt, addr):
            pkt_counter["n"] += 1
            if stall_on_pkt and pkt_counter["n"] == stall_on_pkt[0]:
                clk["t"] += stall_on_pkt[1]
            cur_pkts.append(clk["t"])
            flags = pkt[0]
            if flags & core.DDP_FLAG_PUSH:
                sent_frames.append((cur_pkts[0], pkt[10], list(cur_pkts)))
                cur_pkts.clear()
                if stop_after and len(sent_frames) >= stop_after:
                    ev.set()

    monkeypatch.setattr(core.time, "monotonic", lambda: clk["t"])
    monkeypatch.setattr(core.time, "perf_counter", lambda: clk["t"])
    monkeypatch.setattr(core.socket, "socket", lambda *a, **kw: FakeSocket())
    monkeypatch.setattr(core.socket, "gethostbyname", lambda h: "127.0.0.1")

    s = core.Streamer("127.0.0.1", source, lambda: 100, lambda d: None, lambda st: None,
                      get_max_fps=lambda: max_fps, get_pace_us=lambda: pace_us)
    s._stop_evt = ev
    s.run()
    return sent_frames, s.stats(), clk


def test_matching_fps_cap_with_pacing_does_not_drop_frames(monkeypatch):
    # 30 fps 128x128 video capped at 30 fps with 200 us pacing (6.8 ms packet train):
    # must send EVERY frame, never halve to 15 fps (Codex P1 regression).
    frames = [(bytes([i]) * (128 * 128 * 3), 1.0 / 30.0) for i in range(6)]
    sent, st, _ = _run_sim_streamer(monkeypatch, frames, max_fps=30, pace_us=200, stop_after=6)
    assert [b for _, b, _ in sent] == [0, 1, 2, 3, 4, 5]
    assert st["skipped"] == 0


def test_fractional_fps_cap_delivers_target_rate_and_preserves_gif_hold_frames(monkeypatch):
    # 1) 30 fps source capped at 20 fps -> sends 2 of every 3 frames (~20 fps, not 15 fps).
    frames = [(bytes([i % 250]) * 12, 1.0 / 30.0) for i in range(30)]
    sent, _, _ = _run_sim_streamer(monkeypatch, frames, max_fps=20, pace_us=0, stop_after=10)
    # 10 frames at 20 fps spans ~0.45 s (9 intervals * 50 ms = 0.45 s).
    span = sent[-1][0] - sent[0][0]
    assert 0.40 <= span <= 0.50

    # 2) Short 20 ms frame followed by 5 s hold frame at 10 fps cap -> hold frame MUST be sent + keepalives.
    hold_gif = [(bytes([1]) * 12, 0.02), (bytes([2]) * 12, 5.0)]
    sent2, _, _ = _run_sim_streamer(monkeypatch, hold_gif, max_fps=10, pace_us=0, stop_after=4)
    assert sent2[0][1] == 1
    assert sent2[1][1] == 2
    assert sent2[1][0] == pytest.approx(0.10, abs=0.005)
    # Keepalives of frame 2 follow every ~1.0 s during the 5 s hold.
    assert sent2[2][1] == 2
    assert sent2[2][0] - sent2[1][0] == pytest.approx(1.0, abs=0.05)


def test_keepalive_does_not_suppress_next_gif_frame(monkeypatch):
    # Two-frame GIF (1.05 s each) at 10 fps cap: keepalive at 1.0 s must NOT suppress frame 2 at 1.05 s.
    gif = [(bytes([10]) * 12, 1.05), (bytes([20]) * 12, 1.05)]
    sent, st, _ = _run_sim_streamer(monkeypatch, gif, max_fps=10, pace_us=0, stop_after=3)
    # Frame 0 at 0.0s, keepalive of Frame 0 at 1.0s, Frame 1 at 1.05s!
    assert [b for _, b, _ in sent] == [10, 10, 20]
    assert st["skipped"] == 0


def test_pacing_preserves_gap_after_midframe_stall(monkeypatch):
    # 4-packet frame (5000 bytes) with 1000 us pacing; simulate 5 ms stall on packet 2.
    # Packet 3 and packet 4 must STILL be spaced by 1.0 ms each (no catch-up burst).
    frame = [(bytes([5]) * 5000, 0.2)]
    sent, _, _ = _run_sim_streamer(monkeypatch, frame, max_fps=0, pace_us=1000,
                                   stop_after=1, stall_on_pkt=(2, 0.005))
    pkt_times = sent[0][2]
    assert len(pkt_times) == 4
    assert (pkt_times[2] - pkt_times[1]) >= 0.0009
    assert (pkt_times[3] - pkt_times[2]) >= 0.0009


def test_realtime_fps_cap_enforces_interval_after_late_render(monkeypatch):
    # Realtime source whose first render takes 92 ms at 10 fps cap:
    # next frame must wait a full 100 ms from actual send (t=0.192, not 0.100).
    clk_ref = {"clk": None}

    class SlowFirstFrame:
        realtime_source = True
        def __iter__(self):
            clk_ref["clk"]["t"] += 0.092
            while True:
                yield bytes([3]) * 12, 0.02

    # Hook clk via monkeypatched monotonic inside helper:
    clk = {"t": 0.0}
    clk_ref["clk"] = clk
    ev_sent = []

    class FakeEvent:
        _set = False
        def set(self): self._set = True
        def is_set(self): return self._set
        def wait(self, d=None):
            if d and d > 0:
                clk["t"] += d
            return self._set

    ev = FakeEvent()

    class FakeSock:
        def setsockopt(self, *_): pass
        def close(self): pass
        def sendto(self, pkt, addr):
            ev_sent.append(clk["t"])
            if len(ev_sent) >= 3:
                ev.set()

    monkeypatch.setattr(core.time, "monotonic", lambda: clk["t"])
    monkeypatch.setattr(core.time, "perf_counter", lambda: clk["t"])
    monkeypatch.setattr(core.socket, "socket", lambda *a, **kw: FakeSock())
    monkeypatch.setattr(core.socket, "gethostbyname", lambda h: "127.0.0.1")

    s = core.Streamer("127.0.0.1", SlowFirstFrame(), lambda: 100, lambda d: None, lambda st: None,
                      get_max_fps=lambda: 10)
    s._stop_evt = ev
    s.run()
    assert ev_sent[0] == pytest.approx(0.092)
    assert ev_sent[1] - ev_sent[0] >= 0.099
    assert ev_sent[2] - ev_sent[1] >= 0.099


def test_late_video_frame_enforces_fps_cap_without_burst(monkeypatch):
    # 30 fps video with a 240 ms cold-start decode delay AND a mid-stream 240 ms decode stall
    # under max_fps=10 must never emit back-to-back frames (every gap >= 100 ms).
    clk = {"t": 0.0}
    sends = []

    class FakeEvent:
        _set = False
        def set(self): self._set = True
        def is_set(self): return self._set
        def wait(self, d=None):
            if d and d > 0:
                clk["t"] += d
            return self._set

    ev = FakeEvent()

    class SlowVideo:
        def __iter__(self):
            clk["t"] += 0.24  # cold-start ffmpeg decode delay
            for i in range(40):
                if i == 8:
                    clk["t"] += 0.24  # mid-stream decode stall
                yield bytes([i % 250]) * 30, 1.0 / 30.0

    class FakeSock:
        def setsockopt(self, *_): pass
        def close(self): pass
        def sendto(self, pkt, addr):
            if pkt[0] & core.DDP_FLAG_PUSH:
                sends.append(clk["t"])
                if len(sends) >= 6:
                    ev.set()

    monkeypatch.setattr(core.time, "monotonic", lambda: clk["t"])
    monkeypatch.setattr(core.socket, "socket", lambda *a, **kw: FakeSock())
    monkeypatch.setattr(core.socket, "gethostbyname", lambda h: "127.0.0.1")

    s = core.Streamer("127.0.0.1", SlowVideo(), lambda: 100, lambda d: None, lambda st: None,
                      get_max_fps=lambda: 10)
    s._stop_evt = ev
    s.run()
    assert len(sends) == 6
    gaps = [b - a for a, b in zip(sends, sends[1:])]
    assert all(g >= 0.099 for g in gaps), f"Expected >= 100 ms gaps, got {gaps}"


def test_windows_pacing_budget_accounts_for_1ms_timer_rounding(monkeypatch):
    # Simulate Windows 1 ms ceiling sleep quantization on both 256x256@60fps (137 pkts, 200 us)
    # and 128x128@30fps (35 pkts, 600 us): total pacing waits must stay <= 60% of frame budget.
    import math

    monkeypatch.setattr(core.os, "name", "nt")
    for frame_bytes, budget_s, req_pace_us in [
        (256 * 256 * 3, 1.0 / 60.0, 200),
        (128 * 128 * 3, 1.0 / 30.0, 600),
    ]:
        clk = {"t": 0.0}

        class FakeSock:
            def sendto(self, pkt, addr): pass

        monkeypatch.setattr(core.time, "monotonic", lambda: clk["t"])
        s = core.Streamer("127.0.0.1", [], lambda: 100, lambda d: None, lambda st: None,
                          get_pace_us=lambda p=req_pace_us: p)
        s._pace_wait = lambda sec: (clk.__setitem__("t", clk["t"] + math.ceil(sec * 1000.0) / 1000.0) or True)
        s._send_frame(FakeSock(), ("127.0.0.1", core.DDP_PORT), bytes(frame_bytes), 1,
                      frame_budget_s=budget_s)
        assert clk["t"] <= budget_s * 0.6 + 1e-6, (
            f"Windows rounded pacing {clk['t']*1000:.1f} ms exceeded 60% of {budget_s*1000:.1f} ms"
        )


def test_partial_ddp_send_counts_packets_without_counting_completed_frame(monkeypatch):
    # 1) OSError after 2 of 4 packets: records the 2 sent packets/bytes, but 0 completed frames (fps == 0.0).
    clk = {"t": 10.0}
    monkeypatch.setattr(core.time, "monotonic", lambda: clk["t"])

    class FailingSock:
        def __init__(self):
            self.n = 0
        def sendto(self, pkt, addr):
            self.n += 1
            if self.n == 3:
                raise OSError("network down")

    s = core.Streamer("127.0.0.1", [], lambda: 100, lambda d: None, lambda st: None,
                      get_pace_us=lambda: 0)
    with pytest.raises(OSError):
        s._send_frame(FailingSock(), ("127.0.0.1", core.DDP_PORT), bytes(5000), 1, frame_budget_s=0.1)
    st = s.stats()
    assert st["fps"] == 0.0
    assert st["pps"] > 0
    assert st["kbps"] > 0.0

    # 2) Stop interrupting a pacing wait after 1 of 4 packets: records 1 packet, 0 completed frames.
    class OkSock:
        def sendto(self, pkt, addr): pass

    s2 = core.Streamer("127.0.0.1", [], lambda: 100, lambda d: None, lambda st: None,
                       get_pace_us=lambda: 500)
    s2._pace_wait = lambda sec: False  # interrupted before packet 2
    s2._send_frame(OkSock(), ("127.0.0.1", core.DDP_PORT), bytes(5000), 1, frame_budget_s=0.1)
    st2 = s2.stats()
    assert st2["fps"] == 0.0
    assert st2["pps"] > 0
    assert st2["kbps"] > 0.0
