"""Weapons and character perks (#26): the numbers, a player's gun, the shop's one-time
weapons, switching, and the server's checks online."""

import pygame
import pytest

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay import economy
from gameplay.economy import Economy, owned_weapons
from net.commands import Command
from net.room import Room
from test_game_server import _connect, make_server
from test_outpost import OUTPOST
from test_player import FakeWorld, make_player
from test_waves import _id, _in_break, _match, _room, _zombie
from ui.shop_panel import ShopPanel
from util.constants import (
    BULLET_DAMAGE,
    CHARACTER_LIST,
    CHARACTER_PERKS,
    DEFAULT_MAP,
    DEFAULT_WEAPON,
    PLAYER_MAX_HP,
    SHOOT_RATE,
    SHOP_BASE_PRICE,
    SHOP_ITEMS,
    SHOP_ONE_TIME,
    WEAPON_ORDER,
    WEAPONS,
    Mode,
)

NONE = economy.NO_PURCHASES
BOTH_GUNS = tuple(1 if item in SHOP_ONE_TIME else 0 for item in SHOP_ITEMS)

# ── the numbers ──────────────────────────────────────────────────────────────


def test_every_character_has_exactly_one_perk_and_the_pairs_are_as_specified():
    assert set(CHARACTER_PERKS) == set(CHARACTER_LIST)
    texts = {name: CHARACTER_PERKS[name].text for name in CHARACTER_LIST}
    assert texts == {
        "hitman": "+15% damage",
        "solider": "+15% damage",
        "man_blue": "+15% speed",
        "survivor": "+15% speed",
        "robot": "+30 max HP",
        "man_old": "+30 max HP",
        "man_brown": "+15% fire rate",
        "woman_green": "+15% fire rate",
    }


def test_the_weapon_table_matches_the_order_and_the_shop():
    assert set(WEAPONS) == set(WEAPON_ORDER)
    assert WEAPON_ORDER[0] == DEFAULT_WEAPON == "pistol"
    assert set(SHOP_ONE_TIME) == set(WEAPON_ORDER) - {DEFAULT_WEAPON}
    assert SHOP_BASE_PRICE["machine_gun"] == 150 and SHOP_BASE_PRICE["shotgun"] == 200


def test_weapon_damage_and_rate_follow_the_spec_for_a_character_with_no_perk_to_them():
    plain = "man_blue"  # a speed perk touches neither
    assert economy.bullet_damage(NONE, "pistol", plain) == 10
    assert economy.bullet_damage(NONE, "machine_gun", plain) == 6
    assert economy.bullet_damage(NONE, "shotgun", plain) == 5
    assert economy.shoot_interval_ms(NONE, "pistol", plain) == SHOOT_RATE
    assert economy.shoot_interval_ms(NONE, "machine_gun", plain) == pytest.approx(
        SHOOT_RATE / 2.5
    )
    assert economy.shoot_interval_ms(NONE, "shotgun", plain) == pytest.approx(
        SHOOT_RATE * 1.5
    )


def test_the_shop_upgrades_apply_to_every_weapon():
    two_damage = (0, 2, 0, 0, 0, 0)  # +40%
    two_rate = (0, 0, 2, 0, 0, 0)  # +30%
    assert economy.bullet_damage(two_damage, "machine_gun", "man_blue") == round(
        BULLET_DAMAGE * 0.6 * 1.4
    )
    assert economy.bullet_damage(two_damage, "shotgun", "man_blue") == round(
        BULLET_DAMAGE * 0.5 * 1.4
    )
    assert economy.shoot_interval_ms(two_rate, "shotgun", "man_blue") == pytest.approx(
        SHOOT_RATE * 1.5 / 1.3
    )


def test_each_perk_changes_only_its_own_stat():
    assert economy.bullet_damage(NONE, "pistol", "hitman") == 12  # +15%: 11.5 rounds up
    assert economy.bullet_damage(NONE, "pistol", "robot") == 10
    assert economy.shoot_interval_ms(NONE, "pistol", "woman_green") == pytest.approx(
        SHOOT_RATE / 1.15
    )
    assert economy.shoot_interval_ms(NONE, "pistol", "hitman") == SHOOT_RATE
    assert economy.speed_scale("survivor") == pytest.approx(1.15)
    assert economy.speed_scale("hitman") == 1
    assert economy.max_hp(NONE, "man_old") == PLAYER_MAX_HP + 30
    assert economy.max_hp(NONE, "survivor") == PLAYER_MAX_HP


