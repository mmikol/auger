"""The kit's dividers (js/ui/splitter.js), which every pane of the workspace is built on, on a test page: they
drag, stop at their smallest and largest size, go back with a double click, move with the arrow keys, hide and
come back, and remember all of it over a reload. A browser that keeps nothing still drags."""

from __future__ import annotations

from pathlib import Path

SIDE = ".kit-panes > .ui-pane-handle"          # a pane on the left, its divider to its right
UNDER = ".kit-panes-main > .ui-pane-handle"    # a pane at the bottom, its divider above it


PAGE = Path(__file__).with_name("pages") / "panes.html"  # a test page: the app ships no demo pages


def kit(page, app) -> None:
    """The test page, served at /dev/panes.html of the test server so its ../js and ../css imports are the app's."""
    url = f"{app.base}/dev/panes.html"
    if not getattr(page, "_panes_routed", False):
        page.route(url, lambda route: route.fulfill(body=PAGE.read_text(encoding="utf-8"), content_type="text/html"))
        page._panes_routed = True
    page.goto(url)
    page.wait_for_selector(SIDE)
    page.locator(".kit-panes").scroll_into_view_if_needed()


def width(page) -> float:
    return page.locator("#kit-left").bounding_box()["width"]


def height(page) -> float:
    return page.locator("#kit-under").bounding_box()["height"]


def drag(page, handle: str, dx: int = 0, dy: int = 0) -> None:
    """Press the divider away from its middle (where the hide tab sits), move, let go."""
    at = page.locator(handle).bounding_box()
    wide = at["width"] > at["height"]
    x = at["x"] + (at["width"] / 4 if wide else at["width"] / 2)
    y = at["y"] + (at["height"] / 2 if wide else at["height"] / 4)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y + dy / 2)
    page.mouse.move(x + dx, y + dy)
    page.mouse.up()


def test_a_divider_drags_between_its_smallest_and_largest_size_and_resets(app, page):
    kit(page, app)
    assert width(page) == 150 and height(page) == 96
    drag(page, SIDE, dx=60)
    assert width(page) == 210
    drag(page, SIDE, dx=400)
    assert width(page) == 260
    drag(page, SIDE, dx=-900)
    assert width(page) == 96
    page.locator(SIDE).dblclick(position={"x": 0, "y": 20})
    assert width(page) == 150

    # the pane under the grid grows upward, and its divider is the other way round
    drag(page, UNDER, dy=-40)
    assert height(page) == 136
    drag(page, UNDER, dy=-400)
    assert height(page) == 180
    drag(page, UNDER, dy=400)
    assert height(page) == 48
    # a press that does not move changes nothing
    drag(page, UNDER)
    assert height(page) == 48


def test_a_divider_moves_with_the_keys_and_says_where_it_is(app, page):
    kit(page, app)
    handle = page.locator(SIDE)
    handle.focus()
    assert [handle.get_attribute(name) for name in ("role", "aria-valuenow", "aria-valuemin", "aria-valuemax")] == ["separator", "150", "96", "260"]
    page.keyboard.press("ArrowRight")
    assert width(page) == 166
    page.keyboard.press("Shift+ArrowRight")
    assert width(page) == 230
    page.keyboard.press("ArrowLeft")
    assert width(page) == 214 and handle.get_attribute("aria-valuenow") == "214"
    page.keyboard.press("Home")
    assert width(page) == 96
    page.keyboard.press("End")
    assert width(page) == 260

    under = page.locator(UNDER)
    under.focus()
    page.keyboard.press("ArrowUp")
    assert height(page) == 112
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    assert height(page) == 80
    # Enter hides the pane and brings it back
    page.keyboard.press("Enter")
    page.wait_for_selector("#kit-under", state="detached")
    page.keyboard.press("ArrowUp")
    assert page.locator("#kit-under").count() == 0
    page.keyboard.press("Enter")
    assert height(page) == 80


def test_sizes_and_hidden_panes_are_remembered_over_a_reload(app, page):
    kit(page, app)
    drag(page, SIDE, dx=50)
    drag(page, UNDER, dy=-24)
    kit(page, app)
    assert width(page) == 200 and height(page) == 120

    grid = page.locator(".kit-panes-main").bounding_box()["width"]
    page.get_by_role("button", name="Hide tables").click(force=True)
    page.wait_for_selector("#kit-left", state="detached")
    assert page.locator(".kit-panes-main").bounding_box()["width"] > grid + 180
    assert page.locator(SIDE).get_attribute("aria-valuenow") == "0"
    kit(page, app)
    assert page.locator("#kit-left").count() == 0 and height(page) == 120
    # one click on its strip brings it back as it was
    page.locator(SIDE).click()
    assert width(page) == 200
    assert page.evaluate("Object.keys(localStorage).filter((key) => key.startsWith('auger.split.kit')).sort()") == [
        "auger.split.kit.left", "auger.split.kit.left.collapsed", "auger.split.kit.under"]


def test_a_browser_that_keeps_nothing_still_drags(app, page):
    page.add_init_script("""
        Storage.prototype.getItem = () => { throw new Error('blocked'); };
        Storage.prototype.setItem = () => { throw new Error('blocked'); };
    """)
    kit(page, app)
    assert width(page) == 150
    drag(page, SIDE, dx=40)
    assert width(page) == 190
    page.get_by_role("button", name="Hide tables").click(force=True)
    page.wait_for_selector("#kit-left", state="detached")
    kit(page, app)
    assert width(page) == 150


def test_a_size_kept_from_a_larger_window_is_brought_within_the_limits(app, page):
    kit(page, app)
    page.evaluate("localStorage.setItem('auger.split.kit.left', '5000'); localStorage.setItem('auger.split.kit.under', 'wide')")
    kit(page, app)
    assert width(page) == 260 and height(page) == 96
