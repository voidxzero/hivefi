"""Preset pack downloads (offline: a fake GitHub response serving a tarball)."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import io
import tarfile

import pytest

from hivefi import presetpacks


def _tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name); info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class _Resp:
    def __init__(self, data):
        self.data, self.headers = data, {"Content-Length": str(len(data))}

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        for i in range(0, len(self.data), n):
            yield self.data[i:i + n]


class _Session:
    def __init__(self, data):
        self.data, self.urls = data, []

    def get(self, url, **kw):
        self.urls.append(url); return _Resp(self.data)


def test_download_unpacks_presets_and_notes_only(tmp_path):
    data = _tarball({"projectM-presets-abc/LICENSE.md": b"licence text",
                     "projectM-presets-abc/Fractal/one.milk": b"zoom=1.01\n",
                     "projectM-presets-abc/Fractal/deep/two.milk": b"rot=0.1\n",
                     "projectM-presets-abc/textures/x.jpg": b"jpg",
                     "projectM-presets-abc/../../escape.milk": b"bad",
                     "/abs.milk": b"bad"})
    pack = presetpacks.PACKS[0]
    seen = []
    n = presetpacks.download(tmp_path, pack, progress=lambda g, t: seen.append((g, t)), session=_Session(data))
    d = presetpacks.pack_dir(tmp_path, pack)
    assert n == 2 and presetpacks.installed(tmp_path, pack) == 2
    assert (d / "Fractal" / "one.milk").exists() and (d / "Fractal" / "deep" / "two.milk").exists()
    assert (d / "LICENSE.md").read_bytes() == b"licence text" and not (d / "textures").exists()
    assert not (tmp_path / "escape.milk").exists() and not (tmp_path.parent / "escape.milk").exists()
    assert seen and seen[-1][0] == len(data)
    presetpacks.remove(tmp_path, pack)
    assert presetpacks.installed(tmp_path, pack) == 0


def test_cancel_and_bad_archive_leave_the_old_copy(tmp_path):
    pack = presetpacks.PACKS[0]
    presetpacks.download(tmp_path, pack, session=_Session(_tarball({"r-x/a.milk": b"zoom=1\n"})))
    with pytest.raises(OSError):
        presetpacks.download(tmp_path, pack, cancelled=lambda: True, session=_Session(_tarball({"r-x/b.milk": b"x"})))
    with pytest.raises(OSError):
        presetpacks.download(tmp_path, pack, session=_Session(b"not a tarball"))
    assert presetpacks.installed(tmp_path, pack) == 1          # the earlier download is still there
    assert not any(p.name.startswith(".") for p in tmp_path.iterdir())


def test_pack_presets_appear_in_nested_effect_menus(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")  # noqa: F841
    from PyQt6.QtWidgets import QApplication, QMenu
    from hivefi import vizfx
    from hivefi.ui.visualizer import fill_effects_menu
    app = QApplication.instance() or QApplication([])  # noqa: F841
    monkeypatch.setattr(vizfx, "preset_dir", lambda: tmp_path)
    (tmp_path / "packA" / "Cat").mkdir(parents=True)
    (tmp_path / "packA" / "Cat" / "Same.milk").write_text("zoom=1.02\n")
    (tmp_path / "Same.milk").write_text("zoom=1.03\n")
    names = [c.name for c in vizfx.effect_classes()]
    assert len(names) == len(set(names)) and "Same" in names and any(n.startswith("Same (") for n in names)
    picked = []
    m = QMenu(); fill_effects_menu(m, None, picked.append)
    presets = next(a.menu() for a in m.actions() if a.menu() and a.text().startswith("Presets"))
    presets.aboutToShow.emit()
    titles = [a.text() for a in presets.actions()]
    assert "packA" in titles and "Same" in titles                # folders become submenus, loose files stay on top
