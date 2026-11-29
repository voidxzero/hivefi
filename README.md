# Hivefi

A music manager and player for Linux (PyQt6 + GStreamer) with two-way **Navidrome / Subsonic** sync, an audiophile
playback chain, dockable panels, skins and full-screen visualizers.

![Albums view with an album opened under its row](docs/screenshots/albums.png)

## Install

```
./install.sh --deps   # system packages (Qt6, GStreamer, PyGObject, ffmpeg) via pacman / dnf / apt
./install.sh          # desktop entry + ~/.local/bin/hivefi, runs straight from this folder
./run.sh              # or run from the source tree
```

Arch: `packaging/arch/PKGBUILD` (`cd packaging/arch && makepkg -si`). Tests: `pytest`.

## Library

- **Albums, Columns or Album and Tracks:** a cover grid with an A–Z strip (a clicked album opens under its row), a
  Genre → Artist → Album browser, and a track list grouped by album or as sortable, configurable columns.
- **Tabs** (Ctrl+T) each keep their own source, search, selection, sort and scroll position, and are restored at start-up.
- **Everything links:** click an artist under a cover, in an opened album, on an album line, in the player bar or on
  the Now Playing page to see all their albums; an album's year and genre link too, and every track or album menu has
  **Go to** (album, artist, genre, year, composer). Back / Forward with Alt+← / Alt+→ or the mouse's side buttons.
- **Search syntax:** `artist:pink -live year:<1990 rating:>=4 samplerate:>=96000 bits:24`.
- **Auto playlists** (rule-based), playlists with M3U8 / PLS / XSPF import and export, play history and statistics.
- **Folder view** for local folders and the server's own folder tree.
- **Tools:** tag editor, batch tag tools, Organise Files (move/rename from a tag pattern), Convert (ffmpeg), ReplayGain
  scan (EBU R128), Find Duplicates / Missing Files, cover art search (MusicBrainz), Sync to Folder, Inbox folder.

Nothing is ever deleted from disk: "remove" always means removing from the library.

## Now Playing

![Now Playing page with the cover blurred behind it](docs/screenshots/nowplaying.png)

A whole-window Now Playing page (the cover blurred into the background, previous covers fanned out, the queue and a
spectrum), a Now Playing panel whose fields are all clickable links, Up Next with real shuffle order, synced lyrics
(`.lrc`, embedded, OpenSubsonic or LRCLIB) and a mini player. Waveform seek bar, MPRIS2, tray icon, sleep timer, Auto-DJ.
Right-click the launcher in the taskbar or app menu for Play / Pause, Next, Previous and Stop (`hivefi --play-pause`,
`--next`, `--previous`, `--stop` pass the command to the running Hivefi); KDE Plasma also shows player controls when
you hover over Hivefi's taskbar entry.

## Audio

| Equalizer | Audio settings |
|---|---|
| ![31-band equalizer](docs/screenshots/eq.png) | ![Audio settings dialog](docs/screenshots/audio.png) |

- **Bit-perfect mode**, output device picker (PipeWire / Pulse / ALSA `hw:`), sample rate, bit depth, resampler
  quality, dither and noise shaping, with a live readout of the signal path.
- **Gapless playback** and **crossfade** (0–12 s, equal-power or linear), fade on pause.
- **ReplayGain** (track / album, pre-amp, clip protection), volume curves, peak limiter, balance, mono, headphone
  crossfeed (bs2b).
- **10-, 15- or 31-band equalizer** with auto preamp, shelving end bands and presets that carry across layouts.

Everything is in **Playback → Audio Settings** (Ctrl+Shift+A) and applies live. Without GStreamer, Qt Multimedia is
used as a fallback (no DSP, gapless or crossfade).

## Visualizers

![Full-screen visualizer effects](docs/screenshots/visualizers.jpg)

