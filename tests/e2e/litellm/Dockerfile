# LiteLLM as BerriAI publishes it, its stable release for amd64 and arm64, with
# the model list of the test stack. The stack takes upstream's image because
# mwaeckerlin/litellm is not published on Docker Hub, so the pipeline could not
# pull it.
FROM ghcr.io/berriai/litellm:main-stable
COPY config.yaml record.py refuse.py /etc/litellm/
# the UI copy LiteLLM writes when it runs without root
RUN install -d -o nonroot -g nonroot -m 755 /home/nonroot /var/lib/litellm /var/lib/litellm/ui /var/lib/litellm/assets
ENV HOME=/home/nonroot \
    LITELLM_NON_ROOT=true \
    LITELLM_LOCAL_MODEL_COST_MAP=True
USER nonroot
EXPOSE 4000
HEALTHCHECK --interval=5s --timeout=5s --start-period=120s --retries=30 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/health/liveliness', timeout=5)"]
CMD ["--config", "/etc/litellm/config.yaml", "--port", "4000"]
