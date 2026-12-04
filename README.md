# Discogs Completion

A Home Assistant integration that reads your Discogs collection and suggests
releases you are missing.

It is deterministic: the candidate list comes from the Discogs API, never from
a language model. An optional AI task entity can narrate that list, but it
cannot invent entries.

## What it does

- Reads your full Discogs collection and wantlist.
- Works out which artists you collect most heavily.
- Fetches each artist's master releases and compares them against what you own.
- Ranks the gaps by how much of that artist you already own, whether it is a
  full album, and whether it fills a thin decade in your collection.
- Surfaces the result as a sensor, a to-do list, and an optional AI task.

Releases you own are matched by master ID, with a tolerant title fallback so
editions such as `Shamal (Deluxe Edition)` are not reported as missing when you
own `Shamal`.

## Requirements

- Home Assistant 2026.11 or newer.
- A Discogs account.
- A Discogs personal access token.

## Getting a Discogs token

1. Sign in at [discogs.com](https://www.discogs.com).
2. Go to **Settings → Developers**.
3. Click **Generate new token**.
4. Copy the token. It is shown only once.

The token is stored in the Home Assistant config entry. It is never written to
your YAML configuration.

## Installation

### Marketplace (custom repository)

The Marketplace is built into Home Assistant 2026.11 and newer. It replaces
HACS.

1. Go to **Settings → Marketplace**.
2. Select **Add from link** in the upper-right corner.
3. Enter `https://github.com/Thrasher2020/home-assistant-discogs-completion`
   and select **Add**.
4. Open the repository and select **Install**.

Adding a custom repository needs the Marketplace to be connected to GitHub. If
you have not connected it yet, the Marketplace asks you to at that point and
uses GitHub's device sign-in — you approve it on GitHub, and no password is
entered in Home Assistant.

Once installed, the integration's setup page normally opens straight away. If it
does not, restart Home Assistant and add it under **Settings → Devices &
Services**. Updates appear under **Settings → Updates** and need a restart.

### Manual

Copy `custom_components/discogs_completion/` into your Home Assistant
`config/custom_components/` directory and restart Home Assistant.

## Setup

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **Discogs Completion**.
3. Enter your Discogs username and personal access token.

The token is validated against the Discogs API before the entry is created.

The first crawl runs shortly after Home Assistant has finished starting, so a
slow Discogs response can never delay boot. It fetches your collection and then
the discographies of your 30 most-collected artists, which typically takes about
a minute. After that it settles into the normal cadence.

## Entities

| Entity | Description |
| --- | --- |
| `sensor.discogs_<user>_recommendations` | Number of suggestions. The full ranked list, your decade and style profile, and crawl progress are in the attributes. |
| `todo.discogs_<user>_to_buy` | The same suggestions as a to-do list. |
| `button.discogs_<user>_refresh_now` | Run another crawl cycle immediately. |
| `button.discogs_<user>_reset_dismissals` | Bring back every suggestion you have dismissed. |
| `ai_task.discogs_<user>_collection_recommendations` | Optional. Answers questions about what to add, using the real candidate list. |

Entity IDs include the area name when Home Assistant assigns one, so the exact
IDs may differ.

### The buttons

**Refresh now** starts a crawl cycle immediately instead of waiting for the next
scheduled run. A cycle refetches the collection if its cache has expired, then
fetches the discographies that are stale, up to *Artists per cycle*. Pressing it
repeatedly will not speed things up beyond the normal rate limit; Home Assistant
also debounces repeated refreshes within a few seconds.

**Reset dismissals** clears the list of releases you have dismissed. Completing
or deleting an item in the to-do list dismisses that release permanently, so it
never appears again. This button is the undo for that.

## Options

Configure via **Settings → Devices & Services → Discogs Completion → Configure**.

| Option | Default | Description |
| --- | --- | --- |
| Scan interval | 10 minutes | How often a crawl cycle runs. Minimum 5 minutes. |
| Collection cache | 6 hours | How long the collection snapshot is reused before refetching. |
| Artist cache | 168 hours | How long an artist's discography is reused. |
| Minimum owned | 2 | Only suggest artists you own at least this many releases by. |
| Maximum artists | 75 | How many artists are considered, most-collected first. |
| Artists per cycle | 8 | Discographies fetched per cycle once the cache is warm. |
| Vinyl only | on | Ignore releases that are known not to be on vinyl. |
| Exclude formats | Live, Compilation, Unofficial | Formats never suggested. Also matched against titles, because masters carry no format. |
| Exclude singles by track count | on | Drop releases at or below the track cutoff. Independent of *Exclude formats*, because Discogs files most 12" singles as plain vinyl. |
| Maximum tracks for a single | 3 | Cutoff for the rule above. Three keeps four-track EPs. |
| Genres to allow | Rock | Multi-select of Discogs genres. Leave everything unticked to allow every genre. |
| Suggestions to show | 20 | Length of the ranked list. |
| AI task entity | none | Optional backing `ai_task` entity for the AI entity. |

## How it works

1. The collection is fetched once and cached.
2. Each cycle fetches a few artist discographies from the Discogs search API
   (`type=master`), which is the only endpoint that reports a master's format.
3. Each master is compared against your owned masters by ID, then by title.
4. Candidates are filtered, scored, and capped at three per artist so one
   heavily collected artist cannot fill the whole list.
5. Wantlist items always rank first.

Requests are spaced to stay under the Discogs limit of 60 authenticated requests
per minute. Everything is cached in Home Assistant's own storage through the
supported `Store` helper.

## The AI task (optional)

`ai_task.discogs_<user>_collection_recommendations` answers questions such as
"what should I add next?" using the current candidate list as its only source of
fact. If no backing AI task is configured it returns a plain summary of the list
instead.

This entity is not required and is not used during polling. It returns plain
text, so it is not suitable as Home Assistant's preferred *Suggest* task, which
expects structured data.

## Limitations

- Suggestions are master releases, not specific pressings. It will not tell you
  which vinyl edition to buy.
- Singles are hidden by track count, not format name, because Discogs files most
  12" singles as plain vinyl. *Exclude singles by track count* turns the rule
  off, and *Maximum tracks for a single* sets the cutoff (three by default,
  which keeps four-track EPs). Releases of five or more tracks are always kept.
- Demos and other non-album masters can appear.
- Only the first two pages of search results per artist are read, so extremely
  prolific artists are truncated at 200 masters.
- Read-only. It does not add anything to your Discogs wantlist.

## Licence

MIT. See [LICENSE](LICENSE).
