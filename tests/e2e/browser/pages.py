"""The steps of the browser suite on the chat page of Open WebUI."""
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlparse

from playwright.sync_api import Page, expect

from conftest import FIXTURES, OPEN_WEBUI_URL

SCREENSHOTS = "/tmp/screenshots"
STAND_IN_URL = os.environ.get("STAND_IN_URL", "http://stand-in:8000").rstrip("/")
# Sonner, the toast library of Open WebUI, removes a message after seconds; the
# page keeps every warning and error it showed in window.e2eMessages
KEEP_MESSAGES = """
window.e2eMessages = [];
new MutationObserver(() => {
    for (const toast of document.querySelectorAll('[data-sonner-toast]')) {
        const type = toast.getAttribute('data-type');
        const text = toast.textContent.trim();
        if ((type === 'error' || type === 'warning') && !window.e2eMessages.includes(text)) {
            window.e2eMessages.push(text);
        }
    }
}).observe(document, {childList: true, subtree: true});
"""


def litellm_calls(kind, model, at_least=0):
    """The calls of a kind (embedding, transcription) LiteLLM answered for the
    model, as its callback recorded them at the stand-in. LiteLLM reports a
    call after its answer, so a count below at_least is read again for up to
    30 seconds."""
    for _ in range(30):
        with urllib.request.urlopen(STAND_IN_URL + "/e2e/requests", timeout=30) as response:
            calls = json.load(response)
        count = sum(1 for call in calls if kind in call.get("litellm", "") and call.get("model") == model
                    and call.get("outcome") == "success")
        if count >= at_least:
            break
        time.sleep(1)
    return count


def open_chat(page: Page):
    """A new chat, signed in from the trusted header, with the chat input ready."""
    page.add_init_script(KEEP_MESSAGES)
    page.on("console", lambda message: print(f"console {message.type}: {message.text}")
            if message.type in ("error", "warning") else None)
    page.on("pageerror", lambda error: print(f"page error: {error}"))
    page.goto(OPEN_WEBUI_URL + "/")
    # no sign-in form: the auth page signs in from the header and leaves
    page.wait_for_url(lambda url: not urlparse(url).path.startswith("/auth"), timeout=60_000)
    whats_new = page.get_by_role("button", name="Okay, Let's Go!")
    chat_input = page.locator("#chat-input")
    expect(whats_new.or_(chat_input).first).to_be_visible(timeout=60_000)
    if whats_new.is_visible():
        whats_new.click()
    expect(chat_input).to_be_visible()
    return chat_input


def attach(page: Page, *names):
    """The files attached to the message, each uploaded and processed."""
    page.locator("input[type=file]").first.set_input_files([f"{FIXTURES}/{name}" for name in names])


def attached(page: Page, names):
    """Every file shows in the chat input, without the spinner Open WebUI
    shows while it uploads, extracts and embeds the file."""
    for name in names:
        # the button of a file in the chat input carries its name and size
        item = page.get_by_role("button", name=re.compile("^" + re.escape(name))).first
        expect(item).to_be_visible(timeout=60_000)
        expect(item.locator("svg.spinner_ajPY")).to_have_count(0, timeout=300_000)


def send(page: Page, chat_input, text):
    chat_input.click()
    page.keyboard.type(text)
    send_button = page.locator("#send-message-button")
    expect(send_button).to_be_enabled(timeout=120_000)
    send_button.click()


def messages(page: Page):
    """The warnings and errors the page showed since it opened."""
    return page.evaluate("window.e2eMessages || []")


def wait_for_message(page: Page, timeout=300):
    """The first warning or error the page shows within timeout seconds."""
    for _ in range(timeout):
        shown = messages(page)
        if shown:
            return shown
        page.wait_for_timeout(1000)
    return messages(page)


def picture(page: Page, name):
    page.screenshot(path=f"{SCREENSHOTS}/{name}.png", full_page=True)
    print(f"messages of the page: {messages(page)}")


def api(page: Page, path):
    """The answer of the API of Open WebUI with the session of the page: since
    0.14.2 the session of a browser lives in the cookie `token`, which the
    browser sends with the request, and the page keeps no token of its own."""
    return page.evaluate(
        "path => fetch(path, {credentials: 'same-origin'}).then(response => response.ok ? response.json()"
        " : response.text().then(text => { throw new Error(`${path}: ${response.status} ${text}`); }))",
        path)
