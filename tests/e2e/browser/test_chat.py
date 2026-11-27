"""Open WebUI in Chromium on a network without internet access: the page signs
the user in from the trusted header alone, and a message typed into the chat
is answered by the stand-in for LiteLLM."""
from urllib.parse import urlparse

from playwright.sync_api import Page, expect

from conftest import EMAIL, NAME, OPEN_WEBUI_URL

ANSWER = "The stand-in model answers 4711."
SCREENSHOTS = "/tmp/screenshots"


def test_header_sign_in_and_chat(page: Page):
    requested = []
    page.on("request", lambda request: requested.append(request.url))
    try:
        page.goto(OPEN_WEBUI_URL + "/")
        # no sign-in form: the auth page signs in from the header and leaves
        page.wait_for_url(lambda url: not urlparse(url).path.startswith("/auth"), timeout=60_000)
        whats_new = page.get_by_role("button", name="Okay, Let's Go!")
        chat_input = page.locator("#chat-input")
        expect(whats_new.or_(chat_input).first).to_be_visible(timeout=60_000)
        if whats_new.is_visible():
            whats_new.click()
        expect(chat_input).to_be_visible()
        user = page.evaluate("fetch('/api/v1/auths/', {headers: {Authorization: 'Bearer ' + localStorage.token}})"
                             ".then(response => response.json())")
        assert user["email"] == EMAIL and user["name"] == NAME and user["role"] == "user", user

        chat_input.click()
        page.keyboard.type("Which number?")
        page.locator("#send-message-button").click()
        expect(page.get_by_text(ANSWER).first).to_be_visible(timeout=60_000)
        page.screenshot(path=f"{SCREENSHOTS}/chat.png", full_page=True)
    except Exception:
        page.screenshot(path=f"{SCREENSHOTS}/failure.png", full_page=True)
        raise

    origin = urlparse(OPEN_WEBUI_URL).netloc
    outside = sorted({url for url in requested
                      if urlparse(url).scheme in ("http", "https", "ws", "wss") and urlparse(url).netloc != origin})
    assert not outside, f"the page requested other hosts: {outside}"
