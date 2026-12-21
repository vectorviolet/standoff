"""Waves, coins and the shop (#47): the wave rules and clock, the economy, a room's
purchases, the server's messages for them, and the offline match's view of them."""

import json
import threading
from types import SimpleNamespace

import pygame
import pytest

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay import economy
from gameplay.economy import Economy, bullet_damage, item_price
from gameplay.waves import (
    WaveClock,
    wave_size,
    zombie_hp,
    zombie_speed_scale,
)
from net.commands import Command
from net.player_info import MobInfo, PlayerInfo
from net.room import Room
from util.constants import (
    BULLET_DAMAGE,
    COINS_PER_KILL,
    CORE_MAX_HP,
    DEFAULT_MAP,
    MOB_MAX_HP,
    PLAYER_MAX_HP,
    SHOOT_RATE,
    SHOP_BASE_PRICE,
    SHOP_DAMAGE_STEP,
    SHOP_FIRE_RATE_STEP,
    SHOP_ITEMS,
    SHOP_MAX_HP_STEP,
    SHOP_REPAIR_HP,
    WAVE_BASE_ZOMBIES,
    WAVE_BREAK_MS,
    WAVE_MIN_SPAWN_GAP_MS,
    WAVE_SPAWN_SPAN_MS,
    WAVE_SPEED_CAP,
    Mode,
)
from test_game_server import _connect, make_server
from test_outpost import OUTPOST

# ── the rules ────────────────────────────────────────────────────────────────


def test_wave_n_sends_four_plus_three_n_zombies_per_player():
    assert wave_size(1, 1) == 7
    assert wave_size(2, 1) == 10
    assert wave_size(10, 1) == 34
    assert wave_size(1, 3) == 21
    assert wave_size(5, 4) == 4 * (WAVE_BASE_ZOMBIES + 3 * 5)


def test_zombies_get_eight_percent_more_hp_and_three_percent_more_speed_per_wave():
    assert zombie_hp(1) == MOB_MAX_HP and zombie_speed_scale(1) == 1.0
    assert zombie_hp(2) == 108
    assert zombie_hp(11) == 180
    assert zombie_speed_scale(2) == pytest.approx(1.03)
    assert zombie_speed_scale(11) == pytest.approx(1.30)


def test_the_speed_bonus_stops_at_fifty_percent():
    assert zombie_speed_scale(18) == pytest.approx(1 + WAVE_SPEED_CAP)
    assert zombie_speed_scale(19) == pytest.approx(1.5)
    assert zombie_speed_scale(500) == pytest.approx(1.5)
    assert zombie_hp(500) > zombie_hp(499)  # the HP keeps growing


@pytest.mark.parametrize(
    ("item", "base"),
    [("repair", 40), ("damage", 50), ("fire_rate", 50), ("max_hp", 40)],
)
def test_each_item_starts_at_its_price_and_gets_dearer_with_every_purchase(item, base):
    assert SHOP_BASE_PRICE[item] == base
    prices = [item_price(item, n) for n in range(4)]
    assert prices[0] == base
    assert prices == sorted(set(prices))  # strictly rising


def test_what_the_purchases_do_to_a_player():
    none = economy.NO_PURCHASES
    assert bullet_damage(none, "pistol", "robot") == BULLET_DAMAGE
    assert economy.max_hp(none, "man_blue") == PLAYER_MAX_HP
    two_damage = (0, 2, 0, 0, 0, 0, 0)
    assert bullet_damage(two_damage, "pistol", "robot") == round(
        BULLET_DAMAGE * (1 + 2 * SHOP_DAMAGE_STEP)
    )
    assert economy.fire_rate_scale((0, 0, 3, 0, 0, 0, 0)) == pytest.approx(
        1 + 3 * SHOP_FIRE_RATE_STEP
    )
    assert (
        economy.max_hp((0, 0, 0, 2, 0, 0, 0), "man_blue")
        == PLAYER_MAX_HP + 2 * SHOP_MAX_HP_STEP
    )


# ── the wave clock ───────────────────────────────────────────────────────────


class Sink:
    """What spawns the zombies: counts them, and can refuse."""

    def __init__(self, ok=True):
        self.ok = ok
        self.waves: list[int] = []
        self.kinds: list[str] = []

    def __call__(self, wave, kind):
        if self.ok:
            self.waves.append(wave)
            self.kinds.append(kind)
        return self.ok


def run(clock, ms, sink, players=1, alive=0, step=50):
    """Advance `ms` in steps; `alive` zombies are alive the whole time."""
    for _ in range(round(ms / step)):
        clock.update(step, players, alive, sink)


def test_the_first_update_starts_wave_one_with_a_zombie_at_once():
    clock, sink = WaveClock(), Sink()
    assert clock.wave == 0

    clock.update(16, 1, 0, sink)

    assert clock.wave == 1 and sink.waves == [1] and not clock.in_break


def test_a_wave_is_spread_over_its_span_not_sent_all_at_once():
    clock, sink = WaveClock(), Sink()
    clock.update(16, 1, 0, sink)
    assert len(sink.waves) == 1  # one at the start, six to come
    run(clock, WAVE_SPAWN_SPAN_MS / 2, sink, alive=1)

    halfway = len(sink.waves)
    assert 2 < halfway < wave_size(1, 1)  # neither all at once nor none

    run(clock, WAVE_SPAWN_SPAN_MS, sink, alive=1)
    assert len(sink.waves) == wave_size(1, 1)  # exactly the wave, no more
    assert clock.to_spawn == 0