def test_the_pistol_is_always_owned_and_the_others_once_bought():
    assert owned_weapons(NONE) == ["pistol"]
    assert owned_weapons(BOTH_GUNS) == ["pistol", "machine_gun", "shotgun"]
    only_shotgun = tuple(1 if item == "shotgun" else 0 for item in SHOP_ITEMS)
    assert owned_weapons(only_shotgun) == ["pistol", "shotgun"]


# ── the economy and the room: a weapon is bought once ────────────────────────


def test_a_weapon_is_bought_once_and_goes_into_the_hand():
    bank = Economy()
    bank.earn(1, 1000)

    assert bank.spend(1, "machine_gun")

    assert bank.balance(1) == 1000 - 150
    assert bank.weapon(1) == "machine_gun"
    assert not bank.spend(1, "machine_gun")  # never twice
    assert (
        bank.balance(1) == 850 and bank.counts(1)[SHOP_ITEMS.index("machine_gun")] == 1
    )
    assert bank.weapon(2) == "pistol"  # another player's hand


def test_a_weapon_can_only_be_taken_in_hand_when_owned_and_resets_with_the_match():
    bank = Economy()
    bank.earn(1, 1000)

    assert not bank.equip(1, "shotgun")
    assert bank.weapon(1) == "pistol"
    assert bank.spend(1, "shotgun") and bank.spend(1, "machine_gun")
    assert bank.weapon(1) == "machine_gun"  # the last one bought
    assert bank.equip(1, "shotgun") and bank.weapon(1) == "shotgun"
    assert bank.equip(1, "pistol")
    assert not bank.equip(1, "rocket")

    bank.reset()

    assert bank.weapon(1) == "pistol" and bank.counts(1) == NONE


def test_a_second_purchase_of_a_weapon_is_refused_as_owned_and_takes_no_coins():
    room = _room()
    _in_break(room)
    room.economy.earn(1, 1000)
    assert room.buy(1, "shotgun") == ""

    assert room.buy(1, "shotgun") == "owned"

    assert room.economy.balance(1) == 800


def test_a_weapon_is_only_sold_in_a_break_and_for_enough_coins():
    room = _room()
    room.economy.earn(1, 199)
    assert room.buy(1, "shotgun") == "break"
    _in_break(room)
    assert room.buy(1, "shotgun") == "coins"
    assert room.economy.balance(1) == 199 and room.economy.weapon(1) == "pistol"


# ── a player's gun ───────────────────────────────────────────────────────────


def _fire(player, world):
    player.last_shoot_time = -10_000
    before = len(world.bullets)
    player.shoot()
    return world.bullets[before:]


def test_the_pistol_fires_one_bullet_within_its_spread(assets):
    player, world = make_player(assets)
    player.angle = 0

    bullets = _fire(player, world)

    assert len(bullets) == 1
    assert abs(bullets[0].angle) <= WEAPONS["pistol"].spread
    assert bullets[0].damage == player.bullet_damage and bullets[0].range_left is None


def test_the_shotgun_fires_five_pellets_in_a_cone_that_expire(assets):
    player, world = make_player(assets)
    player.set_weapon("shotgun")
    player.angle = 90

    bullets = _fire(player, world)

    weapon = WEAPONS["shotgun"]
    assert len(bullets) == weapon.pellets == 5
    angles = sorted(b.angle for b in bullets)
    assert angles[0] < 90 < angles[-1]  # a fan, not one line
    assert all(abs(a - 90) <= weapon.spread + 2 for a in angles)
    assert len(set(angles)) == 5
    assert all(b.damage == player.bullet_damage == 5 for b in bullets)
    assert all(b.range_left == weapon.range_px for b in bullets)


