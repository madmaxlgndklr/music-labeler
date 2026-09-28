#!/usr/bin/env python3
"""cdtag — tag ripped CD tracks with metadata from MusicBrainz.

Turns a folder of "Track 1.flac, Track 2.flac ..." into properly named,
fully tagged files: Artist, Title, Album, Year (plus track/disc numbers,
album artist, and MusicBrainz IDs when available).

Identify the release one of three ways (most precise first):
  --release-id <MBID>   Paste a release ID from musicbrainz.org.
  --disc-id <ID>        Look up by CD disc ID.
  --search "text"       Search by "artist album" and pick from a list.

Nothing is written until you confirm (or pass --yes). Use --dry-run to
preview the full plan without touching any files.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import musicbrainzngs as mb
import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3, APIC
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

# --- config -----------------------------------------------------------------

APP_NAME = "cdtag"
APP_VERSION = "0.1"
CONTACT = "maxbarrettjr@gmail.com"

AUDIO_EXTS = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".wma"}

# Tags we set through mutagen's cross-format "easy" interface.
EASY_KEYS = (
    "title", "artist", "album", "albumartist", "date",
    "tracknumber", "discnumber", "genre",
    "musicbrainz_albumid", "musicbrainz_trackid", "musicbrainz_artistid",
)


def _fix_console_encoding() -> None:
    """Print UTF-8 with a safe fallback.

    The Windows console defaults to a legacy code page (e.g. cp1252) that can't
    encode ★, em-dashes, or non-Latin track titles, which would otherwise crash
    the program mid-run. errors='replace' guarantees output never raises.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass  # not a reconfigurable text stream (e.g. redirected/None)


def _ask(prompt: str) -> str:
    """input() that treats EOF/Ctrl-C as an empty answer instead of crashing."""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


# --- data models ------------------------------------------------------------

@dataclass
class TrackMeta:
    number: int
    disc: int
    title: str
    artist: str
    artist_id: str
    recording_id: str


@dataclass
class ReleaseMeta:
    release_id: str
    album: str
    album_artist: str
    album_artist_id: str
    date: str          # full date string as MB has it, e.g. "1987-06-01"
    tracks: list[TrackMeta]

    @property
    def year(self) -> str:
        m = re.match(r"(\d{4})", self.date or "")
        return m.group(1) if m else ""


# --- MusicBrainz ------------------------------------------------------------

def mb_init():
    mb.set_useragent(APP_NAME, APP_VERSION, CONTACT)


def _medium_tracks(medium: dict, disc_no: int, release_credit) -> list[TrackMeta]:
    """Parse one medium (disc) into TrackMeta, numbered within the disc."""
    tracks: list[TrackMeta] = []
    for tr in medium.get("track-list", []):
        rec = tr.get("recording", {})
        raw = str(tr.get("number") or tr.get("position") or "")
        num = int(raw) if raw.isdigit() else len(tracks) + 1
        # Track artist credit (may differ from album artist, e.g. compilations).
        ac = rec.get("artist-credit") or release_credit or []
        artist_name, artist_id = _join_artist_credit(ac)
        tracks.append(TrackMeta(
            number=num,
            disc=disc_no,
            title=rec.get("title") or tr.get("title") or f"Track {num}",
            artist=artist_name,
            artist_id=artist_id,
            recording_id=rec.get("id", ""),
        ))
    return tracks


def _flatten_tracks(release: dict) -> list[TrackMeta]:
    credit = release.get("artist-credit") or []
    tracks: list[TrackMeta] = []
    for disc_i, medium in enumerate(release.get("medium-list", []), start=1):
        tracks.extend(_medium_tracks(medium, disc_i, credit))
    return tracks


def _join_artist_credit(credit_list) -> tuple[str, str]:
    """MB artist-credit is a list mixing dicts and join-phrase strings."""
    name_parts, first_id = [], ""
    for entry in credit_list:
        if isinstance(entry, str):
            name_parts.append(entry)
        elif isinstance(entry, dict):
            art = entry.get("artist", {})
            name_parts.append(entry.get("name") or art.get("name", ""))
            if not first_id:
                first_id = art.get("id", "")
    return ("".join(name_parts).strip() or "Unknown Artist", first_id)


def fetch_release(release_id: str) -> ReleaseMeta:
    data = mb.get_release_by_id(
        release_id,
        includes=["recordings", "artists", "artist-credits", "release-groups"],
    )["release"]
    album_artist, aa_id = _join_artist_credit(data.get("artist-credit", []))
    # Prefer the earliest release date from the release-group if present.
    date = data.get("date") or data.get("release-group", {}).get("first-release-date", "")
    return ReleaseMeta(
        release_id=data["id"],
        album=data.get("title", ""),
        album_artist=album_artist,
        album_artist_id=aa_id,
        date=date,
        tracks=_flatten_tracks(data),
    )


