"""Discogs API client and collection-completion engine."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from typing import Any
from urllib.parse import quote

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    ALBUM_BONUS,
    CONF_ALLOWED_GENRES,
    DEFAULT_ALLOWED_GENRES,
    API_BASE,
    ARTIST_LOYALTY_BONUS,
    ARTIST_FAILURE_LIMIT,
    ARTIST_MAX_PAGES,
    CACHE_ENTRY_VERSION,
    CACHE_SOURCE,
    COLLECTION_PER_PAGE,
    CONF_ARTIST_TTL_HOURS,
    CONF_ARTISTS_PER_CYCLE,
    CONF_COLLECTION_TTL_HOURS,
    CONF_EXCLUDE_FORMATS,
    CONF_EXCLUDE_SINGLES,
    CONF_SINGLE_MAX_TRACKS,
    CONF_MAX_ARTISTS,
    CONF_MIN_OWNED,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_TOKEN,
    CONF_TOP_N,
    CONF_USERNAME,
    CONF_VINYL_ONLY,
    DEFAULT_ARTIST_TTL_HOURS,
    DEFAULT_ARTISTS_PER_CYCLE,
    DEFAULT_COLLECTION_TTL_HOURS,
    DEFAULT_EXCLUDE_FORMATS,
    DEFAULT_EXCLUDE_SINGLES,
    DEFAULT_SINGLE_MAX_TRACKS,
    DEFAULT_MAX_ARTISTS,
    DEFAULT_MIN_OWNED,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_TOP_N,
    DEFAULT_VINYL_ONLY,
    DOMAIN,
    ERA_GAP_BONUS,
    ERA_GAP_SHARE,
    FIRST_RUN_ARTIST_BUDGET,
    HTTP_TIMEOUT_SECONDS,
    MASTER_BONUS,
    MAX_COLLECTION_PAGES,
    MAX_PER_ARTIST,
    MIN_ERA,
    REQUEST_SPACING_SECONDS,
    SAVE_DELAY_SECONDS,
    SINGLE_PENALTY,
    STORAGE_VERSION,
    TRACK_LOOKUP_RETRY_HOURS,
    TRACK_LOOKUPS_PER_CYCLE,
    UNKNOWN_YEAR_PENALTY,
    USER_AGENT,
    WANTLIST_SCORE,
)

_LOGGER = logging.getLogger(__name__)


class _CacheStore(Store):
    """Store that reads data written under an older schema.

    The cache validates its own entries on load, so nothing needs rewriting
    when the schema version changes. Without this, Home Assistant's base Store
    raises NotImplementedError and the integration fails to set up.
    """

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        _LOGGER.info(
            "Reading %s data from schema %s at schema %s",
            self.key,
            old_major_version,
            self.version,
        )
        return old_data

# Releases are matched tolerantly: Discogs editions carry subtitles and suffixes
# such as "(Deluxe Edition)" that must not make an owned album look missing.
_PAREN_NOISE_RE = re.compile(
    r"[\(\[]\s*(?:deluxe|remaster\w*|reissue|expanded|anniversary|special|limited)"
    r"[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_NOISE_WORDS_RE = re.compile(
    r"\b(?:deluxe|remaster(?:ed)?|reissue|expanded|anniversary|edition|bonus|"
    r"mono|stereo)\b",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# The artist discography feed uses shorthand ("2xLP", "12\"", "7\"") rather than
# the word "Vinyl", and master entries carry no format at all. Matching only the
# word "Vinyl" rejected almost every candidate.
_VINYL_RE = re.compile(
    r"(?:^|[^a-z])(?:vinyl|(?:\d+x)?lp|12\"|10\"|7\"|flexi|shellac|acetate)(?:[^a-z]|$)",
    re.IGNORECASE,
)
# Master entries carry no format, so the format-based exclusions cannot see
# them. Fall back to the title for the concepts that are reliably spelled out.
_TITLE_HINTS = {
    "live": re.compile(r"\blive\b", re.IGNORECASE),
    "compilation": re.compile(
        r"\b(?:best of|greatest hits|very best|anthology|the collection|"
        r"complete collection|essential|compilation|sampler|box set)\b",
        re.IGNORECASE,
    ),
    "single": re.compile(r"\b(?:single|maxi-single)\b", re.IGNORECASE),
    "ep": re.compile(r"\bep\b", re.IGNORECASE),
}

# Discogs abbreviates some format descriptions, e.g. "Comp" for a compilation.
_FORMAT_SYNONYMS = {
    "compilation": ("compilation", "comp"),
    "unofficial": ("unofficial", "unofficial release"),
    "single": ("single", "maxi-single", "maxi single"),
    "ep": ("ep",),
}

# Formats that mark a single or EP rather than a full album. These are not
# excluded, only ranked below real albums.
_SINGLE_RE = re.compile(r"\b(?:single|ep|maxi-single)\b", re.IGNORECASE)

_FORMAT_LABELS = ("Vinyl", "CD", "Cassette", "Box Set", "Flexi-disc", "DVD", "Blu-ray")

# Discogs appends a numeric suffix to disambiguate identical names, for example
# "Evil (8)" or "Switch Records (4)". It is not part of the name.
_DISAMBIGUATION_RE = re.compile(r"\s*\(\d+\)\s*$")


class DiscogsError(Exception):
    """Base error for Discogs API problems."""


class DiscogsAuthError(DiscogsError):
    """The token was rejected."""


class DiscogsNotFound(DiscogsError):
    """The requested resource does not exist."""


class DiscogsRateLimitError(DiscogsError):
    """Discogs rate limit was reached."""


def clean_name(text: str | None) -> str:
    """Remove Discogs' numeric disambiguation suffix from a name."""
    if not text:
        return ""
    return _DISAMBIGUATION_RE.sub("", str(text)).strip()