def test_a_pellet_vanishes_after_its_range_and_a_pistol_bullet_does_not(assets):
    player, world = make_player(assets)
    world.mobs, world.players = [], []
    world.delta_time = 1.0
    player.set_weapon("shotgun")
    pellet = _fire(player, world)[0]
    player.set_weapon("pistol")
    bullet = _fire(player, world)[0]
    steps = int(WEAPONS["shotgun"].range_px / 5) + 1  # BULLET_SPEED is 5 px a frame

    for _ in range(steps):
        pellet.update()
        bullet.update()

    assert not pellet.alive and bullet.alive


def test_the_machine_gun_fires_faster_and_the_shotgun_slower_than_the_pistol(assets):
    player, _world = make_player(assets)  # a survivor: a speed perk, no fire-rate one
    player.set_weapon("machine_gun")
    assert player.shoot_rate == pytest.approx(SHOOT_RATE / 2.5)
    assert player.bullet_damage == 6
    player.set_weapon("shotgun")
    assert player.shoot_rate == pytest.approx(SHOOT_RATE * 1.5)


def test_holding_a_gun_changes_the_pose_and_the_downed_look_follows(assets):
    player, _world = make_player(assets)
    pistol_image = player.image

    player.set_weapon("machine_gun")
    machine_image = player.image
    assert machine_image is not pistol_image
    player.set_weapon("shotgun")
    assert player.image is machine_image  # both new guns use the machine pose

    player.set_alive(False)
    gray = player.image
    player.set_weapon(
        "pistol"
    )  # a downed player's pose can change too (the room's word)
    assert player.image is not gray and not player.alive
    player.set_alive(True)
    assert player.image is pistol_image


def test_upgrades_and_the_weapon_in_hand_combine(assets):
    player, _world = make_player(assets)
    player.set_weapon("machine_gun")

    player.set_upgrades((0, 1, 1, 0, 1, 0))

    assert player.bullet_damage == economy.bullet_damage(
        player.upgrades, "machine_gun", player.character
    )
    assert player.shoot_rate == pytest.approx(SHOOT_RATE / (2.5 * (1 + 0.15)))


def test_a_perk_sets_the_players_speed_and_health(assets):
    from gameplay.player import BASE_MAX_SPEED, Player

    world = FakeWorld(assets)

    def build(character):
        return Player(1, "A", (255, 255, 255), character, (0, 0), 1.0, world)

    assert build("survivor").max_speed == pytest.approx(BASE_MAX_SPEED * 1.15)
    assert build("hitman").max_speed == BASE_MAX_SPEED
    old = build("man_old")
    assert old.max_hp == old.hp == PLAYER_MAX_HP + 30
    assert build("hitman").max_hp == PLAYER_MAX_HP


def test_a_perk_bonus_on_max_hp_stays_after_buying_more_health(assets):
    player, _world = make_player(assets)
    player.character = "man_old"

    player.set_upgrades((0, 0, 0, 1, 0, 0))

    assert player.max_hp == PLAYER_MAX_HP + 25 + 30


# ── the shop panel ───────────────────────────────────────────────────────────


def test_an_owned_weapon_row_says_owned_and_its_button_is_disabled():
    pygame.font.init()
    shop = ShopPanel((1920, 1080), SHOP_ITEMS, touch=False, top=150)

    shop.refresh(1000, NONE)
    assert shop._buy_buttons["shotgun"].enabled
    assert shop._buy_buttons["shotgun"]._text == "BUY  200"

    shop.refresh(1000, BOTH_GUNS)
    for gun in SHOP_ONE_TIME:
        assert not shop._buy_buttons[gun].enabled
        assert shop._buy_buttons[gun]._text == "Owned"
    assert shop._buy_buttons["damage"].enabled  # upgrades stay buyable


# ── the offline match ────────────────────────────────────────────────────────


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.OFFLINE
    game.lobby.set_player("Tester", "woman_green")
    game.lobby.create_room(DEFAULT_MAP)
    scene = game.gameplay
    assert isinstance(scene, GameplayScene)
    return game, scene


def _key(scene, key):
    scene.handle_event(pygame.event.Event(pygame.KEYDOWN, key=key))


def _wheel(scene, y):
    scene.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=y))


