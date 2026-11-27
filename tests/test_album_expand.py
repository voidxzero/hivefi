"""The album opened under its row in the Albums grid: its whole track list can be scrolled into view."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtWidgets import QApplication
from tests.test_gui import wait

_APP: list = []


def _tracks(albums, big, n_big):
    return [dict(id=a * 1000 + n, title=f"T{n}", artist=f"Ar{a}", album_artist=f"Ar{a}", album=f"Al{a}", year=2000,
                 genre="x", duration=200, disc_no=1, track_no=n + 1, path="", source="local")
            for a in range(albums) for n in range(n_big if a == big else 5)]


def _grid(tracks, w, h):
    from hivefi.ui.album_grid import AlbumGrid
    _APP.append(QApplication.instance() or QApplication([]))
    g = AlbumGrid(lambda: None); g.set_flat(True); g.resize(w, h); g.show(); g.set_tracks(tracks); wait(100)
    return g


def test_long_album_scrolls_when_the_grid_alone_fits():
    # Four albums fit without the band, so opening it is what brings the scroll bar. That used to start a loop
    # (band out -> no bar -> wider view -> band reopened -> bar back) that kept throwing the view back to the top.
    g = _grid(_tracks(4, 1, 40), 900, 500)
    try:
        g.setCurrentRow(1); wait(300)
        sb = g.verticalScrollBar()
        assert sb.maximum() > 0
        sb.setValue(sb.maximum()); wait(200)
        assert sb.value() == sb.maximum()                              # the scroll position is kept
        band, vp = g.visualItemRect(g._spacer), g.viewport().rect()
        assert band.bottom() <= vp.bottom() and g.panel.geometry() == band
        assert band.height() >= g.panel.height_for(band.width())       # every track row fits in the band
    finally:
        g.close(); g.deleteLater()


def test_band_follows_its_row_when_the_columns_change():
    g = _grid(_tracks(12, 7, 30), 900, 500)
    try:
        g.setCurrentRow(7); wait(300)
        album = g.item(7)
        for width in (560, 1300, 700):
            g.resize(width, 500); wait(300)
            assert sum(1 for i in range(g.count()) if g.item(i).data(0x0100) is None) == 1   # exactly one band
            band = g.visualItemRect(g._spacer)
            row_y = g.visualItemRect(album).y()
            assert band.y() == row_y + g.visualItemRect(album).height()   # straight under the album's row
            nxt = g.row(g._spacer) + 1
            if nxt < g.count():
                assert g.visualItemRect(g.item(nxt)).y() >= band.bottom()    # the rows after it are pushed down
    finally:
        g.close(); g.deleteLater()
