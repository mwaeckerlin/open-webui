# the test client and the stand-in for LiteLLM: the image under test with the
# test scripts, so both run with its Python and nothing installed on the host
FROM mwaeckerlin/open-webui
COPY check_open_webui.py stand_in.py /opt/open-webui-tests/
ENTRYPOINT ["/opt/open-webui/venv/bin/python", "/opt/open-webui-tests/check_open_webui.py"]
