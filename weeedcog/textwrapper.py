"""
    Thanks to Igor Pomoaranskiy (https://stackoverflow.com/users/535884/igor-pomaranskiy) for this class
    Found posted to stackexchange here: https://stackoverflow.com/questions/7698231/python-pil-draw-multiline-text-on-image
"""

from copy import copy

import emoji
from PIL import Image, ImageDraw, ImageFont, features

from .formatting import emoji_spans


def text_width(draw, text, font):
    left, _, right, _ = draw.textbbox((0, 0), text, font=font)
    return right - left


def multiline_text_size(draw, text, font):
    lines = text.split('\n')
    width = max(text_width(draw, line, font) for line in lines)
    # Match Pillow 9's multiline_textsize line height and default spacing.
    line_height = draw.textbbox((0, 0), 'A', font=font)[3]
    return width, len(lines) * line_height + (len(lines) - 1) * 4


class TextWrapper(object):
    """
        Helper class to wrap text in lines, based on given text, font
        and max allowed line width.
    """

    def __init__(self, text, font, max_width):
        self.text = text
        self.text_lines = [
            ' '.join([w.strip() for w in l.split(' ') if w])
            for l in text.split('\n')
            if l
        ]
        self.font = font
        self.max_width = max_width

        self.draw = ImageDraw.Draw(
            Image.new(
                mode='RGB',
                size=(100, 100)
            )
        )

        self.space_width = text_width(self.draw, ' ', self.font)

    def get_text_width(self, text):
        return text_width(self.draw, text, self.font)

    def wrapped_text(self):
        wrapped_lines = []
        buf = []
        buf_width = 0

        for line in self.text_lines:
            for word in line.split(' '):
                word_width = self.get_text_width(word)

                expected_width = word_width if not buf else \
                    buf_width + self.space_width + word_width

                if expected_width <= self.max_width:
                    # word fits in line
                    buf_width = expected_width
                    buf.append(word)
                else:
                    # word doesn't fit in line
                    wrapped_lines.append(' '.join(buf))
                    buf = [word]
                    buf_width = word_width

            if buf:
                wrapped_lines.append(' '.join(buf))
                buf = []
                buf_width = 0

        return '\n'.join(wrapped_lines)


