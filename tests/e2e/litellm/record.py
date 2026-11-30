"""A LiteLLM callback of the test stack: every call LiteLLM answers or fails
is recorded at the stand-in, with its kind, its model and the request Open
WebUI sent (method, path, content type and body fields, the texts of an
embedding shortened to their count and lengths), so the checks see which
request of Open WebUI went through LiteLLM and in which form."""
import asyncio
import json
import urllib.request

from litellm.integrations.custom_logger import CustomLogger

RECORDER = "http://stand-in:8000/e2e/record"


def post(record):
    call = urllib.request.Request(RECORDER, data=json.dumps(record, default=str).encode(), method="POST",
                                  headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=10) as response:
        response.read()


def described(value):
    """A body field as the record keeps it: no text, no audio, only its shape."""
    if isinstance(value, str):
        return {"type": "string", "length": len(value)}
    if isinstance(value, list):
        return {"type": "array", "items": len(value),
                "lengths": [len(item) if isinstance(item, str) else type(item).__name__ for item in value[:20]]}
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return type(value).__name__


def request_of(kwargs):
    server = (kwargs.get("litellm_params") or {}).get("proxy_server_request") or {}
    headers = {name.lower(): value for name, value in (server.get("headers") or {}).items()}
    body = server.get("body") or {}
    return {
        "method": server.get("method"),
        "url": server.get("url"),
        "content_type": headers.get("content-type", "").split(";")[0],
        "body": {name: (value if name in ("model", "encoding_format", "dimensions", "user", "language",
                                          "response_format", "temperature", "prompt") else described(value))
                 for name, value in body.items()} if isinstance(body, dict) else described(body),
    }


class Record(CustomLogger):
    async def record(self, kwargs, outcome):
        logged = kwargs.get("standard_logging_object") or {}
        metadata = (kwargs.get("litellm_params") or {}).get("metadata") or {}
        await asyncio.to_thread(post, {"litellm": kwargs.get("call_type", ""),
                                       "model": logged.get("model_group") or metadata.get("model_group") or "",
                                       "outcome": outcome, "request": request_of(kwargs)})

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        await self.record(kwargs, "success")

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        await self.record(kwargs, "failure")


proxy_handler_instance = Record()
