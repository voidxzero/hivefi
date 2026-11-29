"""Music on a server over SSH: tags from a few ranges of each file, rescans, covers, streaming with seeking, fetching
for devices, and the window. Runs against an sshd of its own on 127.0.0.1 (skipped without OpenSSH's sshd)."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from hivefi import scanner, sftp
from tests.test_gui import win, wait  # noqa: F401 - the shared window fixture

SSHD = shutil.which("sshd") or ("/usr/sbin/sshd" if os.path.exists("/usr/sbin/sshd") else None)
pytestmark = pytest.mark.skipif(not (SSHD and shutil.which("ssh") and shutil.which("ffmpeg")),
                                reason="needs OpenSSH (ssh, sshd) and ffmpeg")


def _ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    d = tmp_path_factory.mktemp("sshd")
    for k in ("host_key", "client_key"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / k)], check=True)
    shutil.copy(d / "client_key.pub", d / "authorized_keys"); (d / "authorized_keys").chmod(0o600)
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0)); port = so.getsockname()[1]
    (d / "sshd_config").write_text(f"Port {port}\nListenAddress 127.0.0.1\nHostKey {d}/host_key\nPidFile {d}/pid\n"
                                   f"AuthorizedKeysFile {d}/authorized_keys\nPasswordAuthentication no\nUsePAM no\n"
                                   "StrictModes no\nLogLevel ERROR\n")
    p = subprocess.Popen([SSHD, "-D", "-f", str(d / "sshd_config")])
    music = d / "music"
    (music / "Artist A" / "Album One").mkdir(parents=True); (music / "Artist B" / "Second (2020)").mkdir(parents=True)
    big = d / "big.jpg"
    _ff("-f", "lavfi", "-i", "color=c=gray:s=1400x1400,noise=alls=100:allf=t", "-frames:v", "1", "-q:v", "2", big)
    tag = lambda **kw: [x for k, v in kw.items() for x in ("-metadata", f"{k}={v}")]  # noqa: E731
    _ff("-f", "lavfi", "-i", "sine=d=40", "-i", big, "-map", "0", "-map", "1", "-c:a", "libmp3lame", "-b:a", "192k",
        "-c:v", "mjpeg", "-id3v2_version", "3", *tag(title="Ünï 'Song'", artist="Artist A", album="Album One", track=1),
        music / "Artist A" / "Album One" / "01 Ünï 'Song'.mp3")
    _ff("-f", "lavfi", "-i", "sine=d=30:sample_rate=48000", "-i", big, "-map", "0", "-map", "1", "-c:a", "flac",
        "-c:v", "mjpeg", "-disposition:v", "attached_pic", *tag(title="Flac Track", artist="Artist A", album="Album One",
                                                              track=2), music / "Artist A" / "Album One" / "02 Flac.flac")
    _ff("-f", "lavfi", "-i", "sine=d=60", "-c:a", "aac", "-b:a", "192k",
        *tag(title="Moov At End", artist="Artist B", album="Second", date=2020, track=1),
        music / "Artist B" / "Second (2020)" / "01 Moov.m4a")
    _ff("-f", "lavfi", "-i", "sine=d=20", "-c:a", "libvorbis", music / "Artist B" / "untagged.ogg")
    _ff("-f", "lavfi", "-i", "testsrc=size=200x200:rate=1", "-frames:v", "1", music / "Artist B" / "Second (2020)" / "cover.jpg")
    old = os.environ.get("HIVEFI_SSH_OPTS")
    os.environ["HIVEFI_SSH_OPTS"] = f"-o UserKnownHostsFile={d}/known_hosts"
    srv = sftp.Server(id="t1", name="Test Server", host="127.0.0.1", port=port, key_file=str(d / "client_key"),
                      root=str(music))
    sftp.SERVERS[srv.id] = srv
    for _ in range(50):                                   # sshd up?
        try:
            sftp.test(srv); break
        except sftp.SSHError:
            time.sleep(0.1)
    yield srv
    p.terminate(); p.wait()
    if old is None:
        os.environ.pop("HIVEFI_SSH_OPTS", None)
    else:
        os.environ["HIVEFI_SSH_OPTS"] = old


def test_connection_report_and_errors(server):
    assert "Connected to Test Server" in sftp.test(server)
    with pytest.raises(sftp.SSHError, match="could not be opened|No such"):
        sftp.test(sftp.Server(**{**server.__dict__, "root": "/no/such/folder"}))
    with pytest.raises(sftp.SSHError):
        sftp.test(sftp.Server(**{**server.__dict__, "port": 1}))


@pytest.mark.parametrize("on_server", [True, False], ids=["python-on-server", "head-and-tail"])
def test_scan_reads_the_same_tags_as_a_local_read(server, tmp_path, monkeypatch, on_server):
    """With python3 on the server only the tag bytes travel (pictures are left there and fetched when shown);
    without it the start and end of each file are read. Both must give what reading the file here gives."""
    from hivefi import art
    from hivefi.db import Database
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    if not on_server:
        monkeypatch.setattr(sftp, "has_python", lambda s: False)
    sent = []
    real_remote, real_ranges = sftp.read_tags_remote, sftp.read_ranges
    monkeypatch.setattr(sftp, "read_tags_remote", lambda *a, **k: (lambda r: (sent.append(sum(
        len(b) for _s, h, _p in r.values() for _o, b in h)), r)[1])(real_remote(*a, **k)))
    monkeypatch.setattr(sftp, "read_ranges", lambda *a, **k: (lambda r: (sent.append(sum(
        len(b) for _s, h in r.values() for _o, b in h)), r)[1])(real_ranges(*a, **k)))
    db = Database(tmp_path / "l.db")
    assert sftp.scan(db, server) == (4, 0)
    tracks = {t["rpath"]: t for t in db.all_tracks("sftp")}
    assert len(tracks) == 4
    for rel, t in tracks.items():
        real = scanner.read_tags(os.path.join(server.root, rel))
        for k in ("title", "artist", "album", "track_no", "year", "sample_rate", "suffix", "size"):
            assert t.get(k) == real.get(k), (rel, k)
        assert abs(t["duration"] - real["duration"]) < 0.2 and t["folder_id"] == "t1" and t["path"] is None
    assert tracks["Artist B/untagged.ogg"]["title"] == "untagged"
    # covers: embedded (the 1.4 MP cover of the MP3, past the first read) and the folder's picture
    mp3 = tracks["Artist A/Album One/01 Ünï 'Song'.mp3"]
    flac = tracks["Artist A/Album One/02 Flac.flac"]
    for t in (mp3, flac):                                 # the very picture inside the file
        assert sftp.get_art(t) == art._embedded(os.path.join(server.root, t["rpath"])) and len(sftp.get_art(t)) > 500_000
    if on_server:                                         # the pictures stayed on the server during the scan
        assert sum(sent) < 600_000, sum(sent)
    assert sftp.get_art(tracks["Artist B/Second (2020)/01 Moov.m4a"]).startswith(b"\xff\xd8")
    # nothing changed: nothing read again; a change, an addition and a removal are picked up
    assert sftp.scan(db, server) == (0, 0)
    root = Path(server.root)
    shutil.copy(root / "Artist B" / "untagged.ogg", root / "Artist B" / "copy.ogg")
    (root / "Artist B" / "untagged.ogg").unlink()
    assert sftp.scan(db, server) == (1, 1)
    assert {t["rpath"] for t in db.all_tracks("sftp")} >= {"Artist B/copy.ogg"}
    shutil.move(root / "Artist B" / "copy.ogg", root / "Artist B" / "untagged.ogg")      # as it was


def test_streaming_with_ranges_and_fetching(server, tmp_path):
    rel = "Artist A/Album One/01 Ünï 'Song'.mp3"
    real = (Path(server.root) / rel).read_bytes()
    t = dict(folder_id="t1", rpath=rel, size=len(real))
    url = sftp.Bridge.get().url(t)
    assert urllib.request.urlopen(url).read() == real
    r = urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=700000-700099"}))
    assert r.status == 206 and r.headers["Content-Range"] == f"bytes 700000-700099/{len(real)}" and r.read() == real[700000:700100]
    r = urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=-64"}))
    assert r.read() == real[-64:]
    got = []
    sftp.fetch_track(t, tmp_path / "x.mp3", got.append)
    assert (tmp_path / "x.mp3").read_bytes() == real and sum(got) == len(real)
    with pytest.raises(sftp.SSHError):
        sftp.fetch_track(dict(t, rpath="no/such.mp3"), tmp_path / "y.mp3")
    assert not (tmp_path / "y.mp3").exists()


def test_server_tracks_sync_to_a_device(server, tmp_path):
    from hivefi import devices, devicesync
    from hivefi.db import Database
    db = Database(tmp_path / "l.db"); sftp.scan(db, server)
    tracks = db.all_tracks("sftp")
    rb = tmp_path / "rb"; (rb / ".rockbox").mkdir(parents=True)
    lib = devices.open_library(devices.probe(rb)); lib.load()
    p = devices.clean_profile({"convert": "lossless", "fmt": "MP3 320 kbps"}, "rockbox")
    assert all(devices.usable(t, p) for t in tracks)
    sp = lib.plan_sync(tracks, {}, p)
    st = lib.run_sync(sp)
    assert st["added"] == len(tracks) and not st["errors"]
    files = sorted(f for f in (rb / "Music").rglob("*") if f.is_file())
    assert len(files) == len(tracks)
    assert {f.suffix for f in files} == {".mp3", ".m4a", ".ogg"}                      # the FLAC was converted
    assert all(devicesync.content_matches(f) for f in files)
    lib.load()
    assert lib.plan_sync(tracks, {}, p).keep == len(tracks)                          # and left alone next time


def test_in_the_window(win, server, monkeypatch):
    w = win
    w.cfg.sftp_servers = [dict(id="t1", name="Test Server", host=server.host, port=server.port,
                               key_file=server.key_file, root=server.root)]
    w._rebuild_api()
    w.scan_servers()
    for _ in range(100):
        wait(100)
        if not w._sftp_worker.isRunning() and w.db.all_tracks("sftp"):
            break
    tracks = w._tracks("sftp")
    assert len(tracks) >= 4
    w.refresh_playlists()
    assert ("sftp", "t1") in w._items and w._items[("sftp", "t1")].text(0) == "Test Server"
    w.source = ("sftp", "t1"); w.load_source()
    assert w.model.rowCount() == len(tracks)
    assert w._resolve(tracks[0]).toString().startswith("http://127.0.0.1:")
    idx = w._folder_index("sftp")
    assert [n for n, _p, _c in idx.children("t1", "")] == ["Artist A", "Artist B"]
    # switched off: gone from the library views
    w.set_library_enabled("sftp:t1", False)
    assert not w._tracks("sftp")
    w.set_library_enabled("sftp:t1", True)
    assert w._tracks("sftp")
    # Preferences: the tab lists it, and saving keeps it
    from hivefi.ui.settings_dialog import SettingsDialog
    dlg = SettingsDialog(w.cfg, w)
    assert dlg.sftp_tab.list.count() == 1 and dlg.sftp_tab.f_host.text() == server.host
    dlg.apply()
    assert w.cfg.sftp_servers[0]["root"] == server.root
    w.cfg.sftp_servers = []; w._rebuild_api()