def normalise(text: str | None) -> str:
    """Normalise a release title or artist name for tolerant matching."""
    if not text:
        return ""
    # Fold accents so "Motörhead" and "Motorhead" compare equal.
    value = unicodedata.normalize("NFKD", str(text))
    value = "".join(ch for ch in value if not unicodedata.combining(ch)).lower()
    value = value.replace("&", " and ")
    value = _PAREN_NOISE_RE.sub(" ", value)
    value = _NOISE_WORDS_RE.sub(" ", value)
    value = _NON_ALNUM_RE.sub(" ", value)
    return " ".join(value.split())


def _count_tracks(tracklist: Any) -> int | None:
    """Count real tracks in a Discogs tracklist, ignoring headings.

    An absent or empty tracklist means "unknown", not "no tracks"; returning 0
    would make the single filter drop the release.
    """
    if not isinstance(tracklist, list):
        return None
    tracks = [
        track
        for track in tracklist
        if str(track.get("type_", "track")) == "track"
    ]
    return len(tracks) or None


def _matches_any(title_norm: str, owned: set[str]) -> bool:
    """Return True when a normalised title matches any owned title.

    Containment is only trusted for titles of at least four characters, so a
    short title such as "I" cannot swallow "In".
    """
    if not title_norm:
        return False
    needle = f" {title_norm} "
    for other in owned:
        if not other:
            continue
        if title_norm == other:
            return True
        haystack = f" {other} "
        if len(title_norm) <= len(other):
            if len(title_norm) >= 4 and needle in haystack:
                return True
        elif len(other) >= 4 and haystack in needle:
            return True
    return False


def titles_match(left: str | None, right: str | None) -> bool:
    """Return True when two titles refer to the same release."""
    a = normalise(left)
    b = normalise(right)
    if not a or not b:
        return False
    return _matches_any(a, {b})


def parse_csv(value: Any) -> list[str]:
    """Turn a comma separated option into a clean list."""
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def is_vinyl_format(value: str | None) -> bool:
    """Return True when a Discogs format string describes a vinyl record."""
    if not value:
        return False
    return bool(_VINYL_RE.search(str(value)))


def format_label(value: str | None) -> str:
    """Shorten a Discogs format string to something readable."""
    if not value:
        return ""
    for label in _FORMAT_LABELS:
        if label.lower() in value.lower():
            return label
    return value.split(",")[0].strip()


def entry_uid(entry: dict[str, Any]) -> str:
    """Stable identifier for a discography entry."""
    if entry.get("type") == "master":
        return f"m{entry['id']}"
    return f"r{entry['id']}"