def lookup_disc_id(disc_id: str) -> list[str]:
    """Return candidate release IDs for a CD disc id."""
    res = mb.get_releases_by_discid(disc_id, includes=["artists"])
    releases = res.get("disc", {}).get("release-list") or \
        res.get("release-list", [])
    return [r["id"] for r in releases]


def search_releases(query: str | None = None, artist: str | None = None,
                    album: str | None = None, limit: int = 8) -> list[dict]:
    """Search releases by free text, or by fielded artist/album, or both.

    Fielded search (artist=, album=) is far more precise than free text and is
    what --batch uses when a folder is named "Artist - Album".
    """
    kwargs: dict = {"limit": limit}
    if query:
        kwargs["query"] = query
    if artist:
        kwargs["artist"] = artist
    if album:
        kwargs["release"] = album  # MB's field for album title is "release"
    res = mb.search_releases(**kwargs)
    return res.get("release-list", [])


def search_recordings(artist: str | None, title: str, limit: int = 10) -> list[dict]:
    """Search individual recordings (tracks) by artist + title, fielded."""
    kwargs: dict = {"limit": limit, "recording": title}
    if artist:
        kwargs["artist"] = artist
    return mb.search_recordings(**kwargs).get("recording-list", [])


# Names that mean "compilation" — searching these as an artist hurts matching.
_VA_NAMES = {"various artists", "various", "va", "v.a.", "v/a", "soundtrack"}

# Trailing disc marker: "(Disc 1)", "[CD 2]", "- Disc 3", "Disk 1", etc.
_DISC_RE = re.compile(
    r"\s*[\(\[]?\s*(?:disc|disk|cd)\s*(\d+)[^\)\]]*[\)\]]?\s*$", re.IGNORECASE)


def parse_folder_name(name: str) -> tuple[str, str, int | None]:
    """Split "Artist - Album (Disc N)" into (artist, album, disc_no).

    disc_no is None when the folder isn't a single disc of a multi-disc set.
    Artist is "" when there's no " - " separator (album-only search then).
    """
    artist, sep, album = name.partition(" - ")
    if not sep:
        artist, album = "", name
    disc_no = None
    m = _DISC_RE.search(album)
    if m:
        disc_no = int(m.group(1))
        album = album[:m.start()].rstrip(" -–—")
    return artist.strip(), album.strip(), disc_no


def _disc_track_count(r: dict, disc_no: int) -> int | None:
    """Track count of the disc_no-th medium in a search result, if known."""
    ml = r.get("medium-list", [])
    if 1 <= disc_no <= len(ml):
        return ml[disc_no - 1].get("track-count")
    return None


# Edition/format noise to strip from a box-set title before searching.
_EDITION_RE = re.compile(
    r"\s*[\(\[][^\)\]]*\b(box\s*set|deluxe|expanded|special\s+edition|"
    r"collector'?s?|anniversary|limited\s+edition|remaster(?:ed)?)\b[^\)\]]*[\)\]]",
    re.IGNORECASE)


def clean_album(title: str) -> str:
    """Drop '(Box Set)', '(Deluxe Edition)', etc. so the search matches."""
    return _EDITION_RE.sub("", title).strip(" -–—")


def _norm(s: str) -> str:
    """Loose key for title comparison: lowercase alphanumerics only."""
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _title_score(query: str, title: str) -> float:
    """Fraction of the query's words that appear in the candidate title."""
    q = set(re.findall(r"[a-z0-9]+", (query or "").lower()))
    t = set(re.findall(r"[a-z0-9]+", (title or "").lower()))
    return len(q & t) / len(q) if q else 0.0


def _is_audio_medium(medium: dict) -> bool:
    """True for CD/vinyl/digital mediums, False for DVD/Blu-ray/video."""
    fmt = (medium.get("format") or "").lower()
    return not any(v in fmt for v in ("dvd", "blu", "video", "vhs"))


# --- files ------------------------------------------------------------------

def find_audio_files(folder: Path) -> list[Path]:
    files = [p for p in folder.iterdir()
             if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    return sorted(files, key=_natural_key)


def _natural_key(p: Path):
    # Sort "Track 2" before "Track 10".
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r"(\d+)", p.name)]


# Names Windows forbids as a whole filename stem, case-insensitive.
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL"} | \
    {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def sanitize(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)  # illegal on Windows/most FS
    name = name.strip().strip(". ")  # Windows drops trailing dots and spaces
    if name.upper() in _WIN_RESERVED:
        name = "_" + name
    return name or "untitled"


# --- planning & applying ----------------------------------------------------

@dataclass
class Assignment:
    path: Path
    track: TrackMeta
    new_name: str


