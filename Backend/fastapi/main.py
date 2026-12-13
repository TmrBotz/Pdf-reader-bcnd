from pathlib import Path
from time import time
from typing import Any, Dict, Optional
from urllib.parse import quote as urlquote
import math
import mimetypes
import secrets

from fastapi import FastAPI, Query, Request, HTTPException
from fastapi.responses import StreamingResponse, HTMLResponse, FileResponse, Response
from fastapi.templating import Jinja2Templates

from Backend import StartTime, __version__, db
from Backend.config import Telegram
from Backend.fastapi import admin
from Backend.fastapi.security import OriginGuardMiddleware
from Backend.helper import fsub
from Backend.helper.cache import thumb_cache
from Backend.helper.custom_dl import ByteStreamer
from Backend.helper.encrypt import decode_string
from Backend.helper.exceptions import InvalidHash
from Backend.helper.pyro import get_readable_time
from Backend.helper.settings import settings
from Backend.logger import LOGGER
from Backend.pyrofork import StreamBot, work_loads, multi_clients


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_THUMB = BASE_DIR / "static" / "default_thumb.svg"

app = FastAPI()
class_cache = {}

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# Only the allowed frontend sites get data (managed from the admin panel); also answers CORS.
app.add_middleware(OriginGuardMiddleware)
app.include_router(admin.router, include_in_schema=False)


@app.get("/", response_model=Dict[str, Any])
async def get_bot_workloads():
    """
    Home route to list each bot's workload and total number of bots.
    """
    response = {
        "server_status": "running",
        "uptime": get_readable_time(time() - StartTime),
        "telegram_bot": "@" + StreamBot.username,
        "connected_bots": len(multi_clients),
        "loads": dict(
            ("bot" + str(c + 1), l)
            for c, (_, l) in enumerate(
                sorted(work_loads.items(), key=lambda x: x[1], reverse=True)
            )
        ),
        "version": __version__,
    }
    return response


@app.get("/is_member")
async def is_member(user_id: int, channel: int):
    # member, or (request-mode channels) someone whose join request the bot has seen
    return {"is_member": await fsub.is_joined(StreamBot, user_id, channel)}


@app.get("/watch/{media_id}", response_class=HTMLResponse)
async def watch(request: Request, media_id: str):
    """Simple PDF page for one file (used by the admin panel's Open button)."""
    return templates.TemplateResponse(request, "index.html", {"id": media_id})


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------

@app.get("/api/collections", response_model=dict)
async def get_collections():
    """All collections with the number of files in each."""
    try:
        return await db.list_collections()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/media", response_model=dict)
async def get_media_list(
    collection: Optional[str] = Query(None, description="Collection name, e.g. 'new videos'. Empty = all files"),
    page: int = Query(default=1, ge=1, description="Page number to return"),
    page_size: int = Query(default=20, ge=1, description="Number of files per page"),
):
    """Latest files first, optionally only from one collection."""
    page_size = min(page_size, settings.get("max_page_size"))
    try:
        return await db.list_media(collection, page, page_size)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/id/{media_id}", response_model=dict)
