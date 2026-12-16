"""Check the request fields the cloud client derives from this host."""

import time

import pytest

from devices.xiaomi.cloud.api import timezone_cookie


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            (2026, 7, 1, 12, 0, 0, 2, 182, 1, "CEST", 7_200),
            "timezone=GMT%2B02%3A00; is_daylight=1; dst_offset=3600000",
        ),
        (
            (2026, 12, 15, 12, 0, 0, 1, 349, 0, "IST", 19_800),
            "timezone=GMT%2B05%3A30; is_daylight=0; dst_offset=0",
        ),
        (
            (2026, 12, 15, 12, 0, 0, 1, 349, 0, "EST", -18_000),
            "timezone=GMT-05%3A00; is_daylight=0; dst_offset=0",
        ),
    ],
)
def test_timezone_cookie_follows_the_clock(fields: tuple[object, ...], expected: str) -> None:
    assert timezone_cookie(time.struct_time(fields)) == expected