def build_plan(files: list[Path], rel: ReleaseMeta, rename: bool) -> list[Assignment]:
    total = len(rel.tracks)
    plan = []
    for i, f in enumerate(files):
        if i >= total:
            break  # more files than the release has tracks; leave the rest alone
        track = rel.tracks[i]
        num = f"{track.number:02d}"
        new_name = f"{num} - {sanitize(track.title)}{f.suffix.lower()}" if rename else f.name
        plan.append(Assignment(path=f, track=track, new_name=new_name))
    return plan


def apply_tags(a: Assignment, rel: ReleaseMeta, total: int) -> None:
    audio = mutagen.File(str(a.path), easy=True)
    if audio is None:
        raise RuntimeError(f"unsupported / unreadable audio: {a.path.name}")
    if audio.tags is None:
        audio.add_tags()
    t = a.track
    values = {
        "title": t.title,
        "artist": t.artist,
        "album": rel.album,
        "albumartist": rel.album_artist,
        "date": rel.year or rel.date,
        "tracknumber": f"{t.number}/{total}",
        "discnumber": str(t.disc),
        "musicbrainz_albumid": rel.release_id,
        "musicbrainz_trackid": t.recording_id,
        "musicbrainz_artistid": t.artist_id,
    }
    for k, v in values.items():
        if not v:
            continue
        try:
            audio[k] = v
        except (KeyError, ValueError):
            pass  # format doesn't support this key via easy interface
    audio.save()


# --- cover art --------------------------------------------------------------

def fetch_cover_art(release_id: str, size: str | None = None) -> bytes | None:
    """Get the front cover from the Cover Art Archive, or None if none exists.

    size is one of "250" / "500" / "1200" (max thumbnail edge in px) or None
    for the full-resolution original.
    """
    try:
        if size:
            return mb.get_image_front(release_id, size)
        return mb.get_image_front(release_id)
    except mb.ResponseError:
        return None  # release simply has no cover art


def _img_mime(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def embed_cover(path: Path, image: bytes) -> None:
    """Embed front-cover art into an audio file, dispatching by format.

    Raises RuntimeError for formats we can't embed into (e.g. WMA/WAV).
    """
    ext = path.suffix.lower()
    mime = _img_mime(image)

    if ext == ".flac":
        pic = Picture()
        pic.data, pic.type, pic.mime = image, 3, mime  # 3 = front cover
        audio = FLAC(str(path))
        audio.clear_pictures()
        audio.add_picture(pic)
        audio.save()
    elif ext == ".mp3":
        try:
            id3 = ID3(str(path))
        except mutagen.id3.ID3NoHeaderError:
            id3 = ID3()
        id3.delall("APIC")
        id3.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=image))
        id3.save(str(path))
    elif ext in (".m4a", ".mp4", ".m4b"):
        fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        audio = MP4(str(path))
        audio["covr"] = [MP4Cover(image, imageformat=fmt)]
        audio.save()
    elif ext in (".ogg", ".opus"):
        pic = Picture()
        pic.data, pic.type, pic.mime = image, 3, mime
        encoded = base64.b64encode(pic.write()).decode("ascii")
        audio = OggOpus(str(path)) if ext == ".opus" else OggVorbis(str(path))
        audio["metadata_block_picture"] = [encoded]
        audio.save()
    else:
        raise RuntimeError(f"cover embedding not supported for {ext}")


# --- CLI --------------------------------------------------------------------

def print_plan(files, rel: ReleaseMeta, plan: list[Assignment]) -> None:
    print(f"\n  Album : {rel.album}")
    print(f"  Artist: {rel.album_artist}")
    print(f"  Year  : {rel.year or '(unknown)'}")
    print(f"  Tracks: {len(rel.tracks)} on release, {len(files)} file(s) found\n")
    for a in plan:
        print(f"  {a.path.name}")
        print(f"     -> {a.new_name}")
        print(f"        {a.track.number:02d}. {a.track.artist} — {a.track.title}")
    print()
    if len(files) != len(rel.tracks):
        print("  ! WARNING: file count != track count. Ordering may be wrong.\n")


def _result_track_count(r: dict) -> int:
    return r.get("medium-track-count") or \
        sum(m.get("track-count", 0) for m in r.get("medium-list", []))


def _describe_result(r: dict) -> str:
    artist = _join_artist_credit(r.get("artist-credit", []))[0]
    date = (r.get("date", "") or "")[:4] or "????"
    return f"{artist} — {r.get('title','')} ({date})"


