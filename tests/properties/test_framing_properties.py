"""Properties of the frames of the device protocol (P-01 to P-03): a message comes out as it went
in whatever way the bytes are cut up on the way, and a bad length is always found."""

import json
import struct
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pulseguard.protocol.framing import FrameDecoder, encode_frame

pytestmark = pytest.mark.rule("REQ-CON-01")

MAX_FRAME = 4096  # P-02, written here and not imported: a changed limit must fail these tests

scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2**53), max_value=2**53),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=40),
)
messages = st.dictionaries(st.text(max_size=12), scalars, max_size=8)


def cut(data: bytes, points: list[int]) -> list[bytes]:
    """`data` cut at the given places (any order, repeats and ends allowed) into chunks."""
    edges = sorted({0, len(data), *(p % (len(data) + 1) for p in points)})
    return [data[a:b] for a, b in zip(edges, edges[1:], strict=False)]


def decode(chunks: list[bytes]) -> tuple[list[bytes], FrameDecoder]:
    decoder = FrameDecoder()
    frames: list[bytes] = []
    for chunk in chunks:
        found, error = decoder.feed(chunk)
        assert error is None
        frames += found
    return frames, decoder


@given(st.lists(messages, min_size=1, max_size=6), st.lists(st.integers(min_value=0), max_size=30))
def test_frames_come_out_as_they_went_in_however_the_bytes_are_cut(
    sent: list[dict[str, Any]], points: list[int]
) -> None:
    data = b"".join(encode_frame(m) for m in sent)
    frames, decoder = decode(cut(data, points))
    assert [json.loads(f) for f in frames] == sent
    assert not decoder.pending


@given(messages, st.integers(min_value=1))
def test_a_frame_that_is_not_all_there_yields_nothing_and_is_held_back(
    message: dict[str, Any], missing: int
) -> None:
    data = encode_frame(message)
    short = data[: len(data) - 1 - missing % (len(data) - 1)] if len(data) > 1 else b""
    frames, decoder = decode([short])
    assert frames == []
    assert decoder.pending == bool(short)


@given(
    st.lists(messages, max_size=4),
    st.one_of(st.just(0), st.integers(min_value=MAX_FRAME + 1, max_value=2**32 - 1)),
    st.binary(max_size=20),
)
def test_a_length_outside_the_allowed_range_is_found_and_the_frames_before_it_are_kept(
    sent: list[dict[str, Any]], length: int, after: bytes
) -> None:
    data = b"".join(encode_frame(m) for m in sent) + struct.pack(">I", length) + after
    frames, error = FrameDecoder().feed(data)
    assert [json.loads(f) for f in frames] == sent
    assert error is not None


OVERHEAD = len('{"x":""}')  # the bytes of the message around its text


@given(st.integers(min_value=MAX_FRAME - OVERHEAD + 1, max_value=MAX_FRAME * 3))
def test_a_message_that_would_not_fit_in_a_frame_is_not_encoded(text_length: int) -> None:
    with pytest.raises(ValueError, match="P-02"):
        encode_frame({"x": "a" * text_length})


@given(st.integers(min_value=OVERHEAD, max_value=MAX_FRAME))
def test_a_message_of_up_to_4096_bytes_is_encoded_and_decoded_whole(size: int) -> None:
    frames, error = FrameDecoder().feed(encode_frame({"x": "a" * (size - OVERHEAD)}))
    assert error is None
    assert [len(f) for f in frames] == [size]
