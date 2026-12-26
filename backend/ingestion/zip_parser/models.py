"""Pydantic v2 output models for the ZIP archive parser.

:class:`ConversationSummary` describes a single conversation thread.
:class:`ParseResult` groups all conversations extracted from one archive.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class ConversationSummary(BaseModel):
    """Metadata summary for a single conversation thread.

    Attributes:
        conversation_id: Platform-specific stable identifier for the thread
            (folder name, chat ID, or filename stem).
        title: Human-readable thread title or contact name.
        platform: Source platform (``instagram``, ``facebook``, ``whatsapp``,
            ``telegram``, or ``reddit``).
        participants: Unique display names of all participants, sorted
            alphabetically.
        message_count: Number of user messages (system messages excluded).
        first_message_at: Timestamp of the earliest message, or ``None`` if
            timestamps could not be parsed.
        last_message_at: Timestamp of the most recent message, or ``None`` if
            timestamps could not be parsed.
    """

    conversation_id: str = Field(description="Platform-specific thread identifier.")
    title: str = Field(description="Human-readable thread title or contact name.")
    platform: str = Field(description="Source platform name.")
    participants: list[str] = Field(
        default_factory=list,
        description="Sorted list of unique participant display names.",
    )
    message_count: int = Field(
        ge=0, description="Number of user messages in the thread."
    )
    first_message_at: datetime | None = Field(
        default=None,
        description="Timestamp of the earliest message.",
    )
    last_message_at: datetime | None = Field(
        default=None,
        description="Timestamp of the most recent message.",
    )


class ParseResult(BaseModel):
    """Top-level result returned by :func:`~zip_parser.parser.parse_zip`.

    Attributes:
        platform: Detected source platform for the entire archive.
        conversations: Ordered list of conversation summaries.
        warnings: Non-fatal parse warnings (e.g. threads with no messages,
            unreadable JSON files).
    """

    platform: str = Field(description="Detected source platform.")
    conversations: list[ConversationSummary] = Field(
        default_factory=list,
        description="Conversation summaries extracted from the archive.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Non-fatal warnings produced during parsing.",
    )
