"""A small ctypes binding to libgpod, the library that reads and writes the music database of iPods running Apple's
firmware (iTunesDB, artwork, the checksums newer models want). Only what Hivefi needs is mapped.

libgpod is optional: without it, iPods with Apple's firmware can still be identified (model, firmware, storage) but
their music cannot be listed or changed. Rockbox needs nothing: its music is plain files."""
import ctypes as C
import ctypes.util
import os
import threading
import time

S = C.c_char_p


class GList(C.Structure):
    pass


GList._fields_ = [("data", C.c_void_p), ("next", C.POINTER(GList)), ("prev", C.POINTER(GList))]


class GError(C.Structure):
    _fields_ = [("domain", C.c_uint32), ("code", C.c_int), ("message", S)]


class IpodInfo(C.Structure):
    _fields_ = [("model_number", S), ("capacity", C.c_double), ("ipod_model", C.c_int), ("ipod_generation", C.c_int),
                ("musicdirs", C.c_uint)]


class Playlist(C.Structure):
    _fields_ = [("itdb", C.c_void_p), ("name", S), ("type", C.c_uint8), ("flag1", C.c_uint8), ("flag2", C.c_uint8),
                ("flag3", C.c_uint8), ("num", C.c_int), ("members", C.POINTER(GList)), ("is_spl", C.c_int)]


class Database(C.Structure):
    _fields_ = [("tracks", C.POINTER(GList)), ("playlists", C.POINTER(GList)), ("filename", S), ("device", C.c_void_p)]


_STR1 = "title ipod_path album artist genre filetype comment category composer grouping description podcasturl podcastrss"
_STR2 = ("subtitle tvshow tvepisode tvnetwork albumartist keywords sort_artist sort_title sort_album sort_albumartist "
         "sort_composer sort_tvshow")
STRINGS = set(_STR1.split()) | set(_STR2.split())
u8, u16, u32, i32, u64 = C.c_uint8, C.c_uint16, C.c_uint32, C.c_int32, C.c_uint64


class Track(C.Structure):
    """The start of Itdb_Track (libgpod 0.8), up to mediatype; Hivefi never allocates one itself."""
    _fields_ = ([("itdb", C.c_void_p)] + [(n, S) for n in _STR1.split()] + [("chapterdata", C.c_void_p)]
                + [(n, S) for n in _STR2.split()] + [
        ("id", u32), ("size", u32), ("tracklen", i32), ("cd_nr", i32), ("cds", i32), ("track_nr", i32),
        ("tracks", i32), ("bitrate", i32), ("samplerate", u16), ("samplerate_low", u16), ("year", i32),
        ("volume", i32), ("soundcheck", u32), ("time_added", C.c_long), ("time_modified", C.c_long),
        ("time_played", C.c_long), ("bookmark_time", u32), ("rating", u32), ("playcount", u32),
        ("playcount2", u32), ("recent_playcount", u32), ("transferred", C.c_int), ("BPM", C.c_int16),
        ("app_rating", u8), ("type1", u8), ("type2", u8), ("compilation", u8), ("starttime", u32),
        ("stoptime", u32), ("checked", u8), ("dbid", u64), ("drm_userid", u32), ("visible", u32),
        ("filetype_marker", u32), ("artwork_count", u16), ("artwork_size", u32), ("samplerate2", C.c_float),
        ("unk126", u16), ("unk132", u32), ("time_released", C.c_long), ("unk144", u16), ("explicit_flag", u16),
        ("unk148", u32), ("unk152", u32), ("skipcount", u32), ("recent_skipcount", u32), ("last_skipped", u32),
        ("has_artwork", u8), ("skip_when_shuffling", u8), ("remember_playback_position", u8), ("flag4", u8),
        ("dbid2", u64), ("lyrics_flag", u8), ("movie_flag", u8), ("mark_unplayed", u8), ("unk179", u8),
        ("unk180", u32), ("pregap", u32), ("samplecount", u64), ("unk196", u32), ("postgap", u32), ("unk204", u32),
        ("mediatype", u32)])