def test_a_big_wave_never_comes_closer_than_the_minimum_gap():
    clock, sink = WaveClock(), Sink()
    clock.update(0, 100, 0, sink)  # a hundred players: 700 zombies in wave 1
    assert WAVE_SPAWN_SPAN_MS / 700 < WAVE_MIN_SPAWN_GAP_MS

    clock.update(WAVE_MIN_SPAWN_GAP_MS, 100, 1, sink)

    assert len(sink.waves) == 2  # the first at once, one more a gap later


def test_the_wave_size_counts_the_players_in_the_room():
    clock, sink = WaveClock(), Sink()
    clock.update(16, 3, 0, sink)

    assert clock.to_spawn + len(sink.waves) == wave_size(1, 3)


def test_the_wave_ends_when_its_last_zombie_dies_and_a_break_starts():
    clock, sink = WaveClock(), Sink()
    clock.update(16, 1, 0, sink)
    run(clock, WAVE_SPAWN_SPAN_MS + 1000, sink, alive=1)
    assert clock.to_spawn == 0 and not clock.in_break  # the last one is still alive

    clock.update(50, 1, 0, sink)  # now it is dead

    assert clock.in_break and clock.wave == 1
    assert clock.break_left_ms == WAVE_BREAK_MS


def test_the_wave_does_not_end_on_the_tick_that_sends_its_last_zombie():
    clock, sink = WaveClock(), Sink()
    clock.update(16, 1, 0, sink)
    run(clock, WAVE_SPAWN_SPAN_MS, sink, alive=1)
    clock.queue = ["normal"]
    clock._spawn_timer_ms = clock._spawn_gap_ms  # it comes in this tick

    clock.update(50, 1, 0, sink)  # `0 alive` was counted before that zombie came

    assert clock.to_spawn == 0 and not clock.in_break
    clock.update(50, 1, 1, sink)
    assert not clock.in_break  # and it is alive now
    clock.update(50, 1, 0, sink)
    assert clock.in_break


def test_no_zombies_come_in_the_break_and_the_next_wave_follows_it():
    clock, sink = WaveClock(), Sink()
    clock.wave, clock.break_left_ms = 1, WAVE_BREAK_MS

    run(clock, WAVE_BREAK_MS - 100, sink)
    assert clock.in_break and sink.waves == []

    run(clock, 200, sink)

    assert clock.wave == 2 and not clock.in_break
    assert clock.to_spawn + len(sink.waves) == wave_size(2, 1)
    assert sink.waves == [2]  # the first zombie of wave 2 came in


def test_the_break_ends_at_once_when_every_living_player_is_ready():
    clock, sink = WaveClock(), Sink()
    clock.wave, clock.break_left_ms = 1, WAVE_BREAK_MS

    assert clock.set_ready(1, True)
    clock.update(16, 2, 0, sink, living=[1, 2])
    assert clock.in_break and clock.ready_count([1, 2]) == 1  # one of two: it goes on

    assert clock.set_ready(2, True)
    clock.update(16, 2, 0, sink, living=[1, 2])

    assert clock.wave == 2 and not clock.in_break
    assert clock.ready == set()  # the next break starts with nobody ready


def test_a_player_can_take_the_ready_back_and_a_dead_one_does_not_block():
    clock, sink = WaveClock(), Sink()
    clock.wave, clock.break_left_ms = 1, WAVE_BREAK_MS
    clock.set_ready(1, True)
    clock.set_ready(1, False)
    clock.set_ready(2, True)

    clock.update(16, 2, 0, sink, living=[1, 2])
    assert clock.in_break  # player 1 is not ready

    clock.update(16, 1, 0, sink, living=[2])  # player 1 died or left
    assert clock.wave == 2


def test_a_ready_that_left_does_not_count_and_nobody_living_never_skips():
    clock, sink = WaveClock(), Sink()
    clock.wave, clock.break_left_ms = 1, WAVE_BREAK_MS
    clock.set_ready(9, True)  # a player who has since left

    assert clock.ready_count([1, 2]) == 0
    clock.update(16, 1, 0, sink, living=[])
    assert clock.in_break  # nobody is alive: nothing to skip with
    clock.update(16, 1, 0, sink)  # and the default is "nobody" too
    assert clock.in_break


def test_ready_is_only_taken_in_a_break():
    clock = WaveClock()
    assert not clock.set_ready(1, True) and clock.ready == set()  # before wave 1
    clock.wave = 1  # a wave being fought
    assert not clock.set_ready(1, True) and clock.ready == set()


def test_a_ready_player_does_not_carry_over_to_the_next_break():
    clock, sink = WaveClock(), Sink()
    clock.wave, clock.break_left_ms = 1, 50.0
    clock.set_ready(1, True)
    clock.update(100, 1, 0, sink, living=[2])  # the time runs out; 2 was not ready
    assert clock.wave == 2 and clock.ready == set()


def test_a_zombie_that_cannot_come_in_waits_for_somebody_to_come_for():
    clock, nobody = WaveClock(), Sink(ok=False)

    run(clock, 5000, nobody)
    assert clock.to_spawn == wave_size(1, 1) and not clock.in_break

    somebody = Sink()
    clock.update(16, 1, 0, somebody)
    assert somebody.waves == [1]


# ── the economy ──────────────────────────────────────────────────────────────


def test_every_player_has_a_purse_of_their_own_by_default():
    bank = Economy()

    bank.earn(1, 15)

    assert bank.balance(1) == 15 and bank.balance(2) == 0


