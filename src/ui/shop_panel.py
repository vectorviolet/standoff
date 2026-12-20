"""The shop between waves: a panel over the match with one row per item, the coins in
hand and a CLOSE button, plus the SHOP button that opens it.

It only shows what it is given (`refresh`) and says what the player clicked
(`handle_event`); the match decides whether a purchase happens.
"""

from __future__ import annotations

import pygame

from gameplay.economy import Counts, bought, item_price
from pygamine import PanelManager, Transform
from ui.widgets import ShapeButton
from util.constants import (
    SHOP_DAMAGE_STEP,
    BARRICADE_HP,
    SHOP_CONSUMABLES,
    SHOP_FIRE_RATE_STEP,
    SHOP_ITEMS,
    SHOP_MAX_HP_STEP,
    SHOP_ONE_TIME,
    SHOP_REPAIR_HP,
    WEAPONS,
    Gray,
    Green,
    Red,
    White,
    Yellow,
)

# The panel starts this fraction of the window down (under the HUD's base bar and wave line) and
# ends this many pixels above the bottom edge.
SHOP_TOP_FRACTION = 0.14
SHOP_BOTTOM_MARGIN = 12

CLOSE = (
    "close"  # what handle_event returns for the CLOSE button (an item name otherwise)
)
OPEN = "open"  # ... and for the SHOP button

NAMES = {
    "repair": "Repair base",
    "damage": "Weapon damage",
    "fire_rate": "Fire rate",
    "max_hp": "Max HP",
    "barricade": "Barricade",
    "machine_gun": WEAPONS["machine_gun"].label,
    "shotgun": WEAPONS["shotgun"].label,
}
EFFECTS = {
    "repair": f"+{SHOP_REPAIR_HP} base HP",
    "damage": f"+{round(SHOP_DAMAGE_STEP * 100)}% damage per shot",
    "fire_rate": f"+{round(SHOP_FIRE_RATE_STEP * 100)}% shots per second",
    "max_hp": f"+{SHOP_MAX_HP_STEP} max HP and heal to full",
    "barricade": f"E places it where you aim ({BARRICADE_HP} HP)",
    "machine_gun": f"{WEAPONS['machine_gun'].rate:g}x fire rate, "
    f"{round(WEAPONS['machine_gun'].damage * 100)}% damage",
    "shotgun": f"{WEAPONS['shotgun'].pellets} pellets at "
    f"{round(WEAPONS['shotgun'].damage * 100)}%, short range",
}
# What a refused purchase says (PURCHASE_RESULT's reason).
REFUSALS = {
    "coins": "Not enough coins",
    "break": "The shop is open between waves",
    "full": "The base is already whole",
    "unavailable": "Not on this map",
    "owned": "You already own it",
    "unknown": "No such item",
}


