"""Regression tests for uuid7 (the version nibble must survive rand_a packing)."""

from __future__ import annotations

import time
import uuid

from agent_bridge.db.base import uuid7


def test_uuid7_is_version_7_with_rfc_variant_bits() -> None:
    ids = [uuid7() for _ in range(2000)]
    for value in ids:
        assert (value.int >> 76) & 0xF == 0x7, "version nibble must be 7"
        assert (value.int >> 62) & 0b11 == 0b10, "variant bits must be 10"


def test_uuid7_carries_unix_ms_timestamp() -> None:
    before_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    value = uuid7()
    after_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    embedded_ms = value.int >> 80
    assert before_ms <= embedded_ms <= after_ms


def test_uuid7_is_time_ordered() -> None:
    time.sleep(0.002)
    earlier = uuid7()
    time.sleep(0.005)
    later = uuid7()
    assert earlier < later
