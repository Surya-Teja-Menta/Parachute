import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from parachute.providers import AnthropicProvider, OpenAICompatProvider, ProviderError, make_provider
from parachute.providers.base import check_url, post_json


class Srv:
    def __init__(self, handler):
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, dict(self.headers), body))
                code, payload = handler(len(outer.requests))
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def srv():
    made = []

    def mk(h):
        s = Srv(h)
        made.append(s)
        return s

    yield mk
    for s in made:
        s.close()


def test_openai_wire_format_and_key_header(srv, monkeypatch):
    s = srv(lambda n: (200, {"choices": [{"message": {"content": '{"actions": []}'}}]}))
    monkeypatch.setenv("MY_KEY", "k-123456789")
    p = OpenAICompatProvider("m", s.url + "/v1", "MY_KEY")
    assert p.decide("SYS", "hello", b"\x89PNGfake") == '{"actions": []}'
    path, headers, body = s.requests[0]
    assert path == "/v1/chat/completions" and headers["Authorization"] == "Bearer k-123456789"
    parts = body["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "hello"} and parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert body["messages"][0] == {"role": "system", "content": "SYS"}


def test_anthropic_wire_format(srv, monkeypatch):
    s = srv(lambda n: (200, {"content": [{"type": "text", "text": "hi"}, {"type": "text", "text": "!"}]}))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ak-1234567890")
    p = AnthropicProvider("m", s.url, allow_insecure=True)
    assert p.decide("SYS", "hello", b"png") == "hi!"
    path, headers, body = s.requests[0]
    assert path == "/v1/messages" and headers["X-Api-Key"] == "ak-1234567890" and headers["Anthropic-Version"] == "2023-06-01"
    assert body["system"][0]["text"] == "SYS" and body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["messages"][0]["content"][0]["type"] == "image"
    assert body["max_tokens"] > 0


def test_retries_then_succeeds_and_gives_up(srv, monkeypatch):
    s = srv(lambda n: (503, {"error": "busy"}) if n < 3 else (200, {"ok": True}))
    sleeps = []
    assert post_json(s.url + "/x", {}, {}, retries=2, sleep=sleeps.append) == {"ok": True}
    assert sleeps == [0.5, 1.0]
    s2 = srv(lambda n: (500, {"error": "down"}))
    with pytest.raises(ProviderError, match="giving up"):
        post_json(s2.url + "/x", {}, {}, retries=1, sleep=lambda _: None)


def test_client_errors_are_not_retried_and_never_echo_the_key(srv, monkeypatch):
    secret = "sk-supersecretsupersecret1234"
    s = srv(lambda n: (401, {"error": f"bad key {secret}"}))
    monkeypatch.setenv("MY_KEY", secret)
    p = OpenAICompatProvider("m", s.url, "MY_KEY")
    with pytest.raises(ProviderError) as e:
        p.decide("s", "u", None)
    assert secret not in str(e.value) and len(s.requests) == 1


def test_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("NOPE_KEY", raising=False)
    with pytest.raises(ProviderError, match="NOPE_KEY"):
        OpenAICompatProvider("m", "https://api.example.com/v1", "NOPE_KEY").decide("s", "u", None)


def test_cleartext_http_to_remote_hosts_is_refused():
    with pytest.raises(ProviderError, match="cleartext"):
        check_url("http://api.example.com/v1")
    check_url("https://api.example.com/v1")
    check_url("http://localhost:11434/v1")
    check_url("http://127.0.0.1:8000/v1")
    check_url("http://[::1]:8000/v1")
    check_url("http://10.0.0.5/v1", allow_insecure=True)
    with pytest.raises(ProviderError):
        check_url("ftp://x/")


def test_factory():
    assert isinstance(make_provider("ollama", "llava"), OpenAICompatProvider)
    with pytest.raises(ProviderError, match="--model"):
        make_provider("openai")
    with pytest.raises(ProviderError, match="unknown"):
        make_provider("nope", "m")
    assert make_provider("scripted:/dev/null".replace("/dev/null", __file__.replace("test_providers.py", "scripted_ok.json"))) is not None