class ShopPanel:
    def __init__(
        self, size: tuple[int, int], items: tuple[str, ...], touch: bool
    ) -> None:
        assert items and set(items) <= set(SHOP_ITEMS)
        self.items = items
        w, h = size
        screen = Transform((0, 0), size)
        rows = len(items) + 2  # the title row, the items, the footer
        # Below the HUD (the base bar, the wave line) down to the bottom edge, at any size.
        top = round(h * SHOP_TOP_FRACTION)
        row_h = min(h // 10, (h - top - SHOP_BOTTOM_MARGIN) // rows)
        self.rect = pygame.Rect(0, top, min(720, w - 40), rows * row_h)
        self.rect.centerx = w // 2
        self._row_h = row_h
        self._title_font = pygame.font.Font(None, max(26, row_h * 2 // 3))
        self._name_font = pygame.font.Font(None, max(20, row_h * 2 // 5))
        self._text_font = pygame.font.Font(None, max(15, row_h // 3))
        self._wash = pygame.Surface(self.rect.size, pygame.SRCALPHA)
        pygame.draw.rect(
            self._wash, (0, 0, 0, 225), self._wash.get_rect(), border_radius=14
        )
        pygame.draw.rect(
            self._wash, (255, 255, 255, 120), self._wash.get_rect(), 2, border_radius=14
        )

        self.coins = 0
        self.counts: Counts = (0,) * len(SHOP_ITEMS)
        self.message = ""
        self.message_color = White

        self._panel = PanelManager(starting_tab="shop")
        self._buy_buttons: dict[str, ShapeButton] = {}
        btn_w, btn_h = max(150, row_h * 2), min(max(44, row_h * 3 // 4), row_h - 4)
        right = self.rect.right - 20
        for i, item in enumerate(items):
            top = self.rect.top + (i + 1) * row_h + (row_h - btn_h) // 2
            button = ShapeButton(
                screen,
                (right - btn_w, top),
                (btn_w, btn_h),
                normal_color=Green,
                hover_color=Red,
                text_size=max(26, btn_h * 2 // 3),
                text="BUY",
            )
            self._buy_buttons[item] = button
            self._panel.add_object("shop", f"buy_{item}", button)
        close_h = btn_h
        self._close_button = ShapeButton(
            screen,
            (right - btn_w, self.rect.bottom - row_h + (row_h - close_h) // 2),
            (btn_w, close_h),
            normal_color=Green,
            hover_color=Red,
            text="CLOSE (B)" if not touch else "CLOSE",
            text_size=max(26, close_h * 2 // 3),
        )
        self._panel.add_object("shop", "close", self._close_button)

        # The SHOP button: below the wave text at the top center, bigger to tap on a phone.
        open_w, open_h = (260, 70) if touch else (200, 52)
        self.open_button = ShapeButton(
            screen,
            ((w - open_w) // 2, 0),  # the scene moves it under the wave text
            (open_w, open_h),
            normal_color=Green,
            hover_color=Red,
            text="SHOP" if touch else "SHOP (B)",
            text_size=max(28, open_h * 3 // 5),
        )
        self._open_panel = PanelManager(starting_tab="open")
        self._open_panel.add_object("open", "shop", self.open_button)
        self.refresh(0, self.counts)

    def place_open_button(self, top: int) -> None:
        self.open_button.rect.y = top

    def refresh(self, coins: int, counts: Counts, core_full: bool = False) -> None:
        """Show these coins and purchase counts: every BUY button says its price and is
        grayed when it can't be paid (or the base is whole)."""
        self.coins, self.counts = coins, counts
        for item, button in self._buy_buttons.items():
            price = item_price(item, bought(counts, item))
            owned = item in SHOP_ONE_TIME and bought(counts, item) > 0
            button.set_label("Owned" if owned else f"BUY  {price}")
            button.set_enabled(
                not owned and coins >= price and not (item == "repair" and core_full)
            )

    def handle_event(self, event, mouse, open_shop: bool) -> str | None:
        """Feed an event. Returns CLOSE, an item's name (a BUY click), or None. With the shop
        shut (`open_shop` False) only the SHOP button listens, and it returns OPEN."""
        if not open_shop:
            self._open_panel.handle_event(event, mouse)
            return OPEN if self.open_button.is_clicked(event, mouse) else None
        self._panel.handle_event(event, mouse)
        for item, button in self._buy_buttons.items():
            if button.is_clicked(event, mouse):
                return item
        if self._close_button.is_clicked(event, mouse):
            return CLOSE
        return None

    def covers(self, pos, open_shop: bool) -> bool:
        """Whether a click at `pos` lands on the shop (so the gun must not fire)."""
        if open_shop:
            return self.rect.collidepoint(pos)
        return self.open_button.rect.collidepoint(pos)

    def set_message(self, text: str, ok: bool) -> None:
        self.message, self.message_color = text, Green if ok else Red

    def draw(self, window) -> None:
        window.blit(self._wash, self.rect.topleft)
        pad = 20
        title = self._title_font.render("SHOP", True, White)
        window.blit(
            title,
            title.get_rect(
                midleft=(self.rect.left + pad, self.rect.top + self._row_h // 2)
            ),
        )
        coins = self._title_font.render(f"{self.coins} coins", True, Yellow)
        window.blit(
            coins,
            coins.get_rect(
                midright=(self.rect.right - pad, self.rect.top + self._row_h // 2)
            ),
        )
        for i, item in enumerate(self.items):
            top = self.rect.top + (i + 1) * self._row_h
            pygame.draw.line(
                window, Gray, (self.rect.left + pad, top), (self.rect.right - pad, top)
            )
            name = self._name_font.render(f"{i + 1}  {NAMES[item]}", True, White)
            name_top = top + self._row_h // 6
            window.blit(name, (self.rect.left + pad, name_top))
            if item not in SHOP_ONE_TIME:  # a weapon's button says "Owned" itself
                word = "carrying" if item in SHOP_CONSUMABLES else "bought"
                owned = self._text_font.render(
                    f"{word} {bought(self.counts, item)}", True, Gray
                )
                window.blit(
                    owned,
                    owned.get_rect(
                        midleft=(
                            self.rect.left + pad + name.get_width() + 16,
                            name.get_rect(topleft=(0, name_top)).centery,
                        )
                    ),
                )
            text = self._text_font.render(EFFECTS[item], True, Gray)
            window.blit(text, (self.rect.left + pad, name_top + name.get_height() + 2))
        if self.message:
            line = self._text_font.render(self.message, True, self.message_color)
            window.blit(
                line,
                line.get_rect(
                    midleft=(self.rect.left + pad, self.rect.bottom - self._row_h // 2)
                ),
            )
        self._panel.draw(window)

    def draw_open_button(self, window) -> None:
        self._open_panel.draw(window)
