from collections.abc import AsyncIterator

from telethon.tl.types import (
    ChannelParticipantsAdmins,
    PeerChannel,
    PeerChat,
    User,
)

class Message:
    id: int
    action: object | None

class TelegramClient:
    session: str

    def __init__(self, session: str, api_id: int, api_hash: str) -> None: ...
    async def connect(self) -> None: ...
    async def is_user_authorized(self) -> bool: ...
    async def start(self) -> TelegramClient: ...
    async def disconnect(self) -> None: ...
    async def get_me(self) -> User | None: ...
    async def get_dialogs(self) -> list[object]: ...
    async def get_input_entity(
        self,
        peer: PeerChannel | PeerChat,
    ) -> object: ...
    def iter_participants(
        self,
        entity: PeerChannel | PeerChat,
        *,
        filter: ChannelParticipantsAdmins | None = None,
    ) -> AsyncIterator[User]: ...
    def iter_messages(
        self,
        entity: PeerChannel | PeerChat | object,
    ) -> AsyncIterator[Message]: ...