def _break_with_coins(scene, coins):
    scene.set_wave(1, 20_000)
    scene._room.waves.wave, scene._room.waves.break_left_ms = 1, 20_000
    me = scene._info.id
    scene._room.economy.earn(me, coins)
    scene.set_coins(scene._room.economy.balance(me))


def test_buying_a_gun_equips_it_at_once_and_the_hud_names_it(offline):
    _game, scene = offline
    _break_with_coins(scene, 1000)

    scene.buy("machine_gun")

    assert scene.player.weapon == "machine_gun"
    assert scene.coins == 1000 - 150
    assert scene._shop.message == "Bought: Machine gun"
    scene.draw()  # the HUD label draws


def test_keys_pick_owned_guns_and_skip_unowned_ones(offline):
    _game, scene = offline
    _key(scene, pygame.K_3)
    assert scene.player.weapon == "pistol"  # not bought: nothing happens
    _break_with_coins(scene, 1000)
    scene.buy("shotgun")
    assert scene.player.weapon == "shotgun"

    _key(scene, pygame.K_2)  # the machine gun is not owned
    assert scene.player.weapon == "shotgun"
    _key(scene, pygame.K_1)
    assert scene.player.weapon == "pistol"
    _key(scene, pygame.K_3)
    assert scene.player.weapon == "shotgun"


def test_number_keys_buy_while_the_shop_is_open_and_do_not_switch(offline):
    _game, scene = offline
    _break_with_coins(scene, 1000)
    scene.open_shop()

    _key(scene, pygame.K_5)  # the fifth row: the machine gun

    assert scene.player.weapon == "machine_gun"
    _key(scene, pygame.K_1)  # the first row, a repair: no switch to the pistol
    assert scene.player.weapon == "machine_gun"


def test_the_wheel_cycles_through_owned_guns_only(offline, monkeypatch):
    _game, scene = offline
    _break_with_coins(scene, 1000)
    scene.buy("shotgun")
    assert scene.player.weapon == "shotgun"
    ticks = [10_000]
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: ticks[0])

    def turn(y):
        ticks[0] += 1000  # well apart: no debounce here
        _wheel(scene, y)

    turn(1)  # pistol and shotgun are owned: wraps to the pistol
    assert scene.player.weapon == "pistol"
    turn(1)
    assert scene.player.weapon == "shotgun"
    turn(-1)
    assert scene.player.weapon == "pistol"
    turn(-1)  # the other way round wraps too
    assert scene.player.weapon == "shotgun"


def test_with_only_the_pistol_the_wheel_changes_nothing(offline):
    _game, scene = offline

    _wheel(scene, 1)
    _wheel(scene, -1)

    assert scene.player.weapon == "pistol"


def test_the_weapon_survives_death_and_respawn_and_a_new_match_resets_it(offline):
    game, scene = offline
    _break_with_coins(scene, 1000)
    scene.buy("machine_gun")
    scene.player.lose_hp(10_000)
    assert not scene.player.alive

    scene._respawn_remaining_ms = lambda: 0
    scene._respawn()

    assert scene.player.alive and scene.player.weapon == "machine_gun"
    assert scene.player.bullet_damage == economy.bullet_damage(
        scene._room.economy.counts(scene._info.id), "machine_gun", "woman_green"
    )
    game.lobby.create_room(DEFAULT_MAP)  # a new match
    fresh = game.gameplay
    assert fresh is not scene
    assert fresh.player.weapon == "pistol"
    assert fresh._room.economy.counts(fresh._info.id) == NONE


def test_the_touch_button_cycles_the_owned_guns():
    from gameplay.controls import TouchControls
    from test_controls import SIZE, _FakeAssets

    controls = TouchControls(SIZE, _FakeAssets())
    assert not controls.take_weapon_request()

    controls.handle_event(
        pygame.event.Event(
            pygame.MOUSEBUTTONDOWN,
            button=1,
            pos=tuple(controls._weapon_center),
        )
    )

    assert controls.take_weapon_request()
    assert not controls.take_weapon_request()  # once per press
    assert not controls.is_firing()  # the press was the weapon button's, not fire's


# ── online: the server's checks ──────────────────────────────────────────────


def _weapon_of(conn):
    message = conn.last_with(Command.WEAPON)
    return None if message is None else message["value"]


