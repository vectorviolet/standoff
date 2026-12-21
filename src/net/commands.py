"""Game network protocol command names — the single source of truth.

The client (``Game.get_data``) and the server (``GameServer._on_message``) each
dispatch on these strings. Keeping them here, rather than as literals scattered
across both sides, means the two dispatchers can never silently drift apart: a
renamed command is a one-line change, and a typo is an ``AttributeError`` at
import time instead of a message that's quietly ignored on the wire.

These are this game's protocol, so they live in ``net`` (the game's network
layer), not in the game-agnostic ``pygamine`` engine.
"""

from __future__ import annotations


class Command:
    # Client -> Server (requests / actions)
    SET_PLAYER = "!SET_PLAYER"
    CREATE_ROOM = "!CREATE_ROOM"
    JOIN_ROOM = "!JOIN_ROOM"
    # Room browser: client sends with no value, server replies with the same
    # command name carrying a list of public-room summaries (see _cmd_list_rooms).
    LIST_ROOMS = "!LIST_ROOMS"
    GET_READY = "!GET_READY"
    GET_UNREADY = "!GET_UNREADY"
    # "Join Game": ready up if the match hasn't started, or drop straight into a
    # match already in progress (server replies with START_GAME + the live mobs).
    JOIN_GAME = "!JOIN_GAME"
    HIT_MOB = "!HIT_MOB"  # a client's bullet hit a mob; server owns the HP/kill
    BUY = "!BUY"  # buy a shop item (the name); the server checks and answers PURCHASE_RESULT
    # Take a weapon in hand (its name, #26). The server equips it only when the player owns it, and
    # answers with WEAPON either way (to the room when it changed, else to the sender).
    SET_WEAPON = "!SET_WEAPON"
    # Build a barricade on a tile as (column, row), sent when the player has finished building it
    # (#62, build mode); the server checks the tile is near the player, then the tile and the
    # purse (BUILD_PRICE coins), and answers PLACE_RESULT.
    PLACE_BARRICADE = "!PLACE_BARRICADE"
    # Say whether the sender is ready for the next wave (True or False), only meant in the break
    # between waves. The server starts the wave at once when every living player is ready.
    SET_WAVE_READY = "!SET_WAVE_READY"

    # Server -> Client (state pushes)
    SET_PLAYER_COUNT = "!SET_PLAYER_COUNT"
    UPDATE_ROOM = "!UPDATE_ROOM"
    SPAWN = "!SPAWN"
    UPDATE_MOBS = "!UPDATE_MOBS"  # authoritative mob positions + hp, per tick
    # Each zombie's attack state (gameplay.attack): (mob id, code, target id) for those winding
    # up or cooling down, after every UPDATE_MOBS; the target id is who a hit lands on (-1: the
    # base, nobody) or, for a wind-up on a barricade, that barricade. An older server sends none.
    MOB_ATTACKS = "!MOB_ATTACKS"
    KILL_MOB = "!KILL_MOB"  # server decided a mob died; clients remove it
    # The shared base (maps with one): its HP when it changes, and the end of the match
    # with the milliseconds it held. The server owns both.
    BASE_HP = "!BASE_HP"
    GAME_OVER = "!GAME_OVER"
    # The wave loop, all owned by the server: the wave number with the break's milliseconds
    # left (0 while it is fought), the receiver's coins (the shooter's, or the room's with a
    # shared purse), a player's purchase counts (to the whole room: they change what the
    # player's gun and health are), and the answer to a BUY.
    WAVE = "!WAVE"
    COINS = "!COINS"
    UPGRADES = "!UPGRADES"
    PURCHASE_RESULT = "!PURCHASE_RESULT"
    # How many of the room's living players are ready to skip the break, as (ready, living); sent
    # to the room when either changes, to a late joiner, and (0, 0) once the break is over.
    WAVE_READY = "!WAVE_READY"
    # The weapon in a player's hand as (player id, weapon name), to the whole room: after a
    # purchase of a weapon, a SET_WEAPON, and to a late joiner for each player. It decides the
    # damage the server accepts from the player's hits and the pose everyone draws.
    WEAPON = "!WEAPON"
    # The barricades (#49), all owned by the server: the room's complete list as (id, column,
    # row, hp), sent whenever it changes (placed, hit, broken, match reset) and to a late
    # joiner; and the answer to a PLACE_BARRICADE ("" when built, else the reason).
    BARRICADES = "!BARRICADES"
    PLACE_RESULT = "!PLACE_RESULT"

    # Bidirectional (sent by one side, relayed/echoed by the other)
    LEAVE_ROOM = "!LEAVE_ROOM"
    START_GAME = "!START_GAME"
    SHOOT = "!SHOOT"
    UPDATE_PLAYER = "!UPDATE_PLAYER"
    DISCONNECT = "!DISCONNECT"