def test_a_shared_purse_is_one_pot_for_the_room():
    bank = Economy(shared_purse=True)

    bank.earn(1, 15)
    bank.earn(2, 10)

    assert bank.balance(1) == bank.balance(2) == 25
    bank.earn(1, 20)
    assert bank.spend(2, "repair")  # 45 coins in the pot, 40 for the repair
    assert bank.balance(1) == bank.balance(2) == 5


def test_spending_takes_the_price_counts_it_and_raises_the_next_price():
    bank = Economy()
    bank.earn(1, 500)

    assert bank.spend(1, "damage")
    assert bank.balance(1) == 450 and bank.counts(1) == (0, 1, 0, 0, 0, 0, 0)
    assert bank.price(1, "damage") == item_price("damage", 1)
    assert bank.price(2, "damage") == item_price("damage", 0)  # another player's count


def test_a_purchase_the_purse_cannot_pay_changes_nothing():
    bank = Economy()
    bank.earn(1, 39)

    assert not bank.spend(1, "repair")
    assert bank.balance(1) == 39 and bank.counts(1) == economy.NO_PURCHASES


# ── a room: purchases ────────────────────────────────────────────────────────


def _room(outpost=OUTPOST):
    room = Room(1, "x", {1: (100.0, 100.0), 2: (200.0, 100.0)}, False, outpost=outpost)
    room.add_player(PlayerInfo(1, name="A", character_name="robot"), True)
    room.add_player(PlayerInfo(2, name="B", character_name="robot"), False)
    return room


def _in_break(room):
    room.waves.wave, room.waves.break_left_ms = 1, WAVE_BREAK_MS


def test_the_shop_items_are_in_wire_order():
    assert SHOP_ITEMS == (
        "repair",
        "damage",
        "fire_rate",
        "max_hp",
        "barricade",
        "machine_gun",
        "shotgun",
    )


def test_repairing_adds_two_hundred_hp_and_never_goes_above_the_max():
    room = _room()
    _in_break(room)
    room.economy.earn(1, 1000)
    room.core_hp = 500

    assert room.buy(1, "repair") == ""
    assert room.core_hp == 500 + SHOP_REPAIR_HP

    room.core_hp = CORE_MAX_HP - 50
    assert room.buy(1, "repair") == ""
    assert room.core_hp == CORE_MAX_HP  # capped, and the 40 coins are paid


def test_anyone_can_pay_for_the_repair_and_the_price_rises_for_the_payer():
    room = _room()
    _in_break(room)
    room.core_hp = 100
    room.economy.earn(2, 500)

    assert room.buy(2, "repair") == ""

    assert room.economy.balance(2) == 460 and room.economy.balance(1) == 0
    assert room.economy.price(2, "repair") == item_price("repair", 1)
    assert room.economy.price(1, "repair") == item_price("repair", 0)


@pytest.mark.parametrize("item", ["damage", "fire_rate", "max_hp"])
def test_an_upgrade_is_counted_for_the_buyer_alone(item):
    room = _room()
    _in_break(room)
    room.economy.earn(1, 500)

    assert room.buy(1, item) == ""

    index = SHOP_ITEMS.index(item)
    assert room.economy.counts(1)[index] == 1
    assert room.economy.counts(2) == economy.NO_PURCHASES
    assert room.economy.balance(1) == 500 - SHOP_BASE_PRICE[item]


def test_the_price_of_an_item_rises_with_each_purchase():
    room = _room()
    _in_break(room)
    room.economy.earn(1, 10_000)
    spent = []
    for _ in range(3):
        before = room.economy.balance(1)
        assert room.buy(1, "fire_rate") == ""
        spent.append(before - room.economy.balance(1))

    assert spent == [item_price("fire_rate", n) for n in range(3)]
    assert spent[0] < spent[1] < spent[2]


def test_a_purchase_without_enough_coins_is_refused_and_changes_nothing():
    room = _room()
    _in_break(room)
    room.core_hp = 100
    room.economy.earn(1, SHOP_BASE_PRICE["repair"] - 1)

    assert room.buy(1, "repair") == "coins"

    assert room.core_hp == 100
    assert room.economy.balance(1) == SHOP_BASE_PRICE["repair"] - 1
    assert room.economy.counts(1) == economy.NO_PURCHASES


def test_the_shop_is_closed_while_a_wave_is_fought():
    room = _room()
    room.waves.wave = 1  # fighting: no break
    room.economy.earn(1, 500)
    room.core_hp = 100

    assert room.buy(1, "damage") == "break"
    assert room.buy(1, "repair") == "break"

    assert room.economy.balance(1) == 500 and room.core_hp == 100


def test_a_whole_base_is_not_repaired_and_costs_nothing():
    room = _room()
    _in_break(room)
    room.economy.earn(1, 500)

    assert room.buy(1, "repair") == "full"

    assert (
        room.economy.balance(1) == 500
        and room.economy.counts(1) == economy.NO_PURCHASES
    )


def test_on_a_map_without_a_shared_base_there_is_nothing_to_repair():
    room = _room(outpost=None)
    _in_break(room)
    room.economy.earn(1, 500)

    assert room.buy(1, "repair") == "unavailable"
    assert room.buy(1, "damage") == ""  # the rest of the shop works as everywhere


def test_an_unknown_item_is_refused():
    room = _room()
    _in_break(room)
    room.economy.earn(1, 500)

    assert room.buy(1, "rocket") == "unknown"
    assert room.economy.balance(1) == 500


def test_a_new_match_starts_without_coins_upgrades_or_waves():
    room = _room()
    _in_break(room)
    room.economy.earn(1, 500)
    room.buy(1, "damage")
    room.core_hp = 5

    room.reset_match()

    assert (
        room.economy.balance(1) == 0 and room.economy.counts(1) == economy.NO_PURCHASES
    )
    assert room.waves.wave == 0 and room.core_hp == CORE_MAX_HP