def choose_search_result(results: list[dict], n_files: int) -> str | None:
    print("\n  Matches (★ = track count matches your files):")
    for i, r in enumerate(results, 1):
        media = _result_track_count(r)
        star = "★" if media == n_files else " "
        artist = _join_artist_credit(r.get("artist-credit", []))[0]
        date = r.get("date", "")[:4]
        country = r.get("country", "")
        print(f"  {star}[{i}] {artist} — {r.get('title','')} "
              f"({date or '????'}) {country} · {media} tracks · {r.get('id')}")
    print(f"   [0] none of these  (or Enter to skip)")
    while True:
        sel = _ask("  Pick a release [number]: ")
        if sel in ("", "0"):  # Enter / EOF / 0 all mean "skip this one"
            return None
        if sel.isdigit() and 1 <= int(sel) <= len(results):
            return results[int(sel) - 1]["id"]
        print("  Invalid choice.")


def resolve_release(args, n_files: int) -> ReleaseMeta | None:
    if args.release_id:
        return fetch_release(args.release_id)
    if args.disc_id:
        candidates = lookup_disc_id(args.disc_id)
        if not candidates:
            print("  No release found for that disc id.")
            return None
        if len(candidates) == 1:
            return fetch_release(candidates[0])
        print(f"  {len(candidates)} releases share this disc id:")
        for i, c in enumerate(candidates, 1):
            print(f"   [{i}] {c}")
        sel = _ask("  Pick [number]: ")
        return fetch_release(candidates[int(sel) - 1]) if sel.isdigit() else None
    if args.search:
        results = search_releases(args.search)
        if not results:
            print("  No search results.")
            return None
        rid = choose_search_result(results, n_files)
        return fetch_release(rid) if rid else None
    print("  Provide one of: --release-id, --disc-id, or --search.")
    return None


def _split_query(query: str) -> tuple[str, str]:
    """Turn a search string into (artist, title). "Artist - Title" splits on
    the last ' - '; otherwise the whole thing is the title (broader search)."""
    if " - " in query:
        artist, title = query.rsplit(" - ", 1)
        return artist.strip(), title.strip()
    return "", query.strip()


def _derive_query(path: Path) -> str:
    """Guess a search string from a file's existing tags, else its filename."""
    try:
        audio = mutagen.File(str(path), easy=True)
    except Exception:  # noqa: BLE001
        audio = None
    if audio and audio.tags:
        artist = (audio.get("artist") or [""])[0]
        title = (audio.get("title") or [""])[0]
        junk = ("", "unknown artist", "unknown title")
        looks_generic = re.fullmatch(r"track\s*\d+", title.strip(), re.I)
        if title and title.lower() not in junk and not looks_generic:
            return f"{artist} - {title}".strip(" -") if artist.lower() not in junk \
                else title
    # Fall back to the filename minus any leading "NN - " track number.
    return re.sub(r"^\d+\s*[-.]\s*", "", path.stem).strip()


def _best_release_for_recording(rec: dict) -> dict | None:
    """Pick the most canonical release a recording appears on: prefer an
    Official studio Album, then the earliest date."""
    rels = rec.get("release-list", [])
    if not rels:
        return None

    return sorted(rels, key=_release_rank)[0]


def _release_rank(r: dict):
    rg = r.get("release-group", {})
    return (rg.get("primary-type", "") != "Album",   # albums before comps/singles
            r.get("status", "") != "Official",        # official before promo/bootleg
            r.get("date") or "9999")                  # earliest (original) first


def _recording_rank(rec: dict):
    """Rank a recording by how canonical its best release is, then popularity."""
    br = _best_release_for_recording(rec)
    base = _release_rank(br) if br else (True, True, "9999")
    return (*base, -len(rec.get("release-list", [])))


def _track_on_release(rel: ReleaseMeta, title: str, recording_id: str = ""):
    """Find a track on a release by recording id, then exact, then loose title."""
    tkey = _norm(title)
    return (recording_id and next((t for t in rel.tracks
                                   if t.recording_id == recording_id), None)) \
        or next((t for t in rel.tracks if _norm(t.title) == tkey), None) \
        or next((t for t in rel.tracks if tkey and tkey in _norm(t.title)), None)


def _resolve_track_by_album(artist: str, title: str,
                            album_hint: str) -> ReleaseMeta | None:
    """Pin a track by searching for the named album directly (accurate) and
    locating the song within it — used when the user supplies an album."""
    key = _norm(album_hint)
    cands = search_releases(artist=artist or None, album=album_hint, limit=12)

    def rank(r):  # exact album title, then official studio album, then earliest
        return (_norm(r.get("title", "")) != key, *_release_rank(r))
    for r in sorted(cands, key=rank):
        rel = fetch_release(r["id"])
        track = _track_on_release(rel, title)
        if track:
            print(f"  matched album {rel.album!r} ({rel.year}): "
                  f"{track.artist} — {track.title}")
            rel.tracks = [track]
            return rel
    return None


