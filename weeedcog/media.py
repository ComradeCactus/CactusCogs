import asyncio
import re
from dataclasses import dataclass, field
from io import BytesIO
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, UnidentifiedImageError


EMOJI_RE = re.compile(r"<(a?):([a-zA-Z0-9_]+):([0-9]+)>")
MAX_EMOJIS = 50
MAX_IMAGES = 40
MAX_EMOJI_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 16_000_000


def is_video_only(message):
    return (
        not message.content.strip()
        and bool(message.attachments)
        and all(
            (attachment.content_type or "").startswith("video/")
            or (
                attachment.content_type is None
                and getattr(attachment, "filename", "").lower().endswith(
                    (".mp4", ".mov", ".webm", ".m4v")
                )
            )
            for attachment in message.attachments
        )
    )


class MediaUnavailable(Exception):
    pass


@dataclass
class ComicMedia:
    emojis: dict = field(default_factory=dict)
    images: dict = field(default_factory=dict)
    spoilers: set = field(default_factory=set)
    unavailable_images: set = field(default_factory=set)
    unavailable: int = 0


def _image_attachment(message):
    for attachment in message.attachments:
        content_type = attachment.content_type
        if (content_type and content_type.startswith("image/")) or (
            content_type is None and attachment.width and attachment.height
        ):
            return attachment
    return None


def _decode_image(data, size):
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in {"PNG", "JPEG", "GIF", "WEBP"}:
                raise MediaUnavailable("Unsupported image format")
            if image.width * image.height > MAX_PIXELS:
                raise MediaUnavailable("Image dimensions exceed the limit")
            image.seek(0)
            image.thumbnail((size, size))
            return image.convert("RGBA")
    except (
        UnidentifiedImageError, OSError, Image.DecompressionBombError,
        Image.DecompressionBombWarning, SyntaxError, ValueError,
    ) as error:
        raise MediaUnavailable("Image could not be decoded") from error


async def _download(session, url, limit, budget):
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"cdn.discordapp.com", "media.discordapp.net"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            raise MediaUnavailable("Untrusted media URL")
    except ValueError as error:
        raise MediaUnavailable("Invalid media URL") from error

    async with session.get(url, allow_redirects=False) as response:
        if response.status != 200:
            raise MediaUnavailable("Discord media download failed")
        if response.content_length is not None and response.content_length > limit:
            raise MediaUnavailable("Media exceeds the size limit")
        data = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            budget[0] += len(chunk)
            if len(data) + len(chunk) > limit or budget[0] > MAX_TOTAL_BYTES:
                raise MediaUnavailable("Media exceeds the download limit")
            data.extend(chunk)
        return bytes(data)


async def load_media(messages):
    result = ComicMedia()
    emoji_urls = {}
    image_urls = {}
    for index, message in enumerate(messages):
        emoji_size = 128 if not message.attachments and EMOJI_RE.fullmatch(message.content.strip()) else 32
        for match in EMOJI_RE.finditer(message.content):
            animated, _, emoji_id = match.groups()
            if emoji_id in emoji_urls and emoji_urls[emoji_id][1] >= emoji_size:
                continue
            if emoji_id not in emoji_urls and len(emoji_urls) >= MAX_EMOJIS:
                result.unavailable += 1
                continue
            extension = "gif" if animated else "png"
            emoji_urls[emoji_id] = (
                f"https://cdn.discordapp.com/emojis/{emoji_id}.{extension}?size={emoji_size}",
                emoji_size,
            )
        attachment = _image_attachment(message)
        if attachment is None:
            continue
        if attachment.is_spoiler():
            result.spoilers.add(index)
        elif len(image_urls) >= MAX_IMAGES or attachment.size > MAX_IMAGE_BYTES:
            result.unavailable_images.add(index)
            result.unavailable += 1
        else:
            image_urls[index] = attachment.url

    if not emoji_urls and not image_urls:
        return result

    budget = [0]
    failed_emojis = set()
    semaphore = asyncio.Semaphore(4)
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(
        timeout=timeout, auto_decompress=False, headers={"Accept-Encoding": "identity"}
    ) as session:
        async def fetch(key, url, is_emoji, size):
            async with semaphore:
                try:
                    data = await _download(
                        session, url, MAX_EMOJI_BYTES if is_emoji else MAX_IMAGE_BYTES, budget
                    )
                    image = await asyncio.get_running_loop().run_in_executor(
                        None, _decode_image, data, size
                    )
                except (MediaUnavailable, aiohttp.ClientError, asyncio.TimeoutError):
                    result.unavailable += 1
                    if is_emoji:
                        failed_emojis.add(key)
                    else:
                        result.unavailable_images.add(key)
                    return
                if is_emoji:
                    result.emojis[key] = image
                else:
                    result.images[key] = image

        tasks = [
            asyncio.create_task(fetch(key, url, True, 96 if size == 128 else 32))
            for key, (url, size) in emoji_urls.items()
        ] + [
            asyncio.create_task(fetch(key, url, False, 96)) for key, url in image_urls.items()
        ]
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=30)
        except asyncio.TimeoutError:
            for key in emoji_urls:
                if key not in result.emojis and key not in failed_emojis:
                    result.unavailable += 1
            for key in image_urls:
                if key not in result.images and key not in result.unavailable_images:
                    result.unavailable_images.add(key)
                    result.unavailable += 1
    return result
