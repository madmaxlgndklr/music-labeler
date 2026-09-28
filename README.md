# Music Labeler (`cdtag`)

Turn folders of untagged CD rips — `Track 1.mp3`, `Track 2.mp3`, … — into
properly named, fully tagged music files using metadata from
[MusicBrainz](https://musicbrainz.org). Every track gets at least **Artist,
Title, Album, and Release Year**, plus track/disc numbers, album artist,
embedded **cover art**, and MusicBrainz IDs when available.

Ships as a **double-click desktop app** and a **command-line tool**, for both
**Windows** and **Linux**.

- Formats: FLAC, MP3, M4A/ALAC, OGG, Opus (cover art embedded on all of these).
- Compilations (`Various Artists`) and multi-disc sets (`… (Disc 1)`) handled.
- In-progress rips (folders named `Unknown Album …`) are skipped automatically.
- Nothing is written until you preview and confirm.

---

## Install

### Windows
Download **`MusicLabeler-Setup-x.y.z.exe`** from the
[Releases](https://github.com/madmaxlgndklr/music-labeler/releases) page and run
it. It installs the **CD Tagger** app (Start Menu + optional desktop icon) and,
if you tick the box, the `cdtag` command-line tool on your PATH.

Prefer no installer? Grab **`CDTagger-windows.zip`** (GUI — unzip and run
`CDTagger.exe` from the folder) or **`cdtag.exe`** (CLI) from the same page.

> **If Windows warns you:** the apps aren't code-signed yet, so SmartScreen may
> say *"Windows protected your PC"* — click **More info → Run anyway**. This is
> the normal prompt for a new indie app, not a virus. (The builds are verified
> clean against Windows Defender.)

### Linux
Download the source (or clone), then:

```bash
./packaging/linux/install.sh
```

This creates a self-contained virtualenv under `~/.local/share/music-labeler`
and installs two commands: `cdtag` (CLI) and `cdtag-gui` (the app, also added to
your application menu). No root required. The GUI needs Tk — if it's missing the
installer tells you the one package to install (`python3-tk` on Debian/Ubuntu).
Remove everything with `./packaging/linux/uninstall.sh`.

---

## Using the app (GUI)

1. Launch **CD Tagger**.
2. **Browse** to an album folder (or a folder that holds many album subfolders,
   and tick *batch*).
3. Choose options — embed cover art + size, rename files.
4. **Preview (no changes)** to see exactly what would happen.
5. **Tag Files** to write it.

## Using the command line

```bash
# One album — identified automatically from its "Artist - Album" folder name
cdtag "/path/to/Radiohead - My Iron Lung"

# A whole shelf at once, unattended
cdtag "/path/to/Music" --batch --yes --log cdtag.log

# Be explicit instead of relying on the folder name
cdtag "/path/to/album" --search "miles davis kind of blue"
cdtag "/path/to/album" --release-id 47200511-4174-4424-911c-111a03805a9e

# Preview only; pick cover size; keep filenames
cdtag "/path/to/album" --dry-run --cover-size 1200 --no-rename

# A single loose track — point at the file and name the song
cdtag "/path/to/09 Track 9.mp3" --search "Garth Brooks - It's Midnight Cinderella"
# ...and pin the album when a song appears on several
cdtag "/path/to/song.mp3" --search "Garth Brooks - The Thunder Rolls" --album "No Fences"
```

Windows users of the standalone CLI: substitute `cdtag.exe` and Windows paths,
e.g. `cdtag.exe "C:\rips\Artist - Album"`.

### Folder naming

Name folders `Artist Name - Album Name`. Two special cases are handled:

- **Multi-disc:** append the disc — `Garth Brooks - The Ultimate Hits (Disc 1)`
  (also `[CD 2]`, `- Disc 3`, `Disk 1`). Each disc folder is matched to *that
  disc's* track list and tagged with the right `discnumber`.
- **Compilations:** `Various Artists - <album>` (also `Soundtrack`, `VA`)
  searches by album title only, since each track has a different artist.

### Box sets

A **box set** is a parent folder whose subfolders are the *discs* of one
release (often named by disc theme, not as standalone albums), e.g.:

```
Garth Brooks - Blame It All on My Roots (Box Set)/
  Garth Brooks - Blue-Eyed Soul/          (11 tracks)
  Garth Brooks - Classic Rock/            (11 tracks)
  Garth Brooks - The Ultimate Hits (Disc 1)/   (17 tracks)
  …
```

Pick **"A box set"** in the app, or use `--box-set` on the command line. It
finds the one box-set release, maps each subfolder to the correct disc (by
track count, disambiguated by disc title), and tags every track with the box
set as the album and the right disc number. DVD/video discs in the release are
ignored. Use this instead of *batch* when the subfolders aren't standalone
albums — batch would search each disc name as its own album and mis-match.

### Single tracks

For one loose file (a stray rip, a single), pick **"A single track"** in the app
(or point the CLI at the file). Type the song as **Artist - Title**; because a
song appears on many releases, add the **Album** to pin the exact one and get the
right year and track number. Without an album it picks the most canonical release
(official studio album, earliest year), or lists options to choose from.

In batch mode with `--yes`, each folder is matched to the pressing whose track
count fits and, among those, the **earliest-dated** one (truest original release
year). Anything it can't match confidently — including in-progress `Unknown
Album` rips — is skipped and reported. `--log FILE` records every folder's
outcome.

---

## The CD backup workflow

`cdtag` does the **tagging**; rip the audio first with a dedicated tool (they do
better error correction on scratched discs):

| OS       | Ripper                              |
|----------|-------------------------------------|
| Windows  | Exact Audio Copy (EAC), dBpoweramp  |
| macOS    | XLD                                 |
| Linux    | `abcde`, or `cdparanoia` + `flac`   |

Rip to **FLAC** for the best tag and cover-art support. Name each output folder
`Artist - Album`, then point `cdtag` (or the app) at it.

---

## Building from source

Requires Python 3.9+.

```bash
pip install -r requirements.txt
python cdtag.py --help      # CLI
python cdtag_gui.py         # GUI
```

**Windows binaries + installer:**

```bat
packaging\windows\build.bat                          rem builds dist\*.exe
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" packaging\windows\installer.iss
```

The installer lands in `packaging\windows\Output\`.

## License

MIT — see [LICENSE](LICENSE).
