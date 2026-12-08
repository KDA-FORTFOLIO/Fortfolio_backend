from typing import Literal

from pydantic import BaseModel, Field

# Hyphens are left out so a nickname never collides with debug ids such as "dev-yourname".
NICKNAME_PATTERN = r"^[0-9A-Za-z가-힣_]{2,16}$"


class EnterInput(BaseModel):
    nickname: str = Field(pattern=NICKNAME_PATTERN)
    pin: str = Field(pattern=r"^\d{4}$")


ICON_PATTERN = r"^[a-z0-9_-]{1,32}$"


class EnterView(BaseModel):
    nickname: str
    icon: str | None
    token: str
    # true: this call registered the nickname; false: signed in to an existing player.
    created: bool


class MeView(BaseModel):
    nickname: str
    # Profile picture key; null until the player picks one.
    icon: str | None


class ProfileInput(BaseModel):
    icon: str = Field(pattern=ICON_PATTERN)


class FriendView(BaseModel):
    nickname: str
    icon: str | None
    buildings: int


class FriendsView(BaseModel):
    friends: list[FriendView]
    # Requests sent to me, and requests I sent, both still waiting.
    incoming: list[FriendView]
    outgoing: list[FriendView]


class FriendRequestInput(BaseModel):
    nickname: str = Field(pattern=NICKNAME_PATTERN)


class FriendStatusView(BaseModel):
    status: Literal["requested", "friends", "removed"]
