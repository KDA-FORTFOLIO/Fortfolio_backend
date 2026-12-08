"""Web Push (VAPID) to the browser or installed web app a player is signed in on."""

import json
import logging

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import requests
from py_vapid import Vapid
from py_vapid.utils import b64urlencode
from pywebpush import webpush

from app.core.config import settings

log = logging.getLogger(__name__)

# Phones that are off get the notification when they come back within a day.
TTL_SECONDS = 24 * 60 * 60

# Ignores HTTPS_PROXY: on the server that is the Kiwoom-only proxy, which refuses the push services.
_direct = requests.Session()
_direct.trust_env = False


def _private_key() -> str:
    return settings.vapid_private_key.get_secret_value().strip() if settings.vapid_private_key else ""


def public_key() -> str | None:
    """The applicationServerKey browsers subscribe with; None when VAPID_PRIVATE_KEY is not set."""
    key = _private_key()
    if not key:
        return None
    return b64urlencode(Vapid.from_string(key).public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def send(subscription: dict, payload: dict) -> None:
    """Send one notification. Blocks on the network, so run it in a thread (BackgroundTasks does).

    Never raises: a lost notification must not fail the request that caused it.
    shortcut: an expired subscription (404/410) is only logged and tried again next time;
    delete it here once that noise matters.
    """
    key = _private_key()
    if not key:
        return
    try:
        webpush(
            subscription,
            json.dumps(payload),
            vapid_private_key=key,
            vapid_claims={"sub": settings.vapid_subject},  # new dict each time: webpush writes aud and exp into it
            ttl=TTL_SECONDS,
            timeout=10,
            requests_session=_direct,
        )
    except Exception as error:  # the message can hold the endpoint, a secret URL, so only its kind is logged
        response = getattr(error, "response", None)
        log.warning("Push notification was not delivered: %s %s", type(error).__name__, getattr(response, "status_code", ""))


if __name__ == "__main__":  # python -m app.services.push: a new key for the server's environment
    new = Vapid()
    new.generate_keys()
    print("VAPID_PRIVATE_KEY=" + b64urlencode(new.private_key.private_numbers().private_value.to_bytes(32, "big")))
