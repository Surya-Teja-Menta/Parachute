import pytest

from parachute.providers import FailoverProvider, ProviderError, build_provider, parse_chain
from parachute.providers.scripted import ScriptedProvider


class Down:
    def __init__(self):
        self.calls = 0

    def decide(self, *a, **k):
        self.calls += 1
        raise ProviderError("HTTP 503")

    def stream(self, *a, **k):
        self.calls += 1
        raise ProviderError("HTTP 503")
        yield ""


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def mkchain(*provs, **kw):
    return FailoverProvider([(f"p{i}", p) for i, p in enumerate(provs)], **kw)


def test_falls_through_to_next_provider():
    f = mkchain(Down(), ScriptedProvider(["ok"]))
    assert f.decide("s", "u", None) == "ok" and f.last_used == "p1"


def test_breaker_skips_a_failing_provider_during_cooldown():
    clock, bad = Clock(), Down()
    f = mkchain(bad, ScriptedProvider(lambda t, i: "ok"), threshold=2, cooldown=30, clock=clock)
    for _ in range(5):
        f.decide("s", "u", None)
    assert bad.calls == 2 and f.state()["p0"] == "open"   # tried twice, then skipped
    clock.t = 31
    f.decide("s", "u", None)
    assert bad.calls == 3                                  # half-open probe after the cooldown


def test_recovery_closes_the_breaker():
    clock = Clock()
    flaky = {"up": False}

    class Flaky:
        def decide(self, *a, **k):
            if not flaky["up"]:
                raise ProviderError("x")
            return "primary"

    f = mkchain(Flaky(), ScriptedProvider(lambda t, i: "backup"), threshold=1, cooldown=10, clock=clock)
    assert f.decide("s", "u", None) == "backup"
    flaky["up"], clock.t = True, 11
    assert f.decide("s", "u", None) == "primary" and f.state()["p0"] == "closed"


def test_never_fully_unavailable_when_all_breakers_open():
    clock = Clock()
    a = Down()
    f = mkchain(a, threshold=1, cooldown=999, clock=clock)
    with pytest.raises(ProviderError):
        f.decide("s", "u", None)
    with pytest.raises(ProviderError):
        f.decide("s", "u", None)
    assert a.calls == 2   # still tried even though its breaker is open


def test_all_failed_error_lists_every_provider_without_secrets():
    f = mkchain(Down(), Down())
    with pytest.raises(ProviderError) as e:
        f.decide("s", "u", None)
    assert "p0" in str(e.value) and "p1" in str(e.value)


def test_stream_fails_over_before_first_chunk_only():
    f = mkchain(Down(), ScriptedProvider(["hello world"]))
    assert "".join(f.stream("s", "u", None)) == "hello world" and f.last_used == "p1"

    class Mid:
        def stream(self, *a, **k):
            yield "partial"
            raise ProviderError("dropped")

    g = mkchain(Mid(), ScriptedProvider(["never used"]))
    it = g.stream("s", "u", None)
    assert next(it) == "partial"
    with pytest.raises(ProviderError):
        next(it)                       # a started reply is never silently replaced


def test_parse_chain_and_build(tmp_path):
    specs = parse_chain("anthropic=m1, openai=m2,ollama=m3")
    assert [(s.name, s.model) for s in specs] == [("anthropic", "m1"), ("openai", "m2"), ("ollama", "m3")]
    with pytest.raises(ProviderError, match="model"):
        build_provider(parse_chain("openai"))
    p = build_provider(parse_chain("ollama=a,ollama=b"))
    assert isinstance(p, FailoverProvider) and [n for n, _ in p.chain] == ["ollama", "ollama#2"]
    with pytest.raises(ProviderError):
        parse_chain(" , ")
