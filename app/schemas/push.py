from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

# The server posts to the endpoint, so only real push services are accepted (anything else
# would let a player make the server call a URL of their choice).
PUSH_HOSTS = ("fcm.googleapis.com", "push.apple.com", "push.services.mozilla.com", "notify.windows.com")


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=128)
    auth: str = Field(min_length=1, max_length=64)


class PushSubscriptionInput(BaseModel):
    """What the browser's PushSubscription.toJSON() gives; other fields are ignored."""

    endpoint: str = Field(max_length=2048)
    keys: PushKeys

    @field_validator("endpoint")
    @classmethod
    def known_push_service(cls, value: str) -> str:
        url = urlsplit(value)
        host = url.hostname or ""
        if url.scheme != "https" or not any(host == known or host.endswith("." + known) for known in PUSH_HOSTS):
            raise ValueError("endpoint is not a known push service")
        return value


class PushKeyView(BaseModel):
    public_key: str


class PushStateView(BaseModel):
    subscribed: bool
