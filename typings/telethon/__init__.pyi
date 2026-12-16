from collections.abc import AsyncIterator

from telethon.tl.types import (
    ChannelParticipantsAdmins,
    PeerChannel,
    PeerChat,
    User,
)

class TelegramClient:
    session: str

    def __init__(self, session: str, api_id: int, api_hash: str) -> None: ...
    async def connect(self) -> None: ...
    async def is_user_authorized(self) -> bool: ...
    async def start(self) -> TelegramClient: ...
    async def disconnect(self) -> None: ...
    def iter_participants(
        self,
        entity: PeerChannel | PeerChat,
        *,
        filter: ChannelParticipantsAdmins | None = None,
    ) -> AsyncIterator[User]: ...
