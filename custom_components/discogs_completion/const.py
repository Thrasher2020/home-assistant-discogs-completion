"""Constants for the Discogs Completion integration."""

from __future__ import annotations

DOMAIN = "discogs_completion"
NAME = "Discogs Completion"
VERSION = "0.1.23"

API_BASE = "https://api.discogs.com"
USER_AGENT = (
    f"DiscogsCompletion/{VERSION} "
    "(+https://github.com/Thrasher2020/home-assistant-discogs-completion)"
)

COLLECTION_PER_PAGE = 100
MAX_COLLECTION_PAGES = 60

# Discogs allows 60 authenticated requests per minute. The token is often shared
# with other Discogs integrations, so stay well below it and leave headroom.
REQUEST_SPACING_SECONDS = 1.5
HTTP_TIMEOUT_SECONDS = 30

CONF_USERNAME = "username"
CONF_TOKEN = "token"

CONF_SCAN_INTERVAL_MINUTES = "scan_interval_minutes"
CONF_COLLECTION_TTL_HOURS = "collection_ttl_hours"
CONF_ARTIST_TTL_HOURS = "artist_ttl_hours"
CONF_MIN_OWNED = "min_owned"
CONF_MAX_ARTISTS = "max_artists"
CONF_ARTISTS_PER_CYCLE = "artists_per_cycle"
CONF_VINYL_ONLY = "vinyl_only"
CONF_EXCLUDE_FORMATS = "exclude_formats"
CONF_EXCLUDE_SINGLES = "exclude_singles"
CONF_ALLOWED_GENRES = "allowed_genres"
CONF_TOP_N = "top_n"
CONF_AI_TASK_ENTITY = "ai_task_entity"

DEFAULT_SCAN_INTERVAL_MINUTES = 10
DEFAULT_COLLECTION_TTL_HOURS = 6
DEFAULT_ARTIST_TTL_HOURS = 168
DEFAULT_MIN_OWNED = 2
DEFAULT_MAX_ARTISTS = 75
DEFAULT_ARTISTS_PER_CYCLE = 8
DEFAULT_VINYL_ONLY = True
DEFAULT_EXCLUDE_FORMATS = "Live, Compilation, Unofficial"
# Singles are detected by track count, separately from the format list, because
# Discogs files most 12" singles as plain "Vinyl" with no "Single" in the format.
DEFAULT_EXCLUDE_SINGLES = True

# Top-level Discogs genres. Each spelling was checked against the Discogs
# search API, so the filter's exact match is reliable. Metal and punk are filed
# under Rock on Discogs.
DISCOGS_GENRES = (
    "Rock",
    "Electronic",
    "Pop",
    "Hip Hop",
    "Jazz",
    "Classical",
    "Funk / Soul",
    "Reggae",
    "Latin",
    "Folk, World, & Country",
    "Brass & Military",
    "Stage & Screen",
    "Non-Music",
    "Children's",
)
DEFAULT_ALLOWED_GENRES = ["Rock"]
DEFAULT_TOP_N = 20

# The very first crawl after setup uses a larger budget so a new install shows
# useful results instead of waiting hours for the normal cadence to catch up.
# Each artist now costs several requests, so this stays small enough to finish
# inside one cycle without tripping the rate limit.
FIRST_RUN_ARTIST_BUDGET = 12

# Stop a cycle after this many artists fail in a row. A permanent failure (for
# example a deleted artist) would otherwise burn the whole budget every cycle.
ARTIST_FAILURE_LIMIT = 5

# Discography pages fetched per artist. One page is 100 entries; prolific
# artists run to several pages, and their albums are spread across them.
ARTIST_MAX_PAGES = 2

# A decade holding less than this share of the collection counts as a gap.
ERA_GAP_SHARE = 0.08
MIN_ERA = 1950
ERA_GAP_BONUS = 6
WANTLIST_SCORE = 100
ARTIST_LOYALTY_BONUS = 3
MASTER_BONUS = 2
UNKNOWN_YEAR_PENALTY = 5

# Prefer full albums over singles and EPs when ranking candidates.
ALBUM_BONUS = 5
SINGLE_PENALTY = 8

# A master whose main release has this many tracks or fewer is treated as a
# single when "Single" is excluded. Full EPs run longer, so they are kept.
SINGLE_MAX_TRACKS = 4
# Track counts looked up per cycle. Each one costs two API requests, well under
# the Discogs limit of 60 requests a minute at the default interval.
# One request per master now that the master endpoint supplies the tracklist,
# so this can cover the visible list quickly without extra load.
TRACK_LOOKUPS_PER_CYCLE = 40
# A master whose lookup returned nothing is tried again after this long, rather
# than being skipped for good.
TRACK_LOOKUP_RETRY_HOURS = 24

# Without this, one heavily collected artist fills the whole list, because
# every one of their releases scores the same artist-loyalty bonus.
MAX_PER_ARTIST = 3

STORAGE_VERSION = 2
SAVE_DELAY_SECONDS = 30

# Marks artist cache entries produced by the master-search crawler. Entries
# written by an older source are dropped on load so they are fetched again.
CACHE_SOURCE = "search-masters-v2"
# Shape version written on each cached artist discography. Entries cached
# before genres were recorded predate it; the loader also checks for genre data
# directly, so old entries are refetched rather than kept forever.
CACHE_ENTRY_VERSION = 2
