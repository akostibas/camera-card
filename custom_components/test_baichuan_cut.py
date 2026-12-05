# /// script
# requires-python = ">=3.13"
# dependencies = ["reolink-aio==0.23.0"]  # match manifest.json
# ///
"""Check which NVR recording file a cut picks, and how its footage is read. Free: no NVR is contacted.

  uv run custom_components/test_baichuan_cut.py
"""
import asyncio
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "reolink"))  # the module alone: the package needs Home Assistant
from baichuan_cut import find_file, parse_bcmedia  # noqa: E402


def _t(tag, t):
    return f"<{tag}>" + "".join(f"<{k}>{getattr(t, k)}</{k}>" for k in ("year", "month", "day", "hour", "minute", "second")) + f"</{tag}>"


class FakeNvr:
    def __init__(self, *files):
        self.files = files

    async def send(self, cmd_id, channel, body, **_):
        if cmd_id == 14:
            return "<handle>7</handle>"
        return "".join(f"<FileInfo><name>{n}</name><Id>id-{n}</Id>{_t('startTime', s)}{_t('endTime', e)}</FileInfo>"
                       for n, s, e in self.files) if cmd_id == 15 else ""


def at(hms):
    return datetime.fromisoformat(f"2026-11-26T{hms}")


def find(nvr, start, end):
    return asyncio.run(find_file(nvr, "uid", 1, "main", at(start), at(end)))


def test_file_contains_start():
    nvr = FakeNvr(("a", at("11:40:00"), at("11:43:50")), ("b", at("11:43:52"), at("11:44:30")))
    assert find(nvr, "11:43:34", "11:43:54") == ("a", "id-a", at("11:43:34"), at("11:43:50"))


def test_file_starts_inside_range():
    nvr = FakeNvr(("a", at("11:20:00"), at("11:21:00")), ("b", at("11:43:37"), at("11:43:59")),
                  ("c", at("11:43:50"), at("11:44:30")))
    assert find(nvr, "11:43:34", "11:43:54") == ("b", "id-b", at("11:43:37"), at("11:43:54"))


def test_no_overlap_raises():
    nvr = FakeNvr(("a", at("11:20:00"), at("11:21:00")), ("b", at("11:43:54"), at("11:44:30")))
    try:
        find(nvr, "11:43:34", "11:43:54")
    except LookupError as e:
        assert "11:20:00-11:21:00, 11:43:54-11:44:30" in str(e), e
    else:
        raise AssertionError("expected LookupError")


def test_parse_bcmedia():
    def le(n, w=4):
        return n.to_bytes(w, "little")

    def frame(tag, us, data, extra=b""):
        return tag + b"H264" + le(len(data)) + le(len(extra)) + le(us) + le(0) + extra + data + b"\0" * ((8 - len(data) % 8) % 8)

    def aac(data):
        return b"05wb" + le(len(data), 2) * 2 + data + b"\0" * ((8 - len(data) % 8) % 8)

    media = (b"1001" + bytes(28) + aac(b"early")
             + frame(b"00dc", 1_000_000, b"IFRAME", extra=bytes(8)) + aac(b"A1")
             + frame(b"01dc", 1_100_000, b"P1") + frame(b"01dc", 1_200_000, b"P2") + aac(b"A2"))
    codec, video, audio, fps = parse_bcmedia(media)
    assert (codec, video, audio) == ("H264", b"IFRAMEP1P2", b"A1A2"), (codec, video, audio)  # pre-video audio dropped
    assert abs(fps - 10) < 1e-9, fps


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
