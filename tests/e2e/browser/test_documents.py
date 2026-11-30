"""Documents in the chat of Chromium: LiteLLM embeds them, the answer names the
one source that belongs to the question, and the formats pandoc reads come
out as text."""
import re

import pytest
from playwright.sync_api import Page, expect

from pages import api, attach, attached, litellm_calls, messages, open_chat, picture, send

EMBEDDING_MODEL = "text-embedding-3-small"
QUESTION = "Where do the fishing boats leave from in the morning?"
HARBOUR = "Porto Vettore"
KEEPER = "Elsa Brunner"
# the text of tests/e2e/fixtures/scan.pdf, which lies only in its image
FERRY = "Stella Maris"


def test_answer_cites_the_document_of_the_question(page: Page):
    # the document of the question comes last, so only the search finds it
    names = ("mountain.md", "river.md", "harbour.md")
    try:
        chat_input = open_chat(page)
        before = litellm_calls("embedding", EMBEDDING_MODEL)
        attach(page, *names)
        attached(page, names)
        assert messages(page) == []
        assert litellm_calls("embedding", EMBEDDING_MODEL, before + len(names)) - before >= len(names)

        before = litellm_calls("embedding", EMBEDDING_MODEL)
        send(page, chat_input, QUESTION)
        answer = page.get_by_text("The stand-in model read:").first
        expect(answer).to_be_visible(timeout=120_000)
        expect(answer).to_contain_text(HARBOUR)
        expect(answer).not_to_contain_text("Piz Lunghin")
        expect(answer).not_to_contain_text("Aare")
        # the question itself was embedded through LiteLLM to find the source
        assert litellm_calls("embedding", EMBEDDING_MODEL, before + 1) - before >= 1

        # the page lists the chunk of each file the search returned, the
        # harbour among them
        page.get_by_role("button", name=re.compile(r"^Toggle \d+ sources?$")).click()
        expect(page.get_by_role("button", name=re.compile(r"^View source: \d+ harbour\.md$"))).to_be_visible()
        picture(page, "document-answer")
    except Exception:
        picture(page, "document-answer-failure")
        raise


@pytest.fixture
def text_recognition_through_tika(admin):
    """The administrator sends the documents to Tika and has it read the images of PDF documents."""
    original = admin.call("GET", "/api/v1/retrieval/config")
    admin.call("POST", "/api/v1/retrieval/config/update",
               {"CONTENT_EXTRACTION_ENGINE": "tika", "PDF_EXTRACT_IMAGES": True})
    yield
    admin.call("POST", "/api/v1/retrieval/config/update",
               {"CONTENT_EXTRACTION_ENGINE": original["CONTENT_EXTRACTION_ENGINE"],
                "PDF_EXTRACT_IMAGES": original["PDF_EXTRACT_IMAGES"]})


def test_text_of_a_scanned_pdf_found_through_tika(page: Page, text_recognition_through_tika):
    try:
        chat_input = open_chat(page)
        attach(page, "scan.pdf")
        attached(page, ["scan.pdf"])
        assert messages(page) == []
        send(page, chat_input, "What is the ferry to the island called?")
        answer = page.get_by_text("The stand-in model read:").first
        expect(answer).to_be_visible(timeout=120_000)
        expect(answer).to_contain_text(FERRY)
        page.get_by_role("button", name="Toggle 1 source").click()
        expect(page.get_by_role("button", name="View source: 1 scan.pdf")).to_be_visible()
        picture(page, "scanned-pdf")
    except Exception:
        picture(page, "scanned-pdf-failure")
        raise


def imported(page: Page, name):
    """The document attached to a new chat is stored with its text, without a message."""
    try:
        open_chat(page)
        attach(page, name)
        attached(page, [name])
        assert messages(page) == []
        files = api(page, "/api/v1/files/?content=true")
        items = files.get("items", files) if isinstance(files, dict) else files
        stored = [item for item in items if item.get("filename") == name]
        assert stored, f"no stored file {name}: {str(files)[:300]}"
        data = stored[-1].get("data") or {}
        assert data.get("status") == "completed" and KEEPER in (data.get("content") or ""), str(data)[:400]
        picture(page, f"import-{name}")
    except Exception:
        picture(page, f"import-{name}-failure")
        raise


@pytest.mark.parametrize("name", ["document.rst", "document.epub", "document.odt", "document.docx"])
def test_document_of_a_pandoc_format_imported(page: Page, name):
    imported(page, name)


def test_text_of_a_plain_pdf_read_without_tika(page: Page):
    # the extraction engine of the image, without Tika: pypdf reads the text layer
    imported(page, "plain.pdf")