class UnicodeEmojiRenderer:
    def __init__(self, font_path):
        self.font_path = font_path
        self.font = None
        self.font_checked = False
        self.cache = {}
        self.errors = set()

    def render(self, value, size):
        key = (value, size)
        if key in self.cache:
            return self.cache[key]
        if len(self.cache) >= 200:
            self.errors.add("the Unicode emoji limit was reached")
            return None
        if not self.font_checked:
            self.font_checked = True
            if not features.check("raqm"):
                self.errors.add("Pillow lacks libraqm text-shaping support")
            else:
                try:
                    self.font = ImageFont.truetype(
                        self.font_path, 109, layout_engine=ImageFont.Layout.RAQM
                    )
                except (OSError, ValueError):
                    self.errors.add("the bundled Noto Color Emoji font could not be loaded")
        if self.font is None:
            self.cache[key] = None
            return None
        try:
            draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
            left, top, right, bottom = draw.textbbox(
                (0, 0), value, font=self.font, embedded_color=True
            )
            advance = draw.textlength(value, font=self.font, embedded_color=True)
            default_advance = draw.textlength("😀", font=self.font, embedded_color=True)
            if right <= left or bottom <= top or advance > default_advance * 1.5:
                raise ValueError("Unsupported emoji sequence")
            image = Image.new("RGBA", (right - left, bottom - top))
            ImageDraw.Draw(image).text(
                (-left, -top), value, font=self.font, embedded_color=True
            )
            if image.getbbox() is None:
                raise ValueError("Unsupported emoji glyph")
            image.thumbnail((size, size), Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            self.errors.add("the bundled font or Pillow cannot render some Unicode emoji")
            image = None
        self.cache[key] = image
        return image


class InlineText:
    def __init__(self, text, font, max_width, emojis, unicode_renderer=None, emoji_size=16):
        self.font = font
        self.draw = ImageDraw.Draw(Image.new('RGB', (1, 1)))
        self.lines = None
        self.wrapped = None
        rendered = {}

        def part_for(span):
            if span.value in rendered:
                return rendered[span.value]
            if span.custom_id is not None:
                image = emojis.get(span.custom_id)
                if image is not None:
                    scale = min(emoji_size / image.width, emoji_size / image.height)
                    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
                    result = image.resize(size, Image.Resampling.LANCZOS)
                else:
                    result = f":{span.name}:"
            else:
                image = unicode_renderer.render(span.value, emoji_size) if unicode_renderer else None
                result = image if image is not None else (
                    emoji.demojize(span.value) if unicode_renderer else span.value
                )
            rendered[span.value] = result
            return result

        spans = emoji_spans(text)
        if not any(not isinstance(part_for(span), str) for span in spans):
            for span in reversed(spans):
                text = text[:span.start] + part_for(span) + text[span.end:]
            self.wrapped = TextWrapper(text, font, max_width).wrapped_text()
            self.width, self.height = multiline_text_size(self.draw, self.wrapped, font)
            self.line_count = len(self.wrapped.split('\n'))
            return

        self.line_height = max(emoji_size, self.draw.textbbox((0, 0), 'A', font=font)[3])
        space = text_width(self.draw, ' ', font)
        self.lines = []
        for line in text.split('\n'):
            if not line:
                continue
            current, current_width = [], 0
            for word in (word.strip() for word in line.split(' ') if word):
                parts = []
                pos = 0
                for span in emoji_spans(word):
                    if span.start > pos:
                        parts.append(word[pos:span.start])
                    parts.append(part_for(span))
                    pos = span.end
                if pos < len(word):
                    parts.append(word[pos:])
                word_width = sum(self._width(part) for part in parts)
                if word_width > max_width:
                    if current:
                        self.lines.append((current, current_width))
                        current, current_width = [], 0
                    for part in parts:
                        pieces = part if isinstance(part, str) and self._width(part) > max_width else [part]
                        for piece in pieces:
                            piece_width = self._width(piece)
                            if current and current_width + piece_width > max_width:
                                self.lines.append((current, current_width))
                                current, current_width = [], 0
                            current.append(piece)
                            current_width += piece_width
                    continue
                expected = current_width + (space if current else 0) + word_width
                if current and expected > max_width:
                    self.lines.append((current, current_width))
                    current, current_width = [], 0
                if current:
                    current.append(' ')
                    current_width += space
                current.extend(parts)
                current_width += word_width
            if current:
                self.lines.append((current, current_width))
        if not self.lines:
            self.lines.append(([], 0))
        self.width = max(width for _, width in self.lines)
        self.line_count = len(self.lines)
        self.height = self.line_count * self.line_height + (self.line_count - 1) * 4

    def split(self, max_height):
        if self.lines is None or self.height <= max_height:
            return [self]
        max_lines = max(1, (max_height + 4) // (self.line_height + 4))
        chunks = []
        for start in range(0, len(self.lines), max_lines):
            chunk = copy(self)
            chunk.lines = self.lines[start:start + max_lines]
            chunk.width = max(width for _, width in chunk.lines)
            chunk.line_count = len(chunk.lines)
            chunk.height = chunk.line_count * chunk.line_height + (chunk.line_count - 1) * 4
            chunks.append(chunk)
        return chunks

    def _width(self, part):
        return text_width(self.draw, part, self.font) if isinstance(part, str) else part.width

    def render(self, canvas, draw, xy):
        if self.lines is None:
            draw.multiline_text(xy, self.wrapped, font=self.font, fill="white")
            return
        x, y = xy
        for parts, _ in self.lines:
            offset = 0
            for part in parts:
                if isinstance(part, str):
                    draw.text((x + offset, y), part, font=self.font, fill="white")
                else:
                    canvas.paste(part, (x + offset, y + self.line_height - part.height), part)
                offset += self._width(part)
            y += self.line_height + 4
