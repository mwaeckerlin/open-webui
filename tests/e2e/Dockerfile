# the test client and the stand-in for the chat model: the image under test
# with the test scripts and fixtures, so both run with its Python and nothing
# installed on the host
ARG OPEN_WEBUI_IMAGE="mwaeckerlin/open-webui"

# the homes of tests/run-homes.sh as their administrator creates them: alice,
# bob and erin owned by uid 1000 with group 500, which Open WebUI reaches them
# through, carol a link to the home of alice, dave without a home, beside the
# empty folders somebody (uid 100) and coder (uid 101) the /home of the image
# under test already holds; and the directory the phases of the check hand
# their state on in
FROM mwaeckerlin/very-base AS homes
RUN install -d -m 2770 /layout/homes/home /layout/homes/home/alice /layout/homes/home/bob /layout/homes/home/erin
RUN ln -s /home/alice /layout/homes/home/carol
RUN install -d -m 0770 /layout/state/state

FROM ${OPEN_WEBUI_IMAGE}
COPY check_open_webui.py check_homes.py stand_in.py /opt/open-webui-tests/
COPY fixtures/jfk.wav fixtures/harbour.md fixtures/mountain.md fixtures/river.md /opt/open-webui-tests/fixtures/
COPY --from=homes --chown=1000:500 /layout/homes/ /
COPY --from=homes --chown=100:500 /layout/state/ /
ENTRYPOINT ["/opt/open-webui/venv/bin/python", "/opt/open-webui-tests/check_open_webui.py"]
