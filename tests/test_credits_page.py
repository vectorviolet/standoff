"""The in-game CREDITS page (the `credits` panel in config/panels.yaml): it is
reached from the main menu, scrolls with pygamine's scrolling panel, lists the
code and the engine, every asset pack of assets/SOURCES.yaml with its author and
license, and the thanks to KidsCanCode, and has a red GO BACK button."""

from pathlib import Path

import pytest
import yaml

from pygamine import PanelLoader, PanelManager, Transform, make_factory
from pygamine import make_scrolling_panel_factory, make_slider_factory
from pygamine.ui_widgets.scrolling_panel import ScrollingPanel
from ui.widgets import (
    make_ellipse_button_factory,
    make_input_factory,
    make_text_factory,
    make_triangle_button_factory,
)
from util.constants import Red

ROOT = Path(__file__).resolve().parent.parent

# The license as the in-game CREDITS page writes it.
PAGE_LICENSES = {"CC0-1.0": "CC0"}


@pytest.fixture(scope="module")
def panels() -> dict:
    return yaml.safe_load((ROOT / "config" / "panels.yaml").read_text("utf-8"))


@pytest.fixture(scope="module")
def sources() -> dict:
    return yaml.safe_load((ROOT / "assets" / "SOURCES.yaml").read_text("utf-8"))


@pytest.fixture(scope="module")
def entries(panels) -> list[str]:
    objects = panels["panels"]["credits"]["objects"]
    return [o["text"] for o in objects.values() if o.get("type") == "text"]


def test_the_main_menu_shows_the_credits_button(panels):
    button = panels["panels"]["main_menu"]["objects"]["credits"]
    assert button.get("is_active", True) is True


def test_the_page_lists_every_pack_with_its_author_and_license(sources, entries):
    for pack in sources["packs"].values():
        label = PAGE_LICENSES[pack["license"]]
        expected = f"{pack['author']}: {pack['name']} ({label})"
        assert expected in entries, pack["name"]


def test_the_page_lists_the_code_the_engine_and_the_thanks(entries):
    text = "\n".join(entries)
    for word in ("Umutcan Ekinci", "pygamine", "KidsCanCode"):
        assert word in text


def test_the_page_scrolls_every_entry(panels):
    objects = panels["panels"]["credits"]["objects"]
    scroller = objects["credits_scroller"]
    assert scroller["type"] == "scrolling_panel"
    texts = {n for n, o in objects.items() if o.get("type") == "text"}
    assert set(scroller["targets"]) == texts


def test_the_loaded_page_has_a_scroller_that_restarts(assets):
    manager = PanelManager(starting_tab="main_menu")
    loader = PanelLoader(manager, Transform((0, 0), (1920, 1080)), assets)
    loader.authored_size = (1920, 1080)
    loader.register("object", make_factory(assets), default=True)
    loader.register("text", make_text_factory())
    loader.register("ellipse_button", make_ellipse_button_factory())
    loader.register("triangle_button", make_triangle_button_factory())
    loader.register("input", make_input_factory())
    loader.register("slider", make_slider_factory(assets))
    loader.register("scrolling_panel", make_scrolling_panel_factory(assets))
    loader.load("config/panels.yaml")

    page = manager["credits"]
    scroller = page["credits_scroller"]
    assert isinstance(scroller, ScrollingPanel)
    assert "credits_h0" not in page  # the scroller owns its entries
    # The shared `pill` template is red by default, like the other BACK buttons.
    assert page["back"]._normal_color == Red
    assert page["back"]._text == "GO BACK"
    start = scroller._offset
    scroller._offset -= 100
    scroller.reset()
    assert scroller._offset == start
    assert page["back"].rect.top >= scroller.rect.bottom
    assert page["back"].rect.bottom <= page["panel_bg"].rect.bottom
