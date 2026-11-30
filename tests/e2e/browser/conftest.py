"""Shared settings of the browser suite: the address of Open WebUI, the
headers Authentik's forwardAuth middleware adds in front of it, the speech
sample as the microphone of Chromium, and the settings an administrator
changes through the API of the admin panel."""
import json
import os
import urllib.request
from urllib.parse import quote

import pytest

OPEN_WEBUI_URL = os.environ.get("OPEN_WEBUI_URL", "http://localhost:8080").rstrip("/")
EMAIL = "browser@e2e.test"
NAME = "Browser User"
ADMIN = "admin@e2e.test"
FIXTURES = "/tests/fixtures"
SPEECH = f"{FIXTURES}/jfk.wav"


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    # the speech sample plays as the microphone, allowed without a prompt
    return {**browser_type_launch_args,
            "args": ["--use-fake-ui-for-media-stream",
                     "--use-fake-device-for-media-stream",
                     f"--use-file-for-fake-audio-capture={SPEECH}"]}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args,
            "permissions": ["microphone"],
            "extra_http_headers": {"X-authentik-email": EMAIL, "X-authentik-name": quote(NAME)}}


class Admin:
    """The administrator of the stack, signed in through the trusted header."""

    def __init__(self):
        self.token = self.call("POST", "/api/v1/auths/signin", {"email": "", "password": ""})["token"]

    def call(self, method, path, body=None):
        headers = {"Content-Type": "application/json", "X-authentik-email": ADMIN}
        if getattr(self, "token", None):
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        call = urllib.request.Request(OPEN_WEBUI_URL + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(call, timeout=120) as response:
            return json.load(response)


@pytest.fixture
def admin():
    return Admin()