@dataclass(slots=True)
class Recommendation:
    """A single suggested addition to the collection."""

    uid: str
    title: str
    artist: str
    year: int | None
    label: str
    format: str
    url: str
    reason: str
    strategy: str
    score: int

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON friendly representation."""
        return {
            "uid": self.uid,
            "title": self.title,
            "artist": self.artist,
            "year": self.year,
            "label": self.label,
            "format": self.format,
            "url": self.url,
            "reason": self.reason,
            "strategy": self.strategy,
            "score": self.score,
        }


@dataclass(slots=True)
class CompletionData:
    """Computed view of the collection and its recommendations."""

    recommendations: list[Recommendation]
    collection_size: int
    wantlist_size: int
    artists_tracked: int
    artists_pending: int
    decade_distribution: dict[str, int]
    style_distribution: dict[str, int]
    last_collection_sync: str | None


class DiscogsClient:
    """Minimal async Discogs API client with rate limiting."""

    def __init__(self, hass: HomeAssistant, token: str) -> None:
        self._session = async_get_clientsession(hass)
        self._token = token
        self._lock = asyncio.Lock()
        self._last_request = 0.0
        self._timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SECONDS)

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Discogs token={self._token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }

    async def _async_get(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = f"{API_BASE}{path}"
        async with self._lock:
            wait = REQUEST_SPACING_SECONDS - (monotonic() - self._last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                async with self._session.get(
                    url, headers=self._headers, params=params, timeout=self._timeout
                ) as response:
                    if response.status == 401:
                        raise DiscogsAuthError("Discogs rejected the token")
                    if response.status == 404:
                        raise DiscogsNotFound(f"Discogs has no resource at {path}")
                    if response.status == 429:
                        raise DiscogsRateLimitError(
                            "Discogs rate limit reached, will retry next cycle"
                        )
                    if response.status >= 400:
                        raise DiscogsError(
                            f"Discogs returned HTTP {response.status} for {path}"
                        )
                    return await response.json(content_type=None)
            except TimeoutError as err:
                raise DiscogsError("Discogs request timed out") from err
            except aiohttp.ClientError as err:
                raise DiscogsError(f"Could not reach Discogs: {err}") from err
            finally:
                self._last_request = monotonic()

    async def async_validate(self, username: str) -> None:
        """Check that the token can read the given profile."""
        await self._async_get(f"/users/{quote(username, safe='')}")

    async def async_fetch_track_count(self, master_id: int) -> int | None:
        """Return the number of tracks on a master.

        Singles are not labelled as such on the master, so the tracklist is the
        reliable signal. The master endpoint already carries the tracklist, so
        one request is normally enough; the main release is only consulted for
        the rare master that has none.
        """
        master = await self._async_get(f"/masters/{int(master_id)}")
        count = _count_tracks(master.get("tracklist"))
        if count is not None:
            return count
        main_release = master.get("main_release")
        if not main_release:
            return None
        release = await self._async_get(f"/releases/{int(main_release)}")
        return _count_tracks(release.get("tracklist"))

    async def async_fetch_collection_total(self, username: str) -> int | None:
        """Read the live collection size with a single one-item request."""
        payload = await self._async_get(
            f"/users/{quote(username, safe='')}/collection/folders/0/releases",
            {"page": 1, "per_page": 1},
        )
        total = (payload.get("pagination") or {}).get("items")
        return int(total) if total is not None else None

    async def async_fetch_collection(
        self, username: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Fetch the full collection and wantlist."""
        releases = await self._async_paginate(
            f"/users/{quote(username, safe='')}/collection/folders/0/releases",
            sort="added",
        )
        wantlist = await self._async_paginate(
            f"/users/{quote(username, safe='')}/wants"
        )
        return releases, wantlist

    async def _async_paginate(
        self, path: str, sort: str | None = None
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while page <= MAX_COLLECTION_PAGES:
            params: dict[str, Any] = {
                "page": page,
                "per_page": COLLECTION_PER_PAGE,
            }
            if sort:
                params["sort"] = sort
                params["sort_order"] = "desc"
            payload = await self._async_get(path, params)
            for item in payload.get("releases") or payload.get("wants") or []:
                parsed = _parse_collection_item(item)
                if parsed is not None:
                    items.append(parsed)
            pagination = payload.get("pagination") or {}
            pages = int(pagination.get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return items

    async def async_fetch_discography_master_ids(self, artist_id: int) -> set[int]:
        """Master IDs credited to this exact artist.

        The search endpoint matches on the artist name only, so two bands that
        share a name are mixed together. The discography endpoint is keyed by
        artist ID, so it settles identity. Only releases where the artist is the
        main credit count; guest appearances are not missing albums.
        """
        master_ids: set[int] = set()
        page = 1
        while page <= ARTIST_MAX_PAGES:
            payload = await self._async_get(
                f"/artists/{artist_id}/releases",
                {
                    "per_page": COLLECTION_PER_PAGE,
                    "page": page,
                    "sort": "year",
                    "sort_order": "asc",
                },
            )
            for item in payload.get("releases") or []:
                if item.get("type") != "master":
                    continue
                if str(item.get("role") or "").lower() != "main":
                    continue
                master_id = item.get("id")
                if master_id:
                    master_ids.add(int(master_id))
            pages = int((payload.get("pagination") or {}).get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return master_ids

    async def async_fetch_artist_masters(
        self, artist_id: int, artist_name: str
    ) -> list[dict[str, Any]]:
        """Fetch an artist's masters, which is where album formats live.

        The artist discography endpoint omits the format on master entries, so
        vinyl and compilation filtering cannot work there. The search endpoint
        returns a real format list per master. Results are kept only when the
        discography endpoint lists that master for this artist ID, so a band
        with a similar name cannot contribute releases.
        """
        owned_master_ids = await self.async_fetch_discography_master_ids(artist_id)
        entries: list[dict[str, Any]] = []
        seen: set[int] = set()
        page = 1
        while page <= ARTIST_MAX_PAGES:
            payload = await self._async_get(
                "/database/search",
                {
                    "artist": artist_name,
                    "type": "master",
                    "per_page": COLLECTION_PER_PAGE,
                    "page": page,
                },
            )
            for item in payload.get("results") or []:
                parsed = _parse_search_item(item, artist_name)
                if parsed is None or parsed["id"] in seen:
                    continue
                if parsed["id"] not in owned_master_ids:
                    continue
                seen.add(parsed["id"])
                entries.append(parsed)
            pages = int((payload.get("pagination") or {}).get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return entries


def _parse_collection_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """Normalise a collection or wantlist entry."""
    info = item.get("basic_information") or {}
    release_id = info.get("id") or item.get("id")
    if not release_id:
        return None

    artists: list[list[Any]] = []
    for artist in info.get("artists") or []:
        try:
            artists.append([int(artist["id"]), clean_name(artist.get("name"))])
        except (KeyError, TypeError, ValueError):
            continue

    labels: list[list[Any]] = []
    for label in info.get("labels") or []:
        try:
            labels.append([int(label["id"]), clean_name(label.get("name"))])
        except (KeyError, TypeError, ValueError):
            continue

    formats: list[str] = []
    for fmt in info.get("formats") or []:
        if isinstance(fmt, dict):
            if fmt.get("name"):
                formats.append(str(fmt["name"]))
            for description in fmt.get("descriptions") or []:
                formats.append(str(description))
        elif fmt:
            formats.append(str(fmt))

    year = info.get("year")
    return {
        "id": int(release_id),
        "master_id": info.get("master_id") or None,
        "title": str(info.get("title") or ""),
        "year": int(year) if year else None,
        "artists": artists,
        "labels": labels,
        "formats": formats,
        "genres": [str(value) for value in info.get("genres") or []],
        "styles": [str(value) for value in info.get("styles") or []],
    }


def _parse_search_item(
    item: dict[str, Any], artist_name: str
) -> dict[str, Any] | None:
    """Normalise one database-search result into a discography entry."""
    if item.get("type") != "master":
        return None
    master_id = item.get("master_id") or item.get("id")
    if not master_id:
        return None

    # Search titles are formatted "Artist - Release". Keep only results that
    # actually credit the artist we searched for; the search is fuzzy and
    # otherwise returns "Infant Annihilator" for "Annihilator".
    raw_title = str(item.get("title") or "")
    prefix, separator, rest = raw_title.partition(" - ")
    if separator and normalise(clean_name(prefix)) != normalise(artist_name):
        return None
    title = rest.strip() if separator else raw_title.strip()
    if not title:
        return None

    year = item.get("year")
    formats = item.get("format") or []
    if isinstance(formats, str):
        formats = [formats]
    labels = item.get("label") or []
    if isinstance(labels, str):
        labels = [labels]

    genres = item.get("genre") or []
    if isinstance(genres, str):
        genres = [genres]

    return {
        "id": int(master_id),
        "type": "master",
        "title": title,
        "year": int(year) if year else None,
        "format": ", ".join(str(value) for value in formats),
        "label": clean_name(labels[0]) if labels else "",
        "genres": [str(value) for value in genres],
    }


class DiscogsCompletionCoordinator(DataUpdateCoordinator[CompletionData]):
    """Polls Discogs incrementally and computes recommendations."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.username: str = entry.data[CONF_USERNAME]
        self._client = DiscogsClient(hass, entry.data[CONF_TOKEN])
        self._store: Store[dict[str, Any]] = _CacheStore(
            hass, STORAGE_VERSION, f"{DOMAIN}.{self.username.lower()}"
        )
        self._collection: dict[str, Any] | None = None
        self._artists: dict[str, Any] = {}
        self._dismissed: dict[str, Any] = {}
        self._cleared: set[str] = set()
        self._genreless_warned = False
        self._unsub_start: Any = None
        self._unsub_stop: Any = None
        self._refresh_task: asyncio.Task[Any] | None = None

        minutes = int(
            entry.options.get(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES)
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {self.username}",
            update_interval=timedelta(minutes=max(minutes, 5)),
            config_entry=entry,
        )

    # ------------------------------------------------------------------ setup

    @staticmethod
    def _is_current_artist_cache(value: Any) -> bool:
        """Whether a cached discography is usable by the current filters."""
        if not isinstance(value, dict):
            return False
        if value.get("source") != CACHE_SOURCE:
            return False
        releases = value.get("releases")
        if not isinstance(releases, list):
            return False
        # Entries cached before genres were recorded would slip through the
        # genre rule, because a candidate with no genre data is kept.
        return all(
            isinstance(entry, dict) and "genres" in entry for entry in releases
        )

    async def async_load(self) -> None:
        """Load the cached collection before entities are created."""
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            stored = {}
        self._collection = stored.get("collection")
        cached_artists = stored.get("artists") or {}
        self._artists = {
            key: value
            for key, value in cached_artists.items()
            if self._is_current_artist_cache(value)
        }
        stale = len(cached_artists) - len(self._artists)
        if stale:
            _LOGGER.info(
                "Discarding %s cached artist discographies that predate genre "
                "support; they will be fetched again",
                stale,
            )
        self._dismissed = stored.get("dismissed") or {}
        self._cleared = set(stored.get("cleared") or [])
        if self._collection:
            self.async_set_updated_data(self._compute())

    def async_start(self) -> None:
        """Run the first crawl without blocking Home Assistant startup."""
        self._unsub_stop = self.hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._handle_stop
        )
        if self.hass.is_running:
            self._schedule_refresh()
            return
        self._unsub_start = self.hass.bus.async_listen_once(
            "homeassistant_started", self._handle_started
        )

    async def _handle_started(self, _event: Any) -> None:
        self._unsub_start = None
        self._schedule_refresh()

    def _handle_stop(self, _event: Any) -> None:
        """Cancel the first refresh before Home Assistant tears the loop down."""
        self._unsub_stop = None
        if self._refresh_task and not self._refresh_task.done():
            self._refresh_task.cancel()

    def _schedule_refresh(self) -> None:
        if self._refresh_task and not self._refresh_task.done():
            return
        self._refresh_task = self.hass.async_create_background_task(
            self.async_refresh(), f"{DOMAIN} first refresh"
        )

    async def async_shutdown(self) -> None:
        """Stop listeners and persist the cache."""
        if self._unsub_start is not None:
            self._unsub_start()
            self._unsub_start = None
        if self._unsub_stop is not None:
            self._unsub_stop()
            self._unsub_stop = None
        if self._refresh_task and not self._refresh_task.done():
            self._refresh_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._refresh_task
        await self.async_save_now()
        await super().async_shutdown()

    # ------------------------------------------------------------------ store

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "collection": self._collection,
            "artists": self._artists,
            "dismissed": self._dismissed,
            "cleared": sorted(self._cleared),
        }

    def _schedule_save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY_SECONDS)

    async def async_save_now(self) -> None:
        """Write the cache immediately."""
        await self._store.async_save(self._data_to_save())

    def async_dismiss(self, uid: str, summary: str | None = None) -> None:
        """Never suggest this release again.

        The summary is kept so the to-do list can still show a completed item
        after it has dropped out of the recommendations.
        """
        if not uid:
            return
        self._dismissed[uid] = {
            "dismissed_at": dt_util.utcnow().isoformat(),
            "summary": summary or self._summary_for(uid),
        }
        self._schedule_save()
        if self._collection:
            self.async_set_updated_data(self._compute())

    def _summary_for(self, uid: str) -> str:
        for item in self.data.recommendations if self.data else []:
            if item.uid == uid:
                return f"{item.artist} - {item.title}"
        return uid

    @property
    def dismissed_uids(self) -> set[str]:
        return set(self._dismissed)

    @property
    def cleared_uids(self) -> set[str]:
        return set(self._cleared)

    def dismissed_items(self) -> list[tuple[str, str]]:
        """Return (uid, summary) for every dismissed release."""
        items: list[tuple[str, str]] = []
        for uid, value in self._dismissed.items():
            if isinstance(value, dict):
                summary = value.get("summary") or uid
            else:
                summary = uid
            items.append((uid, summary))
        return items

    def async_restore(self, uid: str) -> None:
        """Allow a previously dismissed release to be suggested again."""
        if uid and self._dismissed.pop(uid, None) is not None:
            self._cleared.discard(uid)
            self._schedule_save()
            if self._collection:
                self.async_set_updated_data(self._compute())

    def async_clear_completed(self, uid: str) -> None:
        """Remove a completed row from the list. The release stays dismissed."""
        if uid in self._dismissed and uid not in self._cleared:
            self._cleared.add(uid)
            self._schedule_save()
            self.async_update_listeners()

    async def async_reset_dismissed(self) -> None:
        """Clear every dismissal."""
        self._dismissed.clear()
        self._schedule_save()
        if self._collection:
            self.async_set_updated_data(self._compute())

    # ------------------------------------------------------------------ update

    async def _async_update_data(self) -> CompletionData:
        # A rate limit stops the current cycle but must not throw away the work
        # already done. Everything fetched so far is saved and the next cycle
        # resumes from there, so a slow rebuild still makes progress.
        try:
            await self._async_ensure_collection()
        except DiscogsRateLimitError as err:
            _LOGGER.warning(
                "Discogs rate limit reached while refreshing the collection; "
                "keeping the cached copy: %s",
                err,
            )
        except DiscogsError as err:
            if not self._collection:
                raise UpdateFailed(str(err)) from err
            _LOGGER.warning(
                "Could not refresh the collection, keeping the cached copy: %s",
                err,
            )

        try:
            await self._async_crawl_artists()
        except DiscogsRateLimitError as err:
            _LOGGER.warning(
                "Discogs rate limit reached while crawling artists; "
                "keeping progress so far: %s",
                err,
            )
        except DiscogsError as err:
            _LOGGER.warning("Artist crawl stopped early: %s", err)

        try:
            await self._async_enrich_track_counts()
        except DiscogsRateLimitError as err:
            _LOGGER.warning(
                "Discogs rate limit reached while reading track counts: %s", err
            )
        except DiscogsError as err:
            _LOGGER.warning("Track count enrichment stopped early: %s", err)

        self._schedule_save()
        return self._compute()

    async def _async_ensure_collection(self) -> None:
        ttl = timedelta(
            hours=int(
                self.entry.options.get(
                    CONF_COLLECTION_TTL_HOURS, DEFAULT_COLLECTION_TTL_HOURS
                )
            )
        )
        fetched = dt_util.parse_datetime(
            (self._collection or {}).get("fetched_at") or ""
        )
        if self._collection and fetched and dt_util.utcnow() - fetched < ttl:
            # The TTL alone can keep a snapshot that has drifted from Discogs,
            # for example after a release was added. One cheap request reads
            # the live total and forces a re-sync when the counts disagree.
            live_total = await self._client.async_fetch_collection_total(
                self.username
            )
            synced_total = self._collection.get("live_total")
            if live_total is None or live_total == synced_total:
                return
            _LOGGER.debug(
                "Collection drifted (synced %s, live %s); re-syncing",
                synced_total,
                live_total,
            )

        releases, wantlist = await self._client.async_fetch_collection(self.username)
        self._collection = {
            "fetched_at": dt_util.utcnow().isoformat(),
            "live_total": await self._client.async_fetch_collection_total(
                self.username
            ),
            "releases": releases,
            "wantlist": wantlist,
        }
        _LOGGER.debug(
            "Fetched %s collection releases and %s wantlist entries for %s",
            len(releases),
            len(wantlist),
            self.username,
        )

    async def _async_crawl_artists(self) -> None:
        budget = int(
            self.entry.options.get(
                CONF_ARTISTS_PER_CYCLE, DEFAULT_ARTISTS_PER_CYCLE
            )
        )
        if len(self._artists) < FIRST_RUN_ARTIST_BUDGET:
            # The cache is still being filled, so use the larger budget. This
            # also covers an interrupted first run.
            budget = max(budget, FIRST_RUN_ARTIST_BUDGET)
        if budget <= 0:
            return
        ttl = int(
            self.entry.options.get(CONF_ARTIST_TTL_HOURS, DEFAULT_ARTIST_TTL_HOURS)
        )
        failures = 0
        for artist_id, name, _count in self._target_artists():
            if budget <= 0 or failures >= ARTIST_FAILURE_LIMIT:
                break
            if self._artist_cache_fresh(artist_id, ttl):
                continue
            try:
                releases = await self._client.async_fetch_artist_masters(
                    artist_id, name
                )
            except DiscogsRateLimitError as err:
                # Keep everything fetched so far. The next cycle carries on
                # from here instead of restarting the rebuild.
                _LOGGER.warning(
                    "Discogs rate limit reached while crawling %s (%s): %s",
                    name,
                    artist_id,
                    err,
                )
                break
            except DiscogsError as err:
                # One broken artist must not cost the whole cycle. It is not
                # cached, so it is retried on a later cycle.
                failures += 1
                _LOGGER.warning(
                    "Skipping artist %s (%s): %s", name, artist_id, err
                )
                continue
            self._artists[str(artist_id)] = {
                "name": name,
                "source": CACHE_SOURCE,
                "cache_version": CACHE_ENTRY_VERSION,
                "fetched_at": dt_util.utcnow().isoformat(),
                "releases": releases,
            }
            budget -= 1

    async def _async_enrich_track_counts(self) -> None:
        """Look up track counts for the masters most likely to be suggested.

        Only masters that are still missing a count are fetched, and at most
        TRACK_LOOKUPS_PER_CYCLE per cycle. A failed lookup is left unknown and
        tried again after TRACK_LOOKUP_RETRY_HOURS, so it never drops a release
        by mistake and never blocks one for good.
        """
        if not self._collection:
            return
        options = dict(self.entry.options)
        if not bool(
            options.get(CONF_EXCLUDE_SINGLES, DEFAULT_EXCLUDE_SINGLES)
        ):
            return

        budget = TRACK_LOOKUPS_PER_CYCLE
        now = dt_util.utcnow()
        # Check what is actually being suggested before working through the
        # backlog, so a visible single disappears on the next cycle instead of
        # after thousands of unrelated lookups.
        visible = {
            str(getattr(item, "uid", ""))
            for item in getattr(getattr(self, "data", None), "recommendations", None)
            or []
        }
        priority: list[dict[str, Any]] = []
        backlog: list[dict[str, Any]] = []
        for cached in self._artists.values():
            for entry in cached.get("releases") or []:
                if entry.get("type") != "master" or entry.get("track_count") is not None:
                    continue
                retry_at = dt_util.parse_datetime(
                    str(entry.get("track_lookup_at") or "")
                )
                if retry_at is not None:
                    if now - retry_at < timedelta(hours=TRACK_LOOKUP_RETRY_HOURS):
                        continue
                if f"m{entry.get('id')}" in visible:
                    priority.append(entry)
                else:
                    backlog.append(entry)

        for entry in priority + backlog:
            if budget <= 0:
                break
            budget -= 1
            try:
                count = await self._client.async_fetch_track_count(entry["id"])
            except DiscogsRateLimitError as err:
                # Stop looking up counts for this cycle instead of burning
                # the rest of the budget on requests that will also fail.
                _LOGGER.warning(
                    "Discogs rate limit reached while reading track counts: %s",
                    err,
                )
                self._schedule_save()
                return
            except DiscogsError as err:
                _LOGGER.debug("Track count lookup failed for %s: %s", entry["id"], err)
                entry["track_lookup_at"] = now.isoformat()
                continue
            entry["track_lookup_at"] = now.isoformat()
            if count is not None:
                entry["track_count"] = count
        self._schedule_save()

    def _artist_cache_fresh(self, artist_id: int, ttl_hours: int) -> bool:
        cached = self._artists.get(str(artist_id))
        if not cached:
            return False
        fetched = dt_util.parse_datetime(cached.get("fetched_at") or "")
        if fetched is None:
            return False
        return dt_util.utcnow() - fetched < timedelta(hours=ttl_hours)

    def _target_artists(self) -> list[tuple[int, str, int]]:
        """Artists worth tracking, most collected first."""
        min_owned = int(
            self.entry.options.get(CONF_MIN_OWNED, DEFAULT_MIN_OWNED)
        )
        max_artists = int(
            self.entry.options.get(CONF_MAX_ARTISTS, DEFAULT_MAX_ARTISTS)
        )
        counts: dict[int, dict[str, Any]] = {}
        for release in (self._collection or {}).get("releases") or []:
            for artist_id, name in release.get("artists") or []:
                record = counts.setdefault(int(artist_id), {"name": name, "count": 0})
                record["count"] += 1
        targets = [
            (artist_id, record["name"], record["count"])
            for artist_id, record in counts.items()
            if record["count"] >= min_owned
            and record["name"].strip().lower() != "various"
        ]
        targets.sort(key=lambda item: (-item[2], item[1].lower()))
        return targets[:max_artists]

    # ----------------------------------------------------------------- compute

    def _passes_filters(
        self, entry: dict[str, Any], options: dict[str, Any]
    ) -> bool:
        fmt = str(entry.get("format") or "").strip()
        # A master entry carries no format, so an empty value means "unknown",
        # not "not vinyl". Only reject a format we can positively identify.
        if (
            bool(options.get(CONF_VINYL_ONLY, DEFAULT_VINYL_ONLY))
            and fmt
            and not is_vinyl_format(fmt)
        ):
            return False
        excluded = [
            value.lower()
            for value in parse_csv(
                options.get(CONF_EXCLUDE_FORMATS, DEFAULT_EXCLUDE_FORMATS)
            )
        ]
        fmt_lower = fmt.lower()
        if any(
            synonym in fmt_lower
            for value in excluded
            for synonym in _FORMAT_SYNONYMS.get(value, (value,))
        ):
            return False
        title = str(entry.get("title") or "")
        for value in excluded:
            hint = _TITLE_HINTS.get(value)
            if hint and hint.search(title):
                return False
        track_count = entry.get("track_count")
        max_tracks = int(
            options.get(CONF_SINGLE_MAX_TRACKS, DEFAULT_SINGLE_MAX_TRACKS)
        )
        if (
            options.get(CONF_EXCLUDE_SINGLES, DEFAULT_EXCLUDE_SINGLES)
            and track_count is not None
            and track_count <= max_tracks
        ):
            return False
        # Keep to the chosen genres. An empty setting turns the rule off, and a
        # candidate with no genre data is kept, the same as an unknown format.
        chosen = options.get(CONF_ALLOWED_GENRES, DEFAULT_ALLOWED_GENRES)
        if isinstance(chosen, str):
            chosen = parse_csv(chosen)
        allowed = {str(value).strip().lower() for value in chosen if str(value).strip()}
        genres = [str(genre).lower() for genre in entry.get("genres") or []]
        if allowed and genres and not any(genre in allowed for genre in genres):
            return False
        year = entry.get("year")
        if year and int(year) > dt_util.utcnow().year + 2:
            return False
        return True

    def _compute(self) -> CompletionData:
        collection = self._collection or {}
        releases: list[dict[str, Any]] = collection.get("releases") or []
        wantlist: list[dict[str, Any]] = collection.get("wantlist") or []
        options = dict(self.entry.options)
        total = len(releases)

        min_owned = int(options.get(CONF_MIN_OWNED, DEFAULT_MIN_OWNED))
        top_n = int(options.get(CONF_TOP_N, DEFAULT_TOP_N))

        artist_counts: dict[int, dict[str, Any]] = {}
        decade_counter: Counter[int] = Counter()
        style_counter: Counter[str] = Counter()
        label_counter: Counter[str] = Counter()
        owned_by_artist: dict[int, tuple[set[str], set[str]]] = {}

        for release in releases:
            release_key = (
                f"m{release['master_id']}"
                if release.get("master_id")
                else f"r{release['id']}"
            )
            title_norm = normalise(release.get("title"))
            for artist_id, name in release.get("artists") or []:
                artist_id = int(artist_id)
                record = artist_counts.setdefault(
                    artist_id, {"name": name, "count": 0}
                )
                record["count"] += 1
                keys, titles = owned_by_artist.setdefault(artist_id, (set(), set()))
                keys.add(release_key)
                if title_norm:
                    titles.add(title_norm)
            for style in release.get("styles") or []:
                style_counter[str(style)] += 1
            for label in release.get("labels") or []:
                label_counter[str(label[1])] += 1
            year = release.get("year")
            if year:
                decade_counter[(int(year) // 10) * 10] += 1

        def decade_share(decade: int) -> float:
            return decade_counter.get(decade, 0) / total if total else 0.0

        candidates: dict[str, Recommendation] = {}
        seen_titles: set[tuple[str, str]] = set()
        chosen_genres = options.get(CONF_ALLOWED_GENRES, DEFAULT_ALLOWED_GENRES)
        if isinstance(chosen_genres, str):
            chosen_genres = parse_csv(chosen_genres)
        allowed_genres = {
            str(value).strip().lower()
            for value in chosen_genres
            if str(value).strip()
        }
        genreless = 0

        def add(recommendation: Recommendation, artist_name: str, title: str) -> bool:
            key = (normalise(artist_name), normalise(title))
            if key[1] and key in seen_titles:
                return False
            candidates[recommendation.uid] = recommendation
            if key[1]:
                seen_titles.add(key)
            return True

        # Wantlist entries are the strongest signal we have.
        for release in wantlist:
            uid = f"r{release['id']}"
            if uid in self._dismissed:
                continue
            artist_name = ", ".join(
                name for _artist_id, name in release.get("artists") or []
            ) or "Unknown artist"
            title = release.get("title") or "Unknown title"
            year = release.get("year")
            add(
                Recommendation(
                    uid=uid,
                    title=title,
                    artist=artist_name,
                    year=year,
                    label=(release.get("labels") or [["", ""]])[0][1],
                    format=format_label(", ".join(release.get("formats") or [])),
                    url=f"https://www.discogs.com/release/{release['id']}",
                    reason="Already on your Discogs wantlist.",
                    strategy="wantlist",
                    score=WANTLIST_SCORE,
                ),
                artist_name,
                title,
            )

        # Missing albums by artists already collected.
        for artist_id, record in artist_counts.items():
            owned_count = int(record["count"])
            if owned_count < min_owned:
                continue
            cached = self._artists.get(str(artist_id))
            if not cached:
                continue
            owned_keys, owned_titles = owned_by_artist.get(artist_id, (set(), set()))
            for entry in cached.get("releases") or []:
                uid = entry_uid(entry)
                if uid in candidates or uid in self._dismissed:
                    continue
                if uid in owned_keys:
                    continue
                title = entry.get("title") or ""
                if _matches_any(normalise(title), owned_titles):
                    continue
                if not self._passes_filters(entry, options):
                    continue
                if allowed_genres and not entry.get("genres"):
                    genreless += 1

                year = entry.get("year")
                score = 50 + min(owned_count, 12) * ARTIST_LOYALTY_BONUS
                if entry.get("type") == "master":
                    score += MASTER_BONUS
                entry_format = str(entry.get("format") or "")
                if "album" in entry_format.lower():
                    score += ALBUM_BONUS
                elif _SINGLE_RE.search(entry_format):
                    score -= SINGLE_PENALTY
                reason = (
                    f"You own {owned_count} releases by {record['name']}; "
                    "this one is missing."
                )
                if year:
                    decade = (int(year) // 10) * 10
                    if decade >= MIN_ERA and decade_share(decade) < ERA_GAP_SHARE:
                        score += ERA_GAP_BONUS
                        reason += (
                            f" Adds to a thin {decade}s shelf "
                            f"({decade_share(decade):.0%} of your collection)."
                        )
                else:
                    score -= UNKNOWN_YEAR_PENALTY

                entry_type = entry.get("type")
                url = (
                    f"https://www.discogs.com/master/{entry['id']}"
                    if entry_type == "master"
                    else f"https://www.discogs.com/release/{entry['id']}"
                )
                add(
                    Recommendation(
                        uid=uid,
                        title=title,
                        artist=record["name"],
                        year=year,
                        label=entry.get("label") or "",
                        format=format_label(entry.get("format")),
                        url=url,
                        reason=reason,
                        strategy="artist_gap",
                        score=score,
                    ),
                    record["name"],
                    title,
                )

        ranked = sorted(
            candidates.values(),
            key=lambda item: (-item.score, item.year or 9999, item.title.lower()),
        )
        # Spread the list across artists instead of letting one heavily
        # collected artist fill every slot. Wantlist items are never capped.
        ordered: list[Recommendation] = []
        per_artist: Counter[str] = Counter()
        limit = max(top_n, 1)
        for item in ranked:
            if item.strategy != "wantlist":
                key = normalise(item.artist)
                if per_artist[key] >= MAX_PER_ARTIST:
                    continue
                per_artist[key] += 1
            ordered.append(item)
            if len(ordered) >= limit:
                break

        if genreless and not self._genreless_warned:
            self._genreless_warned = True
            _LOGGER.warning(
                "%s candidate releases have no genre data, so the chosen genres "
                "cannot be checked for them; their discography needs refreshing",
                genreless,
            )

        targets = self._target_artists()
        tracked = sum(1 for artist_id, _n, _c in targets if str(artist_id) in self._artists)

        return CompletionData(
            recommendations=ordered,
            collection_size=total,
            wantlist_size=len(wantlist),
            artists_tracked=tracked,
            artists_pending=max(len(targets) - tracked, 0),
            decade_distribution={
                f"{decade}s": count
                for decade, count in sorted(decade_counter.items())
            },
            style_distribution=dict(style_counter.most_common(12)),
            last_collection_sync=collection.get("fetched_at"),
        )

    # ----------------------------------------------------------------- context

    def build_context(self, limit: int = 15) -> str:
        """Build a compact factual brief for an AI task."""
        data = self.data
        if data is None:
            return "No collection data has been analysed yet."
        lines = [f"The collector has {data.collection_size} releases on Discogs."]
        if data.decade_distribution:
            thin = sorted(data.decade_distribution.items(), key=lambda kv: kv[1])[:3]
            lines.append(
                "Thinnest decades: " + ", ".join(f"{k} ({v})" for k, v in thin)
            )
        if data.style_distribution:
            lines.append(
                "Most collected styles: "
                + ", ".join(
                    f"{name} ({count})"
                    for name, count in list(data.style_distribution.items())[:8]
                )
            )
        lines.append(
            "Real candidate releases taken from Discogs. Do not invent others:"
        )
        for item in data.recommendations[:limit]:
            lines.append(
                f"- {item.artist} - {item.title} "
                f"({item.year or 'year unknown'}) [{item.strategy}: {item.reason}]"
            )
        return "\n".join(lines)
