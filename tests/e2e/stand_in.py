"""Stand-in for the chat model behind LiteLLM in the end-to-end stack
(tests/run-e2e.sh).

An OpenAI-compatible server of the test stack: it answers /v1/models and
/v1/chat/completions, streamed and not, and records the path, the host and
the Authorization header of every request, which GET /e2e/requests returns,
beside the calls LiteLLM reports to POST /e2e/record.

It answers the way a model with tool calling does for documents: when Open
WebUI offers the tool query_chat_files, which it offers for the files
attached to a chat, the stand-in calls it with the question; it answers with
the chunk of the result with the highest score, or with the sources Open WebUI
put into the context itself, so the answer shows which document the
retrieval ranked first. Every other chat gets the fixed answer. The chat provider of a
deployment is external, so the stand-in is the outermost foreign boundary
of the stack.
"""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "stand-in-model"
ANSWER = "The stand-in model answers 4711."
READ = "The stand-in model read: "
TOOL = "query_chat_files"
SOURCE = re.compile(r"<source\b[^>]*>(.*?)</source>", re.S)
# Open WebUI puts the list of the chat files before the text of the user
# (backend/open_webui/utils/middleware.py line 1509); a model searches with
# the question alone
ATTACHED_FILES = re.compile(r"<attached_files>.*?</attached_files>", re.S)
RECORDED = []
# the embedding inputs the stand-in has LiteLLM refuse: POST /e2e/refusals arms
# a marker, which every input that holds it meets until an input holds `until`;
# tests/e2e/litellm/refuse.py asks per request
REFUSALS = {"marker": "", "until": "", "armed": False, "refused": 0}
LOCK = threading.Lock()


def text_of(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content)


def best_chunk(result):
    """The chunk with the highest score of the result of query_chat_files, a
    JSON list of chunks with content, source and score ("distance", higher
    is nearer) before the instructions Open WebUI appends; the whole text when
    the result holds no such list."""
    try:
        chunks, _ = json.JSONDecoder().raw_decode(result.strip())
        best = max(chunks, key=lambda chunk: chunk["distance"])
        return f'{best["content"]} ({best["source"]})'
    except (ValueError, TypeError, KeyError):
        return result


def answer(body):
    """A tool call, or the text the answer carries: the nearest chunk of the
    result of the tool, the sources of the context, or the fixed answer."""
    messages = body.get("messages") or []
    if messages and messages[-1].get("role") == "tool":
        return {"content": READ + " ".join(best_chunk(text_of(messages[-1])).split())}
    offered = [tool.get("function", {}).get("name") for tool in body.get("tools") or []]
    if TOOL in offered:
        question = next((text_of(message) for message in reversed(messages) if message.get("role") == "user"), "")
        question = ATTACHED_FILES.sub("", question).strip()
        return {"tool_call": {"id": "call_e2e", "type": "function",
                              "function": {"name": TOOL, "arguments": json.dumps({"query": question})}}}
    sources = [" ".join(found.split()) for message in messages for found in SOURCE.findall(text_of(message))]
    return {"content": READ + " | ".join(sources) if sources else ANSWER}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def record(self):
        with LOCK:
            RECORDED.append({
                "path": self.path,
                "host": self.headers.get("Host", ""),
                "authorization": self.headers.get("Authorization", ""),
            })

    def reply(self, status, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/e2e/requests":
            with LOCK:
                return self.reply(200, list(RECORDED))
        if self.path == "/e2e/refusals":
            with LOCK:
                return self.reply(200, dict(REFUSALS))
        self.record()
        if self.path.rstrip("/").endswith("/models"):
            return self.reply(200, {"object": "list", "data": [
                {"id": MODEL, "object": "model", "created": 0, "owned_by": "e2e"}]})
        return self.reply(404, {"error": {"message": f"no route {self.path}"}})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self.reply(400, {"error": {"message": "the body is no JSON"}})
        # a call LiteLLM reports through its callback (tests/e2e/litellm/record.py)
        if self.path == "/e2e/record":
            with LOCK:
                RECORDED.append(body)
            return self.reply(200, {"recorded": True})
        if self.path == "/e2e/refusals":
            with LOCK:
                marker, until = str(body.get("marker", "")), str(body.get("until", ""))
                REFUSALS.update(marker=marker, until=until, armed=bool(marker and until), refused=0)
                return self.reply(200, dict(REFUSALS))
        if self.path == "/e2e/refuse":
            with LOCK:
                texts = body.get("inputs") or []
                if REFUSALS["armed"] and any(REFUSALS["until"] in text for text in texts):
                    REFUSALS["armed"] = False
                hit = REFUSALS["armed"] and any(REFUSALS["marker"] in text for text in texts)
                if hit:
                    REFUSALS["refused"] += 1
                return self.reply(200, {"refuse": hit})
        self.record()
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self.reply(404, {"error": {"message": f"no route {self.path}"}})
        created = int(time.time())
        result = answer(body)
        call = result.get("tool_call")
        finish = "tool_calls" if call else "stop"
        if not body.get("stream"):
            message = {"role": "assistant", "content": None, "tool_calls": [call]} if call else \
                {"role": "assistant", "content": result["content"]}
            return self.reply(200, {
                "id": "chatcmpl-e2e", "object": "chat.completion", "created": created, "model": MODEL,
                "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        if call:
            chunks = [{"role": "assistant", "content": None, "tool_calls": [{"index": 0, **call}]}]
        else:
            chunks = [{"role": "assistant", "content": ""}, {"content": result["content"]}]
        events = [{"id": "chatcmpl-e2e", "object": "chat.completion.chunk", "created": created, "model": MODEL,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in chunks]
        events.append({"id": "chatcmpl-e2e", "object": "chat.completion.chunk", "created": created, "model": MODEL,
                       "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        data = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events) + b"data: [DONE]\n\n"
        return self.reply(200, data, "text/event-stream")

    def log_message(self, *arguments):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
