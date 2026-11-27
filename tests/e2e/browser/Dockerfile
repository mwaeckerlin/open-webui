# pytest with Playwright and Chromium, run as an unprivileged user
FROM python:slim
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
WORKDIR /tests
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# the Node.js of the Playwright driver links libatomic, which python:slim lacks
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
RUN playwright install --with-deps chromium
RUN useradd --create-home tester
RUN install -d -o tester /tmp/screenshots
COPY pytest.ini conftest.py test_*.py ./
USER tester
CMD ["pytest", "-v", "--tb=short", "-p", "no:cacheprovider"]
