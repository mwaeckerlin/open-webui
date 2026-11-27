"""Stand-in for LiteLLM in the end-to-end stack (tests/run-e2e.sh).

An OpenAI-compatible server of the test stack: it answers /v1/models and
/v1/chat/completions, streamed and not, and records the path, the host and
the Authorization header of every request, which GET /e2e/requests returns.
It is the outermost foreign boundary of the stack; everything inside Open
WebUI runs unchanged.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "stand-in-model"
ANSWER = "The stand-in model answers 4711."
RECORDED = []
LOCK = threading.Lock()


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
        self.record()
        if self.path.rstrip("/").endswith("/models"):
            return self.reply(200, {"object": "list", "data": [
                {"id": MODEL, "object": "model", "created": 0, "owned_by": "e2e"}]})
        return self.reply(404, {"error": {"message": f"no route {self.path}"}})

    def do_POST(self):
        self.record()
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self.reply(400, {"error": {"message": "the body is no JSON"}})
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self.reply(404, {"error": {"message": f"no route {self.path}"}})
        created = int(time.time())
        if not body.get("stream"):
            return self.reply(200, {
                "id": "chatcmpl-e2e", "object": "chat.completion", "created": created, "model": MODEL,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": ANSWER}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        chunks = [{"role": "assistant", "content": ""}, {"content": ANSWER}]
        events = [{"id": "chatcmpl-e2e", "object": "chat.completion.chunk", "created": created, "model": MODEL,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in chunks]
        events.append({"id": "chatcmpl-e2e", "object": "chat.completion.chunk", "created": created, "model": MODEL,
                       "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        data = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events) + b"data: [DONE]\n\n"
        return self.reply(200, data, "text/event-stream")

    def log_message(self, *arguments):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
