# Reviving Standoff to the game standard
<!-- index | refs: #8, PR #5, PR #16, PR #18 | area: Docs, tooling -->

**Date:** 2026-12-11 · **Area:** Docs, tooling · **Issues:** [#8](https://github.com/vectorviolet/standoff/issues/8) · **PRs:** [#5](https://github.com/vectorviolet/standoff/pull/5), [#16](https://github.com/vectorviolet/standoff/pull/16), [#18](https://github.com/vectorviolet/standoff/pull/18)

## Context

Standoff was frozen on an old pygamine (v0.24.0) with a "feature-frozen" banner in its README. The
owner revived it to the standard every active VectorViolet game meets (pygamine's
`docs/STANDARDS.md`), in three steps.

## What was done

- **PR #5: pygamine 2.0.0.** The engine submodule moved from v0.24.0 to v2.0.0 (renamed
  `PanelLoader`, `window_mode`, `set_windowed()` and `set_fullscreen()`).
- **PR #16: tooling and CI.** ruff, mypy and codespell are configured and enforced, CI has the same
  jobs as the other games (lint, spelling, typecheck, engine and app tests with the coverage badge,
  smoke test), and the code was brought in line (return annotations, Optional types fixed at the
  source, American English).
- **PR #18: docs, licenses and credits.** A README with a badge row and no frozen banner,
  `CONTRIBUTING.md`, `SECURITY.md`, a short `CLAUDE.md`, `docs/ARCHITECTURE.md`, this devlog and the
  decision records with generated index tables, and an in-game CREDITS page. The open items of the
  old `docs/BUGS.md` and `docs/TODO.md` went to GitHub issues and the files were deleted.

## The CREDITS page

The main menu had a CREDITS button that was shown disabled. The owner approved this spec (issue #8):

- The button is enabled and opens a `credits` panel that scrolls like Highrise's (pygamine's
  `scrolling_panel`, restarted each time the page opens).
- The page lists the code and the pygamine engine, then every asset pack from `assets/SOURCES.yaml`
  with its author and license, then the thanks to KidsCanCode.
- A red GO BACK button returns to the main menu. It is the menus' default `pill` button, like every
  other BACK, with the label GO BACK.
- `tests/test_credits_page.py` fails if a pack in `SOURCES.yaml` is missing from the page.

The look follows the existing menus: the gray box, the default pygame font, white text, headings
only bigger than entries. Highrise's gray headings and black entries are for its light panels and were
not copied.

## Result

![The CREDITS page, mid-scroll](img/8-credits.png)

## Open

The README still shows the original three screenshots and no preview GIF; new 1920x1080 media
needs a play-test session.