def resolve_single_track(query: str, yes: bool,
                         album_hint: str | None = None) -> ReleaseMeta | None:
    """Identify one track from a search string and return a ReleaseMeta holding
    just that track. An album_hint pins which release the album/year come from
    (a song appears on many); otherwise the most canonical release is used."""
    artist, title = _split_query(query)
    if not title:
        print("  give me something to search for (a song title).")
        return None

    # With an album hint, search releases directly — far more accurate than the
    # incomplete per-recording release lists.
    if album_hint:
        rel = _resolve_track_by_album(artist, title, album_hint)
        if rel:
            return rel
        print(f"  couldn't find {title!r} on an album like {album_hint!r}; "
              f"falling back to a track search.")

    recs = search_recordings(artist or None, title, limit=10)
    if not recs:
        print(f"  no recordings found for: {query!r}")
        return None

    def describe(rec):
        who = _join_artist_credit(rec.get("artist-credit", []))[0]
        br = _best_release_for_recording(rec) or {}
        return f"{who} — {rec.get('title','')}  ·  {br.get('title','?')} " \
               f"({(br.get('date','') or '')[:4] or '????'})"

    if yes:
        rec = min(recs, key=_recording_rank)  # most canonical release wins
        print(f"  matched: {describe(rec)}")
    else:
        print("\n  Which recording?")
        for i, rec in enumerate(recs, 1):
            print(f"   [{i}] {describe(rec)}")
        print("   [0] none  (or Enter to skip)")
        sel = _ask("  Pick [number]: ")
        if sel in ("", "0") or not sel.isdigit() or not (1 <= int(sel) <= len(recs)):
            return None
        rec = recs[int(sel) - 1]

    br = _best_release_for_recording(rec)
    if not br:
        print("  that recording isn't on any release MusicBrainz knows.")
        return None
    rel = fetch_release(br["id"])
    track = _track_on_release(rel, rec.get("title", ""), rec["id"])
    if track is None:
        print("  couldn't locate the track on its release.")
        return None
    rel.tracks = [track]
    return rel


def _narrow_to_disc(rel: ReleaseMeta, disc_no: int) -> ReleaseMeta:
    """Keep only the tracks of one disc (their number/discnumber already set)."""
    rel.tracks = [t for t in rel.tracks if t.disc == disc_no]
    return rel


def resolve_by_query(artist: str, album: str, disc_no: int | None,
                     n_files: int, yes: bool) -> ReleaseMeta | None:
    """Identify a release from a parsed folder name (used in --batch).

    - Various-Artists / soundtrack folders search by album only.
    - "(Disc N)" folders match on that disc's track count and narrow to it.
    - Otherwise match on the whole release's track count.

    With --yes, auto-picks the earliest-dated matching pressing (truest
    original year); interactively, lists the matches to choose from.
    """
    if not artist:  # no "Artist - Album" separator — too weak to trust blindly
        if yes:
            print("  skipped: folder isn't named 'Artist - Album', so a "
                  "track-count match alone isn't trustworthy. Rename it or "
                  "re-run this folder without -y to pick manually.")
            return None
        print("  note: folder isn't named 'Artist - Album'; matching on album "
              "text only — check the result carefully.")

    is_va = artist.lower() in _VA_NAMES
    if artist and not is_va:
        results = search_releases(artist=artist, album=album, limit=25)
    else:
        results = search_releases(album=album, limit=25)
    if not results:  # last resort: everything as free text
        results = search_releases(query=f"{artist} {album}".strip(), limit=25)
    if not results:
        print(f"  no MusicBrainz matches for: {artist} - {album}".rstrip(" -"))
        return None

    # Which pressings have the right number of tracks (on the right disc)?
    if disc_no:
        exact = [r for r in results if _disc_track_count(r, disc_no) == n_files]
        what = f"disc {disc_no}"
    else:
        exact = [r for r in results if _result_track_count(r) == n_files]
        what = "release"

    if not exact:
        if yes:
            print(f"  skipped: no {n_files}-track {what} among "
                  f"{len(results)} results. Re-run this folder without -y.")
            return None
        print(f"  no exact {n_files}-track {what}; showing all results:")
        rid = choose_search_result(results, n_files)
        rel = fetch_release(rid) if rid else None
        return _narrow_to_disc(rel, disc_no) if (rel and disc_no) else rel

    if len(exact) == 1 or yes:
        chosen = min(exact, key=lambda r: r.get("date") or "9999-99")
        tag = f" (disc {disc_no})" if disc_no else ""
        print(f"  auto-matched: {_describe_result(chosen)}{tag}  ·  {chosen['id']}")
        rel = fetch_release(chosen["id"])
        return _narrow_to_disc(rel, disc_no) if disc_no else rel

    rid = choose_search_result(exact, n_files)  # several pressings; let user pick
    rel = fetch_release(rid) if rid else None
    return _narrow_to_disc(rel, disc_no) if (rel and disc_no) else rel


