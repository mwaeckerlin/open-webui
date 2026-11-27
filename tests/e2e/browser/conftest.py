"""Shared settings of the browser suite: the address of Open WebUI and the
headers Authentik's forwardAuth middleware adds in front of it."""
import os
from urllib.parse import quote

import pytest

OPEN_WEBUI_URL = os.environ.get("OPEN_WEBUI_URL", "http://open-webui:8080").rstrip("/")
EMAIL = "browser@e2e.test"
NAME = "Browser User"


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    # the stack serves plain HTTP on a container name; the page needs the APIs
    # of a secure context, which a deployment gets from its HTTPS proxy
    return {**browser_type_launch_args,
            "args": [f"--unsafely-treat-insecure-origin-as-secure={OPEN_WEBUI_URL}"]}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args,
            "extra_http_headers": {"X-authentik-email": EMAIL, "X-authentik-name": quote(NAME)}}