def test_zombies_of_a_later_wave_are_tougher_and_faster():
    room = _room()
    room.waves.wave = 11
    spawned = []

    room._spawn_one(spawned.append, 11)

    assert spawned[0].hp == spawned[0].max_hp == zombie_hp(11)
    assert spawned[0].speed_scale == pytest.approx(zombie_speed_scale(11))


def test_a_zombie_keeps_its_wave_hp_over_the_wire():
    mob = MobInfo(1, None, (0, 0), (5, 5))
    mob.hp, mob.max_hp = 90, 180

    back = MobInfo.from_dict(json.loads(json.dumps(mob.to_dict())))

    assert (back.hp, back.max_hp) == (90, 180)


def test_a_zombie_from_a_0_2_1_server_has_the_base_hp():
    data = {"id": 1, "position": [5, 5], "size": 1, "target_base": [0, 0], "hp": 100}

    mob = MobInfo.from_dict(data)

    assert mob.hp == mob.max_hp == MOB_MAX_HP


@pytest.mark.parametrize("max_hp", [0, -5, "9", float("nan"), 10**9])
def test_a_zombie_with_a_bad_max_hp_is_refused(max_hp):
    data = {"id": 1, "position": [5, 5], "size": 1, "target_base": [0, 0], "hp": 5}
    data["max_hp"] = max_hp

    with pytest.raises(ValueError):
        MobInfo.from_dict(data)


# ── a player's gun and health ────────────────────────────────────────────────


def _player(assets):
    from test_player import make_player

    player, _world = make_player(assets)
    return player


def test_upgrades_speed_up_the_gun_and_harden_the_shot(assets):
    player = _player(assets)

    counts = (0, 2, 2, 0, 0, 0, 0)
    player.set_upgrades(counts)

    assert player.bullet_damage == bullet_damage(counts, "pistol", player.character)
    assert player.shoot_rate == pytest.approx(
        SHOOT_RATE
        / (
            1
            + 2 * SHOP_FIRE_RATE_STEP
            + economy.perk_bonus(player.character, "fire_rate")
        )
    )


def test_a_max_hp_purchase_raises_the_max_and_heals_to_full(assets):
    player = _player(assets)
    player.set_hp(20)

    player.set_upgrades((0, 0, 0, 1))

    assert player.max_hp == PLAYER_MAX_HP + SHOP_MAX_HP_STEP
    assert player.hp == player.max_hp


def test_an_unchanged_max_hp_does_not_heal(assets):
    player = _player(assets)
    player.set_upgrades((0, 0, 0, 1))
    player.set_hp(20)

    player.set_upgrades((0, 1, 0, 1))  # a damage purchase

    assert player.hp == 20


# ── the server ───────────────────────────────────────────────────────────────


def _match(gs):
    """A started room of a host and a guest on a map with a shared base."""
    host, guest = _connect(gs), _connect(gs)
    bases = {1: (1, 1), 2: (2, 2), 3: (3, 3)}  # room for a third player
    gs._on_message(host, {"command": "!CREATE_ROOM", "value": ("map", bases)})
    gs._on_message(guest, {"command": "!JOIN_ROOM", "value": 1})
    room = gs.room_list[1]
    room.started = True
    for conn in (
        host,
        guest,
    ):  # a character with no damage perk: the numbers are the base's
        gs._players_by_connection[conn].set_character_name("robot")
        conn.sent.clear()
    return host, guest, room


def _zombie(gs, room, hp=10):
    mob = MobInfo(1, room, (0, 0), (0, 0))
    gs.spawn_mob(room, mob)
    mob.hp = hp
    return mob


def _id(gs, conn):
    return gs._players_by_connection[conn].id


def test_a_kill_pays_the_shooter_and_only_the_shooter():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    mob = _zombie(gs, room)

    gs._on_message(guest, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert room.economy.balance(_id(gs, guest)) == COINS_PER_KILL
    assert room.economy.balance(_id(gs, host)) == 0
    assert guest.last_with(Command.COINS)["value"] == COINS_PER_KILL
    assert host.last_with(Command.COINS) is None  # nothing for the other player
    assert host.last_with(Command.KILL_MOB)["value"] == mob.id  # both see the kill


def test_a_hit_that_does_not_kill_pays_nothing():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    mob = _zombie(gs, room, hp=100)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert room.economy.balance(_id(gs, host)) == 0
    assert host.last_with(Command.COINS) is None


def test_a_second_report_of_the_same_kill_pays_once():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    mob = _zombie(gs, room)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})
    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert room.economy.balance(_id(gs, host)) == COINS_PER_KILL


def test_a_hit_cannot_be_harder_than_the_shooters_upgrades_allow():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    mob = _zombie(gs, room, hp=1000)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 999)})

    assert (
        mob.hp == 1000 - BULLET_DAMAGE
    )  # the claimed 999 is cut to what a bullet does


def test_a_damage_purchase_makes_the_shooters_hits_harder():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.economy.earn(_id(gs, host), 500)
    gs._on_message(host, {"command": "!BUY", "value": "damage"})
    room.waves.break_left_ms = 0
    mob = _zombie(gs, room, hp=1000)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 12)})

    assert mob.hp == 1000 - 12  # +20%: 12 per bullet
    gs._on_message(guest, {"command": "!HIT_MOB", "value": (mob.id, 12)})
    assert mob.hp == 1000 - 12 - BULLET_DAMAGE  # the guest has bought nothing