async def get_media_details(media_id: str):
    """Details of one file by its id."""
    doc = await db.get_media(media_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Requested details not found")
    return db.to_public(doc)


@app.get("/api/search/", response_model=dict)
async def search_documents_endpoint(
    query: str = Query(..., description="Search query string"),
    collection: Optional[str] = Query(None, description="Search only inside this collection"),
    page: int = Query(default=1, ge=1, description="Page number to return"),
    page_size: int = Query(default=10, ge=1, description="Number of files per page"),
):
    """Search titles. Every word of the query must be present in the title."""
    page_size = min(page_size, settings.get("max_page_size"))
    try:
        return await db.search_documents(query=query, page=page, page_size=page_size, collection=collection)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ----------------------------------------------------------------------
# Cover (thumbnail)
#   1. image uploaded from the admin panel
#   2. the photo posted right before the PDF in the channel
#   3. Telegram's own thumbnail of the PDF (if it has one)
#   4. default image
# ----------------------------------------------------------------------
THUMB_HEADERS = {"Cache-Control": "public, max-age=86400"}
MAX_CHANNEL_IMAGE = 6 * 1024 * 1024  # never download a huge "photo sent as file" for a card


def _default_thumb() -> FileResponse:
    return FileResponse(
        DEFAULT_THUMB,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


def _sniff_image(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"


async def _download_image(client, file_id: str) -> Optional[bytes]:
    buf = await client.download_media(file_id, in_memory=True)
    content = bytes(buf.getbuffer()) if hasattr(buf, "getbuffer") else None
    return content or None


async def _channel_cover(client, chat_id: int, msg_id: int, secure_hash: str) -> Optional[bytes]:
    """The cover photo the admin posted before the PDF."""
    message = await client.get_messages(chat_id, msg_id)
    if not message or getattr(message, "empty", False):
        return None
    media = message.photo or message.document
    if not media or media.file_unique_id[:6] != secure_hash:
        return None
    if message.document and (media.file_size or 0) > MAX_CHANNEL_IMAGE:
        return None
    return await _download_image(client, media.file_id)


async def _pdf_own_thumb(client, chat_id: int, msg_id: int, secure_hash: str) -> Optional[bytes]:
    message = await client.get_messages(chat_id, msg_id)
    media = (message.document or message.video) if message and not getattr(message, "empty", False) else None
    if not media or not getattr(media, "thumbs", None) or media.file_unique_id[:6] != secure_hash:
        return None
    thumb = max(media.thumbs, key=lambda t: t.file_size or 0)
    return await _download_image(client, thumb.file_id)


@app.get("/thumb/{media_id}")
async def thumbnail(media_id: str):
    cached = thumb_cache.get(media_id)
    if cached is not None:
        thumb_cache.move_to_end(media_id)
        return Response(content=cached, media_type=_sniff_image(cached), headers=THUMB_HEADERS)

    try:
        data = await decode_string(media_id)
        chat_id = int(f"-100{data['chat_id']}")
        msg_id = int(data["msg_id"])
        secure_hash = data["hash"]
    except Exception:
        return _default_thumb()

    content: Optional[bytes] = None
    try:
        info = await db.thumb_info(media_id)
        if info and info.get("has_custom_thumb"):
            content = await db.get_custom_thumb(media_id)

        index = min(work_loads, key=work_loads.get)
        client = multi_clients[index]

        if content is None and info and info.get("thumb_msg_id") and info.get("thumb_hash"):
            content = await _channel_cover(client, chat_id, int(info["thumb_msg_id"]), info["thumb_hash"])

        # Only fall back to Telegram's own PDF thumbnail when the admin did not remove the cover on purpose
        if content is None and info and not info.get("thumb_msg_id") and not info.get("has_custom_thumb"):
            content = await _pdf_own_thumb(client, chat_id, msg_id, secure_hash)
    except Exception as e:
        LOGGER.debug(f"Thumbnail error for {media_id[:12]}...: {e}")
        content = None

    if not content:
        return _default_thumb()

    max_cached = settings.get("thumb_cache_max")
    if max_cached > 0:
        thumb_cache[media_id] = content
        while len(thumb_cache) > max_cached:
            thumb_cache.popitem(last=False)
    return Response(content=content, media_type=_sniff_image(content), headers=THUMB_HEADERS)


# ----------------------------------------------------------------------
# PDF delivery
#   /pdf/<id>/<name>  inline      -> the online reader (pdf.js reads it with Range requests)
#   /dl/<id>/<name>   attachment  -> "Download PDF" button
# ----------------------------------------------------------------------
async def _serve(request: Request, id: str, disposition: str):
    try:
        decoded_data = await decode_string(id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid id")
    if not decoded_data.get('msg_id') or not decoded_data.get('hash'):
        raise HTTPException(status_code=400, detail="Missing id or hash")
    chat_id = f"-100{decoded_data['chat_id']}"
    return await media_streamer(request, int(chat_id), int(decoded_data['msg_id']), decoded_data['hash'], disposition)


@app.get('/pdf/{id}/{name}')
async def pdf_inline_handler(request: Request, id: str, name: str):
    return await _serve(request, id, "inline")


@app.get('/dl/{id}/{name}')
async def pdf_download_handler(request: Request, id: str, name: str):
    return await _serve(request, id, "attachment")


def _content_disposition(kind: str, file_name: str) -> str:
    """Header values must be latin-1: give an ASCII fallback plus the real (Hindi etc.) name (RFC 5987)."""
    fallback = "".join(c if (c.isascii() and (c.isalnum() or c in " ._-()")) else "_" for c in file_name).strip() or "document.pdf"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{urlquote(file_name, safe='')}"


async def media_streamer(request: Request, chat_id: int, id: int, secure_hash: str, disposition: str = "inline"):
    range_header = request.headers.get("Range", 0)
    index = min(work_loads, key=work_loads.get)
    faster_client = multi_clients[index]
    if Telegram.MULTI_CLIENT:
        LOGGER.debug(f"Client {index} is now serving {request.client.host}")
    if faster_client in class_cache:
        tg_connect = class_cache[faster_client]
        LOGGER.debug(f"Using cached ByteStreamer object for client {index}")
    else:
        LOGGER.debug(f"Creating new ByteStreamer object for client {index}")
        tg_connect = ByteStreamer(faster_client)
        class_cache[faster_client] = tg_connect
    file_id = await tg_connect.get_file_properties(chat_id=chat_id, message_id=id)
    if file_id.unique_id[:6] != secure_hash:
        LOGGER.debug(f"Invalid hash for message with ID {id}")
        raise InvalidHash
    file_size = file_id.file_size
    if range_header:
        from_bytes, until_bytes = range_header.replace("bytes=", "").split("-")
        from_bytes = int(from_bytes)
        until_bytes = int(until_bytes) if until_bytes else file_size - 1
    else:
        from_bytes = 0
        until_bytes = file_size - 1
    if (until_bytes > file_size) or (from_bytes < 0) or (until_bytes < from_bytes):
        return StreamingResponse(
            content=(f"416: Range not satisfiable",),
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    chunk_size = 1024 * 1024
    until_bytes = min(until_bytes, file_size - 1)

    offset = from_bytes - (from_bytes % chunk_size)
    first_part_cut = from_bytes - offset
    last_part_cut = until_bytes % chunk_size + 1

    req_length = until_bytes - from_bytes + 1
    part_count = math.ceil(until_bytes / chunk_size) - math.floor(offset / chunk_size)
    body = tg_connect.yield_file(
        file_id, index, offset, first_part_cut, last_part_cut, part_count, chunk_size
    )

    file_name = file_id.file_name or ""
    if not file_name:
        file_name = f"{secrets.token_hex(2)}.pdf"
    mime_type = file_id.mime_type or mimetypes.guess_type(file_name)[0] or "application/pdf"
    if file_name.lower().endswith(".pdf"):
        mime_type = "application/pdf"  # Telegram sometimes stores PDFs as octet-stream

    return StreamingResponse(
        status_code=206 if range_header else 200,
        content=body,
        headers={
            "Content-Type": mime_type,
            "Content-Range": f"bytes {from_bytes}-{until_bytes}/{file_size}",
            "Content-Length": str(req_length),
            "Content-Disposition": _content_disposition(disposition, file_name),
            "Accept-Ranges": "bytes",
            "X-Content-Type-Options": "nosniff",
        },
    )