33 effects in a panel, as a tab, or full screen: MilkDrop-style feedback effects (need numpy, among them Flame Spectrum and
Morph Shapes), classic ones like bars, scope, starfield, a wireframe vortex, Tidal Wave, Color Grid and Prism Bloom,
and analyser looks: LCD Analyzer, LED Equalizer, Spectrum Terrain (a rolling 3D landscape), Analog VU needles,
Lissajous and Orbital Rings; and two game-like ones: Vector Rail, a wireframe rail shooter that locks on
and fires on the beat, and Beat Highway, a three-lane road shaped by the song with blocks to collect. Next to them are spectrum bars, radial, spectrogram and VU meters with selectable
palettes. The panel, the Visualizer tab and full screen are one and the same: pick a style under View → Visualizer →
Style (or right-click → Style), and F, F8 or a double-click shows exactly that visualization over the whole screen
(Esc, F or a double-click brings it back). Added visualizer panels each run their own style. ← / → change style,
Space cycles through the effects automatically.

**Winamp MilkDrop presets** (`.milk`) can be imported with View → Visualizer → Import Presets (or a
whole folder of them); each one becomes an effect. **Download Preset Packs** (same menu) fetches the original
preset collections published by the projectM project on GitHub (MilkDrop's own presets, about 4,200 projectM
classics, En D's, Cream of the Crop) straight into your presets folder; nothing is bundled with Hivefi. MilkDrop
presets were never released under a specific licence: their authors keep the copyright, and projectM treats them as
freely shared (each pack keeps its LICENSE / README). Hivefi runs them itself (no projectM needed): the warp with its
per-frame and per-pixel equations, decay, borders, texture wrap, gamma, the waveform, custom waves and shapes. MilkDrop 2 pixel shaders are not
supported, so presets built on them look different from Winamp. AVS presets and Winamp visualization plugins (DLLs)
cannot be used.

## Skins and layout

![MusicBee Glow skin](docs/screenshots/glow.png)

![A selection of skins](docs/screenshots/skins.png)

- **38 skins** (View → Skin) in Flat, Neomorphic, Classic, Modern and Colour Scheme groups; **MusicBee Glow** blurs
  the playing cover behind the window. Spindle skin files import as they are.
- **Every panel and toolbar is dockable.** The layout is locked by default; Edit Mode (Ctrl+Shift+E) lets you drag,
  float, tab and close panels, and layouts can be saved by name (View → Layouts).
- **View → Panels → Add Panel** opens as many extra Visualizer, Now Playing, Up Next, Lyrics and Track Info panels as you like,
  each with its own settings (three visualizers with three effects side by side); View → Panels → Remove Panel takes one away.
- Short fades when switching tabs and pages, jumping through links and opening albums (Preferences → General).
- **Customizable player bar** (View → Customize Player Bar, or right-click it): top or bottom of the window, which
  controls show and in what order, album art and the playing song, flexible spaces, the status line on or off,
  button borders (as the skin draws them, shown or hidden) and its own button, active and background colours. Drag
  its inner edge to resize it (double-click for the automatic height); the album art grows with it.
- Window state, panels, selection and the queue with its position are restored on start-up.

**Writing a skin:** drop a `.json` file in `~/.config/hivefi/skins/` with any of `name`, `base` (a built-in to inherit),
colours (`window text base alt button highlight hl_text accent`, plus gradient keys like `panel_top panel_bot border`)
and `qss` / `qss_file`. See `data/skins/ocean.json`.

## Navidrome / Subsonic

Edit → Preferences → Navidrome.

- **Pull:** the whole server library (streamed on demand, optional bitrate cap), ratings, stars, play counts, playlists,
  internet radio stations.
- **Push:** scrobbles and "now playing", stars, ratings, playlist changes. Offline changes are queued and sent at the
  next sync.
- Sync on start, on an interval or manually (Ctrl+Shift+S). Local files are not uploaded (the API has no upload).
- Each music folder and the server is a library you can switch off (View → Libraries) without deleting anything.

Also: **Last.fm** and **ListenBrainz** scrobbling, podcasts, internet radio and desktop notifications.

## Music on a server over SSH / SFTP

Preferences → SSH / SFTP adds a server you can log in to with SSH (the same login SFTP uses): its host, user, the
music folder, and a password or key (your `~/.ssh/config`, keys and agent are used as in a terminal). Hivefi then
reads the files themselves, with no music server in between: the folders (Sources → the server → Folders), the tags
and the covers (embedded ones and `cover.jpg` / `folder.jpg`), as their own library that can be switched off under
View → Libraries like any other.

- **Scanning:** one `find` lists the music. When the server has python3 (almost every Linux server or NAS), a small
  reader runs there and sends only the bytes that hold each file's tags, leaving embedded pictures behind (they are
  fetched when a cover is first shown): a few tens of kB per file. Without python3 the start and the end of each file
  are read instead. Batches travel a few at a time over one connection and are parsed in parallel; later scans read
  only what changed.