def test_a_hit_on_a_zombie_of_another_room_is_ignored():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    other = _connect(gs)
    gs._on_message(other, {"command": "!CREATE_ROOM", "value": ("map", {1: (1, 1)})})
    mob = _zombie(gs, room)

    gs._on_message(other, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert mob.id in gs.mobs and gs.room_list[2].economy.balance(_id(gs, other)) == 0


def test_a_purchase_changes_the_buyer_alone_and_is_answered():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.economy.earn(_id(gs, guest), 100)

    gs._on_message(guest, {"command": "!BUY", "value": "fire_rate"})

    assert guest.last_with(Command.PURCHASE_RESULT)["value"] == ["fire_rate", ""]
    assert host.last_with(Command.PURCHASE_RESULT) is None
    assert guest.last_with(Command.COINS)["value"] == 100 - SHOP_BASE_PRICE["fire_rate"]
    assert host.last_with(Command.COINS) is None  # their coins are their own
    guest_counts = [_id(gs, guest), [0, 0, 1, 0, 0, 0, 0]]
    for conn in (host, guest):  # what a gun is is everyone's business
        assert conn.last_with(Command.UPGRADES)["value"] == guest_counts
    assert room.economy.counts(_id(gs, host)) == economy.NO_PURCHASES


def test_a_repair_raises_the_one_base_for_both_players():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.core_hp = 300
    room.economy.earn(_id(gs, host), 100)

    gs._on_message(host, {"command": "!BUY", "value": "repair"})

    assert room.core_hp == 300 + SHOP_REPAIR_HP
    for conn in (host, guest):
        assert conn.last_with(Command.BASE_HP)["value"] == 500


@pytest.mark.parametrize(
    ("setup", "item", "reason"),
    [
        ("poor", "damage", "coins"),
        ("fighting", "damage", "break"),
        ("whole", "repair", "full"),
        ("rich", "rocket", "unknown"),
    ],
)
def test_a_refused_purchase_is_answered_and_changes_nothing(setup, item, reason):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    if setup != "fighting":
        _in_break(room)
    if setup in ("whole", "rich", "fighting"):
        room.economy.earn(_id(gs, host), 500)
    if setup == "poor":
        room.core_hp = 100
    elif setup == "fighting":
        room.core_hp = 100

    gs._on_message(host, {"command": "!BUY", "value": item})

    assert host.last_with(Command.PURCHASE_RESULT)["value"] == [item, reason]
    assert (
        host.last_with(Command.COINS) is None
        and host.last_with(Command.UPGRADES) is None
    )
    assert guest.commands() == []
    assert room.economy.counts(_id(gs, host)) == economy.NO_PURCHASES


def test_a_purchase_outside_a_match_is_refused():
    gs = make_server(outpost=OUTPOST)
    lonely = _connect(gs)
    lonely.sent.clear()

    gs._on_message(lonely, {"command": "!BUY", "value": "damage"})

    assert lonely.last_with(Command.PURCHASE_RESULT)["value"] == ["damage", "break"]


def test_with_a_shared_purse_a_kill_and_a_purchase_reach_everyone():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    room.economy.shared_purse = True
    mob = _zombie(gs, room)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    for conn in (host, guest):
        assert conn.last_with(Command.COINS)["value"] == COINS_PER_KILL
    assert room.economy.balance(_id(gs, guest)) == COINS_PER_KILL


def test_a_player_who_joins_a_running_match_is_told_the_wave_coins_and_upgrades():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    room.waves.wave, room.waves.break_left_ms = 4, 12_345.2
    room.economy.earn(_id(gs, guest), 77)
    room.economy.earn(_id(gs, host), 60)
    assert room.economy.spend(_id(gs, host), "damage")
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    late.sent.clear()

    gs._on_message(late, {"command": "!JOIN_GAME", "value": None})

    assert late.last_with(Command.WAVE)["value"] == [4, 12_346]
    assert late.last_with(Command.COINS)["value"] == 0  # their own purse
    seen = {
        m["value"][0]: m["value"][1]
        for m in late.sent
        if m["command"] == Command.UPGRADES
    }
    assert seen[_id(gs, host)] == [0, 1, 0, 0, 0, 0, 0]


def test_the_server_announces_each_wave_and_each_break_to_the_room(monkeypatch):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    monkeypatch.setattr("net.game_server.time.sleep", lambda _s: None)
    ticks = []

    def fake_update(spawn, dt_ms, alive):
        ticks.append(alive)
        if len(ticks) == 1:
            room.waves.wave = 1  # wave 1 begins
        elif len(ticks) == 2:
            room.waves.break_left_ms = float(WAVE_BREAK_MS)  # and ends
        else:
            room.core_hp = 0  # stop the loop

    monkeypatch.setattr(room, "update", fake_update)
    gs.handle_room(room)

    for conn in (host, guest):
        waves = [m["value"] for m in conn.sent if m["command"] == Command.WAVE]
        assert waves == [[1, 0], [1, WAVE_BREAK_MS]]


def test_set_wave_ready_is_taken_from_a_living_player_in_a_break_only():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    host_id, guest_id = _id(gs, host), _id(gs, guest)
    ready = {"command": Command.SET_WAVE_READY, "value": True}

    gs._on_message(host, ready)
    assert room.ready_status() == ((), 0)  # no break: nothing is recorded

    _in_break(room)
    gs._players_by_connection[guest].alive = False
    gs._on_message(guest, ready)  # a dead player's request is ignored
    assert room.ready_status() == ((), 1)
    gs._on_message(host, ready)
    assert room.ready_status() == ((host_id,), 1)
    gs._on_message(host, {"command": Command.SET_WAVE_READY, "value": False})
    assert room.ready_status() == ((), 1)
    assert guest_id not in room.waves.ready


def test_the_server_tells_the_room_who_is_ready_and_starts_the_wave(monkeypatch):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    host_id, guest_id = _id(gs, host), _id(gs, guest)
    monkeypatch.setattr("net.game_server.time.sleep", lambda _s: None)
    _in_break(room)
    ticks = []

    def real_update(spawn, dt_ms, alive):
        Room.update(room, spawn, dt_ms, alive)
        ticks.append(room.waves.wave)
        if len(ticks) == 1:
            gs._on_message(host, {"command": Command.SET_WAVE_READY, "value": True})
        elif len(ticks) == 2:
            gs._on_message(guest, {"command": Command.SET_WAVE_READY, "value": True})
        elif len(ticks) == 4:
            room.core_hp = 0  # stop the loop

    monkeypatch.setattr(room, "update", real_update)
    gs.handle_room(room)

    assert ticks[:3] == [1, 1, 2]  # the second ready ended the break
    for conn in (host, guest):
        shown = [m["value"] for m in conn.sent if m["command"] == Command.WAVE_READY]
        assert shown == [[[host_id], 2], [[host_id, guest_id], 2], [[], 0]]


def test_a_player_who_leaves_stops_blocking_the_break():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    gs._on_message(host, {"command": Command.SET_WAVE_READY, "value": True})
    assert room.ready_status() == ((_id(gs, host),), 2)

    gs._on_message(guest, {"command": "!LEAVE_ROOM", "value": None})
    assert room.ready_status() == ((_id(gs, host),), 1)
    room.update(lambda *_: None, 16, 0)

    assert room.waves.wave == 2


def test_a_member_still_in_the_lobby_does_not_block_the_break():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    lobby = _connect(gs)
    gs._on_message(
        lobby, {"command": "!JOIN_ROOM", "value": 1}
    )  # in the room, not the game
    _in_break(room)

    for conn in (host, guest):
        gs._on_message(conn, {"command": Command.SET_WAVE_READY, "value": True})
    assert len(room) == 3 and room.ready_status()[1] == 2
    room.update(lambda *_: None, 16, 0)

    assert room.waves.wave == 2  # the two in the match were enough


def test_a_member_who_joins_while_the_match_starts_is_in_it(monkeypatch):
    gs = make_server(outpost=OUTPOST)
    host = _connect(gs)
    gs._on_message(
        host, {"command": "!CREATE_ROOM", "value": ("map", {1: (1, 1), 2: (2, 2)})}
    )
    room = gs.room_list[1]
    joiner = _connect(gs)

    class JoinsRightAfterStarted(type(room)):  # type: ignore[misc]
        """A JOIN_ROOM handled right after `started` is set, before START_GAME goes out."""

        @property
        def started(self):
            return self.__dict__["started"]

        @started.setter
        def started(self, value):
            self.__dict__["started"] = value
            if value:
                gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})

    room.__class__ = JoinsRightAfterStarted
    monkeypatch.setattr(gs, "handle_room", lambda r: None)
    gs._on_message(host, {"command": "!START_GAME", "value": None})

    assert joiner.last_with(Command.START_GAME) is not None  # they got START_GAME...
    assert all(p.in_match for p in room)  # ...and count as in the match
    _in_break(room)
    assert room.ready_status()[1] == 2


