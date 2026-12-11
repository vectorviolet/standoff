# 0001. The CREDITS page's entries are written in panels.yaml
<!-- index | refs: #8, PR #18 -->

- **Status:** Accepted (owner approved the page's spec on 2026-12-11)
- **Date:** 2026-12-11
- **Issues / PRs:** [#8](https://github.com/vectorviolet/standoff/issues/8), [PR #18](https://github.com/vectorviolet/standoff/pull/18)

## Context

The in-game CREDITS page lists the code, the pygamine engine, every asset pack in
`assets/SOURCES.yaml` with its author and license, and the thanks to KidsCanCode. Standoff builds
every menu page from `config/panels.yaml`, and pygamine's `scrolling_panel` scrolls objects that are
named in that file.

## Decision

The page's text objects are written in `config/panels.yaml`, like Highrise's, and
`tests/test_credits_page.py` fails when a pack in `SOURCES.yaml` has no matching entry
("Author: Pack (LICENSE)"). The page stays a plain YAML panel, and the lines read as the owner
approved them.

## Consequences

Adding an asset pack means adding one line to the page too; the test names the missing pack.
The test knows how each license is written on the page (`CC0-1.0` as "CC0"), so a pack with another
license needs its label added there.

## Alternatives considered

- Build the page's objects in code from `SOURCES.yaml` when the lobby loads. It can never go
  stale, but the scroll layout (positions, spacing) would be computed in code instead of authored,
  against the rule that menu layout lives in YAML.
