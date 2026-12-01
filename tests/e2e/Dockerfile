# the test client and the stand-in for the chat model: the image under test
# with the test scripts and fixtures, so both run with its Python and nothing
# installed on the host
ARG OPEN_WEBUI_IMAGE="mwaeckerlin/open-webui"
FROM ${OPEN_WEBUI_IMAGE}
COPY check_open_webui.py stand_in.py /opt/open-webui-tests/
COPY fixtures/jfk.wav fixtures/harbour.md fixtures/mountain.md fixtures/river.md fixtures/refused.md /opt/open-webui-tests/fixtures/
ENTRYPOINT ["/opt/open-webui/venv/bin/python", "/opt/open-webui-tests/check_open_webui.py"]
