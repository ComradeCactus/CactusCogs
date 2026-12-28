"""
    Thanks to Igor Pomoaranskiy (https://stackoverflow.com/users/535884/igor-pomaranskiy) for this class
    Found posted to stackexchange here: https://stackoverflow.com/questions/7698231/python-pil-draw-multiline-text-on-image
"""

from PIL import Image, ImageDraw

from .media import EMOJI_RE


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


class InlineText:
    def __init__(self, text, font, max_width, emojis):
        self.font = font
        self.draw = ImageDraw.Draw(Image.new('RGB', (1, 1)))
        self.lines = None
        self.wrapped = None
        if not any(match.group(3) in emojis for match in EMOJI_RE.finditer(text)):
            text = EMOJI_RE.sub(lambda match: f":{match.group(2)}:", text)
            self.wrapped = TextWrapper(text, font, max_width).wrapped_text()
            self.width, self.height = multiline_text_size(self.draw, self.wrapped, font)
            self.line_count = len(self.wrapped.split('\n'))
            return

        self.line_height = max(16, self.draw.textbbox((0, 0), 'A', font=font)[3])
        space = text_width(self.draw, ' ', font)
        self.lines = []
        for line in text.split('\n'):
            if not line:
                continue
            current, current_width = [], 0
            for word in (word.strip() for word in line.split(' ') if word):
                parts = []
                pos = 0
                for match in EMOJI_RE.finditer(word):
                    if match.start() > pos:
                        parts.append(word[pos:match.start()])
                    parts.append(emojis.get(match.group(3)) or f":{match.group(2)}:")
                    pos = match.end()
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