MEDIATYPE_AUDIO = 1
PT, PD, PP = C.POINTER(Track), C.POINTER(Database), C.POINTER(Playlist)
_API = [
    ("itdb_parse", PD, [S, C.c_void_p]), ("itdb_write", C.c_int, [PD, C.c_void_p]), ("itdb_free", None, [PD]),
    ("itdb_init_ipod", C.c_int, [S, S, S, C.c_void_p]),
    ("itdb_track_new", PT, []), ("itdb_track_add", None, [PD, PT, i32]), ("itdb_track_remove", None, [PT]),
    ("itdb_cp_track_to_ipod", C.c_int, [PT, S, C.c_void_p]), ("itdb_filename_on_ipod", C.c_void_p, [PT]),
    ("itdb_track_set_thumbnails_from_data", C.c_int, [PT, C.c_char_p, C.c_size_t]),
    ("itdb_playlist_mpl", PP, [PD]), ("itdb_playlist_new", PP, [S, C.c_int]), ("itdb_playlist_add", None, [PD, PP, i32]),
    ("itdb_playlist_remove", None, [PP]), ("itdb_playlist_add_track", None, [PP, PT, i32]),
    ("itdb_playlist_remove_track", None, [PP, PT]), ("itdb_playlist_is_mpl", C.c_int, [PP]),
    ("itdb_playlist_is_podcasts", C.c_int, [PP]), ("itdb_playlist_contains_track", C.c_int, [PP, PT]),
    ("itdb_device_new", C.c_void_p, []), ("itdb_device_free", None, [C.c_void_p]),
    ("itdb_device_set_mountpoint", None, [C.c_void_p, S]), ("itdb_device_read_sysinfo", C.c_int, [C.c_void_p]),
    ("itdb_device_get_ipod_info", C.POINTER(IpodInfo), [C.c_void_p]),
    ("itdb_device_get_sysinfo", C.c_void_p, [C.c_void_p, S]),
    ("itdb_device_supports_artwork", C.c_int, [C.c_void_p]),
    ("itdb_info_get_ipod_model_name_string", S, [C.c_int]),
    ("itdb_info_get_ipod_generation_string", S, [C.c_int]),
]
_lib = _glib = None
_tried = False
LOCK = threading.RLock()        # libgpod is not thread-safe: one call at a time


def load():
    """The library, or None when libgpod is not installed. HIVEFI_LIBGPOD may name the .so file."""
    global _lib, _glib, _tried
    if _tried:
        return _lib
    _tried = True
    names = [os.environ.get("HIVEFI_LIBGPOD"), ctypes.util.find_library("gpod"), "libgpod.so.4"]
    for n in filter(None, names):
        try:
            lib = C.CDLL(n)
            for name, res, args in _API:
                f = getattr(lib, name); f.restype = res; f.argtypes = args
            _glib = C.CDLL(ctypes.util.find_library("glib-2.0") or "libglib-2.0.so.0")
            _glib.g_strdup.restype = C.c_void_p; _glib.g_strdup.argtypes = [S]
            _glib.g_free.restype = None; _glib.g_free.argtypes = [C.c_void_p]
            _lib = lib
            break
        except (OSError, AttributeError):
            continue
    return _lib


def available() -> bool:
    return load() is not None


class GpodError(RuntimeError):
    pass


def _check(ok, err, what):
    if not ok:
        msg = err.contents.message.decode("utf-8", "replace") if err else "unknown error"
        raise GpodError(f"{what}: {msg}")


def _gstr(ptr) -> str:
    """A g_malloc'd string returned by libgpod, freed here."""
    if not ptr:
        return ""
    try:
        return C.cast(ptr, S).value.decode("utf-8", "replace")
    finally:
        _glib.g_free(ptr)


def _iter(glist, typ):
    n = glist
    while n:
        yield C.cast(n.contents.data, C.POINTER(typ))
        n = n.contents.next


def _s(b) -> str:
    return b.decode("utf-8", "replace") if b else ""


def set_str(track: PT, field: str, value: str):
    """Set a string field; libgpod frees it with the track, so it is g_strdup'd."""
    off = getattr(Track, field).offset
    slot = C.c_void_p.from_address(C.addressof(track.contents) + off)
    if slot.value:
        _glib.g_free(slot.value)
    slot.value = _glib.g_strdup(value.encode("utf-8")) if value else None


def device_info(mount) -> dict:
    """Model name, generation, capacity and SysInfo values as libgpod knows them ({} without libgpod)."""
    lib = load()
    if not lib:
        return {}
    with LOCK:
        dev = lib.itdb_device_new()
        try:
            lib.itdb_device_set_mountpoint(dev, os.fsencode(mount))
            lib.itdb_device_read_sysinfo(dev)
            out = {}
            info = lib.itdb_device_get_ipod_info(dev)
            if info:
                i = info.contents
                out["model_number"] = _s(i.model_number)
                out["model"] = _s(lib.itdb_info_get_ipod_model_name_string(i.ipod_model))
                out["generation"] = _s(lib.itdb_info_get_ipod_generation_string(i.ipod_generation))
                out["capacity_gb"] = i.capacity
            out["artwork"] = bool(lib.itdb_device_supports_artwork(dev))
            return out
        finally:
            lib.itdb_device_free(dev)


def init_ipod(mount, model_number="MA450", name="iPod"):
    """Create an empty iPod_Control tree (used by the tests, and for an iPod whose database is gone)."""
    lib = load()
    err = C.POINTER(GError)()
    with LOCK:
        _check(lib.itdb_init_ipod(os.fsencode(mount), model_number.encode(), name.encode(), C.byref(err)), err,
               "Could not set up the iPod")


