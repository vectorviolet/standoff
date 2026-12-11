# art/

Source art that is not loaded by the game and not shipped (the PyInstaller spec and the web build
only copy `assets/` and `config/`).

| Folder | What it is |
|---|---|
| `sfx-candidates/<sound>/` | Candidate sound effects for each combat sound (`shoot`, `player_hurt`, `player_death`, `mob_hurt`, `mob_death`), for the owner to listen to and pick from (issue #14). Unmodified files from Kenney's Sci-Fi Sounds and Impact Sounds (CC0, license texts in `licenses/assets/`). The file in `assets/sounds/<sound>.ogg` is the one wired in; delete this folder once the owner has picked, and copy the pick over `assets/sounds/<sound>.ogg` (and update its `original:` in `assets/SOURCES.yaml`). |

`sfx-candidates` holds third-party files only for the length of the pick. They stay out of the
shipped game, and pygamine's art rules keep third-party files out of `art/` otherwise.
