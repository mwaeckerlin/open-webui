"""The failures of LiteLLM as the user meets them in Chromium: a missing
embedding model, a failing speech to text and a stopped LiteLLM each end in a
message on the page, and the page keeps working."""
import uuid

import pytest
from playwright.sync_api import Page, expect

from pages import attach, messages, open_chat, picture, send, wait_for_message
from test_speech import record

MISSING = "missing-model-of-the-e2e-stack"


@pytest.fixture
def embedding_model_missing(admin):
    """The administrator names an embedding model LiteLLM does not offer."""
    original = admin.call("GET", "/api/v1/retrieval/embedding")
    changed = {**original, "RAG_EMBEDDING_MODEL": MISSING}
    admin.call("POST", "/api/v1/retrieval/embedding/update", changed)
    yield
    admin.call("POST", "/api/v1/retrieval/embedding/update", original)


@pytest.fixture
def speech_model_missing(admin):
    """The administrator names a speech model LiteLLM does not offer."""
    original = admin.call("GET", "/api/v1/audio/config")
    changed = {"tts": original["tts"], "stt": {**original["stt"], "MODEL": MISSING}}
    admin.call("POST", "/api/v1/audio/config/update", changed)
    yield
    admin.call("POST", "/api/v1/audio/config/update", {"tts": original["tts"], "stt": original["stt"]})


def test_missing_embedding_model_named_on_the_page(page: Page, embedding_model_missing):
    try:
        open_chat(page)
        attach(page, "harbour.md")
        shown = wait_for_message(page)
        # since 0.14.1 Open WebUI names the status of the answer of LiteLLM
        # without its address (backend/open_webui/routers/retrieval.py line
        # 1618); tests/run-e2e.sh › log_names_the_address_of_the_failed_embedding
        # checks that the log names the address
        assert "The embedding service returned an error (400)." in shown, shown
        picture(page, "embedding-model-missing")
    except Exception:
        picture(page, "embedding-model-missing-failure")
        raise


def test_failing_speech_to_text_named_on_the_page(page: Page, speech_model_missing):
    try:
        chat_input = open_chat(page)
        record(page)
        shown = wait_for_message(page, timeout=120)
        # the answer of LiteLLM names the model it does not offer
        assert any(MISSING in text for text in shown), shown
        expect(chat_input).to_be_visible()
        picture(page, "speech-model-missing")
    except Exception:
        picture(page, "speech-model-missing-failure")
        raise


@pytest.mark.litellm_down
def test_chat_without_litellm_shows_an_error(page: Page):
    try:
        # a user who signs in for the first time, so no chat and no stored
        # choice of a model shapes what the page shows
        page.context.set_extra_http_headers({"X-authentik-email": f"fresh-{uuid.uuid4().hex}@e2e.test",
                                             "X-authentik-name": "Fresh%20User"})
        # the page asks Open WebUI for the models of LiteLLM; a message sent
        # before that answer arrives is dropped without a message, by Open
        # WebUI 0.13.5 in 1.0.0 as in this release
        with page.expect_response(lambda response: "/api/models" in response.url, timeout=120_000):
            chat_input = open_chat(page)
        send(page, chat_input, "Which number?")
        # Open WebUI finds no model of LiteLLM for the message; measured
        # 2026-11-30 in this stack, after LiteLLM answered and was stopped, on
        # 1.0.0 and on this release alike. The message does not name LiteLLM;
        # tests/run-e2e.sh › log_names_litellm_while_it_is_down checks that
        # the log does
        wait_for_message(page, timeout=60)
        # a second message would follow within seconds
        page.wait_for_timeout(5000)
        shown = messages(page)
        assert shown == ["Model '' was not found"], shown
        expect(chat_input).to_be_visible()
        picture(page, "litellm-down-chat")
    except Exception:
        picture(page, "litellm-down-chat-failure")
        raise


@pytest.mark.litellm_down
def test_document_without_litellm_named_on_the_page(page: Page):
    try:
        open_chat(page)
        attach(page, "harbour.md")
        shown = wait_for_message(page)
        # since 0.14.1 Open WebUI shows a fixed text without the address
        # (backend/open_webui/routers/retrieval.py line 1620);
        # tests/run-e2e.sh › log_names_litellm_while_it_is_down checks that the
        # log names the address of LiteLLM
        assert "Could not connect to the embedding service." in shown, shown
        picture(page, "litellm-down-document")
    except Exception:
        picture(page, "litellm-down-document-failure")
        raise


@pytest.mark.litellm_down
def test_speech_without_litellm_shows_a_connection_error(page: Page):
    try:
        chat_input = open_chat(page)
        record(page)
        shown = wait_for_message(page, timeout=120)
        # for a connection that failed, Open WebUI shows its fixed text
        # SERVER_CONNECTION_ERROR (backend/open_webui/routers/audio/__init__.py
        # line 973, licensed text that stays as it is) without the address;
        # measured 2026-11-30: «Error transcribing chunk: Open WebUI: Server
        # Connection Error», while 1.0.0 transcribed locally and showed nothing.
        # tests/run-e2e.sh › log_names_litellm_while_it_is_down checks that the
        # log names the address of LiteLLM
        assert any("Error transcribing" in text and "Server Connection Error" in text for text in shown), shown
        expect(chat_input).to_be_visible()
        picture(page, "litellm-down-speech")
    except Exception:
        picture(page, "litellm-down-speech-failure")
        raise
