"""Stand-in for the chat model behind LiteLLM in the end-to-end stack
(tests/run-e2e.sh).

An OpenAI-compatible server of the test stack: it answers /v1/models,
/v1/chat/completions, streamed and not, /v1/audio/transcriptions and
/v1/audio/speech, and
answers as an Open Terminal orchestrator below /machine/, receives the events
of a webhook below /e2e-hook, lists a filter of a pipelines server for every
model and returns each chat that filter receives unchanged, and
records the path, the host, the Authorization and X-User-Id headers, the start of the
address of every image, the messages and the names of the offered tools of
every request, which GET /e2e/requests returns, beside the calls LiteLLM
reports to POST /e2e/record.

It answers the way a model with tool calling does: when the text of the user
ends in `e2e-call <tool> <arguments as JSON>` and Open WebUI offers that tool,
the stand-in calls it with those arguments, or once for each arguments of a
JSON list, in order; when Open WebUI offers the tool
view_file and the user writes `view_file <id>`, the
stand-in calls it for that file; when Open WebUI offers the tool
query_chat_files, which it offers for the files attached to a chat, the
stand-in calls it with the question. It answers with the chunk of the result
with the highest score, the whole result of view_file, or with the sources
Open WebUI put into the context itself, so the answer shows what the model
received. Every other chat gets the fixed answer, every recording the fixed
transcript, every text to speak the bytes of SPEECH followed by the text. The chat provider of a deployment is external, so the stand-in
is the outermost foreign boundary of the stack.

POST /e2e/delay {"seconds": n} has the stand-in record every later recording
and text to speak and answer it n seconds later, so a check acts while Open
WebUI waits for the provider; 0 answers at once again.
"""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "stand-in-model"
# a second model of the connection, which the homes check keeps without a record
# in the database of Open WebUI
UNSTORED = "stand-in-unstored"
# a filter of a pipelines server whose pipelines name `*`: upstream sends it every
# chat with every model of every connection, before the model answers to
# /v1/<id>/filter/inlet and after it to /v1/<id>/filter/outlet, with the id, the
# e-mail address, the name and the role of the user (routers/pipelines.py);
# Open WebUI adds the index of the connection, urlIdx, itself
FILTER = "stand-in-filter"
FILTER_PATH = f"/v1/{FILTER}/filter/"
ANSWER = "The stand-in model answers 4711."
READ = "The stand-in model read: "
TOOL = "query_chat_files"
VIEW_FILE = "view_file"
VIEW = re.compile(r"\bview_file ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b")
# `e2e-call <tool> <arguments as JSON>` at the end of the text of the user: the
# stand-in calls that tool with those arguments when Open WebUI offers it; a
# JSON list of arguments has it call the tool once for each, in order, in the
# same chat request, as a model views a note before it changes it
CALL = re.compile(r"\be2e-call (\w+) (\{.*\}|\[.*\])\s*\Z", re.S)
TRANSCRIPT = "The stand-in model transcribes 4711."
# what the stand-in speaks for a text: these bytes, then the text
SPEECH = b"ID3 stand-in speech: "
SOURCE = re.compile(r"<source\b[^>]*>(.*?)</source>", re.S)
# Open WebUI puts the list of the chat files before the text of the user
# (backend/open_webui/utils/middleware.py line 1509); a model searches with
# the question alone
ATTACHED_FILES = re.compile(r"<attached_files>.*?</attached_files>", re.S)
# an Open Terminal orchestrator below /machine: it names every template with
# the scope user, and answers every other request of an instance with an empty
# list of files; the record names the instance in the field user
MACHINE = "/machine/"
TEMPLATE = re.compile(r"/machine/api/v1/terminals/templates/([^/?]+)\Z")
# a webhook below /e2e-hook: the record names the event, the id of its actor and its data
HOOK = "/e2e-hook"
RECORDED = []
# the embedding inputs the stand-in has LiteLLM refuse: POST /e2e/refusals arms
# a marker, an empty one disarms; every input that holds the armed marker is
# refused; tests/e2e/litellm/refuse.py asks per request
REFUSALS = {"marker": "", "armed": False, "refused": 0}
# the seconds the stand-in waits before it answers a recording or a text to speak
DELAY = {"seconds": 0.0}
LOCK = threading.Lock()


def text_of(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content)


def images_of(body):
    """The start of the address of every image the messages of a chat carry,
    `data:image/png;base64,` for an image Open WebUI read into the request."""
    found = []
    for message in body.get("messages") or [] if isinstance(body, dict) else []:
        content = message.get("content") if isinstance(message, dict) else None
        for part in content if isinstance(content, list) else []:
            image = part.get("image_url") if isinstance(part, dict) else None
            address = image.get("url") if isinstance(image, dict) else image
            if isinstance(address, str):
                found.append(address[:40])
    return found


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


def offered_tools(body):
    return [tool.get("function", {}).get("name") for tool in body.get("tools") or [] if isinstance(tool, dict)]


