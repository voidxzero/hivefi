"""iPods and Rockbox players: recognising them, their details, the music on them, and syncing a chosen part of the
library (artists, albums, genres, playlists) with conversion, playlists and safe removal."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import shutil
import subprocess
from pathlib import Path

import pytest

from hivefi import devices, gpod, scanner
from tests.test_gui import win  # noqa: F401 - the shared window fixture

need_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg needed")
need_gpod = pytest.mark.skipif(not gpod.available(), reason="libgpod needed (or HIVEFI_LIBGPOD=/path/libgpod.so.4)")


def mk(path, rate=44100, fmt=None, **tags):
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=d=2:sample_rate={rate}"]
    if fmt:
        cmd += ["-sample_fmt", fmt]
    for k, v in tags.items():
        cmd += ["-metadata", f"{k}={v}"]
    subprocess.run(cmd + [str(path)], check=True)


@pytest.fixture
def library(tmp_path):
    m = tmp_path / "music"
    mk(m / "a.flac", title="One", artist="Band", album="Alb", track="1", genre="Rock")
    mk(m / "b.flac", rate=96000, fmt="s32", title="Two", artist="Band", album="Alb", track="2", genre="Rock")
    mk(m / "c.mp3", title="Three", artist="Other", album="X", track="1", genre="Jazz")
    mk(m / "d.ogg", title="Four", artist="Third", album="Y", track="1", genre="Pop")
    tracks = []
    for p in sorted(m.iterdir()):
        t = scanner.read_tags(str(p)); t.update(path=str(p), key=str(p), source="local", rg_gain=-6.0, rating=4)
        tracks.append(t)
    return {t["title"]: t for t in tracks}


def rockbox(tmp_path):
    d = tmp_path / "rockbox"
    (d / ".rockbox").mkdir(parents=True)
    (d / ".rockbox" / "rockbox-info.txt").write_text("Target: ipodvideo\nVersion: 4.0-abc\n")
    return d


def test_firmware_version_and_profile_cleaning():
    assert devices.firmware_version({"visibleBuildID": "0x01128000 (1.1.2)"}) == "1.1.2"
    assert devices.firmware_version({"VisibleBuildID": 0x01300000}) == "1.3"
    assert devices.firmware_version({}) == ""
    p = devices.clean_profile({"what": "odd", "artists": ["A", 3], "fmt": "nope", "convert": "x", "remove": 1}, "ipod")
    assert p["what"] == "all" and p["artists"] == ["A", "3"] and p["fmt"] == devices.IPOD_DEFAULT_FMT
    assert p["convert"] == "needed" and p["remove"] is True
    assert devices.clean_profile({}, "rockbox")["fmt"] is None


def test_select_by_artist_album_genre_and_playlist(library):
    t = list(library.values())
    p = devices.clean_profile({"what": "selected", "artists": ["Other"]}, "rockbox")
    assert [x["title"] for x in devices.select(p, t, {})[0]] == ["Three"]
    p["albums"] = [devices.album_key(library["One"])]
    p["genres"] = ["Pop"]
    assert sorted(x["title"] for x in devices.select(p, t, {})[0]) == ["Four", "One", "Three", "Two"]
    p = devices.clean_profile({"what": "selected", "playlists": ["Mix"]}, "rockbox")
    sel, pls = devices.select(p, t, {"Mix": [library["Two"], library["Two"]], "Other": t})
    assert [x["title"] for x in sel] == ["Two"] and list(pls) == ["Mix"]          # each track once
    remote = dict(source="remote", remote_id="9", title="R", artist="Band")
    assert remote not in devices.select(devices.clean_profile({}, "ipod"), t + [remote], {})[0]
    assert remote in devices.select(devices.clean_profile({"server": True}, "ipod"), t + [remote], {})[0]


def test_what_needs_converting():
    flac, mp3 = dict(suffix="flac"), dict(suffix="mp3", sample_rate=44100)
    assert devices.needs_convert(flac, "ipod", "needed") and not devices.needs_convert(flac, "rockbox", "needed")
    assert not devices.needs_convert(mp3, "ipod", "needed") and devices.needs_convert(mp3, "ipod", "all")
    assert devices.needs_convert(dict(suffix="m4a", sample_rate=96000), "ipod", "needed")
    assert devices.needs_convert(flac, "rockbox", "lossless")


def test_recognises_players(tmp_path, monkeypatch):
    rb = rockbox(tmp_path)
    ip = tmp_path / "ipod" / "iPod_Control" / "Device"
    ip.mkdir(parents=True)
    (ip / "SysInfo").write_text("ModelNumStr: xA450\nFirewireGuid: 0x000A27001234ABCD\nvisibleBuildID: 0x01128000 (1.1.2)\n")
    (tmp_path / "stick").mkdir()
    monkeypatch.setenv("HIVEFI_DEVICE_DIRS", os.pathsep.join(map(str, (rb, tmp_path / "ipod", tmp_path / "stick"))))
    found = {d.kind: d for d in devices.find()}
    assert set(found) == {"rockbox", "ipod", "storage"}           # a folder you list yourself is plain storage
    assert not found["storage"].player
    r, i = found["rockbox"], found["ipod"]
    assert r.model == "iPod Video (5th/5.5th gen)" and r.rockbox["Version"] == "4.0-abc"
    assert i.firmware == "1.1.2" and i.uid == "ipod:000A27001234ABCD" and i.sysinfo["ModelNumStr"] == "xA450"
    rows = dict(devices.summary(i))
    assert rows["Firmware"] == "1.1.2" and "free" in rows["Capacity"] and rows["Battery"]
    assert dict(devices.summary(r))["Rockbox version"] == "4.0-abc"


@need_ffmpeg
def test_rockbox_sync_playlists_and_removal(tmp_path, library):
    dev = devices.probe(rockbox(tmp_path))
    lib = devices.open_library(dev); lib.load()
    t = list(library.values())
    p = devices.clean_profile({"what": "selected", "artists": ["Band"], "playlists": ["Mix"]}, "rockbox")
    sel, pls = devices.select(p, t, {"Mix": [library["Three"], library["One"]]})
    sp = lib.plan_sync(sel, pls, p)
    assert len(sp.add) == 3 and sp.keep == 0 and sp.bytes_add > 0
    st = lib.run_sync(sp)
    assert st["added"] == 3 and st["playlists"] == 1 and not st["errors"]
    root = Path(dev.mount)
    assert (root / "Music/Band/Alb/01 - One.flac").exists()                      # FLAC stays FLAC on Rockbox
    lib.load()
    assert sorted(x["title"] for x in lib.tracks) == ["One", "Three", "Two"]
    assert [(n, [m["title"] for m in mem]) for n, _r, mem in lib.playlists()] == [("Mix", ["Three", "One"])]
    assert lib.plan_sync(sel, pls, p).keep == 3                                 # nothing new the second time
    # music the user put there is never removed by a sync
    shutil.copy(library["Four"]["path"], root / "mine.ogg")
    p.update(artists=[], playlists=[], albums=[devices.album_key(library["One"])], remove=True)
    sel, pls = devices.select(p, t, {})
    sp = lib.plan_sync(sel, pls, p)
    assert [x["title"] for x in sp.remove] == ["Three"]
    st = lib.run_sync(sp)
    assert st["removed"] == 1 and (root / "mine.ogg").exists() and not (root / "Music/Other").exists()
    assert not (root / "Playlists/Mix.m3u8").exists()                           # its playlist went with it
    # by hand: remove a track, copy one back to the computer
    lib.load()
    one = next(x for x in lib.tracks if x["title"] == "One")
    assert lib.remove([one]) == [] and not Path(one["path"]).exists()
    n, errors = lib.copy_out([x for x in lib.tracks if x["title"] == "Two"], tmp_path / "back")
    assert n == 1 and not errors and (tmp_path / "back/Band/Alb/02 - Two.flac").exists()


@need_ffmpeg
def test_rockbox_convert_lossless(tmp_path, library):
    dev = devices.probe(rockbox(tmp_path))
    lib = devices.open_library(dev); lib.load()
    p = devices.clean_profile({"convert": "lossless", "fmt": "MP3 192 kbps", "music_dir": ""}, "rockbox")
    sel, _ = devices.select(p, [library["One"], library["Three"]], {})
    assert lib.run_sync(lib.plan_sync(sel, {}, p))["added"] == 2
    root = Path(dev.mount)
    assert (root / "Band/Alb/01 - One.mp3").exists() and (root / "Other/X/01 - Three.mp3").exists()


@need_ffmpeg
@need_gpod
def test_ipod_sync_converts_and_writes_the_itunesdb(tmp_path, library):
    mount = tmp_path / "ipod"; mount.mkdir()
    gpod.init_ipod(str(mount), "MA450", "Test iPod")
    dev = devices.probe(mount)
    assert dev.kind == "ipod" and "Video" in dev.model and "80 GB" in dev.model
    lib = devices.open_library(dev); lib.load()
    assert lib.writable and lib.tracks == []
    t = list(library.values())
    p = devices.clean_profile({"what": "selected", "artists": ["Band", "Other", "Third"], "playlists": ["Mix"]}, "ipod")
    sel, pls = devices.select(p, t, {"Mix": [library["Three"], library["Two"]]})
    st = lib.run_sync(lib.plan_sync(sel, pls, p), profile=p)
    assert st["added"] == 4 and st["playlists"] == 1 and not st["errors"], st
    lib.close()
    lib = devices.open_library(devices.probe(mount)); lib.load()                # read back from the device
    got = {x["title"]: x for x in lib.tracks}
    assert got["One"]["suffix"] == "m4a" and got["Four"]["suffix"] == "m4a"     # FLAC and Ogg became AAC
    assert got["Three"]["suffix"] == "mp3"                                      # MP3 copied as it is
    assert got["Two"]["sample_rate"] <= 48000                                   # 96 kHz brought down
    assert got["One"]["artist"] == "Band" and got["One"]["album"] == "Alb" and got["One"]["track_no"] == 1
    assert got["One"]["rating"] == 4 and abs(got["One"]["duration"] - 2) < 0.3
    assert all(os.path.exists(x["path"]) for x in lib.tracks)
    assert [(n, [m["title"] for m in mem]) for n, _r, mem in lib.playlists()] == [("Mix", ["Three", "Two"])]
    sp = lib.plan_sync(sel, pls, p)
    assert not sp.add and sp.keep == 4                                          # second sync: nothing to do
    # removing: only what Hivefi put there, and its playlist when no longer chosen
    p.update(artists=["Band"], playlists=[], remove=True)
    sel, pls = devices.select(p, t, {})
    sp = lib.plan_sync(sel, pls, p)
    assert sorted(x["title"] for x in sp.remove) == ["Four", "Three"]
    gone = [x["path"] for x in sp.remove]
    st = lib.run_sync(sp, profile=p)
    assert st["removed"] == 2 and not any(os.path.exists(g) for g in gone)
    assert sorted(x["title"] for x in lib.tracks) == ["One", "Two"] and lib.playlists() == []
    # by hand: a playlist, then remove a track
    lib.new_playlist("Faves", [x for x in lib.tracks if x["title"] == "Two"])
    lib.load()
    assert [n for n, _r, _m in lib.playlists()] == ["Faves"]
    lib.remove_playlist(lib.playlists()[0][1]); lib.load()
    assert lib.playlists() == []
    lib.remove([x for x in lib.tracks if x["title"] == "One"]); lib.close()
    lib = devices.open_library(devices.probe(mount)); lib.load()
    assert [x["title"] for x in lib.tracks] == ["Two"]
    lib.close()


def test_ipod_without_libgpod_is_read_only(tmp_path, monkeypatch):
    (tmp_path / "ipod" / "iPod_Control" / "Device").mkdir(parents=True)
    monkeypatch.setattr(gpod, "available", lambda: False)
    lib = devices.open_library(devices.probe(tmp_path / "ipod"))
    assert not lib.writable and "libgpod" in lib.why_not and lib.load() == []


@need_ffmpeg
def test_devices_window(win, tmp_path, monkeypatch):
    from tests.test_gui import wait
    rb = rockbox(tmp_path)
    w = win
    w.cfg.device_folders = [str(rb)]
    w.cfg.device_popup = True
    assert w._devices_win is None
    w._devices_changed(force=True)
    for _ in range(50):                                           # found in the background ...
        wait(100)
        if w._devices and w._devices_win is not None and not w._devices_win._busy and w._devices_win.dev:
            break
    assert [d.kind for d in w._devices] == ["rockbox"]
    dw = w._devices_win                                           # ... and the window opened on it by itself
    assert dw is not None and dw.isVisible() and dw.dev and dw.dev.kind == "rockbox" and dw.tabs.isVisible()
    assert dw.b_eject.text() == "" and not dw.b_eject.icon().isNull()
    labels = [dw.info.itemAt(i, dw.info.ItemRole.LabelRole).widget().text() for i in range(dw.info.rowCount())]
    assert "Rockbox version:" in labels and "Battery:" in labels and "Capacity:" in labels
    # choose one artist; the choice is remembered for this device
    dw.r_sel.setChecked(True)
    lst = dw._lists["Artists"]
    item = next(lst.item(i) for i in range(lst.count()) if lst.item(i).data(0x0100) == "Local")
    from PyQt6.QtCore import Qt
    item.setCheckState(Qt.CheckState.Checked); wait(300)
    assert w.cfg.devices[dw.dev.uid]["artists"] == ["Local"] and w.cfg.devices[dw.dev.uid]["what"] == "selected"
    assert "Chosen: 2 tracks" in dw.sel_info.text()
    seen = []
    dw.pbar.valueChanged.connect(lambda _v: seen.append((dw.stack.isEnabled(), dw.top_w.isEnabled(), dw.pbar.isVisible())))
    dw._sync(dry=False)
    for _ in range(60):
        wait(200)
        if not dw._busy and dw.model.tracks:
            break
    assert seen and all(s == (False, False, True) for s in seen)   # greyed out with a progress bar while it ran
    assert dw.stack.isEnabled() and dw.top_w.isEnabled() and dw.pbar.isHidden()
    assert sorted(t["title"] for t in dw.model.tracks) == ["L1", "L2"]
    assert (rb / "Music/Local/LA").is_dir()
    # Send to Device from the track list's menu
    remote = [t for t in w.db.all_tracks("local")][:1]
    dw.lib.remove([t for t in dw.model.tracks if t["title"] == remote[0]["title"]]); dw._loaded()
    w._send_to_device(dw.dev.uid, remote)
    for _ in range(60):
        wait(200)
        if not dw._busy and len(dw.model.tracks) == 2:
            break
    assert len(dw.model.tracks) == 2
    dw.close()


def _play_counts(mount, counts, when):
    """Write iPod_Control/iTunes/Play Counts as the iPod does: one entry per iTunesDB track, in its order."""
    import struct
    mac = int(when) + 2082844800                                   # seconds since 1904
    body = b"".join(struct.pack("<IIII", n, mac if n else 0, 0, 0) for n in counts)
    hdr = b"mhdp" + struct.pack("<III", 0x60, 0x10, len(counts)) + b"\0" * (0x60 - 16)
    (Path(mount) / "iPod_Control" / "iTunes" / "Play Counts").write_bytes(hdr + body)


@need_ffmpeg
@need_gpod
def test_ipod_play_counts_come_back_once(tmp_path, library):
    import time
    mount = tmp_path / "ipod"; mount.mkdir()
    gpod.init_ipod(str(mount), "MA450", "Test iPod")
    t = list(library.values())
    for i, x in enumerate(t, 1):
        x["id"] = i
    lib = devices.open_library(devices.probe(mount)); lib.load()
    p = devices.clean_profile({"what": "selected", "artists": ["Band", "Other"]}, "ipod")
    lib.run_sync(lib.plan_sync(devices.select(p, t, {})[0], {}, p), profile=p)
    order = [x["title"] for x in lib.tracks]
    lib.close()
    _play_counts(mount, [3 if n == "One" else 1 if n == "Three" else 0 for n in order], time.time() - 3600)
    lib = devices.open_library(devices.probe(mount)); lib.load()
    new = {lt["title"]: (n, when) for lt, n, when, _p in lib.new_plays(t)}
    assert {k: v[0] for k, v in new.items()} == {"One": 3, "Three": 1}
    assert all(w <= time.time() for _n, w in new.values())
    # the write after the import fails: next time only plays on top of those are new
    m = lib.manifest(); m.update(plays_seen={x["ipod_path"]: [3] for x in lib.tracks if x["title"] == "One"},
                                 plays_reset=False)
    lib._write_manifest(m)
    assert {lt["title"]: n for lt, n, _w, _p in lib.new_plays(t)} == {"Three": 1}
    m.update(plays_seen={}, plays_reset=True); lib._write_manifest(m)
    lib.ack_plays(lib.new_plays(t)); lib.close()                   # writing the database empties the counter
    assert not (mount / "iPod_Control/iTunes/Play Counts").exists()
    lib = devices.open_library(devices.probe(mount)); lib.load()
    assert lib.new_plays(t) == []
    assert {x["title"]: x["play_count"] for x in lib.tracks}["One"] == 3     # the iPod keeps its own total
    lib.close()


def test_add_plays_counts_and_logs(tmp_path):
    from hivefi.db import Database
    db = Database(tmp_path / "l.db")
    db.upsert_track("/a.mp3", "local", path="/a.mp3", title="A", artist="B", play_count=2, last_played=500.0)
    db.commit()
    tid = db.all_tracks()[0]["id"]
    db.add_plays(tid, [300.0, 100.0, 200.0])
    t = db.track(tid)
    assert t["play_count"] == 5 and t["last_played"] == 500.0              # an older play does not move last played
    db.add_plays(tid, [900.0])
    assert db.track(tid)["last_played"] == 900.0 and len(db.plays_since(0)) == 4


@need_ffmpeg
def test_outside_plays_count_in_the_window(win):
    w = win
    t = w.db.all_tracks("local")[0]
    before = t.get("play_count") or 0
    assert w.record_outside_plays([(t, 2, 1_700_000_000.0)]) == 2
    assert w.db.track(t["id"])["play_count"] == before + 2
    assert sorted(x for i, x in w.db.plays_since(0) if i == t["id"])[-1] == 1_700_000_000.0


@need_ffmpeg
@need_gpod
def test_devices_window_imports_ipod_plays(win, tmp_path):
    import time
    from tests.test_gui import wait
    w = win
    mount = tmp_path / "ipod"; mount.mkdir()
    gpod.init_ipod(str(mount), "MA450", "My iPod")
    w.cfg.device_folders = [str(mount)]
    w.cfg.device_popup = False
    w._devices_changed(force=True)
    for _ in range(50):
        wait(100)
        if w._devices:
            break
    assert w._devices_win is None                                  # no window without the setting
    dw = w.open_devices()

    def idle():
        for _ in range(100):
            wait(200)
            if not dw._busy:
                return
    idle()
    assert dw.dev.title == "My iPod" and not dw.o_plays.isHidden() and dw.o_plays.isChecked()
    dw._sync(dry=False); idle(); idle()
    order = [x["title"] for x in dw.lib.tracks]
    assert sorted(order) == ["L1", "L2"]
    dw.close()
    _play_counts(mount, [2 if n == "L1" else 0 for n in order], time.time() - 600)
    l1 = next(t for t in w.db.all_tracks("local") if t["title"] == "L1")
    before = w.db.track(l1["id"])["play_count"] or 0
    dw = w.open_devices(); idle(); idle()
    assert w.db.track(l1["id"])["play_count"] == before + 2
    assert "Copied 2 play(s)" in dw.status.text()
    assert not (mount / "iPod_Control/iTunes/Play Counts").exists()
    dw.close(); dw = w.open_devices(); idle(); idle()                # read again: nothing counted twice
    assert w.db.track(l1["id"])["play_count"] == before + 2
    dw.close()


def test_progress_tracker_speed_eta_and_throttle():
    from hivefi import progress
    now = [0.0]
    out = []
    t = progress.Tracker(out.append, clock=lambda: now[0])
    for i in range(1, 11):                                         # 10 files of 2 MB, one a second
        for _ in range(20):                                        # reported in 100 kB pieces
            now[0] += 0.05
            t(f"Syncing {i}/10", i, 10, 100_000)
    assert 15 <= len(out) <= 100                                   # throttled, not one per piece
    assert out[-1]["done"] == 10                                   # the last file is always shown
    last = t.state()
    assert last["done"] == 10 and last["total"] == 10 and last["bytes"] == 20_000_000
    assert 1.5e6 < last["speed"] < 2.5e6                           # about 2 MB/s
    assert progress.fmt_speed(2_000_000) == "2.0 MB/s" and progress.fmt_eta(83) == "1:23"
    assert "MB/s" in progress.describe(dict(text="Syncing 3/10", speed=2e6, eta=10)) and "0:10 left" in \
        progress.describe(dict(text="x", speed=0, eta=10))
    plain = []
    for i in range(1, 101):
        progress.report(plain.append, f"Reading {i}/100", i, 100)
        progress.report(plain.append, f"Reading {i}/100", i, 100, 5)   # byte reports never reach a plain callback
    assert len(plain) == 11                                        # 1, 10, 20 ... 100


def test_copy_file_reports_bytes(tmp_path):
    from hivefi import progress
    src = tmp_path / "a.bin"; src.write_bytes(b"x" * (3 * 1024 * 1024 + 5))
    got = []
    sink = lambda text, done=None, total=None, nbytes=0, sub=None: got.append(nbytes)  # noqa: E731
    sink.rich = True
    progress.copy_file(src, tmp_path / "b.bin", sink, "Copying 1/1", 1, 1)
    assert (tmp_path / "b.bin").read_bytes() == src.read_bytes() and sum(got) == src.stat().st_size and len(got) == 4


@need_ffmpeg
def test_conversion_reports_its_own_progress(tmp_path):
    import subprocess
    from hivefi import convert, progress
    src = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=20",
                    str(src)], check=True)
    fracs = []
    convert.run(src, tmp_path / "tone.mp3", "MP3 V0 (VBR ~245 kbps)", 20.0, fracs.append)
    assert (tmp_path / "tone.mp3").stat().st_size > 0 and fracs[-1] == 1.0 and fracs == sorted(fracs)
    with pytest.raises(RuntimeError):
        convert.run(tmp_path / "missing.wav", tmp_path / "x.mp3", "MP3 V0 (VBR ~245 kbps)", 5.0)
    assert not (tmp_path / "x.mp3").exists()
    out = []
    t = progress.Tracker(out.append, interval=0)
    t("Syncing 1/2", 1, 2, sub=("Converting a.flac", 0.5)); t("Syncing 1/2", 1, 2, 1000)
    assert out[0]["sub"] == ("Converting a.flac", 0.5) and out[-1]["sub"] is None
    assert "Converting a.flac 50%" in progress.describe(out[0])


def test_android_and_usb_storage_are_found(tmp_path, monkeypatch):
    stick = tmp_path / "media" / "user" / "STICK"; (stick / "Music").mkdir(parents=True)
    drive = tmp_path / "media" / "user" / "BACKUP"; drive.mkdir(parents=True)
    phone = tmp_path / "gvfs" / "mtp:host=SAMSUNG_Android_RF8N1234ABC"
    (phone / "Internal storage" / "Music").mkdir(parents=True); (phone / "SD card").mkdir()
    monkeypatch.setattr(devices, "REMOVABLE_ROOTS", (str(tmp_path / "media") + "/",))
    monkeypatch.setattr(devices, "mounts", lambda: [("/dev/sdx1", str(stick), "vfat"), ("/dev/sdy1", str(drive), "exfat"),
                                                     ("/dev/sda2", str(tmp_path), "ext4")])
    monkeypatch.setattr(devices, "mtp_devices", lambda: [
        (str(phone / s), devices._mtp_name("SAMSUNG_Android_RF8N1234ABC") + f" ({s})", f"x/{s}")
        for s in ("Internal storage", "SD card")])
    found = {d.title: d for d in devices.find()}
    assert {d.kind for d in found.values()} == {"storage", "android"} and len(found) == 4
    assert found["SAMSUNG Android (Internal storage)"].files and found["SAMSUNG Android (SD card)"].player
    sticks = [d for d in found.values() if d.kind == "storage"]
    assert sorted(d.player for d in sticks) == [False, True]       # a drive without a Music folder is not a player
    assert all(isinstance(devices.open_library(d), devices.RockboxLibrary) for d in found.values())
    rows = dict(devices.summary(sticks[0], battery=""))
    assert rows["Type"] == "USB player / drive" and "Battery" not in rows and "Firmware" not in rows


def test_files_tab_manages_folders(win, tmp_path, monkeypatch):
    from PyQt6.QtCore import QMimeData, QUrl
    from PyQt6.QtWidgets import QMessageBox
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    from tests.test_gui import wait
    from hivefi import devicesync
    from hivefi.ui import device_files
    rb = rockbox(tmp_path)
    (rb / "Music" / "A").mkdir(parents=True); (rb / "Music" / "A" / "x.mp3").write_bytes(b"1" * 100)
    devicesync.write_manifest(rb, {"Music/A/x.mp3"})
    w = win; w.cfg.device_popup = False; w.cfg.device_folders = [str(rb)]
    dw = w.open_devices()

    def idle():
        for _ in range(100):
            wait(100)
            if not dw._busy:
                return
    idle(); idle()
    f = dw.files
    assert dw.dev.files and dw.tabs.isTabVisible(dw.tabs.indexOf(f)) and f.root == str(rb)
    dw.tabs.setCurrentWidget(f)
    # rename a folder: the sync record follows
    m = f.model
    idx = m.index(str(rb / "Music" / "A"))
    assert m.setData(idx, "Artist A")
    assert (rb / "Music" / "Artist A" / "x.mp3").exists() and devicesync.read_manifest(rb) == {"Music/Artist A/x.mp3"}
    assert not m.setData(m.index(str(rb / "Music" / "Artist A")), "bad/name") and "can't be used" in warned[-1]
    # move it by a drop onto another folder
    (rb / "Other").mkdir()
    md = QMimeData(); md.setUrls([QUrl.fromLocalFile(str(rb / "Music" / "Artist A"))])
    m.dropMimeData(md, 0, -1, -1, m.index(str(rb / "Other"))); idle()
    assert (rb / "Other" / "Artist A" / "x.mp3").exists() and devicesync.read_manifest(rb) == {"Other/Artist A/x.mp3"}
    # files from the computer and library tracks are copied in
    outside = tmp_path / "loose.mp3"; outside.write_bytes(b"2" * 50)
    md = QMimeData(); md.setUrls([QUrl.fromLocalFile(str(outside))])
    m.dropMimeData(md, 0, -1, -1, m.index(str(rb / "Other"))); idle()
    assert (rb / "Other" / "loose.mp3").read_bytes() == outside.read_bytes() and outside.exists()
    lib = [t for t in w.db.all_tracks("local") if t.get("path") and os.path.exists(t["path"])][:1]
    if lib:
        f._tracks_dropped(str(rb / "Other"), [lib[0]["id"]]); idle()
        assert (rb / "Other" / os.path.basename(lib[0]["path"])).exists()
    # a second copy of the same name gets " (2)"
    device_files.copy_into([outside], rb / "Other")
    assert (rb / "Other" / "loose (2).mp3").exists()
    # delete: gone from the device and from the record
    assert device_files.delete([rb / "Other" / "Artist A"], str(rb)) == (1, [])
    assert not (rb / "Other" / "Artist A").exists() and devicesync.read_manifest(rb) == set()
    # the music list is read again when it is next shown
    assert dw._files_dirty
    f.changed.emit(); dw.tabs.setCurrentIndex(1); idle()
    assert not dw._files_dirty and any(t["title"] == "loose" or t["path"].endswith("loose.mp3") for t in dw.model.tracks)
    dw.close()


def test_moves_fall_back_to_copy_and_delete(tmp_path, monkeypatch):
    from hivefi.ui import device_files
    root = tmp_path / "dev"; (root / "a" / "sub").mkdir(parents=True); (root / "a" / "sub" / "s.mp3").write_bytes(b"s")
    (root / "b").mkdir()
    real = os.rename
    monkeypatch.setattr(device_files.os, "rename", lambda *a: (_ for _ in ()).throw(OSError(95, "not supported")))
    assert device_files.move_into([root / "a"], root / "b", str(root)) == (1, [])
    monkeypatch.setattr(device_files.os, "rename", real)
    assert (root / "b" / "a" / "sub" / "s.mp3").read_bytes() == b"s" and not (root / "a").exists()
    assert device_files.move_into([root / "b"], root / "b" / "a", str(root)) == (0, [])     # never into itself


@need_ffmpeg
def test_conversions_are_made_locally_and_copies_land_whole(tmp_path, library, monkeypatch):
    """Encoders seek back to write the length; on a phone over MTP that failed and left files without one (slow to
    start, 0:00). Conversions are made in a local temporary folder and copied over in one pass, as '.part' first."""
    from hivefi import convert, devicesync
    rb = rockbox(tmp_path)
    seen = []
    real = convert.run
    monkeypatch.setattr(convert, "run", lambda src, dst, *a, **k: (seen.append(str(dst)), real(src, dst, *a, **k))[1])
    lib = devices.open_library(devices.probe(rb)); lib.load()
    p = devices.clean_profile({"convert": "lossless", "fmt": "MP3 V0 (VBR ~245 kbps)"}, "rockbox")
    st = lib.run_sync(lib.plan_sync(list(library.values()), {}, p))
    assert st["added"] == 4 and not st["errors"] and seen and not any(s.startswith(str(rb)) for s in seen)
    files = [f for f in (rb / "Music").rglob("*") if f.is_file()]
    assert files and not any(f.name.endswith(".part") for f in files)
    for f in files:                                               # every file has its length
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                             capture_output=True, text=True).stdout.strip()
        assert float(out) > 1.5, f
    # a copy cut short is not taken for a finished one; "copy again" writes everything once more
    lib.load()
    assert lib.plan_sync(list(library.values()), {}, p).keep == 4
    again = dict(p, recopy=True)
    sp = lib.plan_sync(list(library.values()), {}, again)
    assert sp.keep == 0 and len(sp.replace) == 4
    # a device that can't rename: written under its own name instead
    monkeypatch.setattr(devicesync.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(95, "no rename")))
    src = tmp_path / "s.bin"; src.write_bytes(b"abc")
    devicesync.place(src, tmp_path / "d.bin")
    assert (tmp_path / "d.bin").read_bytes() == b"abc" and not (tmp_path / "d.bin.part").exists()


@need_ffmpeg
def test_server_tracks_are_converted_and_bad_copies_repaired(tmp_path, library, monkeypatch):
    """Server tracks were downloaded as they are (FLAC) and saved under the .mp3 name the conversion should have made,
    which Rockbox could not play. They are converted now, and such files are made again by the next sync."""
    from hivefi import devicesync
    flac = library["One"]["path"]
    monkeypatch.setattr(devicesync, "_download", lambda api, t, out, timeout=60: shutil.copyfile(flac, out))
    remote = dict(title="Server Song", artist="Srv", album_artist="Srv", album="Cloud", track_no=1, duration=2.0,
                  suffix="flac", size=os.path.getsize(flac), source="remote", remote_id="r1", key="sub:r1")
    rb = rockbox(tmp_path)
    lib = devices.open_library(devices.probe(rb)); lib.load()
    p = devices.clean_profile({"convert": "lossless", "fmt": "MP3 320 kbps", "server": True}, "rockbox")
    sp = lib.plan_sync([remote], {}, p)
    assert sp.extra[0].items[0].action == "download_convert"
    st = lib.run_sync(sp)
    out = rb / sp.extra[0].items[0].rel
    assert not st["errors"] and out.suffix == ".mp3" and devicesync.sniff(out) == "mp3"
    lib.load()
    assert lib.plan_sync([remote], {}, p).keep == 1                     # done properly: left alone next time
    shutil.copyfile(flac, out)                                          # what the old sync left behind
    assert devicesync.sniff(out) == "flac" and not devicesync.content_matches(out)
    sp = lib.plan_sync([remote], {}, p)
    assert sp.keep == 0 and sp.extra[0].items[0].action == "download_convert"
    lib.run_sync(sp)
    assert devicesync.sniff(out) == "mp3"
    for path, fam in ((library["Three"]["path"], "mp3"), (library["Four"]["path"], "ogg"), (flac, "flac")):
        assert devicesync.sniff(path) == fam


@need_ffmpeg
def test_naming_change_renames_and_existing_music_is_not_copied_again(tmp_path, library):
    from hivefi import devicesync, organizer
    rb = rockbox(tmp_path)
    tracks = [library["One"], library["Three"]]
    lib = devices.open_library(devices.probe(rb)); lib.load()
    p = devices.clean_profile({}, "rockbox")
    assert lib.run_sync(lib.plan_sync(tracks, {}, p))["added"] == 2
    p["synced_full"] = devices.full_pattern(p)
    before = sorted(devicesync.read_manifest(rb))
    # another naming: the files are renamed, not sent again, and nothing is left behind
    p2 = dict(p, pattern="%albumartist% - %album%/%track% %title%", remove=True)
    lib.load(); sp = lib.plan_sync(tracks, {}, p2)
    assert sp.moved == 2 and not sp.add and not sp.replace and not sp.remove
    st = lib.run_sync(sp)
    assert st["moved"] == 2 and st["added"] == 0 and st["removed"] == 0
    after = sorted(devicesync.read_manifest(rb))
    assert after != before and all((rb / r).is_file() for r in after) and not any((rb / r).exists() for r in before)
    assert not (rb / "Music" / "Band").exists()                     # emptied folders are gone
    # music you put there yourself, in your own folders, is recognised and not copied again
    rb2 = rockbox(tmp_path / "second")
    own = rb2 / "My Stuff" / "Band - Alb" / "track one.flac"; own.parent.mkdir(parents=True)
    shutil.copyfile(library["One"]["path"], own)
    lib2 = devices.open_library(devices.probe(rb2)); lib2.load()
    sp = lib2.plan_sync(tracks, {}, p)
    assert len(sp.add) == 1 and sp.keep == 1                          # only "Three" is new
    # a duplicate an earlier (older) sync made of it is offered for removal; the original stays
    dup = rb2 / (organizer.render(library["One"], devices.full_pattern(p)) + ".flac")
    dup.parent.mkdir(parents=True); shutil.copyfile(library["One"]["path"], dup)
    devicesync.write_manifest(rb2, {dup.relative_to(rb2).as_posix()})
    lib2.load(); sp = lib2.plan_sync(tracks, {}, p)
    assert sp.dupes == 1 and [Path(t["path"]).name for t in sp.remove] == [dup.name]
    lib2.run_sync(sp)
    assert own.exists() and not dup.exists()
