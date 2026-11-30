"""Open WebUI in Chromium on a network without internet access: the page signs
the user in from the trusted header alone, and a message typed into the chat
is answered by the chat model behind LiteLLM."""
from urllib.parse import urlparse

from playwright.sync_api import Page, expect

from conftest import EMAIL, NAME, OPEN_WEBUI_URL
from pages import api, open_chat, picture, send

ANSWER = "The stand-in model answers 4711."


def test_header_sign_in_and_chat(page: Page):
    requested = []
    page.on("request", lambda request: requested.append(request.url))
    try:
        chat_input = open_chat(page)
        user = api(page, "/api/v1/auths/")
        assert user["email"] == EMAIL and user["name"] == NAME and user["role"] == "user", user

        send(page, chat_input, "Which number?")
        expect(page.get_by_text(ANSWER).first).to_be_visible(timeout=60_000)
        picture(page, "chat")
    except Exception:
        picture(page, "chat-failure")
        raise

    origin = urlparse(OPEN_WEBUI_URL).netloc
    outside = sorted({url for url in requested
                      if urlparse(url).scheme in ("http", "https", "ws", "wss") and urlparse(url).netloc != origin})
    assert not outside, f"the page requested other hosts: {outside}"
