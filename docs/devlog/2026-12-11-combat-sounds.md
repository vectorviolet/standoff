# Shoot, hurt and death sounds
<!-- index | refs: #14, PR #32 | area: Audio -->

**Date:** 2026-12-11 · **Area:** Audio · **Issue:** [#14](https://github.com/vectorviolet/standoff/issues/14) · **PR:** [#32](https://github.com/vectorviolet/standoff/pull/32)

## Context

Combat was silent. The issue asks for a shot, player hurt, player death, mob hurt and mob death
sound, played through pygamine's SFX pool (so the SFX volume slider covers them), quieter with
distance for other players and mobs, CC0 only. The owner picks the sounds from candidates. No
screenshots: the change is audio.

## Options

Candidates per sound, all unmodified Kenney files (Sci-Fi Sounds, Impact Sounds; CC0). The wired
choice is first and marked. The candidates stay in the asset library
(`kenney/sci-fi-sounds/extracted/Audio/` and `kenney/impact-sounds/extracted/Audio/`), not in the repo.

| Sound | Candidates |
|---|---|
| shoot | `laserRetro_000` (wired), `laserSmall_000`, `laserLarge_000` |
| player hurt | `impactPunch_medium_000` (wired), `impactSoft_heavy_000`, `impactGeneric_light_000` |
| player death | `explosionCrunch_000` (wired), `lowFrequency_explosion_000`, `impactBell_heavy_000` |
| mob hurt | `impactSoft_medium_000` (wired), `slime_000`, `impactWood_light_000` |
| mob death | `impactSoft_heavy_001` (wired), `impactPunch_heavy_000`, `slime_001` |

## Decision

- Design: a sound plays where the event happens, and its volume falls off linearly with the distance
  from the local player: full up to 150 px, silent from 1000 px (about one screen), both in
  `config/sfx.yaml`. The local player's own sounds are at distance 0. Chosen by Claude as the
  simple falloff the issue asked for.
- Hooks: `Player.shoot` (every shot, local and remote), `Entity.set_hp` (HP dropped: hurt, or death
  on the killing blow), and the network layer for kills the server decides (`KILL_MOB`) and for a
  remote player going down (`UPDATE_PLAYER` alive flag), so no event plays twice.
- The first choice of each sound was picked by Claude by name and length, without listening. The
  owner picks the final ones; until then the first candidates are wired.

## Rejected alternatives

- Stereo panning by direction: the issue asked for distance only.
- Playing the sound on every `UPDATE_MOBS`: it would repeat; only a drop in HP counts.

## Result

- Every event above plays its sound key; out of range or busy-pool sounds are dropped; a missing
  file is logged once and skipped.
- Online, mob hurt sounds play when the server's HP update shows a drop, so two hits between two
  updates make one sound.

Merged in PR #32.

## Revisit if

- The owner picks other candidates (copy the file from the asset library over `assets/sounds/<sound>.ogg`, update
  `assets/SOURCES.yaml`).
- The falloff feels too wide or too narrow in a real match.
