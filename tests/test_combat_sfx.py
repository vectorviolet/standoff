"""CombatSfx (app/combat_sfx.py): distance falloff from config/sfx.yaml, the
SFX pool and volume, and a missing sound file never crashing the game."""

from pathlib import Path
from types import SimpleNamespace

import pygame
import pytest

from app.combat_sfx import CombatSfx, Falloff
from pygamine import GameAudio

FALLOFF = Falloff(full_distance=100, silent_distance=500)


class FakeChannel:
    def __init__(self):
        self.volume = None

    def set_volume(self, volume):
        self.volume = volume


def fake_assets():
    return SimpleNamespace(sound_path=lambda key: Path(f"{key}.ogg"))


@pytest.fixture
def pool(monkeypatch):
    """Replaces the SFX pool: records the played paths, hands out a fake channel."""
    played = []
    channel = FakeChannel()

    def play_sfx(path):
        played.append(path)
        return channel

    monkeypatch.setattr(GameAudio, "play_sfx", play_sfx)
    monkeypatch.setattr(GameAudio, "effective_sfx_volume", lambda: 0.5)
    return played, channel


def test_the_shipped_falloff_is_about_one_screen():
    falloff = Falloff.load()

    assert 0 < falloff.full_distance < falloff.silent_distance
    assert falloff.silent_distance <= 1920


def test_gain_is_full_near_linear_between_and_silent_beyond():
    assert FALLOFF.gain(0) == 1.0
    assert FALLOFF.gain(100) == 1.0
    assert FALLOFF.gain(300) == pytest.approx(0.5)
    assert FALLOFF.gain(500) == 0.0
    assert FALLOFF.gain(9000) == 0.0


def test_falloff_rejects_bad_numbers():
    with pytest.raises(ValueError, match="full_distance < silent_distance"):
        Falloff(full_distance=500, silent_distance=100)


def test_a_near_sound_plays_at_the_sfx_volume(pool):
    played, channel = pool

    CombatSfx(fake_assets(), FALLOFF).play("shoot", 10)

    assert played == [Path("shoot.ogg")]
    assert channel.volume == 0.5


def test_a_far_sound_is_quieter(pool):
    played, channel = pool

    CombatSfx(fake_assets(), FALLOFF).play("mob_hurt", 300)

    assert played == [Path("mob_hurt.ogg")]
    assert channel.volume == pytest.approx(0.25)


def test_a_sound_beyond_range_is_not_played(pool):
    played, _ = pool

    CombatSfx(fake_assets(), FALLOFF).play("mob_hurt", 500)

    assert played == []


def test_a_dropped_sound_when_the_pool_is_busy_is_fine(monkeypatch):
    monkeypatch.setattr(GameAudio, "play_sfx", lambda path: None)

    CombatSfx(fake_assets(), FALLOFF).play("shoot")  # must not raise


def test_a_missing_sound_file_is_logged_once_and_never_crashes(monkeypatch):
    calls = []

    def play_sfx(path):
        calls.append(path)
        raise FileNotFoundError(path)

    monkeypatch.setattr(GameAudio, "play_sfx", play_sfx)
    log = []
    sfx = CombatSfx(fake_assets(), FALLOFF, log.append)

    sfx.play("shoot")
    sfx.play("shoot")
    sfx.play("mob_hurt")

    assert len(log) == 2 and "shoot" in log[0] and "mob_hurt" in log[1]
    assert len(calls) == 2  # "shoot" is not retried


def test_an_undecodable_sound_file_is_skipped_too(monkeypatch):
    def play_sfx(path):
        raise pygame.error("bad file")

    monkeypatch.setattr(GameAudio, "play_sfx", play_sfx)

    CombatSfx(fake_assets(), FALLOFF).play("shoot")  # must not raise


def test_every_combat_sound_key_resolves_to_a_shipped_file(assets):
    for key in ("shoot", "player_hurt", "player_death", "mob_hurt", "mob_death"):
        assert Path(assets.sound_path(key)).is_file(), key
