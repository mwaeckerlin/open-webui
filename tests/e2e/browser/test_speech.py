"""Speech input in Chromium: the microphone plays the speech sample, Open
WebUI sends the recording through LiteLLM to whisper, and the transcript
lands in the chat input."""
from playwright.sync_api import Page, expect

from pages import litellm_calls, open_chat, picture

SPEECH_MODEL = "whisper-1"
TRANSCRIPT = "ask not what your country can do for you"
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
        expect(chat_input).to_contain_text(TRANSCRIPT, ignore_case=True, timeout=120_000)
        assert litellm_calls("transcription", SPEECH_MODEL, before + 1) - before == 1
        picture(page, "speech")
    except Exception:
        picture(page, "speech-failure")
        raise
