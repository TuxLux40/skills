"""Per-stage timing summary read from the LLM call log (`.okf-llm-log.jsonl`)."""

import json
from dataclasses import dataclass
from pathlib import Path

STAGE_LABELS = {
    "transcribe_page": "page transcription (vision)",
    "describe_image": "image description (vision)",
    "extract": "extraction",
    "verify": "fact check",
    "folder_summary": "folder summary",
    "synthesis": "synthesis",
    "synthesis_matter": "synthesis (matter)",
    "chat": "other calls",
}


@dataclass
class StageTiming:
    """Calls and summed request time of one stage."""

    calls: int = 0
    failures: int = 0
    seconds: float = 0.0
    queued: float = 0.0
    longest: float = 0.0


def read_call_timings(log_path: Path, offset: int = 0) -> dict[str, StageTiming]:
    """Sum the call log from byte `offset` on, per `kind` (older records without one count as 'chat').

    Seconds are request time: the time a call waited for a free slot (`queued_ms`) is counted apart.
    """
    stages: dict[str, StageTiming] = {}
    if not log_path.is_file():
        return stages
    with log_path.open("rb") as handle:
        handle.seek(offset)
        for raw in handle:
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            stage = stages.setdefault(str(record.get("kind") or "chat"), StageTiming())
            queued = float(record.get("queued_ms") or 0) / 1000
            # `duration_ms` is the whole call; the time spent waiting for a free request slot is not
            # request time, so overlap is measured on what remains.
            duration = max(float(record.get("duration_ms") or 0) / 1000 - queued, 0.0)
            stage.queued += queued
            stage.calls += 1
            stage.failures += 0 if record.get("success", True) else 1
            stage.seconds += duration
            stage.longest = max(stage.longest, duration)
    return stages


def format_call_timings(stages: dict[str, StageTiming], wall_seconds: float, jobs: int) -> str:
    """Human-readable table: summed request time per stage next to the run's wall time."""
    lines = [f"Timing: wall {wall_seconds:.0f}s with --jobs {jobs}"]
    total = sum(stage.seconds for stage in stages.values())
    for kind, stage in sorted(stages.items(), key=lambda item: -item[1].seconds):
        failed = f", {stage.failures} failed" if stage.failures else ""
        queue = f", {stage.queued:.1f}s queued" if stage.queued >= 0.5 else ""
        lines.append(
            f"  {STAGE_LABELS.get(kind, kind):<28} {stage.calls:>3} call(s){failed}, "
            f"{stage.seconds:6.1f}s summed, longest {stage.longest:.1f}s{queue}"
        )
    if total and wall_seconds:
        lines.append(f"  summed request time {total:.0f}s = {total / wall_seconds:.1f}x the wall time (overlap)")
    return "\n".join(lines)
