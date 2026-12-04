from pydantic import BaseModel, Field

# Hyphens are left out so a nickname never collides with debug ids such as "dev-yourname".
NICKNAME_PATTERN = r"^[0-9A-Za-z가-힣_]{2,16}$"


class EnterInput(BaseModel):
    nickname: str = Field(pattern=NICKNAME_PATTERN)
    pin: str = Field(pattern=r"^\d{4}$")


class EnterView(BaseModel):
    nickname: str
    token: str
    # true: this call registered the nickname; false: signed in to an existing player.
    created: bool


class MeView(BaseModel):
    nickname: str