def apply_release(folder: Path, files: list[Path], rel: ReleaseMeta,
                  args) -> int:
    """Plan, confirm, and write tags/art/renames for one album folder.

    Returns the number of files tagged (0 if dry-run or aborted).
    """
    plan = build_plan(files, rel, rename=not args.no_rename)
    print_plan(files, rel, plan)

    if args.dry_run:
        print("  (dry run — nothing written)")
        return 0
    if not args.yes:
        if _ask("  Apply this? [y/N] ").lower() not in ("y", "yes"):
            print("  Aborted.")
            return 0

    cover = None
    if not args.no_cover:
        size = None if args.cover_size == "max" else args.cover_size
        try:
            cover = fetch_cover_art(rel.release_id, size)
        except mb.WebServiceError as e:
            print(f"  ! could not fetch cover art: {e}", file=sys.stderr)
        if cover:
            ext = ".png" if _img_mime(cover) == "image/png" else ".jpg"
            (folder / f"cover{ext}").write_bytes(cover)  # folder-level art
            print(f"  cover art: {len(cover) // 1024} KB "
                  f"({'original' if size is None else size + 'px'})")
        else:
            print("  cover art: none available for this release")

    total = len(rel.tracks)
    written = 0
    for a in plan:
        try:
            apply_tags(a, rel, total)
            if cover:
                try:
                    embed_cover(a.path, cover)
                except RuntimeError as e:
                    print(f"  ! {a.path.name}: {e}", file=sys.stderr)
            if a.new_name != a.path.name:
                target = a.path.with_name(a.new_name)
                if target.exists() and not target.samefile(a.path):
                    print(f"  ! keeping name for {a.path.name}: "
                          f"{a.new_name} already exists", file=sys.stderr)
                else:
                    a.path.rename(target)
            written += 1
        except Exception as e:  # noqa: BLE001 — report and keep going
            print(f"  ! {a.path.name}: {e}", file=sys.stderr)
    print(f"\n  Done. Tagged {written}/{len(plan)} file(s).")
    return written


def resolve_boxset(artist: str, album: str, yes: bool):
    """Find the multi-disc box-set release, returning (raw_release, ReleaseMeta).

    Prefers the candidate with the most discs (box sets are big); interactively
    lets the user confirm/pick. Returns None if nothing suitable is found.
    """
    album = clean_album(album)
    results = search_releases(artist=artist or None, album=album, limit=25) \
        or search_releases(query=f"{artist} {album}".strip(), limit=25)
    multi = [r for r in results if (r.get("medium-count") or 1) > 1]
    if not multi:
        print(f"  no multi-disc release found for: {artist} - {album}".rstrip(" -"))
        return None
    # Best = closest title first, then most discs (title must dominate, or a
    # bigger unrelated box set would win).
    multi.sort(key=lambda r: (_title_score(album, r.get("title", "")),
                              r.get("medium-count") or 1), reverse=True)
    if yes:
        chosen = multi[0]
        print(f"  box set: {_describe_result(chosen)} — "
              f"{chosen.get('medium-count')} discs · {chosen['id']}")
    else:
        rid = choose_search_result(multi, 0)
        if not rid:
            return None
        chosen = next(r for r in multi if r["id"] == rid)
    raw = mb.get_release_by_id(
        chosen["id"],
        includes=["recordings", "artists", "artist-credits", "release-groups"],
    )["release"]
    return raw, fetch_release(chosen["id"])


def _match_disc(mediums: list[dict], n_files: int,
                disc_name: str, disc_no: int | None) -> int | None:
    """Pick the medium index (1-based) for a subfolder of a box set.

    Filters to audio discs whose track count equals the file count, then, if
    several remain, disambiguates by disc-title similarity.
    """
    cands = [(i, m) for i, m in enumerate(mediums, start=1)
             if _is_audio_medium(m) and (m.get("track-count") or 0) == n_files]
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0][0]
    key = _norm(disc_name)
    scored = [(i, m) for i, m in cands if key and key in _norm(m.get("title", ""))]
    if len(scored) == 1:
        return scored[0][0]
    if disc_no and 1 <= disc_no <= len(mediums):  # last resort: the literal number
        for i, _ in cands:
            if i == disc_no:
                return i
    return None


