"""Bounded, strict UTF-8 reader for one v1 recording file, after a replay's options line."""

from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
from contextlib import contextmanager

MAX_UPLOAD = 256 * 1024 * 1024
MAX_FRAMES = 10_000
MAX_TOKEN = 2 * 1024 * 1024
_OPTIONS = 65536
_BLOCK = 65536
_SPACE = re.compile(r"[ \t\n\r]*")


def _canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


class Cancelled(Exception):
    """The request ended. Not a ValueError, so no replay check can report it as a refusal."""


class FrameStore:
    """Canonical lines in a request-private temporary file. Only offsets stay in memory."""

    def __init__(self, stream, stop=None, announce=None):
        self.stream = stream
        self.stop = stop
        self.announce = announce
        self.offsets = []

    def check(self):
        """Stop at the next observation once the request has ended."""
        if self.stop is not None and self.stop.is_set():
            raise Cancelled

    def observe(self, index):
        """Before each observation's check. Replay calls it only once every check of the recording has passed."""
        self.check()
        if not index and self.announce is not None:
            self.announce()

    def append(self, row):
        self.check()
        if len(self) >= MAX_FRAMES:
            raise ValueError(f"Supply 2 to {MAX_FRAMES} observations.")
        # Any JSON value is kept, so replay refuses a malformed observation exactly as it does for a small file.
        self.offsets.append(self.stream.tell())
        self.stream.write(_canonical(row) + b"\n")

    def __len__(self):
        return len(self.offsets)

    def __getitem__(self, index):
        self.check()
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
        """Hash exactly the bytes of the canonical object, independent of chunk boundaries."""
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
            self.offset = _SPACE.match(self.buffer, self.offset).end()
            if self.offset < len(self.buffer):
                return self.buffer[self.offset]
            self.buffer = self.stream.read(_BLOCK)
            self.offset = 0
            if not self.buffer:
                return ""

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
                # Read at least as much again, so a long token is parsed a few times, not once per block.
                chunk = self.stream.read(max(_BLOCK, len(remainder)))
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
                # An empty array reaches replay, which names the observation count as it does for a small file.
                more = self.peek() != "]"
                while more:
                    rows.append(self.value())
                    more = self.peek() != "]"
                    if more:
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
def read_import(upload, unique_keys, stop=None, announce=None, *, preview=False):
    upload.seek(0)
    decoder = json.JSONDecoder(object_pairs_hook=unique_keys)
    options = {}
    # A preview sends the recording file alone. A replay sends its options line first.
    if not preview:
        line = upload.readline(_OPTIONS + 1)
        if len(line) > _OPTIONS or not line.endswith(b"\n"):
            raise ValueError("Invalid replay header.")
        options = decoder.decode(line.decode("utf-8"))
        if not isinstance(options, dict) or "recording" in options:
            raise ValueError("Invalid replay options.")
    # utf-8-sig drops one byte order mark at the start of the file, as a browser reading it does.
    # No newline translation: the parser reads exactly the bytes that were sent.
    with tempfile.TemporaryFile() as frames, io.TextIOWrapper(upload, encoding="utf-8-sig", newline="") as text:
        recording = _Reader(text, decoder).recording(FrameStore(frames, stop, announce))
        yield {**options, "recording": recording}
