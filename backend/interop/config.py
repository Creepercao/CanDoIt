"""Admin-configured origins only. Never derive an endpoint from a Host header."""
import json
import os
import re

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


def inbound_peers():
    """Stable operator-assigned names own tasks. Tokens can rotate independently."""
    legacy = os.getenv("A2A_TOKEN")
    peers = {"default": credential(legacy)} if legacy else {}

    def unique_object(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate A2A peer name")
        return result

    raw = os.getenv("A2A_PEER_TOKENS")
    if raw:
        parsed = json.loads(raw, object_pairs_hook=unique_object)
        if not isinstance(parsed, dict):
            raise ValueError("A2A_PEER_TOKENS must be a JSON object")
        for name, token in parsed.items():
            if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or name == "default"
                    or not isinstance(token, str) or token in peers.values()):
                raise ValueError("Invalid or duplicate A2A peer name or credential")
            peers[name] = credential(token)
    if not peers:
        raise ValueError("Set A2A_TOKEN or A2A_PEER_TOKENS before publishing the card")
    return peers