def answers_a_call_of(messages, name):
    """Whether the last message is the result of a call of the tool name. From
    0.14 on Open WebUI puts calls of its own and their results after the
    question, list_attached_knowledge in a chat whose folder carries knowledge,
    and others for the memories, so a result is the stand-in's own only when it
    answers a call of the tool the question names."""
    call_id = messages[-1].get("tool_call_id")
    for message in messages:
        for call in message.get("tool_calls") or [] if message.get("role") == "assistant" else []:
            if call.get("id") == call_id:
                return call.get("function", {}).get("name") == name
    return False


def calls_of(messages, name):
    """How many calls of the tool name the assistant messages hold."""
    return sum(call.get("function", {}).get("name") == name for message in messages
               if message.get("role") == "assistant" for call in message.get("tool_calls") or [])


def answer(body):
    """A tool call, or the text the answer carries: the nearest chunk of the
    result of the tool, the sources of the context, or the fixed answer."""
    messages = body.get("messages") or []
    question = next((text_of(message) for message in reversed(messages) if message.get("role") == "user"), "")
    called = CALL.search(question)
    viewed = VIEW.search(question)
    name = called.group(1) if called else VIEW_FILE if viewed else TOOL
    steps = json.loads(called.group(2)) if called else []
    steps = steps if isinstance(steps, list) else [steps]
    done = calls_of(messages, name)
    offered = offered_tools(body)
    if messages and messages[-1].get("role") == "tool" and answers_a_call_of(messages, name) \
            and not (done < len(steps) and name in offered):
        return {"content": READ + " ".join(best_chunk(text_of(messages[-1])).split())}
    if called and name in offered and done < len(steps):
        return {"tool_call": {"id": f"call_e2e_{done}", "type": "function",
                              "function": {"name": name, "arguments": json.dumps(steps[done])}}}
    if VIEW_FILE in offered and viewed:
        return {"tool_call": {"id": "call_e2e", "type": "function",
                              "function": {"name": VIEW_FILE, "arguments": json.dumps({"file_id": viewed.group(1)})}}}
    if TOOL in offered:
        question = ATTACHED_FILES.sub("", question).strip()
        return {"tool_call": {"id": "call_e2e", "type": "function",
                              "function": {"name": TOOL, "arguments": json.dumps({"query": question})}}}
    sources = [" ".join(found.split()) for message in messages for found in SOURCE.findall(text_of(message))]
    return {"content": READ + " | ".join(sources) if sources else ANSWER}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def record(self, body=None):
        with LOCK:
            RECORDED.append({
                "path": self.path,
                "host": self.headers.get("Host", ""),
                "authorization": self.headers.get("Authorization", ""),
                "user": self.headers.get("X-User-Id", ""),
                "images": images_of(body or {}),
                "messages": json.dumps((body or {}).get("messages") or []),
                "tools": offered_tools(body or {}),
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
        template = TEMPLATE.match(self.path)
        if template:
            return self.reply(200, {"id": template.group(1), "data": {"scope": "user", "name": "e2e"}})
        if self.path.startswith(MACHINE):
            return self.reply(200, {"files": []})
        if self.path.rstrip("/").endswith("/models"):
            return self.reply(200, {"object": "list", "data": [
                {"id": MODEL, "object": "model", "created": 0, "owned_by": "e2e"},
                {"id": UNSTORED, "object": "model", "created": 0, "owned_by": "e2e"},
                {"id": FILTER, "object": "model", "created": 0, "owned_by": "e2e",
                 "pipeline": {"type": "filter", "pipelines": ["*"], "priority": 0}}]})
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
                marker = str(body.get("marker", ""))
                REFUSALS.update(marker=marker, armed=bool(marker), refused=0 if marker else REFUSALS["refused"])
                return self.reply(200, dict(REFUSALS))
        if self.path == "/e2e/refuse":
            with LOCK:
                hit = REFUSALS["armed"] and any(REFUSALS["marker"] in text for text in body.get("inputs") or [])
                if hit:
                    REFUSALS["refused"] += 1
                return self.reply(200, {"refuse": hit})
        if self.path == "/e2e/delay":
            with LOCK:
                DELAY["seconds"] = max(0.0, float(body.get("seconds") or 0))
                return self.reply(200, dict(DELAY))
        if self.path.startswith(HOOK):
            with LOCK:
                RECORDED.append({"path": self.path, "event": body.get("event"),
                                 "actor": (body.get("actor") or {}).get("id"), "data": body.get("data") or {}})
            return self.reply(200, {"received": True})
        # the record names the user the filter received in its own field, apart
        # from the field user of the requests of a machine, and holds the chat as JSON
        if self.path.startswith(FILTER_PATH):
            with LOCK:
                RECORDED.append({"path": self.path, "filtered_user": (body.get("user") or {}).get("id"),
                                 "filtered": json.dumps(body.get("body") or {})})
            return self.reply(200, body.get("body") or {})
        self.record(body)
        audio = self.path.rstrip("/").endswith(("/audio/transcriptions", "/audio/speech"))
        if audio:
            with LOCK:
                delay = DELAY["seconds"]
            time.sleep(delay)
        if self.path.rstrip("/").endswith("/audio/transcriptions"):
            return self.reply(200, {"text": TRANSCRIPT})
        if self.path.rstrip("/").endswith("/audio/speech"):
            return self.reply(200, SPEECH + str(body.get("input", "")).encode(), "audio/mpeg")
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
