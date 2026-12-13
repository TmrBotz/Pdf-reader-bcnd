from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class MediaSchema(BaseModel):
    """One document = one PDF posted in an AUTH_CHANNEL."""
    title: str = Field(..., description="PDF caption (or the file name when there is no caption)")
    collections: List[str] = Field(..., description="Collections this file belongs to")
    id: str = Field(..., description="Encoded {chat_id, msg_id, hash} used by /pdf, /dl and /thumb")
    size: str = Field(..., description="Readable size, e.g. 12.40MB")
    file_name: str = Field("document.pdf", description="Original Telegram file name")
    mime_type: str = Field("", description="Telegram mime type")
    file_unique_id: str = Field(..., description="Telegram file_unique_id, used to avoid duplicates")
    has_thumb: bool = Field(False, description="Telegram has its own thumbnail for the PDF")
    added_on: datetime = Field(default_factory=datetime.utcnow, description="When the file was added")
    # Cover = the photo the admin posted right before the PDF
    thumb_msg_id: Optional[int] = Field(None, description="Message id of the cover photo in the same channel")
    thumb_hash: Optional[str] = Field(None, description="First 6 chars of the cover's file_unique_id")
    # Cover uploaded from the admin panel (stored in the 'thumbs' collection, wins over the channel photo)
    has_custom_thumb: bool = Field(False)
    thumb_v: int = Field(0, description="Changes when the cover changes (cache buster)")
