"""Bounded, strict UTF-8 reader for an options line and one v1 recording file."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
from contextlib import contextmanager

MAX_UPLOAD = 256 * 1024 * 1024
MAX_FRAMES = 10_000
MAX_TOKEN = 2 * 1024 * 1024
_OPTIONS = 65536
_BLOCK = 65536


def _canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


class FrameStore:
    """Canonical lines in a request-private temporary file. Only offsets stay in memory."""

    def __init__(self, stream):
        self.stream = stream
        self.offsets = []

    def append(self, row):
        if len(self) >= MAX_FRAMES or not isinstance(row, dict):
            raise ValueError("Invalid recording frame or count.")
        self.offsets.append(self.stream.tell())
        self.stream.write(_canonical(row) + b"\n")

    def __len__(self):
        return len(self.offsets)

    def __getitem__(self, index):
        self.stream.seek(self.offsets[index])
        return json.loads(self.stream.readline())

    def chunks(self, recording):
        """The same canonical bytes back the upload digest and the archive download."""
        yield b"{"
        for index, key in enumerate(sorted(recording)):
            if index:
                yield b","
            yield _canonical(key) + b":"
            if key == "observations":
                yield b"["
                self.stream.seek(0)
                for i, row in enumerate(self.stream):
                    yield (b"," if i else b"") + row[:-1]
                yield b"]"
            else:
                yield _canonical(recording[key])
        yield b"}"

    def digest(self, recording):
        digest = hashlib.sha256()
        for chunk in self.chunks(recording):
            digest.update(chunk)
        return digest.hexdigest()


class _Reader:
    """Only the outer object and observations array span unbounded JSON tokens."""

    def __init__(self, stream, decoder):
        self.stream = stream
        self.decoder = decoder
        self.buffer = ""
        self.offset = 0

    def peek(self):
        while True:
            if self.offset == len(self.buffer):
                self.buffer = self.stream.read(_BLOCK)
                self.offset = 0
                if not self.buffer:
                    return ""
            char = self.buffer[self.offset]
            if char not in " \r\n\t":
                return char
            self.offset += 1

    def expect(self, token):
        if self.peek() != token:
            raise ValueError("Invalid recording format.")
        self.offset += 1

    def value(self):
        self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.offset)
            except json.JSONDecodeError:
                remainder = self.buffer[self.offset :]
                if len(remainder) >= MAX_TOKEN:
                    raise ValueError("Recording field too large.") from None
                chunk = self.stream.read(_BLOCK)
                if not chunk:
                    raise ValueError("Incomplete recording.") from None
                self.buffer = remainder + chunk
                self.offset = 0
            else:
                if end - self.offset > MAX_TOKEN:
                    raise ValueError("Recording field too large.")
                self.offset = end
                return value

    def recording(self, rows):
        result = {}
        self.expect("{")
        while True:
            key = self.value()
            if key in result or key not in ("format", "market_id", "observations", "provider", "source"):
                raise ValueError("Invalid recording fields.")
            self.expect(":")
            if key == "observations":
                self.expect("[")
                while True:
                    rows.append(self.value())
                    if self.peek() == "]":
                        break
                    self.expect(",")
                self.expect("]")
                result[key] = rows
            else:
                result[key] = self.value()
            if self.peek() == "}":
                break
            self.expect(",")
        self.expect("}")
        if self.peek():
            raise ValueError("Unexpected recording suffix.")
        return result


@contextmanager
def read_import(upload, unique_keys, *, preview=False):
    upload.seek(0)
    decoder = json.JSONDecoder(object_pairs_hook=unique_keys)
    options = {}
    if not preview:
        line = upload.readline(_OPTIONS + 1)
        if len(line) > _OPTIONS or not line.endswith(b"\n"):
            raise ValueError("Invalid replay header.")
        options = decoder.decode(line.decode("utf-8"))
        if not isinstance(options, dict) or "recording" in options:
            raise ValueError("Invalid replay options.")
    with tempfile.TemporaryFile() as frames, io.TextIOWrapper(upload, encoding="utf-8") as text:
        recording = _Reader(text, decoder).recording(FrameStore(frames))
        yield {**options, "recording": recording}
