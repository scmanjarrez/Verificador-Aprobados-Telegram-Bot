class User:
    id: int
    bot: bool
    deleted: bool
    username: str | None
    first_name: str | None
    last_name: str | None

class PeerChannel:
    channel_id: int

    def __init__(self, channel_id: int) -> None: ...

class PeerChat:
    chat_id: int

    def __init__(self, chat_id: int) -> None: ...

class ChannelParticipantsAdmins:
    def __init__(self) -> None: ...

class MessageActionChatAddUser:
    users: list[int]

class MessageActionChatJoinedByLink:
    inviter_id: int

class MessageActionChatJoinedByRequest: ...

class MessageActionChatDeleteUser:
    user_id: int