def test_a_member_who_plays_without_join_game_is_in_the_match_on_their_first_message():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    player = gs._players_by_connection[late]
    assert not player.in_match
    _in_break(room)

    gs._on_message(late, {"command": Command.SET_WAVE_READY, "value": True})

    assert player.in_match and room.ready_status() == ((player.id,), 3)
    player.in_match = False
    gs._on_message(
        late, {"command": "!UPDATE_PLAYER", "value": [player.id, [1, 1], 0, True]}
    )
    assert player.in_match


def test_join_game_puts_a_late_member_in_the_match_and_the_count():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    _in_break(room)
    gs._on_message(host, {"command": Command.SET_WAVE_READY, "value": True})
    assert room.ready_status() == (
        (_id(gs, host),),
        2,
    )  # the lobby member is not counted

    gs._on_message(late, {"command": "!JOIN_GAME", "value": None})

    assert late.last_with(Command.WAVE_READY)["value"] == [[_id(gs, host)], 3]


def test_a_ready_set_after_the_break_ended_cannot_outlive_the_wave():
    """set_ready waits for the break-to-wave step instead of landing in the middle of it."""
    clock = WaveClock()
    clock.wave, clock.break_left_ms = 1, WAVE_BREAK_MS
    result = []
    with clock._lock:  # the sim thread is ending the break
        worker = threading.Thread(
            target=lambda: result.append(clock.set_ready(1, True))
        )
        worker.start()
        worker.join(timeout=0.2)
        assert worker.is_alive()  # the request waits its turn
        clock.break_left_ms = 0.0
        clock._begin(2, 1)
    worker.join(timeout=2)

    assert result == [False] and clock.ready == set()


def test_the_break_is_thirty_seconds():
    assert WAVE_BREAK_MS == 30_000


def test_starting_a_match_twice_does_not_reset_the_one_that_runs(monkeypatch):
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    started = []
    monkeypatch.setattr(gs, "handle_room", lambda r: started.append(r))
    room.economy.earn(_id(gs, host), 50)

    gs._on_message(host, {"command": "!START_GAME", "value": None})

    assert started == [] and room.economy.balance(_id(gs, host)) == 50


