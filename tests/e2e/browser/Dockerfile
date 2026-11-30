# the import check as EPUB, ODT and DOCX, written by the pandoc of the image
# under test
ARG OPEN_WEBUI_IMAGE="mwaeckerlin/open-webui"
FROM ${OPEN_WEBUI_IMAGE} AS documents
COPY fixtures/document.rst /tmp/document.rst
RUN ["/usr/bin/pandoc", "/tmp/document.rst", "--output", "/tmp/document.epub"]
RUN ["/usr/bin/pandoc", "/tmp/document.rst", "--output", "/tmp/document.odt"]
RUN ["/usr/bin/pandoc", "/tmp/document.rst", "--output", "/tmp/document.docx"]

# pytest with Playwright and Chromium, run as an unprivileged user
FROM python:slim
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
WORKDIR /tests
COPY browser/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# the Node.js of the Playwright driver links libatomic, which python:slim lacks
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
RUN playwright install --with-deps chromium
RUN useradd --create-home tester
RUN install -d -o tester /tmp/screenshots
COPY fixtures/ /tests/fixtures/
COPY --from=documents /tmp/document.epub /tmp/document.odt /tmp/document.docx /tests/fixtures/
COPY browser/pytest.ini browser/conftest.py browser/pages.py browser/test_*.py ./
USER tester
# -rA prints what every test printed, the messages of the page among it
CMD ["sh", "-c", "exec pytest -v -rA --tb=short -p no:cacheprovider -m \"${E2E_BROWSER_MARKERS}\""]