def run_boxset(args) -> int:
    parent = args.folder
    artist, album_raw, _ = parse_folder_name(parent.name)
    discs = [d for d in sorted(parent.iterdir())
             if d.is_dir() and find_audio_files(d)]
    if not discs:
        print(f"error: no disc subfolders with audio under {parent}",
              file=sys.stderr)
        return 2
    print(f"box set: {parent.name}\n  {len(discs)} disc folder(s)\n")

    try:
        found = resolve_boxset(artist, album_raw, args.yes)
    except mb.WebServiceError as e:
        print(f"error: MusicBrainz request failed: {e}", file=sys.stderr)
        return 1
    if not found:
        return 1
    raw, rel = found
    mediums = raw.get("medium-list", [])
    credit = raw.get("artist-credit") or []
    print()

    processed = 0
    log: list[str] = []
    for d in discs:
        files = find_audio_files(d)
        _, disc_name, disc_no = parse_folder_name(d.name)
        pos = _match_disc(mediums, len(files), disc_name, disc_no)
        print(f"=== {d.name} ({len(files)} files) ===")
        if pos is None:
            print(f"  skipped: no matching {len(files)}-track disc in this box set.")
            log.append(f"SKIP   {d.name}  (no disc match)")
            print()
            continue
        medium = mediums[pos - 1]
        disc_title = medium.get("title") or rel.album
        if getattr(args, "disc_as_album", False):
            # Each disc is its own single-disc album (album = disc title, disc 1).
            album, disc_no_tag = disc_title, 1
        else:
            # One box-set album spanning all discs (album = box title, real disc no).
            album, disc_no_tag = rel.album, pos
        disc_rel = ReleaseMeta(
            release_id=rel.release_id, album=album,
            album_artist=rel.album_artist, album_artist_id=rel.album_artist_id,
            date=rel.date, tracks=_medium_tracks(medium, disc_no_tag, credit))
        print(f"  -> disc {pos}: {disc_title}"
              + (f"  (album = \"{album}\")" if album != disc_title else ""))
        if apply_release(d, files, disc_rel, args):
            processed += 1
            log.append(f"TAGGED {d.name}  ->  album \"{album}\" "
                       f"(box disc {pos}: {disc_title}), {len(files)} tracks")
        else:
            log.append(f"SKIP   {d.name}  (aborted / dry-run)")
        print()
    summary = f"box set complete: wrote {processed}/{len(discs)} disc(s)."
    print(summary)
    if args.log:
        write_batch_log(args.log, parent, log, summary)
        print(f"log written: {args.log}")
    return 0


def run_single_file(args) -> int:
    """Tag one audio file, identified from --search or its existing tags/name."""
    path = args.folder  # a file in single-file mode
    if path.suffix.lower() not in AUDIO_EXTS:
        print(f"error: not an audio file: {path}", file=sys.stderr)
        return 2
    query = args.search or _derive_query(path)
    if not query:
        print("error: can't tell what this song is. Pass --search "
              "\"Artist - Title\".", file=sys.stderr)
        return 2
    album_hint = getattr(args, "album", None)
    print(f"single file: {path.name}\n  searching: {query}"
          + (f"  (album: {album_hint})" if album_hint else ""))
    try:
        rel = resolve_single_track(query, args.yes, album_hint)
    except mb.WebServiceError as e:
        print(f"error: MusicBrainz request failed: {e}", file=sys.stderr)
        return 1
    if rel is None:
        return 1
    apply_release(path.parent, [path], rel, args)
    return 0


def run_batch(args) -> int:
    albums = [d for d in sorted(args.folder.iterdir())
              if d.is_dir() and find_audio_files(d)]
    if not albums:
        print(f"error: no album subfolders with audio under {args.folder}",
              file=sys.stderr)
        return 2
    print(f"batch: {len(albums)} album folder(s) under {args.folder}\n")
    processed = 0
    log: list[str] = []
    for d in albums:
        print(f"=== {d.name} ===")
        files = find_audio_files(d)
        artist, album, disc_no = parse_folder_name(d.name)
        rel = None
        try:
            rel = resolve_by_query(artist, album, disc_no, len(files), args.yes)
        except mb.WebServiceError as e:
            print(f"  ! MusicBrainz request failed: {e}", file=sys.stderr)
            log.append(f"ERROR  {d.name}  ({e})")
        if rel is None:
            if not log or not log[-1].endswith(f"({d.name})"):
                log.append(f"SKIP   {d.name}  (no confident match)")
        else:
            n = apply_release(d, files, rel, args)
            disc = f" disc {disc_no}" if disc_no else ""
            if n:
                processed += 1
                verb = "TAGGED" if not args.dry_run else "DRYRUN"
                log.append(f"{verb} {d.name}  ->  {rel.album_artist} — "
                           f"{rel.album}{disc} ({rel.year or '?'}), {n} tracks")
            else:
                log.append(f"SKIP   {d.name}  (aborted / dry-run)")
        print()
    summary = f"batch complete: wrote {processed}/{len(albums)} folder(s)."
    print(summary)
    if args.log:
        write_batch_log(args.log, args.folder, log, summary)
        print(f"log written: {args.log}")
    return 0


def write_batch_log(path: Path, root: Path, entries: list[str],
                    summary: str) -> None:
    from datetime import datetime
    header = (f"# cdtag batch log — {datetime.now().isoformat(timespec='seconds')}\n"
              f"# root: {root}\n")
    body = "\n".join(entries)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{header}{body}\n{summary}\n\n")