def test_buying_a_gun_online_tells_the_whole_room_what_is_in_hand():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.economy.earn(_id(gs, guest), 500)

    gs._on_message(guest, {"command": "!BUY", "value": "machine_gun"})

    for conn in (host, guest):
        assert _weapon_of(conn) == [_id(gs, guest), "machine_gun"]
    assert room.economy.weapon(_id(gs, guest)) == "machine_gun"
    assert room.economy.weapon(_id(gs, host)) == "pistol"


def test_a_refused_gun_purchase_changes_no_weapon():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.economy.earn(_id(gs, guest), 100)

    gs._on_message(guest, {"command": "!BUY", "value": "shotgun"})

    assert guest.last_with(Command.PURCHASE_RESULT)["value"] == ["shotgun", "coins"]
    assert _weapon_of(host) is None and _weapon_of(guest) is None


def test_the_server_only_equips_an_owned_weapon_and_corrects_the_sender():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.economy.earn(_id(gs, guest), 500)
    gs._on_message(guest, {"command": "!BUY", "value": "shotgun"})
    for conn in (host, guest):
        conn.sent.clear()

    gs._on_message(guest, {"command": "!SET_WEAPON", "value": "pistol"})
    assert _weapon_of(host) == _weapon_of(guest) == [_id(gs, guest), "pistol"]
    for conn in (host, guest):
        conn.sent.clear()

    gs._on_message(
        guest, {"command": "!SET_WEAPON", "value": "machine_gun"}
    )  # not owned
    gs._on_message(guest, {"command": "!SET_WEAPON", "value": "bazooka"})  # unknown

    assert room.economy.weapon(_id(gs, guest)) == "pistol"
    assert _weapon_of(host) is None  # nobody else hears of a refused switch
    assert _weapon_of(guest) == [_id(gs, guest), "pistol"]  # the sender is told


def test_a_hit_is_cut_to_what_the_shooters_weapon_allows():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)  # robots: no damage perk
    _in_break(room)
    room.economy.earn(_id(gs, host), 500)
    gs._on_message(host, {"command": "!BUY", "value": "shotgun"})
    room.waves.break_left_ms = 0
    mob = _zombie(gs, room, hp=1000)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert mob.hp == 1000 - 5  # a pellet does 50%, whatever the client claims

    gs._on_message(host, {"command": "!SET_WEAPON", "value": "pistol"})
    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 999)})

    assert mob.hp == 1000 - 5 - 10


def test_a_perk_raises_the_damage_the_server_accepts():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    gs._players_by_connection[host].set_character_name("hitman")
    mob = _zombie(gs, room, hp=1000)

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 999)})

    assert mob.hp == 1000 - 12  # +15% of 10, rounded


def test_a_player_who_joins_late_is_told_every_weapon_in_hand():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _in_break(room)
    room.economy.earn(_id(gs, host), 500)
    gs._on_message(host, {"command": "!BUY", "value": "machine_gun"})
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    late.sent.clear()

    gs._on_message(late, {"command": "!JOIN_GAME", "value": None})

    seen = {
        m["value"][0]: m["value"][1]
        for m in late.sent
        if m["command"] == Command.WEAPON
    }
    assert seen[_id(gs, host)] == "machine_gun"
    assert seen[_id(gs, guest)] == "pistol"


def test_a_switch_outside_a_match_is_ignored():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    room.started = False

    gs._on_message(host, {"command": "!SET_WEAPON", "value": "pistol"})

    assert _weapon_of(host) is None


def test_room_reset_match_returns_every_weapon_to_the_pistol():
    room = Room(1, "x", {1: (0.0, 0.0)}, False)
    room.economy.earn(1, 500)
    assert room.economy.spend(1, "shotgun")

    room.reset_match()

    assert room.economy.weapon(1) == "pistol"


# ── review fixes: the shop fits the window, gray poses are pinned, the wheel is debounced ──