# ── the offline match ────────────────────────────────────────────────────────


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.OFFLINE
    game.lobby.set_player("Tester", "robot")
    game.lobby.create_room(DEFAULT_MAP)
    scene = game.gameplay
    assert isinstance(scene, GameplayScene)
    return game, scene


def _kill_all(scene):
    for mob in list(scene.mobs):
        scene.hit_mob(mob, 10_000, scene.player)


def test_an_offline_match_runs_waves_pays_kills_and_opens_the_shop(offline):
    game, scene = offline
    scene.update()
    assert scene.wave == 1 and not scene.in_break
    assert len(scene.mobs) == 1

    _kill_all(scene)
    assert scene.coins == COINS_PER_KILL
    scene.update()  # nothing left to spawn yet; the wave is not over
    scene._room.waves.queue.clear()
    scene.update()

    assert scene.in_break and scene.wave == 1
    scene.open_shop()
    assert scene.shop_open
    scene.set_coins(200)
    scene._room.economy.earn(
        game.player_info.id, 200 - scene._room.economy.balance(game.player_info.id)
    )

    scene.buy("max_hp")

    assert scene.coins == 200 - SHOP_BASE_PRICE["max_hp"]
    assert scene.player.max_hp == PLAYER_MAX_HP + SHOP_MAX_HP_STEP + economy.perk_bonus(
        "robot", "max_hp"
    )
    scene.buy("repair")  # the base is whole
    assert scene._shop.message == "The base is already whole"
    scene.draw()


def test_n_in_an_offline_break_starts_the_next_wave_at_once(offline):
    _game, scene = offline
    scene.update()
    scene._room.waves.queue.clear()
    for mob in list(scene.mobs):
        scene.hit_mob(mob, 10_000, scene.player)
    scene.update()
    assert scene.in_break and scene.wave == 1

    scene.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_n))
    assert scene.local_ready and (scene.ready_count, scene.ready_total) == (1, 1)
    scene.update()

    assert scene.wave == 2 and not scene.in_break and not scene.local_ready
    assert (scene.ready_count, scene.ready_total) == (0, 0)


def test_n_again_takes_the_ready_back_and_does_nothing_outside_a_break(offline):
    _game, scene = offline
    scene.set_wave(1, 0)
    scene.toggle_ready()  # a wave is on
    assert not scene.local_ready

    scene._room.waves.wave, scene._room.waves.break_left_ms = 1, 5000.0
    scene.set_wave(1, 5000)
    scene.toggle_ready()
    scene.toggle_ready()

    assert not scene.local_ready and scene._room.ready_status() == ((), 1)
    scene.update()
    assert scene.in_break  # nobody is ready: the timer goes on


def test_the_hud_shows_the_ready_count_next_to_the_break_timer(offline):
    _game, scene = offline
    scene.set_wave(1, 12_000)
    scene.set_ready([2, 3], 3)
    shown = []
    real_render = scene._wave_note_font.render
    scene._wave_note_font = SimpleNamespace(
        render=lambda text, *a: shown.append(text) or real_render(text, *a)
    )

    scene.draw()

    assert "Next wave in 12 s   Ready 2/3" in shown


def test_online_n_sends_the_choice_and_shows_only_the_servers_view(offline):
    game, scene = offline
    sent = []
    game.mode = Mode.ONLINE
    game.client = SimpleNamespace(send=lambda *args: sent.append(args))
    me = scene._info.id
    scene.set_wave(1, 5000)

    scene.toggle_ready()
    assert sent == [(Command.SET_WAVE_READY, True)]
    assert not scene.local_ready  # not lit until the server says so

    scene.set_ready([me, me + 1], 3)
    assert scene.local_ready and (scene.ready_count, scene.ready_total) == (2, 3)
    scene.toggle_ready()
    assert sent[-1] == (Command.SET_WAVE_READY, False)

    scene.set_ready([me + 1], 3)  # the server took it back (or ignored the request)
    assert not scene.local_ready

    scene.set_ready([me], 3)
    scene.set_wave(2, 0)  # the break ended
    assert not scene.local_ready and (scene.ready_count, scene.ready_total) == (0, 0)


def test_the_game_hands_the_servers_ready_list_to_the_scene(offline):
    game, scene = offline
    game._on_wave_ready([[scene._info.id, 9], 4])
    assert (scene.ready_count, scene.ready_total) == (2, 4) and scene.local_ready


def test_the_shop_shuts_when_the_break_ends(offline):
    _game, scene = offline
    scene.set_wave(1, 5000)
    scene.open_shop()
    assert scene.shop_open

    scene.set_wave(2, 0)

    assert not scene.shop_open and scene.wave == 2


def test_the_shop_does_not_open_in_a_wave_or_for_a_dead_player(offline):
    _game, scene = offline
    scene.set_wave(1, 0)
    scene.open_shop()
    assert not scene.shop_open

    scene.set_wave(1, 5000)
    scene.player.alive = False
    scene.open_shop()
    assert not scene.shop_open


def test_b_opens_and_closes_the_shop_and_number_keys_buy(offline):
    game, scene = offline
    scene.set_wave(1, 5000)
    scene._room.waves.wave, scene._room.waves.break_left_ms = 1, 5000.0
    scene._room.economy.earn(game.player_info.id, 500)
    scene.set_coins(500)

    def key(k):
        scene.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k))

    key(pygame.K_b)
    assert scene.shop_open
    key(pygame.K_3)  # fire rate
    assert scene.player.shoot_rate < SHOOT_RATE
    key(pygame.K_b)
    assert not scene.shop_open


