"""Coins and the shop's rules: who has how many coins, what each item costs, and what a
player has bought. No pygame, no sockets: `net.room.Room` owns one per match and applies the
rest of a purchase (the base's repair)."""

from __future__ import annotations

import threading

from util.constants import (
    BULLET_DAMAGE,
    PLAYER_MAX_HP,
    SHARED_PURSE,
    SHOP_BASE_PRICE,
    SHOP_CONSUMABLES,
    SHOP_DAMAGE_STEP,
    SHOP_FIRE_RATE_STEP,
    SHOP_ITEMS,
    SHOP_MAX_HP_STEP,
    SHOP_PRICE_GROWTH,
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


def damage_scale(counts: Counts) -> float:
    return 1 + SHOP_DAMAGE_STEP * bought(counts, "damage")


def fire_rate_scale(counts: Counts) -> float:
    return 1 + SHOP_FIRE_RATE_STEP * bought(counts, "fire_rate")


def bullet_damage(counts: Counts) -> int:
    """The HP one bullet of a player with these purchases takes off a zombie."""
    return round(BULLET_DAMAGE * damage_scale(counts))


def max_hp(counts: Counts) -> int:
    return PLAYER_MAX_HP + SHOP_MAX_HP_STEP * bought(counts, "max_hp")


class Economy:
    """The coins and purchase counts of one match. Thread-safe: online, kills and
    purchases arrive on each player's own connection thread."""

    def __init__(self, shared_purse: bool = SHARED_PURSE) -> None:
        self.shared_purse = shared_purse
        self._lock = threading.Lock()
        self._coins: dict[int, int] = {}  # purse key -> coins
        self._counts: dict[int, Counts] = {}  # player id -> purchases

    def purse_key(self, player_id: int) -> int:
        """Whose purse a player's coins are in: their own, or the room's one (0)."""
        return 0 if self.shared_purse else player_id

    def balance(self, player_id: int) -> int:
        return self._coins.get(self.purse_key(player_id), 0)

    def counts(self, player_id: int) -> Counts:
        return self._counts.get(player_id, NO_PURCHASES)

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
        one, for a consumable).
        False (nothing changed) when it can't."""
        key = self.purse_key(player_id)
        with self._lock:
            price = item_price(item, bought(self.counts(player_id), item))
            if self._coins.get(key, 0) < price:
                return False
            self._coins[key] -= price
            counts = list(self.counts(player_id))
            counts[SHOP_ITEMS.index(item)] += 1
            self._counts[player_id] = tuple(counts)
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
        """A fresh match: no coins, no purchases."""
        with self._lock:
            self._coins.clear()
            self._counts.clear()
