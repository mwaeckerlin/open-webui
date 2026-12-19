"""Speech input in Chromium: the microphone plays the speech sample, Open
WebUI sends the recording through LiteLLM to whisper, and the transcript
lands in the chat input."""
import re

from playwright.sync_api import Page, expect

from pages import litellm_calls, open_chat, picture

SPEECH_MODEL = "whisper-1"
# whisper writes «ask not» or «asked not» for the same sample, depending on the
# CPU, and breaks the line between two words where its segments end; the chat
# input holds that line break as an element, which textContent drops
# («can dofor you», measured 2026-12-18 on 0.14.2) and innerText keeps
TRANSCRIPT = re.compile(r"ask(ed)?\s+not\s+what\s+your\s+country\s+can\s+do\s+for\s+you", re.IGNORECASE)
# the sample lasts 11 seconds; the recording runs until the counter shows 12
RECORDED = "0:12"


def record(page: Page):
    page.locator("#voice-input-button").click()
    confirm = page.locator("#confirm-recording-button")
    expect(confirm).to_be_visible(timeout=60_000)
    expect(page.get_by_text(RECORDED, exact=True)).to_be_visible(timeout=60_000)
    confirm.click()


def test_speech_input_transcribed(page: Page):
    try:
        chat_input = open_chat(page)
        before = litellm_calls("transcription", SPEECH_MODEL)
        record(page)
        expect(chat_input).to_contain_text(TRANSCRIPT, timeout=120_000, use_inner_text=True)
        assert litellm_calls("transcription", SPEECH_MODEL, before + 1) - before == 1
        picture(page, "speech")
    except Exception:
        picture(page, "speech-failure")
        raise