class ITunesDB:
    """An iPod's opened music database. Nothing reaches the device's database until save()."""

    def __init__(self, mount):
        self.lib = load()
        if not self.lib:
            raise GpodError("libgpod is not installed")
        self.mount = mount
        err = C.POINTER(GError)()
        with LOCK:
            self.db = self.lib.itdb_parse(os.fsencode(mount), C.byref(err))
        _check(bool(self.db), err, "Could not read the iPod's music database")

    def close(self):
        if self.db:
            with LOCK:
                self.lib.itdb_free(self.db)
            self.db = None

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass

    # --- reading ---
    def tracks(self) -> list:
        with LOCK:
            return list(_iter(self.db.contents.tracks, Track))

    def playlists(self) -> list:
        """[(name, Playlist*, [Track*])], without the master playlist (the whole library) and Podcasts."""
        out = []
        with LOCK:
            for p in _iter(self.db.contents.playlists, Playlist):
                if self.lib.itdb_playlist_is_mpl(p) or self.lib.itdb_playlist_is_podcasts(p):
                    continue
                out.append((_s(p.contents.name), p, list(_iter(p.contents.members, Track))))
        return out

    def name(self) -> str:
        """The iPod's own name (what iTunes calls it), kept as the master playlist's name."""
        with LOCK:
            mpl = self.lib.itdb_playlist_mpl(self.db)
            return _s(mpl.contents.name) if mpl else ""

    def filename(self, t: PT) -> str:
        with LOCK:
            return _gstr(self.lib.itdb_filename_on_ipod(t))

    @staticmethod
    def as_dict(t: PT) -> dict:
        c = t.contents
        sr = c.samplerate or int(c.samplerate2 or 0)
        return dict(title=_s(c.title), artist=_s(c.artist), album=_s(c.album), album_artist=_s(c.albumartist) or _s(c.artist),
                    genre=_s(c.genre), composer=_s(c.composer), year=c.year, track_no=c.track_nr, disc_no=c.cd_nr or 1,
                    duration=c.tracklen / 1000, size=c.size, bitrate=c.bitrate, sample_rate=sr,
                    filetype=_s(c.filetype), rating=round(c.rating / 20), play_count=c.playcount,
                    ipod_path=_s(c.ipod_path), last_played=c.time_played, date_added=c.time_added,
                    recent_plays=c.recent_playcount)

    # --- changing ---
    def add_track(self, src: str, meta: dict, artwork: bytes | None = None) -> PT:
        """Copy a file the iPod can play onto it and add it to the library (the master playlist)."""
        lib = self.lib
        err = C.POINTER(GError)()
        with LOCK:
            t = lib.itdb_track_new()
            for k in ("title", "artist", "album", "albumartist", "genre", "composer", "comment", "filetype"):
                if meta.get(k):
                    set_str(t, k, str(meta[k]))
            c = t.contents
            for k in ("track_nr", "cd_nr", "year", "tracklen", "bitrate", "rating", "soundcheck", "tracks", "cds"):
                if meta.get(k):
                    setattr(c, k, int(meta[k]))
            sr = int(meta.get("samplerate") or 0)
            c.samplerate = sr if sr < 65536 else 0
            c.samplerate2 = float(sr)
            c.size = os.path.getsize(src)
            c.mediatype = MEDIATYPE_AUDIO
            c.time_added = c.time_modified = int(meta.get("time_added") or 0) or int(time.time())
            if artwork:
                lib.itdb_track_set_thumbnails_from_data(t, artwork, len(artwork))
            lib.itdb_track_add(self.db, t, -1)
            lib.itdb_playlist_add_track(lib.itdb_playlist_mpl(self.db), t, -1)
            if not lib.itdb_cp_track_to_ipod(t, os.fsencode(src), C.byref(err)):
                self._drop(t)
                _check(False, err, os.path.basename(src))
        return t

    def _drop(self, t: PT):
        """Take a track out of every playlist and the library (libgpod frees it)."""
        for p in _iter(self.db.contents.playlists, Playlist):
            while self.lib.itdb_playlist_contains_track(p, t):
                self.lib.itdb_playlist_remove_track(p, t)
        self.lib.itdb_track_remove(t)

    def remove_track(self, t: PT, delete_file=True):
        with LOCK:
            path = _gstr(self.lib.itdb_filename_on_ipod(t)) if delete_file else ""
            self._drop(t)
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

    def new_playlist(self, name: str, tracks=()) -> PP:
        with LOCK:
            p = self.lib.itdb_playlist_new(name.encode("utf-8"), 0)
            self.lib.itdb_playlist_add(self.db, p, -1)
            for t in tracks:
                self.lib.itdb_playlist_add_track(p, t, -1)
        return p

    def set_playlist_tracks(self, p: PP, tracks):
        with LOCK:
            for t in list(_iter(p.contents.members, Track)):
                self.lib.itdb_playlist_remove_track(p, t)
            for t in tracks:
                self.lib.itdb_playlist_add_track(p, t, -1)

    def remove_playlist(self, p: PP):
        with LOCK:
            self.lib.itdb_playlist_remove(p)

    def save(self):
        err = C.POINTER(GError)()
        with LOCK:
            _check(self.lib.itdb_write(self.db, C.byref(err)), err, "Could not write the iPod's music database")
