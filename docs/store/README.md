# Store page (itch.io)

The itch.io page at <https://umutcanekinci.itch.io/standoff> is edited by hand on itch.io, which has
no API for editing a game page. What goes into it lives in data, not prose:

- [`store.yaml`](store.yaml): the one source for every edit-page field (tagline, kind, platforms,
  genre, tags, uploads, AI disclosure, install text, media files, theme, the description's text).
- [`CHECKLIST.md`](CHECKLIST.md) and [`description.html`](description.html): generated from it. The
  checklist says field by field what to set on the edit page; the description is pasted in HTML mode.
  Don't edit them by hand.
- `cover_itchio.png` (630x500) is the cover (the README header too); `cover.png` is its full-size source. Both were generated with Google Gemini (credited in CREDITS.md).
- The description embeds `docs/preview.gif` from the `main` branch on GitHub (it shows once the GIF is merged).
  The pictures come from `scripts/capture_readme.py`, see [CONTRIBUTING.md](../../CONTRIBUTING.md#readme-media).

## Changing the page

1. Edit `store.yaml` (the facts) and run `uv run python scripts/gen_store.py gen`. The tool
   (pygamine's `pygamine.devtools.store`, its ADR 0009) also checks the YAML against the repo: the
   version in `pyproject.toml` (and the latest git tag), the butler channels and platforms of
   `release.yml`, the tag count, and that every listed file exists. `check` fails when the committed
   outputs are stale; `tests/test_store.py` runs it in CI.
2. Paste `description.html` into the description field and set the fields `CHECKLIST.md` lists.
3. A weekly workflow (`.github/workflows/store-drift.yml`, also runnable by hand) fetches the public
   page, compares it with the YAML and keeps one issue open, titled "itch.io page differs from
   docs/store", while they differ. Run it locally with `uv run python scripts/gen_store.py drift`.
   `tests/fixtures/itch_standoff.html` is a saved copy of the live page for the drift tests (it checks
   the tool's parser, not that the page is current).

## Known gaps

- **Android:** the page lists Android and the APK (`standoff-android-debug.apk`, `android` channel,
  pushed by `android.yml`). The store tool only reads `release.yml`'s channels, so store.yaml can't
  list them yet (pygamine#124). `scripts/gen_store.py drift` treats Android as an expected platform;
  remove `EXTRA_PLATFORMS` there when pygamine supports it. Tick Android and set the APK's platform by hand.
- **Icon, banner, social preview:** not made yet (Standoff #33), so their `media` entries are null and
  CHECKLIST.md shows them as `None`.
- **AI disclosure statement:** the live page has none yet. The tool refuses to read a page without
  one, so `scripts/gen_store.py drift` reads the page without it and reports the missing statement as
  a difference. After pasting the statement, remove `parse_page_without_ai_statement` there, refresh
  the saved page and set `fixture` in `tests/test_store_drift.py`.

## Why these values

The values come from the old paste-ready kit (`docs/itch-page.md`, replaced by this folder) and the README.

- **Tagline:** it does not repeat the title.
- **Genre:** Shooter and Action. **Tags:** at most 10, not repeating the genre or the platforms.
- **Pricing:** $0 or donate, suggested $2.00, like every VectorViolet game.
- **Theme colors:** a dark slate that matches the cover's mood; the owner can change them in the theme editor.
