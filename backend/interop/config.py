"""Admin-configured origins only. Never derive an endpoint from a Host header."""
import httpx


CARD_PATH = "/.well-known/agent-card.json"


def origin(value):
    url = httpx.URL(value)
    local = url.host in {"127.0.0.1", "::1", "localhost"}
    if (not url.host or url.userinfo or url.raw_path != b"/" or url.fragment
            or not (url.scheme == "https" or (local and url.scheme == "http"))):
        raise ValueError("Expected an HTTPS origin or loopback HTTP origin")
    return str(url).rstrip("/")


def credential(value):
    if len(value) < 24 or not value.isascii() or not value.isprintable() or " " in value:
        raise ValueError("Configure an A2A bearer token with at least 24 printable ASCII characters")
    return value