- **Playing:** streamed over SSH through a small local bridge, with seeking.
- **Syncing to a device:** the original files are fetched and copied, converted first when the device profile asks
  for it, like local music.

It uses the system's OpenSSH client and shares one connection per server. The server needs an SSH login with a shell
(find, stat, head, tail: any Linux, BSD or NAS has them); an SFTP-only account can't be read.

## iPods, Rockbox, Android and other players

Tools → Devices (Ctrl+Shift+D) or the Send to Device item on a track's right-click menu. Players are found as soon as
they are mounted, and the Devices window opens on a player when it is plugged in (Preferences → General turns that
off). Besides iPods and Rockbox players, Android phones and tablets (MTP, as the desktop mounts them) and any other
USB player or drive show up too. Everything that is not an iPod with Apple's firmware gets a **Files** tab: the
device's folders as a tree, to arrange as you like: new folders, rename in place (F2), delete, move by dragging or Cut
/ Paste, copy files in (Add Files, dragging them from a file manager, or dragging tracks from the library onto a folder)
and Copy to Computer. Moves and renames keep the record of what a sync put there, so a later sync still knows its own
files. On those devices the Sync tab also chooses the **file names** (a preset or your own pattern, with a preview);
changing it renames what an earlier sync put there instead of sending it again. Music that is already on the device
in your own folders is recognised by its tags and not copied a second time, and server tracks are converted like
local ones (a file whose contents don't match its extension, from an older sync, is made again). Reading, syncing and copying run in the background: the window is greyed out with a progress bar showing how
many tracks are done, the transfer speed and the time left, and a file being converted shows its own progress.

- **Summary:** model, firmware or Rockbox version, serial number, capacity with a music / other / free bar, and the
  battery level when the system can read it (most iPods in disk mode don't report it).
- **Music and playlists on the device:** search, remove, copy back to the computer, make or delete playlists.
- **Sync:** all music, or only the artists, albums, genres and playlists you check, with a size check against free
  space. Formats the player can't play are converted (an iPod gets AAC, ALAC or MP3; anything over 48 kHz is brought
  down), and you can choose to convert all lossless files to save space. Removing music that is no longer chosen only
  ever touches what Hivefi put there.
- **Play counts come back from an iPod:** songs played on it count as plays in the library (play count, history and
  last played, at the time they were played) and are scrobbled to Navidrome, Last.fm and ListenBrainz where that is on.
- **Rockbox** players (any model) are plain files and need nothing extra; update the database on the player afterwards.
  **iPods with Apple's firmware** need [libgpod](https://sourceforge.net/projects/gtkpod/) (`./install.sh --deps`
  installs it) to read and write the iTunesDB, with album art.

## Updates

On start-up Hivefi checks `github.com/voidxzero/hivefi` (`main`) and offers to update and restart (Help → Check for
Updates; can be turned off in Settings → General). The repo is private, so it authenticates with the `gh` CLI login,
`$GITHUB_TOKEN`, or a token set in Settings → General.

## Files

Config: `~/.config/hivefi/config.json` (mode 0600, holds the server password). Library, session and crash log:
`~/.local/share/hivefi/`.

## Not done yet

DSD, room-correction convolution, CD ripping, MusicBrainz auto-tagging, and play counts from Rockbox players.
