"""Coins and the shop's rules: who has how many coins, what each item costs, and what a
player has bought. No pygame, no sockets: `net.room.Room` owns one per match and applies the
rest of a purchase (the base's repair)."""

from __future__ import annotations

import threading

from util.constants import (
    BULLET_DAMAGE,
    CHARACTER_PERKS,
    DEFAULT_WEAPON,
    PLAYER_MAX_HP,
    SHARED_PURSE,
    SHOP_BASE_PRICE,
    SHOP_CONSUMABLES,
    SHOP_DAMAGE_STEP,
    SHOP_FIRE_RATE_STEP,
    SHOP_ITEMS,
    SHOP_MAX_HP_STEP,
    SHOP_ONE_TIME,
    SHOP_PRICE_GROWTH,
    SHOOT_RATE,
    WEAPON_ORDER,
    WEAPONS,
)

# Purchases of each of SHOP_ITEMS, in that order. For a consumable (SHOP_CONSUMABLES) the number
# is how many the player carries now rather than how many they bought: a purchase adds one and
# `Economy.use` takes one.
Counts = tuple[int, ...]
NO_PURCHASES: Counts = (0,) * len(SHOP_ITEMS)


def item_price(item: str, bought: int) -> int:
    """What `item` costs a player who has bought it `bought` times already (a consumable
    always costs its base price: what the player carries says nothing about the price)."""
    if item in SHOP_CONSUMABLES:
        return SHOP_BASE_PRICE[item]
    return round(SHOP_BASE_PRICE[item] * (1 + SHOP_PRICE_GROWTH * bought))


def bought(counts: Counts, item: str) -> int:
    """The purchases of `item`; for a consumable, how many are carried."""
    return counts[SHOP_ITEMS.index(item)]


def perk_bonus(character: str, stat: str) -> float:
    """What the character's perk adds to `stat` (0.15 is +15%; 30 is +30 max HP), 0 when the
    perk is another one."""
    perk = CHARACTER_PERKS[character]
    return perk.amount if perk.stat == stat else 0


def damage_scale(counts: Counts) -> float:
    return 1 + SHOP_DAMAGE_STEP * bought(counts, "damage")


def fire_rate_scale(counts: Counts) -> float:
    return 1 + SHOP_FIRE_RATE_STEP * bought(counts, "fire_rate")


def owned_weapons(counts: Counts) -> list[str]:
    """The weapons these purchases give, in WEAPON_ORDER (the pistol is always one)."""
    return [
        weapon
        for weapon in WEAPON_ORDER
        if weapon == DEFAULT_WEAPON or bought(counts, weapon) > 0
    ]


def bullet_damage(counts: Counts, weapon: str, character: str) -> int:
    """The HP one bullet of `weapon` takes off a zombie when its owner (playing `character`)
    has these purchases: the weapon's share of the base damage, scaled by the shop's damage
    upgrades and the character's perk."""
    scale = damage_scale(counts) + perk_bonus(character, "damage")
    return max(1, round(BULLET_DAMAGE * WEAPONS[weapon].damage * scale))


def shoot_interval_ms(counts: Counts, weapon: str, character: str) -> float:
    """The milliseconds between two shots of `weapon`."""
    rate = fire_rate_scale(counts) + perk_bonus(character, "fire_rate")
    return SHOOT_RATE / (WEAPONS[weapon].rate * rate)


def speed_scale(character: str) -> float:
    """The character's speed relative to the base one."""
    return 1 + perk_bonus(character, "speed")


def max_hp(counts: Counts, character: str) -> int:
    return round(
        PLAYER_MAX_HP
        + SHOP_MAX_HP_STEP * bought(counts, "max_hp")
        + perk_bonus(character, "max_hp")
    )


class Economy:
    """The coins and purchase counts of one match. Thread-safe: online, kills and
    purchases arrive on each player's own connection thread."""

    def __init__(self, shared_purse: bool = SHARED_PURSE) -> None:
        self.shared_purse = shared_purse
        self._lock = threading.Lock()
        self._coins: dict[int, int] = {}  # purse key -> coins
        self._counts: dict[int, Counts] = {}  # player id -> purchases
        self._weapons: dict[int, str] = {}  # player id -> the weapon in hand

    def purse_key(self, player_id: int) -> int:
        """Whose purse a player's coins are in: their own, or the room's one (0)."""
        return 0 if self.shared_purse else player_id

    def balance(self, player_id: int) -> int:
        return self._coins.get(self.purse_key(player_id), 0)

    def counts(self, player_id: int) -> Counts:
        return self._counts.get(player_id, NO_PURCHASES)

    def weapon(self, player_id: int) -> str:
        """The weapon the player holds (the pistol until they pick another)."""
        return self._weapons.get(player_id, DEFAULT_WEAPON)

    def equip(self, player_id: int, weapon: str) -> bool:
        """Take `weapon` in hand. False (nothing changed) when it is not a weapon the player
        owns."""
        with self._lock:
            if weapon not in owned_weapons(self.counts(player_id)):
                return False
            self._weapons[player_id] = weapon
            return True

    def price(self, player_id: int, item: str) -> int:
        return item_price(item, bought(self.counts(player_id), item))

    def earn(self, player_id: int, amount: int) -> int:
        """Pay `amount` coins into the player's purse; returns the new balance."""
        key = self.purse_key(player_id)
        with self._lock:
            self._coins[key] = self._coins.get(key, 0) + amount
            return self._coins[key]

    def spend(self, player_id: int, item: str) -> bool:
        """Buy `item` if the purse can pay: take the price and count the purchase (a carried
        one, for a consumable). A weapon is bought once and goes into the buyer's hand.
        False (nothing changed) when it can't."""
        key = self.purse_key(player_id)
        with self._lock:
            owned = bought(self.counts(player_id), item)
            if item in SHOP_ONE_TIME and owned > 0:
                return False
            price = item_price(item, owned)
            if self._coins.get(key, 0) < price:
                return False
            self._coins[key] -= price
            counts = list(self.counts(player_id))
            counts[SHOP_ITEMS.index(item)] += 1
            self._counts[player_id] = tuple(counts)
            if item in SHOP_ONE_TIME:
                self._weapons[player_id] = item
            return True

    def use(self, player_id: int, item: str) -> bool:
        """Use up one carried `item` (a consumable). False (nothing changed) when the player
        carries none."""
        assert item in SHOP_CONSUMABLES, f"{item!r} is not used up"
        with self._lock:
            counts = list(self.counts(player_id))
            index = SHOP_ITEMS.index(item)
            if counts[index] <= 0:
                return False
            counts[index] -= 1
            self._counts[player_id] = tuple(counts)
            return True

    def reset(self) -> None:
        """A fresh match: no coins, no purchases, every weapon back to the pistol."""
        with self._lock:
            self._coins.clear()
            self._counts.clear()
            self._weapons.clear()
