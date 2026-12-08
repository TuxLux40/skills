"""Tests for the per-stage timing summary of the LLM call log."""

import json
from pathlib import Path

from app.services.call_timing import format_call_timings, read_call_timings


def _record(kind: str | None, duration_ms: int, success: bool = True, queued_ms: int = 0) -> str:
    record: dict[str, object] = {"duration_ms": duration_ms, "success": success, "queued_ms": queued_ms}
    if kind is not None:
        record["kind"] = kind
    return json.dumps(record) + "\n"


def test_timings_are_summed_per_kind_from_the_offset(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    log.write_text(_record("extract", 99000), encoding="utf-8")
    offset = log.stat().st_size
    with log.open("a", encoding="utf-8") as handle:
        handle.write(_record("transcribe_page", 20000))
        handle.write(_record("transcribe_page", 30000))
        handle.write(_record("verify", 10000, success=False))
        handle.write("not json\n")
        handle.write(_record(None, 1000))

    stages = read_call_timings(log, offset)

    assert stages["transcribe_page"].calls == 2
    assert stages["transcribe_page"].seconds == 50
    assert stages["transcribe_page"].longest == 30
    assert stages["verify"].failures == 1
    assert stages["chat"].calls == 1
    assert "extract" not in stages


def test_missing_log_gives_no_timings(tmp_path: Path) -> None:
    assert read_call_timings(tmp_path / "missing.jsonl") == {}


def test_format_lists_stages_by_time_and_reports_overlap(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    log.write_text(_record("extract", 40000) + _record("transcribe_page", 80000), encoding="utf-8")

    text = format_call_timings(read_call_timings(log), wall_seconds=60, jobs=4)

    assert "wall 60s with --jobs 4" in text
    assert text.index("page transcription") < text.index("extraction")
    assert "2.0x the wall time" in text


def test_time_waiting_for_a_slot_is_not_counted_as_request_time(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    # Four serialized 1 s calls with a cap of 1: durations 1+2+3+4 s, but only 4 s of requests.
    log.write_text(
        "".join(_record("extract", 1000 * n, queued_ms=1000 * (n - 1)) for n in range(1, 5)), encoding="utf-8"
    )

    stages = read_call_timings(log)
    text = format_call_timings(stages, wall_seconds=4, jobs=4)

    assert stages["extract"].seconds == 4
    assert stages["extract"].queued == 6
    assert "1.0x the wall time" in text
    assert "6.0s queued" in text
