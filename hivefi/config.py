"""Persistent settings (JSON in XDG config dir)."""
import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP = "hivefi"
LEGACY_APP = "musicbee-linux"       # earlier name of this app: its folders are moved over once


def _dir(env, default, app=APP) -> Path:
    base = Path(os.environ.get(env, Path.home() / default))
    p, old = base / app, base / LEGACY_APP
    if not p.exists() and old.is_dir():
        try:
            old.rename(p)
        except OSError:
            pass
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_dir() -> Path:
    return _dir("XDG_CONFIG_HOME", ".config")


def data_dir() -> Path:
    return _dir("XDG_DATA_HOME", ".local/share")


def cache_dir() -> Path:
    return _dir("XDG_CACHE_HOME", ".cache")


@dataclass
class Config:
    library_dirs: list = field(default_factory=list)
    server_url: str = ""
    username: str = ""
    password: str = ""
    sync_on_start: bool = True
    sync_start_ask: bool = False         # with sync_on_start: ask before the startup sync instead of just running it
    sync_interval_min: int = 15          # 0 = manual only
    scrobble: bool = True
    max_bitrate: int = 0                 # 0 = original / no transcoding
    volume: int = 80
    # --- audio engine / audiophile settings (see ui/audio_dialog.py)
    engine: str = "auto"                 # auto (GStreamer if available) | qt
    output_device: str = ""              # "" = system default
    bit_perfect: bool = False            # bypass all DSP and software volume
    output_rate: int = 0                 # 0 = native
    output_depth: str = "auto"           # auto | 16 | 24 | 32 | float
    resample_quality: int = 6            # 0..10
    dither: str = "none"                 # none | rpdf | tpdf | tpdf-hf
    noise_shaping: str = "none"          # none | error-feedback | simple | medium | high
    buffer_ms: int = 0                   # 0 = device default
    seek_accurate: bool = True
    gapless: bool = True
    crossfade_ms: int = 0
    crossfade_curve: str = "equal-power"  # equal-power | linear
    crossfade_manual: bool = True        # also crossfade when you skip tracks
    crossfade_same_album: bool = False   # False: consecutive album tracks stay gapless
    fade_pause_ms: int = 0
    rg_mode: str = "track"               # off | track | album
    rg_preamp: float = 0.0
    rg_fallback: float = 0.0
    rg_headroom: float = 0.0
    volume_curve: str = "linear"         # linear | cubic | db
    limiter: bool = False
    limiter_threshold_db: float = -1.0
    balance: float = 0.0
    mono: bool = False
    swap_channels: bool = False
    crossfeed: str = "off"               # off | default | cmoy | jmeier
    eq_enabled: bool = False
    eq_bands: int = 10                   # 10 | 15 | 31
    eq_shelf_ends: bool = False
    eq_preset: str = "Flat"
    eq_gains: list = field(default_factory=lambda: [0.0] * 10)   # for the current eq_bands layout
    eq_preamp: float = 0.0
    eq_auto_preamp: bool = True          # keep the preamp at minus the peak of the curve (no clipping)
    eq_user_presets: dict = field(default_factory=dict)          # name -> {"bands": n, "gains": [...]}
    libraries_off: list = field(default_factory=list)   # "navidrome" and/or local folder paths that are switched off
    auto_dj: bool = False
    shuffle: bool = False
    repeat: str = "off"                  # off | all | one
    geometry: str = ""
    state: str = ""                      # dock layout (QMainWindow.saveState)
    header_state: str = ""               # track table columns (order/width/visibility)
    header_columns: list = field(default_factory=list)   # the columns that state was saved with (new ones start hidden)
    skin: str = "MusicBee"
    view_mode: str = "albums"            # browser | albums
    list_mode: str = "albums"            # details | albums (the track list as Album and Tracks)
    show_tray: bool = True
    grid_expand: bool = True             # Albums view: a click opens the album's tracks under its row
    ui_scale: int = 100                  # percent; applied when the program starts (QT_SCALE_FACTOR)
    own_titlebar: bool = True            # window buttons inside the program (no system title bar)
    menu_separate: bool = False          # File / Edit / View... bar in its own small window instead of the main window
    close_to_tray: bool = False
    write_ratings: bool = False          # also store star ratings in local files' tags
    server_folders: list = field(default_factory=list)   # Subsonic music-folder ids to sync ([] = all libraries)
    server_folder_names: dict = field(default_factory=dict)   # id -> name of the server's libraries (last seen)
    devices: dict = field(default_factory=dict)       # iPod / Rockbox device id -> what to sync to it (see devices.py)
    device_folders: list = field(default_factory=list)   # extra folders to look for a player in (Devices → Add Folder)
    player_bar: dict = field(default_factory=dict)    # position, items, height, status, borders, colours; see ui/playerbar
    seek_style: str = "waveform"         # slider | bar | waveform | wave_line
    waveform_remote: bool = False        # also analyse streamed (server) tracks for the waveform: downloads the track
    vis_style: str = "bars"              # bars | mirror | line | radial | spectrogram | vu | auto | fx:<effect>
    vis_enabled: bool = True             # put spectrum/level analysers in the audio chain (about 1% CPU)
    vis_active: bool = False             # runtime only: a visualizer panel is visible
    vis_bars: int = 48
    vis_full_effect: str = "auto"        # unused: the old separate fullscreen effect (full screen now shows vis_style)
    vis_full_cycle: int = 30             # Auto style: seconds per effect (0 = stay)
    vis_full_quality: str = "medium"     # low | medium | high: resolution of the feedback effects
    vis_colors: str = "skin"             # colour scheme name (see ui/visualizer.SCHEMES)
    vis_custom: list = field(default_factory=lambda: ["#7a1fd8", "#ff4fb8", "#ffe14a"])   # custom low/mid/peak
    vis_peaks: bool = True
    layouts: dict = field(default_factory=dict)       # name -> saved window layout (base64)
    browser_state: str = ""              # Genre | Artist | Album splitter
    resume_mode: str = "paused"          # off | paused | play: what to do with last session's queue on start
    listenbrainz_token: str = ""          # scrobble plays to ListenBrainz when set
    listenbrainz_url: str = "https://api.listenbrainz.org"
    shortcuts: dict = field(default_factory=dict)        # menu command -> shortcut ('' = none); only the changed ones
    lyrics_online: bool = False          # look tracks without lyrics up on LRCLIB (sends artist/title/album)
    lyrics_save_sidecar: bool = False    # keep what was found as a .lrc/.txt file beside the song
    watch_folders: bool = False          # rescan automatically when files appear in the library folders
    inbox_dir: str = ""                  # new music dropped here is tagged-named and moved into the library
    inbox_target: str = ""               # library folder the inbox files go to (default: the first enabled one)
    inbox_pattern: str = "%albumartist%/%album%/%disc%%track% - %title%"
    podcast_dir: str = ""                # where downloaded episodes go (empty = the app's data folder)
    ignore_articles: list = field(default_factory=lambda: ["the"])   # leading words ignored when sorting artists/albums
    lastfm_key: str = ""                # the user's own Last.fm API key / secret (last.fm/api/account/create)
    lastfm_secret: str = ""
    lastfm_session: str = ""            # filled in by Connect (browser authorisation)
    lastfm_user: str = ""
    lastfm_url: str = "https://ws.audioscrobbler.com/2.0/"
    lastfm_love_stars: bool = False      # starring a song also loves it on Last.fm
    notify_track: bool = False           # a desktop notification when the song changes
    notify_only_inactive: bool = True    # ... but not while the Hivefi window is in front
    animations: bool = True              # short fades on tab switches, jumps and opened albums
    sftp_servers: list = field(default_factory=list)   # music on servers over SSH: {id, name, host, port, user, ...}
    device_popup: bool = True            # open the Devices window when an iPod / Rockbox player is plugged in
    extra_panels: list = field(default_factory=list)   # View → Panels → Add Panel copies: {"id", "kind", own settings}
    np_fields: list = field(default_factory=lambda: ["title", "artist", "album"])   # what Now Playing shows, in order
    np_labels: bool = False              # ... with the name of each field in front
    check_updates: bool = True           # look for a newer version on GitHub at startup
    github_token: str = ""               # optional; needed to update from a private repo (else `gh auth token`)

    NAVIDROME = "navidrome"

    def lib_enabled(self, key: str) -> bool:
        return key not in self.libraries_off

    def set_lib_enabled(self, key: str, on: bool):
        off = [k for k in self.libraries_off if k != key]
        self.libraries_off = off if on else off + [key]

    @staticmethod
    def server_lib_key(folder_id) -> str:
        """libraries_off key of one library (music folder) on the server."""
        return f"{Config.NAVIDROME}:{folder_id}"

    def enabled_tracks(self, tracks) -> list:
        """Tracks of the libraries that are switched on (a plain copy when nothing is switched off)."""
        if not self.libraries_off:
            return list(tracks)
        return [t for t in tracks if self.track_enabled(t)]

    @property
    def lastfm_connected(self) -> bool:
        return bool(self.lastfm_key and self.lastfm_secret and self.lastfm_session)

    @property
    def server_enabled(self) -> bool:
        return self.server_configured and self.lib_enabled(self.NAVIDROME)

    @property
    def disabled_dirs(self) -> list:
        return [d for d in self.library_dirs if not self.lib_enabled(d)]

    def track_enabled(self, t: dict) -> bool:
        """Is this track part of a library that is currently switched on?"""
        if t["source"] == "sftp":
            return self.lib_enabled(f"sftp:{t.get('folder_id')}")
        if t["source"] == "remote":
            if not self.lib_enabled(self.NAVIDROME):
                return False
            fid = t.get("folder_id")
            return fid is None or self.lib_enabled(self.server_lib_key(fid))
        if not self.libraries_off:
            return True
        p = t.get("path") or ""
        covering = [d for d in self.library_dirs if p.startswith(d.rstrip("/") + "/")]
        return not covering or any(self.lib_enabled(d) for d in covering)

    @property
    def server_configured(self) -> bool:
        return bool(self.server_url and self.username and self.password)

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or config_dir() / "config.json"
        c = cls()
        try:
            data = json.loads(path.read_text())
            for k, v in data.items():
                if hasattr(c, k):
                    setattr(c, k, v)
            if "replaygain" in data and "rg_mode" not in data:      # legacy boolean
                c.rg_mode = "track" if data["replaygain"] else "off"
            c.eq_user_presets = {n: (v if isinstance(v, dict) else {"bands": 10, "gains": list(v)})
                                 for n, v in c.eq_user_presets.items()}
            c.vis_active = False                                     # runtime flag, never persisted as on
            if c.skin == "MusicBee Classic":                         # skin renamed with the app
                c.skin = "Classic"
            if len(c.eq_gains) != c.eq_bands:
                c.eq_gains = [0.0] * c.eq_bands
        except (OSError, ValueError):
            pass
        c._path = path
        return c

    def save(self):
        path = getattr(self, "_path", None) or config_dir() / "config.json"
        d = asdict(self)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f, indent=2)
        os.replace(tmp, path)
