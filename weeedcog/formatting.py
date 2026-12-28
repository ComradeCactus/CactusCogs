from dataclasses import dataclass
from urllib.parse import urlsplit

import emoji
from linkify_it import LinkifyIt
from linkify_it.tlds import TLDS

from .media import EMOJI_RE


LINKIFY = LinkifyIt().tlds(TLDS)


@dataclass(frozen=True)
class EmojiSpan:
    start: int
    end: int
    value: str
    custom_id: str = None
    name: str = None


def emoji_spans(text):
    custom = [
        EmojiSpan(match.start(), match.end(), match.group(), match.group(3), match.group(2))
        for match in EMOJI_RE.finditer(text)
    ]
    unicode = [
        EmojiSpan(item["match_start"], item["match_end"], item["emoji"])
        for item in emoji.emoji_list(text)
        if text[item["match_end"]:item["match_end"] + 1] != "\ufe0e"
        and not any(
            item["match_start"] < span.end and item["match_end"] > span.start
            for span in custom
        )
    ]
    return sorted(custom + unicode, key=lambda span: span.start)


def emoji_only_size(text, attachments):
    spans = emoji_spans(text)
    if attachments or not spans or len(spans) > 7:
        return 16
    previous = 0
    for span in spans:
        if text[previous:span.start].strip():
            return 16
        previous = span.end
    return 21 if not text[previous:].strip() else 16


def format_urls(text):
    matches = LINKIFY.match(text) or []
    for match in reversed(matches):
        if match.schema not in ("", "http:", "https:", "ftp:"):
            continue
        try:
            hostname = urlsplit(match.url).hostname
        except ValueError:
            continue
        if not hostname:
            continue
        start, end = match.index, match.last_index
        if start > 0 and end < len(text) and text[start - 1] == "<" and text[end] == ">":
            start -= 1
            end += 1
        text = f"{text[:start]}🔗 {hostname}{text[end:]}"
    return text
