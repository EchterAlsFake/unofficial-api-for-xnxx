"""Read the selected XNXX video tracker in a matching Chromium profile."""

from __future__ import annotations

import io
import re
from pathlib import Path

from .errors import BrowserListUnavailable

BROWSERS = {
    "brave": "Brave",
    "chrome": "Chrome",
    "chromium": "Chromium",
    "edge": "Edge",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
}
STORES = {"liked": "aVideosILike.ids", "history": "page_view_history.ids"}
HOSTS = {"xnxx.com", "www.xnxx.com"}
SESSION_NAMES = {"session_token", "session_token_auth"}


def _decode(raw: bytes) -> dict:
    # Chromium prefixes the Blink envelope with the record version (varint).
    # Blink 21 adds a trailer offset and size before the V8 payload.
    from chromium_reader._v8_deserializer import Deserializer

    stream = io.BytesIO(raw)
    while stream.read(1)[0] & 0x80:
        pass
    if stream.read(1) != b"\xff":
        raise ValueError("Invalid Blink envelope")
    version = stream.read(1)[0]
    if version >= 21:
        if stream.read(1) != b"\xfe":
            raise ValueError("Missing Blink trailer metadata")
        stream.read(12)
    decoder = Deserializer(stream)
    decoder.read_header()
    return decoder.read_value()


def _read_tracker(folder: Path, kind: str) -> list[str]:
    from chromium_reader.leveldb import KeyState, RawLevelDb

    name = STORES[kind]
    # ObjectStoreNamesKey contains the UTF-16BE name after the database
    # prefix, metadata type 200 and character count. Never assume store IDs.
    suffix = bytes((200, len(name))) + name.encode("utf-16-be")
    with RawLevelDb(folder) as db:
        binding = max(
            (
                r
                for r in db.iterate_records_raw()
                if r.user_key.endswith(suffix)
                and r.user_key[2:4] == b"\0\0"
                and r.user_key[:1] == b"\0"
                and len(r.user_key) == 4 + len(suffix)
            ),
            key=lambda r: r.seq,
            default=None,
        )
        if binding is None or binding.state != KeyState.LIVE:
            raise BrowserListUnavailable("No matching XNXX list in the selected browser.")
        # Only object-store data (index 1), never secondary indexes or other origins.
        store = binding.value
        prefix = bytes(((len(store) - 1) << 2, binding.user_key[1])) + store + b"\x01"
        latest = {}
        for record in db.iterate_records_raw():
            if not record.user_key.startswith(prefix):
                continue
            previous = latest.get(record.user_key)
            if previous is None or record.seq > previous.seq:
                latest[record.user_key] = record

    videos = []
    for record in latest.values():
        if record.state != KeyState.LIVE:
            continue
        # The history store also tracks profiles and galleries. Only vv_ keys are videos.
        if kind == "history" and not record.user_key[len(prefix) + 2 :].startswith(b"\0v\0v\0_"):
            continue
        item = _decode(record.value)
        if kind == "liked" and item.get("v") is not True:
            continue
        key = item["i"]
        if kind == "history":
            if not key.startswith("vv_"):
                continue
            key = key[3:]
        if not re.fullmatch(r"[a-zA-Z0-9]+", key):
            raise ValueError("Invalid stored video ID")
        videos.append((item["t"], key))
    videos.sort(key=lambda entry: entry[0], reverse=True)
    return [key for _, key in videos]


def browser_ids(browser: str, kind: str, session: dict[str, str]) -> list[str]:
    """Read only the selected site's current records after confirming both cookies."""
    browser_class = BROWSERS.get(browser.casefold())
    if not browser_class:
        raise BrowserListUnavailable("Choose a Chromium browser or provide video_ids.")
    try:
        import browser_cookie3

        reader = getattr(browser_cookie3, browser_class)(domain_name="xnxx.com")
        current = {
            c.name: c.value
            for c in reader.load()
            if c.domain.lstrip(".").lower() in HOSTS and not c.is_expired() and c.name in SESSION_NAMES
        }
        if current != session or current.keys() != SESSION_NAMES:
            raise BrowserListUnavailable("The browser does not match the connected XNXX session.")
        profile = Path(reader.cookie_file).parent
        if profile.name == "Network":
            profile = profile.parent
        return _read_tracker(profile / "IndexedDB" / "https_www.xnxx.com_0.indexeddb.leveldb", kind)
    except ImportError:
        raise BrowserListUnavailable("Install the browser extra or provide video_ids.") from None
    except BrowserListUnavailable:
        raise
    except Exception:
        raise BrowserListUnavailable("Cannot read this XNXX list. Provide video_ids instead.") from None
