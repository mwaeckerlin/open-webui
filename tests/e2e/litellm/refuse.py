"""A LiteLLM callback of the test stack: while the stand-in is armed
(POST /e2e/refusals), an embedding request with a text that holds the marker
of the stand-in fails with status 400, as an embedding model fails for one
input. The stand-in decides and counts (POST /e2e/refuse), so the check reads
how many requests were refused."""
import asyncio
import json
import urllib.request

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

DECIDER = "http://stand-in:8000/e2e/refuse"


def refused(texts):
    call = urllib.request.Request(DECIDER, data=json.dumps({"inputs": texts}).encode(), method="POST",
                                  headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=10) as response:
        return json.load(response)["refuse"]


class Refuse(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        inputs = data.get("input") if call_type in ("embeddings", "aembedding") else None
        if inputs is None:
            return data
        texts = [inputs] if isinstance(inputs, str) else [item for item in inputs if isinstance(item, str)]
        if await asyncio.to_thread(refused, texts):
            raise HTTPException(status_code=400, detail="the stand-in of the test stack refuses this input")
        return data


proxy_handler_instance = Refuse()
