from conftest import HELD, PASSWORD, USERNAME, log_in
from playwright.sync_api import expect
from test_tracks import new_track, status

from app import users


def create_user(page, name):
    page.get_by_role("link", name="Users").click()
    page.get_by_role("button", name="New user").click()
    page.locator("dialog").get_by_label("Username").fill(name)
    page.get_by_role("button", name="Create user").click()
    expect(page.get_by_text("User created")).to_be_visible()
    return page.get_by_label("Set-password link").input_value()


def test_invite_and_delete(page, new_page):
    link = create_user(page, "alice")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    copy = page.locator(".copy-btn")
    copy.click()
    expect(copy).to_have_class("primary copy-btn copied")
    assert page.evaluate("navigator.clipboard.readText()") == link
    expect(copy).to_have_class("primary copy-btn")  # says "Copy" again after a moment

    page.keyboard.press("Escape")  # however it's closed, the list is brought up to date
    alice_row = page.locator("tbody tr", has_text="alice")
    expect(alice_row).to_contain_text("Hasn't set a password yet")

    alice = new_page()
    alice.goto(link)
    alice.get_by_label("New password").fill("alicealice")
    alice.get_by_label("Repeat password").fill("alicealice")
    alice.get_by_role("button", name="Save and log in").click()
    expect(alice.get_by_text("No tracks yet")).to_be_visible()
    expect(alice.get_by_role("link", name="Users")).to_have_count(0)

    alice_row.get_by_role("button", name="Delete").click()
    expect(alice_row).to_have_count(0)
    alice.reload()
    expect(alice.get_by_role("heading", name="Log in")).to_be_visible()


def test_copy_without_the_clipboard_api(page):
    """As when the app is reached over plain HTTP from another computer."""
    page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    link = create_user(page, "alice")
    page.locator(".copy-btn").click()
    expect(page.locator(".copy-btn")).to_have_class("primary copy-btn copied")
    assert page.evaluate("getSelection().toString() || document.activeElement.value") == link


def test_search_and_pages(app, page):
    with app.app_context():
        for n in range(1, 13):
            users.create_invite(users.add(f"user{n:02}"))
    page.goto("/users")
    expect(page.locator("#page-range")).to_have_text("1–10 of 13")
    page.get_by_role("button", name="Next").click()
    expect(page.locator("tbody tr:visible")).to_have_count(3)
    page.get_by_role("searchbox").fill("USER1")
    expect(page.locator("tbody tr:visible")).to_have_count(3)
    page.get_by_role("searchbox").fill("nobody")
    expect(page.get_by_text("No users match")).to_be_visible()


def test_change_password_while_downloading(page, new_page, release):
    """The download's response mustn't bring the old session back."""
    track = new_track(page, HELD)
    page.get_by_role("button", name="Password", exact=True).click()
    dialog = page.locator("dialog")
    for current, message in (("wrong", "isn't your current password"), (PASSWORD, "Password changed")):
        dialog.get_by_label("Current password").fill(current)
        dialog.get_by_label("New password", exact=True).fill("brandnew1")
        dialog.get_by_label("Repeat new password").fill("brandnew1")
        dialog.get_by_role("button", name="Change password").click()
        expect(dialog).to_contain_text(message)
    dialog.get_by_role("button", name="Done").click()
    release()
    expect(status(track)).to_have_text("Downloaded")
    expect(track.locator("td.size")).not_to_have_text("")  # the page still works
    page.reload()
    expect(page.get_by_role("heading", name="Tracks")).to_be_visible()
    log_in(new_page(), USERNAME, "brandnew1")