def _match_at(size, monkeypatch):
    """An offline match on a canvas of `size` (a bigger fake screen, as scripts/capture_readme.py)."""
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    display = game.display
    display.fullscreen_size = (3 * size[0] // 2, 3 * size[1] // 2)
    display.fullscreen_width, display.fullscreen_height = display.fullscreen_size
    game.set_resolution(size)
    game.set_windowed()
    assert tuple(game.size) == size
    game.mode = Mode.OFFLINE
    game.lobby.set_player("Tester", "woman_green")
    game.lobby.create_room(DEFAULT_MAP)
    scene = game.gameplay
    assert isinstance(scene, GameplayScene)
    return scene


@pytest.mark.parametrize("size", [(960, 540), (1280, 720), (1920, 1080)])
def test_the_whole_shop_panel_is_on_screen_clear_of_the_hud_and_readable(
    size, monkeypatch
):
    scene = _match_at(size, monkeypatch)
    shop, (w, h) = scene._shop, size
    assert len(shop.items) == len(SHOP_ITEMS)  # the Outpost has a base: every row

    # The HUD's text as _draw_hud draws it, the build hint line included (desktop).
    x, y = scene._coin_pos
    coins = scene._coin_font.render("9999", True, (0, 0, 0))
    gun = scene._wave_note_font.render("Machine gun", True, (0, 0, 0))
    hints = []
    for _ in range(2):  # build mode off, then on: the longer line is the one to clear
        hints.append(scene._wave_note_font.render(scene._build_hint(), True, (0, 0, 0)))
        scene.toggle_build()
    scene.leave_build()
    line = max(hints, key=lambda hint: hint.get_width())
    coin_line = pygame.Rect(
        x, y, coins.get_width() + gun.get_width() + 70, coins.get_height()
    )
    barricade_line = pygame.Rect(
        x, y + coins.get_height() + 8, line.get_width(), line.get_height()
    )
    for text in (coin_line, barricade_line):
        assert not shop.rect.colliderect(text)
        assert not shop.open_button.rect.colliderect(text)  # nor the SHOP button

    assert pygame.Rect(0, 0, w, h).contains(shop.rect)
    buttons = [*shop._buy_buttons.values(), shop._close_button]
    for (
        button
    ) in buttons:  # every button, the footer's CLOSE included, lies in the panel
        assert shop.rect.contains(button.rect)
        assert button.rect.height >= 38  # a button you can click
    rows = sorted(b.rect.centery for b in buttons)
    assert all(b - a >= shop._row_h - 1 for a, b in zip(rows, rows[1:]))  # no overlap
    # a row's name and its effect line fit under each other inside the row
    assert (
        shop._name_font.get_height() + shop._text_font.get_height() + shop._row_h // 6
        <= shop._row_h
    )


def test_a_gray_pose_is_made_once_and_never_freed(assets):
    from gameplay.player import _GRAY_IMAGES

    first, _ = make_player(assets)
    second, _ = make_player(assets)
    first.set_alive(False)
    gray = first.image
    color = first._color_image
    assert (
        _GRAY_IMAGES[id(color)][0] is color
    )  # the color image is held with its gray one

    second.set_alive(False)
    assert second.image is gray  # shared, not rebuilt per player
    first.set_weapon("machine_gun")
    first.set_weapon("pistol")
    assert first.image is gray and not first.alive  # back to the same gray surface


def _wheel_scene(offline, monkeypatch):
    _game, scene = offline
    _break_with_coins(scene, 1000)
    scene.buy("shotgun")
    scene.select_weapon("pistol")
    ticks = [10_000]
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: ticks[0])
    return scene, ticks


def test_a_sideways_scroll_does_not_switch_guns(offline, monkeypatch):
    scene, _ticks = _wheel_scene(offline, monkeypatch)

    _wheel(scene, 0)

    assert scene.player.weapon == "pistol"


def test_a_flurry_of_wheel_events_is_one_step_and_later_turns_count(
    offline, monkeypatch
):
    from util.constants import WEAPON_WHEEL_DEBOUNCE_MS

    scene, ticks = _wheel_scene(offline, monkeypatch)

    for _ in range(10):  # a touchpad swipe: many events in a few milliseconds
        _wheel(scene, 1)
        ticks[0] += 5
    assert scene.player.weapon == "shotgun"  # one step, not ten

    ticks[0] += WEAPON_WHEEL_DEBOUNCE_MS
    _wheel(scene, -1)  # the sign decides the direction
    assert scene.player.weapon == "pistol"
