"""Files shared with a message, downloaded from Slack so the agent can read them.

Images and PDFs go to the model as they are, and text files go in the prompt.
Any other file is named in the prompt as not read, with the reason.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import urlparse

import aiohttp

from agent.workspace import clip

logger = logging.getLogger(__name__)

# Slack serves the files it hosts from here, and the bot token goes nowhere else.
SLACK_FILE_HOST = "files.slack.com"

# Well under the models' limits for one image or PDF, which count the base64 encoding.
MAX_FILE_BYTES = 5 * 1024 * 1024

# About 25,000 tokens of a text file. Clipping keeps most of the end, where a log's errors usually are.
MAX_TEXT_CHARS = 100_000

TOO_LARGE = f"it's over {MAX_FILE_BYTES // 1024 // 1024} MB"

# Slack redirects a download it won't serve to the token, most often one without the `files:read` scope.
REDIRECTED = "Slack redirected the download, which usually means the app needs reinstalling for the files:read scope"

MEDIA_TYPES = ("application/pdf", "image/gif", "image/jpeg", "image/png", "image/webp")


class Unreadable(Exception):
    """A reason a shared file wasn't read, told to the model."""


@dataclass
class SharedMedia:
    """An image or PDF shared with a message, for the model to read as it is."""

    name: str
    # One of `MEDIA_TYPES`.
    media_type: str
    data: bytes


@dataclass
class SharedFiles:
    """What the agent reads from a message's files.

    `text` holds each text file and a note for each file that wasn't read, for
    the prompt. `media` holds the images and PDFs to send with it.
    """

    text: str = ""
    media: list[SharedMedia] = field(default_factory=list)


async def _download(token: str | None, file: dict) -> bytes:
    """Download a file Slack hosts, sending the bot token only to Slack's file host.

    A redirect isn't followed, since it could lead anywhere with the token.
    """
    if file.get("mode") == "external" or file.get("is_external"):
        raise Unreadable("it's hosted outside Slack")
    if (file.get("size") or 0) > MAX_FILE_BYTES:
        raise Unreadable(TOO_LARGE)
    url = file.get("url_private")
    if not url:
        raise Unreadable("Slack didn't include a link to download it")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != SLACK_FILE_HOST:
        raise Unreadable("it isn't on Slack's file host")
    async with (
        aiohttp.ClientSession() as http,
        http.get(
            url, headers={"Authorization": f"Bearer {token}"}, allow_redirects=False
        ) as response,
    ):
        if 300 <= response.status < 400:
            raise Unreadable(REDIRECTED)
        if response.status != 200:
            raise Unreadable(f"downloading it returned HTTP {response.status}")
        data = await response.read()
    if len(data) > MAX_FILE_BYTES:
        raise Unreadable(TOO_LARGE)
    return data


def _decoded(data: bytes) -> str | None:
    """A file's bytes as text, or None for a file that isn't text."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if "\0" in text else text


async def read_files(token: str | None, files: Sequence[dict]) -> SharedFiles:
    """Read the files shared with a message. The bot token needs the `files:read` scope."""
    parts: list[str] = []
    media: list[SharedMedia] = []
    for file in files:
        name = file.get("name") or file.get("id") or "a file"
        try:
            data = await _download(token, file)
            if file.get("mimetype") in MEDIA_TYPES:
                media.append(
                    SharedMedia(name=name, media_type=file["mimetype"], data=data)
                )
                continue
            text = _decoded(data)
            if text is None:
                raise Unreadable(
                    "only PNG, JPEG, GIF, and WebP images, PDFs, and text files can be read"
                )
            parts.append(f'<file name="{name}">\n{clip(text, MAX_TEXT_CHARS)}\n</file>')
        except Unreadable as e:
            parts.append(f"({name} wasn't read: {e})")
        except Exception:
            logger.warning("Couldn't read %s", name, exc_info=True)
            parts.append(f"({name} wasn't read: it couldn't be downloaded)")
    return SharedFiles(text="\n\n".join(parts), media=media)