def build_args(folder, *, batch=False, boxset=False, single_file=False,
               disc_as_album=False, search=None, album=None, apply=False,
               cover=True, cover_size="500", rename=True,
               log=None) -> SimpleNamespace:
    """Construct the options object that run_batch/apply_release expect.

    Used by the GUI (and tests) instead of argparse. `apply=False` means
    dry-run (preview); the job always runs unattended (yes=True).
    """
    return SimpleNamespace(
        folder=Path(folder), batch=batch, box_set=boxset,
        single_file=single_file, disc_as_album=disc_as_album,
        release_id=None, disc_id=None, search=search, album=album,
        no_rename=not rename, no_cover=not cover, cover_size=cover_size,
        dry_run=not apply, yes=True, log=Path(log) if log else None)


def run_job(args, out=None) -> int:
    """Run one tagging job (single folder or --batch), for GUI/embedding.

    If `out` (a writable text stream) is given, all progress output is
    redirected there so a GUI can display it live. Returns an exit code.
    """
    def _do() -> int:
        mb_init()
        if getattr(args, "single_file", False) or args.folder.is_file():
            return run_single_file(args)
        if getattr(args, "box_set", False):
            return run_boxset(args)
        if args.batch:
            return run_batch(args)
        if not args.folder.is_dir():
            print(f"error: not a folder: {args.folder}")
            return 2
        files = find_audio_files(args.folder)
        if not files:
            print(f"error: no audio files in {args.folder} "
                  f"(tick 'folder of albums' if it holds album subfolders)")
            return 2
        artist, album, disc_no = parse_folder_name(args.folder.name)
        try:
            rel = resolve_by_query(artist, album, disc_no, len(files), args.yes)
        except mb.WebServiceError as e:
            print(f"error: MusicBrainz request failed: {e}")
            return 1
        if rel is None:
            return 1
        apply_release(args.folder, files, rel, args)
        return 0

    if out is None:
        return _do()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        return _do()


def main(argv=None) -> int:
    _fix_console_encoding()
    ap = argparse.ArgumentParser(
        prog=APP_NAME, description="Tag ripped CD tracks from MusicBrainz.")
    ap.add_argument("folder", type=Path,
                    help="a folder of ripped audio files, or a single audio "
                         "file to tag (use --search to name it)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--release-id", help="MusicBrainz release MBID")
    g.add_argument("--disc-id", help="MusicBrainz disc id")
    g.add_argument("--search", help='search text, e.g. "miles davis kind of blue"')
    ap.add_argument("--batch", action="store_true",
                    help="treat FOLDER as a parent of album subfolders and "
                         "process each one (identified by its folder name)")
    ap.add_argument("--box-set", action="store_true",
                    help="treat FOLDER as one box set whose subfolders are its "
                         "discs; map each subfolder to a disc of one release")
    ap.add_argument("--disc-as-album", action="store_true",
                    help="box-set mode: tag each disc as its own album (album = "
                         "disc title) instead of one album spanning all discs")
    ap.add_argument("--album", help="single-file mode: pin which album the track "
                                    "is from, e.g. --album \"No Fences\"")
    ap.add_argument("--log", type=Path, metavar="FILE",
                    help="append a per-folder match/skip summary to FILE "
                         "(batch mode)")
    ap.add_argument("--cover-size", choices=["250", "500", "1200", "max"],
                    default="500",
                    help="cover art size: thumbnail edge in px, or 'max' for "
                         "the full-resolution original (default: 500)")
    ap.add_argument("--no-rename", action="store_true",
                    help="tag only; keep existing filenames")
    ap.add_argument("--no-cover", action="store_true",
                    help="don't fetch or embed album cover art")
    ap.add_argument("--dry-run", action="store_true",
                    help="show the plan, write nothing")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="don't ask for confirmation")
    args = ap.parse_args(argv)

    if not args.folder.exists():
        print(f"error: no such file or folder: {args.folder}", file=sys.stderr)
        return 2

    mb_init()

    if args.folder.is_file():
        return run_single_file(args)
    if args.box_set:
        return run_boxset(args)
    if args.batch:
        return run_batch(args)

    files = find_audio_files(args.folder)
    if not files:
        print(f"error: no audio files in {args.folder} "
              f"(use --batch if it holds album subfolders)", file=sys.stderr)
        return 2
    try:
        if args.release_id or args.disc_id or args.search:
            rel = resolve_release(args, len(files))
        else:
            # No explicit identifier: match by the folder's "Artist - Album" name.
            artist, album, disc_no = parse_folder_name(args.folder.name)
            rel = resolve_by_query(artist, album, disc_no, len(files), args.yes)
    except mb.WebServiceError as e:
        print(f"error: MusicBrainz request failed: {e}", file=sys.stderr)
        return 1
    if rel is None:
        return 1

    apply_release(args.folder, files, rel, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
