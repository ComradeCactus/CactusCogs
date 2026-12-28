import asyncio
import base64
import binascii
import logging
import re
from dataclasses import dataclass, field
from io import BytesIO
from urllib.parse import urlsplit

import aiohttp
import discord
from PIL import Image, UnidentifiedImageError
from thumbhash import thumb_hash_to_rgba


EMOJI_RE = re.compile(r"<(a?):([a-zA-Z0-9_]+):([0-9]+)>")
MAX_EMOJIS = 50
MAX_IMAGES = 40
MAX_EMOJI_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 16_000_000
log = logging.getLogger("red.cactuscogs.weeedcog")


def _is_video(attachment):
    return (attachment.content_type or "").startswith("video/") or (
        attachment.content_type is None
        and getattr(attachment, "filename", "").lower().endswith(
            (".mp4", ".mov", ".webm", ".m4v")
        )
    )


def has_video(message):
    return any(_is_video(attachment) for attachment in message.attachments)


class MediaUnavailable(Exception):
    pass


@dataclass
class ComicMedia:
    emojis: dict = field(default_factory=dict)
    images: dict = field(default_factory=dict)
    spoilers: set = field(default_factory=set)
    unavailable_images: set = field(default_factory=set)
    unavailable_stickers: dict = field(default_factory=dict)
    unavailable: int = 0
    budget: list = field(default_factory=lambda: [0])


def _image_attachment(message):
    for attachment in message.attachments:
        if _is_video(attachment):
            continue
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
    sticker_names = {}
    for index, message in enumerate(messages):
        stickers = getattr(message, "stickers", ())
        emoji_size = (
            128 if not message.attachments and not stickers
            and EMOJI_RE.fullmatch(message.content.strip()) else 32
        )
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
        if attachment is not None:
            if attachment.is_spoiler():
                result.spoilers.add(index)
            elif len(image_urls) >= MAX_IMAGES or attachment.size > MAX_IMAGE_BYTES:
                result.unavailable_images.add(index)
                result.unavailable += 1
            else:
                image_urls[index] = attachment.url
        elif stickers:
            sticker = next(
                (item for item in stickers if item.format.name in ("png", "apng", "gif")),
                stickers[0],
            )
            if sticker.format.name not in ("png", "apng", "gif") or len(image_urls) >= MAX_IMAGES:
                result.unavailable_stickers[index] = sticker.name
                result.unavailable += 1
            else:
                image_urls[index] = sticker.url
                sticker_names[index] = sticker.name

    if not emoji_urls and not image_urls:
        return result

    budget = result.budget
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
                    elif key in sticker_names:
                        result.unavailable_stickers[key] = sticker_names[key]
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
                if (key not in result.images and key not in result.unavailable_images
                        and key not in result.unavailable_stickers):
                    if key in sticker_names:
                        result.unavailable_stickers[key] = sticker_names[key]
                    else:
                        result.unavailable_images.add(key)
                    result.unavailable += 1
    return result


def _decode_placeholder(value):
    if not isinstance(value, str) or len(value) > 256:
        raise MediaUnavailable("Invalid video placeholder")
    try:
        data = base64.b64decode(value, validate=True)
        width, height, pixels = thumb_hash_to_rgba(data)
        image = Image.frombytes("RGBA", (width, height), pixels)
        image.thumbnail((96, 96), Image.Resampling.LANCZOS)
        scale = 96 / max(image.size)
        return image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.LANCZOS,
        )
    except (binascii.Error, ValueError, TypeError) as error:
        raise MediaUnavailable("Invalid video placeholder") from error


def _video_embed(source, attachment):
    for embed in getattr(source, "embeds", ()):
        video = getattr(embed, "video", None)
        urls = {url for url in (getattr(video, "url", None), getattr(video, "proxy_url", None)) if url}
        if attachment.url in urls or getattr(attachment, "proxy_url", None) in urls:
            return embed
    return None


async def load_video_previews(entries, result, bot):
    candidates = []
    spoilers = set()
    for index, (action, source) in enumerate(entries):
        attachment = next((item for item in source.attachments if _is_video(item)), None)
        if attachment is None:
            continue
        if attachment.is_spoiler():
            spoilers.add(index)
        elif index not in result.images:
            if len(result.images) + len(candidates) >= MAX_IMAGES:
                result.unavailable += 1
            else:
                candidates.append((index, action, source, attachment))
    if not candidates:
        return spoilers

    raw_tasks = {}
    semaphore = asyncio.Semaphore(4)
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(
        timeout=timeout, auto_decompress=False, headers={"Accept-Encoding": "identity"}
    ) as session:
        async def raw_message(action):
            key = (action.channel.id, action.id)
            if key not in raw_tasks:
                async def fetch():
                    async with semaphore:
                        return await asyncio.wait_for(bot.http.get_message(*key), timeout=8)
                raw_tasks[key] = asyncio.create_task(fetch())
            return await raw_tasks[key]

        async def preview(index, action, source, attachment):
            embed = _video_embed(source, attachment)
            thumbnail = getattr(embed, "thumbnail", None)
            video = getattr(embed, "video", None)
            url = getattr(thumbnail, "proxy_url", None) or getattr(thumbnail, "url", None)
            placeholder = getattr(thumbnail, "placeholder", None) or getattr(video, "placeholder", None)
            if url:
                try:
                    async with semaphore:
                        data = await _download(session, url, MAX_IMAGE_BYTES, result.budget)
                    result.images[index] = await asyncio.get_running_loop().run_in_executor(
                        None, _decode_image, data, 96
                    )
                    return
                except (MediaUnavailable, aiohttp.ClientError, asyncio.TimeoutError) as error:
                    log.warning("Could not retrieve a video thumbnail: %s", type(error).__name__)
            if not placeholder:
                try:
                    raw = await raw_message(action)
                    if source is not action:
                        snapshot_index = next(
                            i for i, snapshot in enumerate(action.message_snapshots)
                            if snapshot is source
                        )
                        raw = raw["message_snapshots"][snapshot_index]["message"]
                    raw_attachment = next(
                        (item for item in raw.get("attachments", ())
                         if str(item.get("id")) == str(attachment.id)), {}
                    )
                    raw_thumbnail = raw_attachment.get("thumbnail") or {}
                    url = raw_thumbnail.get("proxy_url") or raw_thumbnail.get("url")
                    placeholder = raw_thumbnail.get("placeholder") or raw_attachment.get("placeholder")
                except (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError,
                        KeyError, IndexError, OSError) as error:
                    log.warning("Could not retrieve video preview metadata: %s", type(error).__name__)
                    result.unavailable += 1
                else:
                    if url:
                        try:
                            async with semaphore:
                                data = await _download(session, url, MAX_IMAGE_BYTES, result.budget)
                            result.images[index] = await asyncio.get_running_loop().run_in_executor(
                                None, _decode_image, data, 96
                            )
                            return
                        except (MediaUnavailable, aiohttp.ClientError, asyncio.TimeoutError) as error:
                            log.warning("Could not retrieve a video thumbnail: %s", type(error).__name__)
                            if not placeholder:
                                result.unavailable += 1
            if placeholder:
                try:
                    result.images[index] = await asyncio.get_running_loop().run_in_executor(
                        None, _decode_placeholder, placeholder
                    )
                except MediaUnavailable:
                    log.warning("Could not decode a video placeholder")
                    result.unavailable += 1

        tasks = [asyncio.create_task(preview(*candidate)) for candidate in candidates]
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=30)
        except asyncio.TimeoutError:
            log.warning("Timed out while retrieving video previews")
            result.unavailable += sum(index not in result.images for index, *_ in candidates)
    return spoilers