def test_a_click_on_the_shop_does_not_fire_the_gun(offline):
    game, scene = offline
    scene.set_wave(1, 5000)
    pos = scene._shop.open_button.rect.center
    game.mouse.position = pos

    scene.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos))
    scene.handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=pos))

    assert scene.shop_open
    assert not scene.controls.is_firing()


def test_escape_closes_the_shop_before_it_leaves_the_match(offline):
    game, scene = offline
    scene.set_wave(1, 5000)
    scene.open_shop()

    game._handle_back()
    assert game.gameplay is scene and not scene.shop_open

    game._handle_back()
    assert game.gameplay is None


def test_a_restarted_offline_match_starts_over_at_wave_one_without_coins(offline):
    game, scene = offline
    scene.update()
    _kill_all(scene)
    assert scene.coins > 0

    game.start()

    fresh = game.gameplay
    assert fresh is not scene and fresh.wave == 0 and fresh.coins == 0
    assert fresh._room.economy.balance(game.player_info.id) == 0


def test_a_map_without_a_shared_base_has_waves_and_a_shop_without_a_repair(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.OFFLINE
    game.lobby.set_player("Tester", "robot")
    game.lobby.create_room("level2")
    scene = game.gameplay
    assert scene is not None

    scene.update()

    assert scene.wave == 1 and len(scene.mobs) == 1
    assert "repair" not in scene._shop.items and "damage" in scene._shop.items
    scene.draw()


# ── the end screen, the best wave ────────────────────────────────────────────


def test_the_end_screen_names_the_wave_reached(offline):
    _game, scene = offline
    scene.set_wave(7, 0)

    scene.game_over(61_000)

    assert scene._game_over_panel["game_over"]["wave"].text == "Wave reached: 7"
    scene.draw()


def test_a_new_best_wave_is_saved_and_shown_in_the_menu(offline):
    game, scene = offline
    assert game.best_wave == 0

    scene.set_wave(3, 0)
    scene.set_wave(2, 0)  # a lower wave never lowers it

    assert game.best_wave == 3
    saved = json.loads(game.progress_store.path.read_text())
    assert saved == {"best_wave": 3}
    assert game.lobby.panel_manager["main_menu"]["best_wave"].text == "BEST WAVE: 3"


def test_the_best_wave_survives_a_restart_of_the_game(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    first = Game()
    first.record_wave(9)

    second = Game()

    assert second.best_wave == 9
    assert second.lobby.panel_manager["main_menu"]["best_wave"].text == "BEST WAVE: 9"


@pytest.mark.parametrize("junk", ["12", -3, 1.5, None, True, 10**12, [4]])
def test_a_damaged_progress_file_counts_as_no_best_wave(monkeypatch, junk):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    Game().progress_store.save({"best_wave": junk})

    assert Game().best_wave == 0


def test_the_progress_file_is_not_the_real_saves_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.record_wave(2)

    assert tmp_path in game.progress_store.path.parents
    assert game.progress_store.path.name == "progress.json"


# ── review fixes: releases, fingers, saves, simultaneous repairs ─────────────


def _break_scene(offline):
    game, scene = offline
    scene.set_wave(1, 5000)
    scene._room.waves.wave, scene._room.waves.break_left_ms = 1, 5000.0
    return game, scene


def test_a_release_over_the_shop_button_still_reaches_the_controls(offline):
    game, scene = _break_scene(offline)
    pos = scene._shop.open_button.rect.center
    game.mouse.position = pos
    scene.handle_event(
        pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(5, 500))
    )
    assert scene.controls.is_firing()  # trigger held, then dragged onto the SHOP button

    scene.handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=pos))

    assert not scene.controls.is_firing()


def test_a_finger_press_on_the_shop_is_swallowed_but_a_lift_is_not(offline):
    game, scene = _break_scene(offline)
    seen = []
    scene.controls.handle_event = seen.append
    w, h = game.size
    cx, cy = scene._shop.open_button.rect.center
    down = pygame.event.Event(pygame.FINGERDOWN, finger_id=1, x=cx / w, y=cy / h)
    move = pygame.event.Event(pygame.FINGERMOTION, finger_id=1, x=cx / w, y=cy / h)
    up = pygame.event.Event(pygame.FINGERUP, finger_id=1, x=cx / w, y=cy / h)

    for event in (down, move, up):
        scene.handle_event(event)

    assert seen == [up]


def test_a_finger_press_away_from_the_shop_reaches_the_controls(offline):
    _game, scene = _break_scene(offline)
    seen = []
    scene.controls.handle_event = seen.append
    down = pygame.event.Event(pygame.FINGERDOWN, finger_id=1, x=0.05, y=0.9)

    scene.handle_event(down)

    assert seen == [down]


def test_a_failed_save_of_the_best_wave_keeps_it_in_memory(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()

    def broken(**changes):
        raise OSError("disk full")

    monkeypatch.setattr(game.progress_store, "update", broken)

    game.record_wave(5)  # must not raise

    assert game.best_wave == 5
    assert game.lobby.panel_manager["main_menu"]["best_wave"].text == "BEST WAVE: 5"
    assert "disk full" in game._debug_text


def test_two_simultaneous_repairs_do_not_both_pay_for_the_last_hp():
    import threading

    room = _room()
    _in_break(room)
    room.core_hp = CORE_MAX_HP - 50  # one repair fills it
    for pid in (1, 2):
        room.economy.earn(pid, 100)
    results = []
    barrier = threading.Barrier(2)

    def buy(pid):
        barrier.wait()
        results.append(room.buy(pid, "repair"))

    threads = [threading.Thread(target=buy, args=(pid,)) for pid in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == ["", "full"]
    assert room.economy.balance(1) + room.economy.balance(2) == 200 - 40
