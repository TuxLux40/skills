"""Tests for the per-folder aggregate ingest pipeline."""

import threading
import time
from pathlib import Path

import pytest

from app.exceptions import LLMClientError
from app.services import ingest as ingest_module
from app.services.ingest import folder_summary_path, ingest_folder, load_existing_summary


class _StubLLMClient:
    def __init__(self) -> None:
        self.calls = 0

    def extract_structured(self, raw_text: str, context: str = "") -> str:
        self.calls += 1
        return f"---\ntype: Fact\ndescription: extracted\n---\n\nExtracted: {raw_text.strip()}"

    def summarize_sections(self, merged_sections: str) -> str:
        return ""

    def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
        return "OK"


def test_folder_summary_path_is_folder_name_plus_md(tmp_path: Path) -> None:
    directory = tmp_path / "providers"
    directory.mkdir()
    assert folder_summary_path(directory) == directory / "providers.md"


def test_ingest_writes_one_aggregate_per_folder_not_per_file(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("ISP contract details", encoding="utf-8")
    (providers / "electricity.txt").write_text("Electricity provider details", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    assert result.written_paths == [providers / "providers.md"]
    assert not (providers / "isp.md").exists()
    assert not (providers / "electricity.md").exists()

    aggregate_text = (providers / "providers.md").read_text(encoding="utf-8")
    assert "isp.txt" in aggregate_text
    assert "electricity.txt" in aggregate_text
    assert "type: FolderSummary" in aggregate_text
    assert "sources:" in aggregate_text


def test_ingest_is_not_recursive_across_folder_boundaries(tmp_path: Path) -> None:
    parent = tmp_path / "health"
    child = parent / "2026"
    child.mkdir(parents=True)
    (parent / "summary.txt").write_text("Parent-level doc", encoding="utf-8")
    (child / "visit.txt").write_text("Child-level doc", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    written = set(result.written_paths)
    assert parent / "health.md" in written
    assert child / "2026.md" in written

    parent_summary = (parent / "health.md").read_text(encoding="utf-8")
    assert "visit.txt" not in parent_summary
    assert "summary.txt" in parent_summary


def test_reingest_of_unchanged_folder_makes_no_llm_calls(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("Some notes", encoding="utf-8")

    first_client = _StubLLMClient()
    ingest_folder(str(tmp_path), client=first_client)  # type: ignore[arg-type]
    assert first_client.calls == 1

    second_client = _StubLLMClient()
    result = ingest_folder(str(tmp_path), client=second_client)  # type: ignore[arg-type]

    assert second_client.calls == 0
    assert result.written_paths == []
    assert result.unchanged_dirs == [tmp_path]


def test_force_reextracts_an_otherwise_unchanged_folder(tmp_path: Path) -> None:
    """`force=True` must bypass source_hashes entirely — the whole point is applying a
    prompt/schema change (e.g. the identifiers feature) to folders that would otherwise
    be skipped as unchanged."""
    (tmp_path / "notes.txt").write_text("Some notes", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    client = _StubLLMClient()
    result = ingest_folder(str(tmp_path), client=client, force=True)  # type: ignore[arg-type]

    assert client.calls == 1
    assert result.unchanged_dirs == []
    assert result.written_paths == [tmp_path / f"{tmp_path.name}.md"]


def test_reingest_only_reextracts_changed_files(tmp_path: Path) -> None:
    (tmp_path / "stable.txt").write_text("Stays the same", encoding="utf-8")
    (tmp_path / "edited.txt").write_text("Version one", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    (tmp_path / "edited.txt").write_text("Version two", encoding="utf-8")
    client = _StubLLMClient()
    result = ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    assert client.calls == 1
    aggregate = (tmp_path / f"{tmp_path.name}.md").read_text(encoding="utf-8")
    assert "Version two" in aggregate
    assert "Stays the same" in aggregate
    assert result.written_paths == [tmp_path / f"{tmp_path.name}.md"]


def test_ingest_skips_folder_named_after_reserved_filename(tmp_path: Path) -> None:
    reserved = tmp_path / "index"
    reserved.mkdir()
    (reserved / "notes.txt").write_text("Some notes", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    assert result.written_paths == []
    assert any("reserved" in reason for _, reason in result.skipped)


def test_inner_headings_are_demoted_so_sections_survive_reingest(tmp_path: Path) -> None:
    class _HeadingClient:
        calls = 0

        def extract_structured(self, raw_text: str, context: str = "") -> str:
            self.calls += 1
            return "---\ntype: Fact\n---\n\n## Inner Heading\n\nDetail line\n\n###### Deep\n\nMore"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    (tmp_path / "doc.txt").write_text("content", encoding="utf-8")
    client = _HeadingClient()
    ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    aggregate_path = tmp_path / f"{tmp_path.name}.md"
    text = aggregate_path.read_text(encoding="utf-8")
    assert "### Inner Heading" in text
    assert "###### Deep" in text  # h6 stays h6, not pushed past the markdown limit

    (tmp_path / "other.txt").write_text("second file", encoding="utf-8")
    ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    text = aggregate_path.read_text(encoding="utf-8")
    assert "Detail line" in text  # reused section kept its full body
    assert "More" in text


def test_ingest_writes_raw_transcripts_to_hidden_root_folder(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("ISP contract raw text", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    transcript = tmp_path / ".okf-transcripts" / "providers" / "isp.txt.txt"
    assert transcript.read_text(encoding="utf-8") == "ISP contract raw text"


def test_ingest_walk_skips_hidden_directories(tmp_path: Path) -> None:
    hidden = tmp_path / ".git"
    hidden.mkdir()
    (hidden / "config.txt").write_text("not a document", encoding="utf-8")

    client = _StubLLMClient()
    result = ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    assert client.calls == 0
    assert result.written_paths == []


def test_aggregate_prepends_synthesized_orientation_summary(tmp_path: Path) -> None:
    class _SummarizingClient:
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return f"---\ntype: Fact\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            return "Orientation: two documents about the same matter."

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    (tmp_path / "a.txt").write_text("first", encoding="utf-8")
    (tmp_path / "b.txt").write_text("second", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_SummarizingClient())  # type: ignore[arg-type]

    aggregate = (tmp_path / f"{tmp_path.name}.md").read_text(encoding="utf-8")
    assert "Orientation: two documents about the same matter." in aggregate
    summary_index = aggregate.index("Orientation:")
    first_section_index = aggregate.index("## ")
    assert summary_index < first_section_index


def test_aggregate_still_written_when_summary_synthesis_fails(tmp_path: Path) -> None:
    from app.exceptions import LLMClientError

    class _FailingSummaryClient:
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return f"---\ntype: Fact\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            raise LLMClientError("boom")

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    (tmp_path / "a.txt").write_text("first", encoding="utf-8")
    result = ingest_folder(str(tmp_path), client=_FailingSummaryClient())  # type: ignore[arg-type]

    assert result.written_paths == [tmp_path / f"{tmp_path.name}.md"]
    assert any("orientation summary skipped" in reason for _, reason in result.skipped)


def test_merge_chunk_documents_fills_empty_first_chunk_identity() -> None:
    from app.models.okf import OKFDocument, OKFFrontmatter
    from app.services.ingest import merge_chunk_documents

    first = OKFDocument(
        frontmatter=OKFFrontmatter(type="Fact", title=None, description=None, source=None),
        body="part one",
    )
    second = OKFDocument(
        frontmatter=OKFFrontmatter(
            type="Fact", title="Invoice 42", description="Paid already", tags=["billing"], source=None
        ),
        body="part two",
    )
    merged = merge_chunk_documents([first, second])
    assert merged.frontmatter.title == "Invoice 42"
    assert merged.frontmatter.description == "Paid already"
    assert merged.frontmatter.tags == ["billing"]
    assert "part one" in merged.body and "part two" in merged.body


def test_merge_chunk_documents_unions_identifiers_sorted_deduped() -> None:
    from app.models.okf import OKFDocument, OKFFrontmatter
    from app.services.ingest import merge_chunk_documents

    first = OKFDocument(
        frontmatter=OKFFrontmatter(
            type="Fact",
            description=None,
            source=None,
            identifiers={"personalnummer": ["87654321"], "betriebsnummer": ["11122233"]},
        ),
        body="part one",
    )
    second = OKFDocument(
        frontmatter=OKFFrontmatter(
            type="Fact",
            description=None,
            source=None,
            identifiers={
                "betriebsnummer": ["15027365", "11122233"],  # one duplicate, one new
                "versicherungsnummer": ["12345678X901"],
            },
        ),
        body="part two",
    )

    merged = merge_chunk_documents([first, second])

    assert merged.frontmatter.identifiers == {
        "betriebsnummer": ["11122233", "15027365"],
        "personalnummer": ["87654321"],
        "versicherungsnummer": ["12345678X901"],
    }


def test_aggregate_frontmatter_unions_identifiers_from_documents(tmp_path: Path) -> None:
    class _IdClient:
        def __init__(self) -> None:
            self._by_text = {
                "doc A content": (
                    "---\ntype: Fact\nidentifiers:\n  personalnummer:\n    - '87654321'\n"
                    "  betriebsnummer:\n    - '11122233'\n---\n\nFacts from A"
                ),
                "doc B content": (
                    "---\ntype: Fact\nidentifiers:\n  personalnummer:\n    - '11112222'\n"
                    "  betriebsnummer:\n    - '15027365'\n---\n\nFacts from B"
                ),
            }

        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return self._by_text[raw_text.strip()]

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    folder = tmp_path / "social"
    folder.mkdir()
    (folder / "a.txt").write_text("doc A content", encoding="utf-8")
    (folder / "b.txt").write_text("doc B content", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_IdClient())  # type: ignore[arg-type]

    from app.models.okf import OKFDocument

    aggregate = OKFDocument.from_markdown((folder / "social.md").read_text(encoding="utf-8"))
    assert aggregate.frontmatter.identifiers == {
        "betriebsnummer": ["11122233", "15027365"],
        "personalnummer": ["11112222", "87654321"],
    }


def test_oversized_document_is_chunked_and_merged_into_one_section(tmp_path: Path) -> None:
    import re

    class _CountingChunkClient:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract_structured(self, raw_text: str, context: str = "") -> str:
            self.calls.append(context)
            return f"---\ntype: Fact\ntitle: Big Doc\n---\n\n## Facts\n- chunk: {raw_text[:15]}"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    big_text = "This is a paragraph of text. " * 2000  # far exceeds CHUNK_CHAR_THRESHOLD
    (tmp_path / "big.txt").write_text(big_text, encoding="utf-8")
    client = _CountingChunkClient()

    result = ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    assert len(client.calls) > 1
    assert all(call == "" for call in client.calls)
    aggregate = (tmp_path / f"{tmp_path.name}.md").read_text(encoding="utf-8")
    assert len(re.findall(r"^## ", aggregate, flags=re.MULTILINE)) == 1  # exactly one real h2 section
    assert aggregate.count("### Facts") > 1  # each chunk's own heading demoted, not dropped
    assert aggregate.count("_Source: big.txt_") == 1
    assert result.written_paths == [tmp_path / f"{tmp_path.name}.md"]


def test_image_routes_through_vision_model_when_configured(tmp_path: Path) -> None:
    class _VisionClient:
        vision_model = "qwen3-vl-8b-instruct"

        def __init__(self) -> None:
            self.described: list[str] = []

        def describe_image(self, image_path: Path, *, context: str = "") -> str:
            self.described.append(context)
            return "Meter reading: 042317 kWh. A power meter mounted on a wall."

        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return f"---\ntype: Fact\ntitle: Meter\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    (tmp_path / "meter.jpg").write_bytes(b"\xff\xd8\xff fake jpeg bytes")
    client = _VisionClient()

    result = ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    assert client.described == ["meter.jpg"]
    assert result.written_paths == [tmp_path / f"{tmp_path.name}.md"]
    aggregate = (tmp_path / f"{tmp_path.name}.md").read_text(encoding="utf-8")
    assert "Meter reading: 042317 kWh" in aggregate
    transcript = (tmp_path / ".okf-transcripts" / "meter.jpg.txt").read_text(encoding="utf-8")
    assert "power meter mounted on a wall" in transcript


def test_image_falls_back_to_tesseract_when_no_vision_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import ingest as ingest_module

    class _NoVisionClient:
        vision_model = None

        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return f"---\ntype: Fact\ntitle: Meter\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    def _fake_extract_text_from_file(file_path: Path, options: object = None) -> str:
        assert file_path.suffix == ".jpg"
        return "tesseract OCR output"

    monkeypatch.setattr(ingest_module, "transcribe_file", _fake_extract_text_from_file)
    (tmp_path / "meter.jpg").write_bytes(b"\xff\xd8\xff fake jpeg bytes")

    result = ingest_folder(str(tmp_path), client=_NoVisionClient())  # type: ignore[arg-type]

    assert result.written_paths == [tmp_path / f"{tmp_path.name}.md"]
    aggregate = (tmp_path / f"{tmp_path.name}.md").read_text(encoding="utf-8")
    assert "tesseract OCR output" in aggregate


def test_orphan_aggregate_removed_when_folder_emptied(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("content", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]
    aggregate_path = tmp_path / f"{tmp_path.name}.md"
    assert aggregate_path.is_file()

    (tmp_path / "doc.txt").unlink()
    result = ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    assert not aggregate_path.exists()
    assert result.removed_paths == [aggregate_path]


def test_hand_written_markdown_sharing_folder_name_is_never_deleted(tmp_path: Path) -> None:
    # Not our output: no FolderSummary frontmatter. Folder has no supported files.
    hand_written = tmp_path / f"{tmp_path.name}.md"
    hand_written.write_text("# My own notes\n\nDo not touch.", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    assert hand_written.is_file()
    assert result.removed_paths == []


def test_failed_reextraction_keeps_previous_section_and_retries_next_run(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("version one", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]
    aggregate_path = tmp_path / f"{tmp_path.name}.md"
    assert "version one" in aggregate_path.read_text(encoding="utf-8")

    class _FailingClient:
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            raise RuntimeError("LLM down")

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

    (tmp_path / "doc.txt").write_text("version two", encoding="utf-8")
    result = ingest_folder(str(tmp_path), client=_FailingClient())  # type: ignore[arg-type]

    # Old section survives; skip is recorded; next run still sees a hash mismatch.
    text = aggregate_path.read_text(encoding="utf-8")
    assert "version one" in text
    assert any("LLM down" in reason for _, reason in result.skipped)

    retry = _StubLLMClient()
    ingest_folder(str(tmp_path), client=retry)  # type: ignore[arg-type]
    assert retry.calls == 1
    assert "version two" in aggregate_path.read_text(encoding="utf-8")


def test_arbitrary_exception_in_one_file_does_not_abort_run(tmp_path: Path) -> None:
    class _ExplodingOnBClient:
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            if "boom" in raw_text:
                raise ValueError("totally unexpected parser explosion")
            return f"---\ntype: Fact\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    (tmp_path / "a.txt").write_text("fine content", encoding="utf-8")
    (tmp_path / "b.txt").write_text("boom", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_ExplodingOnBClient())  # type: ignore[arg-type]

    aggregate = (tmp_path / f"{tmp_path.name}.md").read_text(encoding="utf-8")
    assert "fine content" in aggregate
    assert any("parser explosion" in reason for _, reason in result.skipped)


def test_exit_code_reflects_skips_and_bad_root(tmp_path: Path) -> None:
    from app.services.ingest import IngestFolderResult

    clean = IngestFolderResult(root=tmp_path)
    assert clean.exit_code == 0

    partial = IngestFolderResult(root=tmp_path, skipped=[(tmp_path / "x.pdf", "reason")])
    assert partial.exit_code == 2

    bad = IngestFolderResult(root=tmp_path / "does-not-exist")
    assert bad.exit_code == 1


def test_backfill_skips_images_when_vision_model_configured(tmp_path: Path) -> None:
    class _VisionBackfillClient:
        vision_model = "some-vl-model"

        def describe_image(self, image_path: Path, *, context: str = "") -> str:
            return "vision transcription of the meter"

        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return f"---\ntype: Fact\ntitle: Meter\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "OK"

    (tmp_path / "meter.jpg").write_bytes(b"\xff\xd8\xff fake jpeg bytes")
    client = _VisionBackfillClient()
    ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    transcript = tmp_path / ".okf-transcripts" / "meter.jpg.txt"
    assert transcript.is_file()
    transcript.unlink()

    # Unchanged re-ingest must NOT backfill a contradicting tesseract transcript.
    ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]
    assert not transcript.exists()


class _FlaggingVerifyClient:
    """A separate verify_client that always flags — used to test the verify_client override."""

    def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
        return "FLAGGED: fabricated detail not present in source"


def test_flagged_extraction_is_still_written_but_marked_and_reported(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp_vertrag.txt").write_text("ISP contract details", encoding="utf-8")

    result = ingest_folder(
        str(tmp_path),
        client=_StubLLMClient(),  # type: ignore[arg-type]
        verify_client=_FlaggingVerifyClient(),  # type: ignore[arg-type]
    )

    assert result.written_paths == [providers / "providers.md"]
    assert len(result.flagged) == 1
    flagged_path, reason = result.flagged[0]
    assert flagged_path == providers / "isp_vertrag.txt"
    assert reason == "fabricated detail not present in source"
    assert result.exit_code == 2

    aggregate_text = (providers / "providers.md").read_text(encoding="utf-8")
    assert "_Verification: FLAGGED — fabricated detail not present in source_" in aggregate_text


def test_no_separate_verify_client_still_verifies_against_extractor_client(tmp_path: Path) -> None:
    class _SelfFlaggingClient:
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            return f"---\ntype: Fact\ndescription: extracted\n---\n\nExtracted: {raw_text.strip()}"

        def summarize_sections(self, merged_sections: str) -> str:
            return ""

        def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
            return "FLAGGED: made up a number"

    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("ISP contract details", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_SelfFlaggingClient())  # type: ignore[arg-type]

    assert len(result.flagged) == 1
    assert result.exit_code == 2


def test_excluded_file_is_not_ingested_and_logged_as_skipped(tmp_path: Path) -> None:
    from app.services.gating import GatingRules

    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "contract.txt").write_text("real contract details", encoding="utf-8")
    (providers / "router-handbuch.txt").write_text("manual boilerplate", encoding="utf-8")

    rules = GatingRules(exclude_patterns=["*handbuch*"])
    result = ingest_folder(str(tmp_path), client=_StubLLMClient(), rules=rules)  # type: ignore[arg-type]

    aggregate = (providers / "providers.md").read_text(encoding="utf-8")
    assert "contract.txt" in aggregate
    assert "handbuch" not in aggregate
    assert any("router-handbuch.txt" in str(path) for path, _ in result.skipped)
    assert result.exit_code == 2


def test_derive_per_file_disabled_writes_no_facts_sidecar(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("ISP contract details", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    assert not (tmp_path / ".okf-facts" / "providers" / "isp.txt.md").exists()


def test_derive_per_file_enabled_writes_facts_sidecar_on_extraction(tmp_path: Path) -> None:
    # Written during actual extraction only — an unchanged re-ingest reuses the section
    # without an LLM call, same as transcripts (no expensive re-extraction backfill).
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("ISP contract details", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient(), derive_per_file=True)  # type: ignore[arg-type]

    facts = tmp_path / ".okf-facts" / "providers" / "isp.txt.md"
    assert facts.is_file()
    assert "type: Fact" in facts.read_text(encoding="utf-8")


def test_rollup_section_added_to_parent_with_subfolders(tmp_path: Path) -> None:
    health = tmp_path / "health"
    visits = health / "visits"
    visits.mkdir(parents=True)
    (health / "overview.txt").write_text("health overview", encoding="utf-8")
    (visits / "checkup.txt").write_text("checkup notes", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    parent = (health / "health.md").read_text(encoding="utf-8")
    assert "## Subfolders" in parent
    assert "[visits](visits/visits.md)" in parent


def test_pure_parent_folder_gets_folder_index(tmp_path: Path) -> None:
    year = tmp_path / "health" / "2026"
    befunde = year / "befunde"
    befunde.mkdir(parents=True)
    (befunde / "result.txt").write_text("lab result", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    index = year / "2026.md"
    assert index.is_file()
    text = index.read_text(encoding="utf-8")
    assert "type: FolderIndex" in text
    assert "[befunde](befunde/befunde.md)" in text


def test_rollup_is_idempotent_across_unchanged_reingest(tmp_path: Path) -> None:
    health = tmp_path / "health"
    visits = health / "visits"
    visits.mkdir(parents=True)
    (health / "overview.txt").write_text("health overview", encoding="utf-8")
    (visits / "checkup.txt").write_text("checkup notes", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]
    first = (health / "health.md").read_text(encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]
    second = (health / "health.md").read_text(encoding="utf-8")

    assert first == second


def test_ingest_generates_navigation_readme_by_default(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("ISP contract details", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    readme = tmp_path / "README.md"
    assert readme.is_file()
    assert "knowledge base" in readme.read_text(encoding="utf-8")


class _ThinBodyStubLLMClient(_StubLLMClient):
    """Extracts successfully, but with a body too thin to pass the density check —
    the shape a weak/undersized model produces (fluent, non-empty, but not really
    grounded in the source)."""

    def extract_structured(self, raw_text: str, context: str = "") -> str:
        self.calls += 1
        return "---\ntype: Fact\ndescription: x\n---\n\nX"


def test_folder_level_validation_failure_is_flagged_in_the_written_aggregate(tmp_path: Path) -> None:
    """A folder-level heuristic failure (here: body too thin per source) must be visible
    directly in the written .md — same `_Verification: FLAGGED` marker `render_section`
    already uses for a per-document fact-check failure — so an agent reading only the
    aggregate (not separately running validate_okf.py) still sees it's untrusted."""
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("a" * 500, encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_ThinBodyStubLLMClient())  # type: ignore[arg-type]

    assert result.flagged
    aggregate_text = (providers / "providers.md").read_text(encoding="utf-8")
    assert "_Verification: FLAGGED" in aggregate_text
    assert "body has at least" in aggregate_text


class _AlwaysFailingLLMClient:
    """Every extraction attempt raises — simulates a folder where nothing can be read."""

    def extract_structured(self, raw_text: str, context: str = "") -> str:
        raise RuntimeError("simulated extraction failure")

    def summarize_sections(self, merged_sections: str) -> str:
        return ""

    def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
        return "OK"


def test_preexisting_fabricated_aggregate_is_overwritten_with_a_flag_when_reextraction_also_fails(
    tmp_path: Path,
) -> None:
    """Reproduces the exact legacy bug this guards against: an aggregate with `sources: []`
    already sitting on disk (e.g. from an old buggy ingest run) for a folder whose real
    files were never actually read. If a later re-ingest attempt *also* fails to extract
    anything, the stale fabricated file must not be left silently in place looking like a
    normal, trustworthy aggregate forever — it must be rewritten as an explicit flag."""
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp.txt").write_text("real contract text", encoding="utf-8")
    (providers / "providers.md").write_text(
        "---\ntype: FolderSummary\ndescription: fabricated\nsources: []\n---\n\nMaterial zu Providers.\n",
        encoding="utf-8",
    )

    result = ingest_folder(str(tmp_path), client=_AlwaysFailingLLMClient())  # type: ignore[arg-type]

    assert result.flagged
    aggregate_text = (providers / "providers.md").read_text(encoding="utf-8")
    assert "_Verification: FLAGGED" in aggregate_text
    assert "Material zu Providers" not in aggregate_text


def test_local_only_file_is_skipped_with_reason_when_remote(tmp_path: Path) -> None:
    from app.services.gating import GatingRules

    health = tmp_path / "health"
    health.mkdir()
    (health / "report.txt").write_text("private report", encoding="utf-8")
    client = _StubLLMClient()

    rules = GatingRules(local_only_patterns=["health/*"], remote_llm=True)
    result = ingest_folder(str(tmp_path), client=client, rules=rules)  # type: ignore[arg-type]

    assert client.calls == 0
    assert any("report.txt" in str(path) and "local-only" in reason for path, reason in result.skipped)
    assert not (health / "health.md").exists()
    assert not (tmp_path / ".okf-transcripts" / "health" / "report.txt.txt").exists()


def test_local_only_file_is_ingested_when_extractor_is_local(tmp_path: Path) -> None:
    from app.services.gating import GatingRules

    health = tmp_path / "health"
    health.mkdir()
    (health / "report.txt").write_text("private report", encoding="utf-8")

    rules = GatingRules(local_only_patterns=["health/*"], remote_llm=False)
    ingest_folder(str(tmp_path), client=_StubLLMClient(), rules=rules)  # type: ignore[arg-type]

    assert "report.txt" in (health / "health.md").read_text(encoding="utf-8")


def test_local_only_block_keeps_an_existing_aggregate(tmp_path: Path) -> None:
    from app.services.gating import GatingRules

    health = tmp_path / "health"
    health.mkdir()
    (health / "report.txt").write_text("private report", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]  # earlier run with a local model
    aggregate_before = (health / "health.md").read_text(encoding="utf-8")

    rules = GatingRules(local_only_patterns=["health/*"], remote_llm=True)
    ingest_folder(str(tmp_path), client=_StubLLMClient(), rules=rules)  # type: ignore[arg-type]

    assert (health / "health.md").read_text(encoding="utf-8") == aggregate_before


def test_on_flagged_skip_no_longer_holds_back_a_flagged_extraction(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp_vertrag.txt").write_text("ISP contract details", encoding="utf-8")

    result = ingest_folder(
        str(tmp_path),
        client=_StubLLMClient(),  # type: ignore[arg-type]
        verify_client=_FlaggingVerifyClient(),  # type: ignore[arg-type]
        on_flagged="skip",
    )

    aggregate_text = (providers / "providers.md").read_text(encoding="utf-8")
    assert "_Verification: FLAGGED" in aggregate_text
    assert not any("held back" in reason for _, reason in result.skipped)
    assert any("isp_vertrag.txt" in str(path) for path, _ in result.flagged)


def test_on_flagged_skip_writes_the_new_flagged_section_of_a_changed_file(tmp_path: Path) -> None:
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "isp_vertrag.txt").write_text("ISP contract details", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]

    (providers / "isp_vertrag.txt").write_text("ISP contract details, changed", encoding="utf-8")
    ingest_folder(
        str(tmp_path),
        client=_StubLLMClient(),  # type: ignore[arg-type]
        verify_client=_FlaggingVerifyClient(),  # type: ignore[arg-type]
        on_flagged="skip",
    )

    after = (providers / "providers.md").read_text(encoding="utf-8")
    assert "changed" in after
    assert "_Verification: FLAGGED" in after


def test_extraction_prompt_forbids_facts_from_the_file_name() -> None:
    from app.services.prompts import load_extraction_prompt

    assert "not told the file name" in load_extraction_prompt().lower()


def test_extraction_never_sees_the_file_name(tmp_path: Path) -> None:
    seen: list[str] = []

    class _RecordingClient(_StubLLMClient):
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            seen.append(context)
            return super().extract_structured(raw_text, context)

    folder = tmp_path / "2019-07-05--Kaufbeleg_SCHMITZ"
    folder.mkdir()
    (folder / "2019-07-05--Kaufbeleg_SCHMITZ.txt").write_text("plain document text", encoding="utf-8")
    (folder / "big-2020-01-01.txt").write_text("This is a paragraph of text. " * 2000, encoding="utf-8")

    ingest_folder(str(tmp_path), client=_RecordingClient())  # type: ignore[arg-type]

    assert seen
    assert not any("2019-07-05" in context or "SCHMITZ" in context or "2020-01-01" in context for context in seen)


def test_only_limits_the_run_and_never_removes_aggregates_elsewhere(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "x.txt").write_text("alpha", encoding="utf-8")
    (b / "y.txt").write_text("beta", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]
    before_b = (b / "b.md").read_text(encoding="utf-8")

    (b / "y.txt").unlink()  # without `only`, b's aggregate would now be removed as an orphan
    (a / "x.txt").write_text("alpha changed", encoding="utf-8")
    client = _StubLLMClient()
    result = ingest_folder(str(tmp_path), client=client, only="a")  # type: ignore[arg-type]

    assert (b / "b.md").read_text(encoding="utf-8") == before_b
    assert result.removed_paths == []
    assert "alpha changed" in (a / "a.md").read_text(encoding="utf-8")
    assert client.calls == 1


def test_only_covers_subfolders_of_the_chosen_folder(tmp_path: Path) -> None:
    sub = tmp_path / "a" / "sub"
    sub.mkdir(parents=True)
    other = tmp_path / "b"
    other.mkdir()
    (sub / "x.txt").write_text("deep", encoding="utf-8")
    (other / "y.txt").write_text("elsewhere", encoding="utf-8")

    ingest_folder(str(tmp_path), client=_StubLLMClient(), only="a")  # type: ignore[arg-type]

    assert (sub / "sub.md").is_file()
    assert not (other / "b.md").exists()


def test_only_rejects_a_missing_folder_and_paths_outside_the_root(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not found"):
        ingest_folder(str(tmp_path), client=_StubLLMClient(), only="nope")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="inside the root"):
        ingest_folder(str(tmp_path), client=_StubLLMClient(), only="../elsewhere")  # type: ignore[arg-type]


def test_only_file_updates_one_document_and_leaves_siblings(tmp_path: Path) -> None:
    folder = tmp_path / "a"
    folder.mkdir()
    (folder / "keep.txt").write_text("unchanged sibling", encoding="utf-8")
    (folder / "edit.txt").write_text("before", encoding="utf-8")
    other = tmp_path / "b"
    other.mkdir()
    (other / "y.txt").write_text("elsewhere", encoding="utf-8")
    ingest_folder(str(tmp_path), client=_StubLLMClient())  # type: ignore[arg-type]
    before_keep = (folder / "a.md").read_text(encoding="utf-8")
    before_b = (other / "b.md").read_text(encoding="utf-8")

    (folder / "edit.txt").write_text("after", encoding="utf-8")
    (folder / "keep.txt").write_text("sibling also changed on disk", encoding="utf-8")
    client = _StubLLMClient()
    result = ingest_folder(str(tmp_path), client=client, only_file="a/edit.txt")  # type: ignore[arg-type]

    body = (folder / "a.md").read_text(encoding="utf-8")
    assert "after" in body
    assert "unchanged sibling" in body
    assert "sibling also changed on disk" not in body
    assert (other / "b.md").read_text(encoding="utf-8") == before_b
    assert result.removed_paths == []
    assert client.calls == 1
    assert before_keep != body


def test_only_file_rejects_a_missing_path_and_paths_outside_the_root(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not found"):
        ingest_folder(str(tmp_path), client=_StubLLMClient(), only_file="nope.txt")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="inside the root"):
        ingest_folder(str(tmp_path), client=_StubLLMClient(), only_file="../elsewhere.txt")  # type: ignore[arg-type]


def test_only_file_accepts_a_symlinked_source_file(tmp_path: Path) -> None:
    """A staged root may link its documents to a read-only tree stored elsewhere."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "doc.txt").write_text("symlinked document", encoding="utf-8")
    root = tmp_path / "staged"
    (root / "a").mkdir(parents=True)
    (root / "a" / "doc.txt").symlink_to(source / "doc.txt")

    client = _StubLLMClient()
    ingest_folder(str(root), client=client, only_file="a/doc.txt")  # type: ignore[arg-type]

    assert client.calls == 1
    assert "symlinked document" in (root / "a" / "a.md").read_text(encoding="utf-8")


def test_only_file_does_not_touch_a_sibling_symlink_to_the_same_source(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "doc.txt").write_text("shared content", encoding="utf-8")
    root = tmp_path / "staged"
    (root / "a").mkdir(parents=True)
    (root / "a" / "doc.txt").symlink_to(source / "doc.txt")
    (root / "a" / "alias.txt").symlink_to(source / "doc.txt")
    ingest_folder(str(root), client=_StubLLMClient())  # type: ignore[arg-type]

    client = _StubLLMClient()
    ingest_folder(str(root), client=client, only_file="a/doc.txt", force=True)  # type: ignore[arg-type]

    assert client.calls == 1


def test_only_and_only_file_cannot_be_combined(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="cannot be used together"):
        ingest_folder(str(tmp_path), client=_StubLLMClient(), only="a", only_file="a/x.txt")  # type: ignore[arg-type]


def test_chunk_chars_decides_whether_a_mid_sized_document_is_split(tmp_path: Path) -> None:
    class _CountingClient(_StubLLMClient):
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            self.calls += 1
            return "---\ntype: Fact\ntitle: Letter\n---\n\n## Facts\n- one"

    text = "This is a paragraph of text. " * 320  # about 9,300 characters
    default_dir, wide_dir = tmp_path / "default", tmp_path / "wide"
    for directory in (default_dir, wide_dir):
        (directory / "docs").mkdir(parents=True)
        (directory / "docs" / "letter.txt").write_text(text, encoding="utf-8")

    default_client, wide_client = _CountingClient(), _CountingClient()
    ingest_folder(str(default_dir), client=default_client)  # type: ignore[arg-type]
    ingest_folder(str(wide_dir), client=wide_client, chunk_chars=20_000)  # type: ignore[arg-type]

    assert default_client.calls > 1
    assert wide_client.calls == 1


class _SlowStubLLMClient(_StubLLMClient):
    """Extraction waits at a barrier, so it only returns when `parties` extractions overlap."""

    def __init__(self, parties: int, fail_on: str | None = None) -> None:
        super().__init__()
        self.barrier = threading.Barrier(parties, timeout=10)
        self.fail_on = fail_on
        self._lock = threading.Lock()

    def extract_structured(self, raw_text: str, context: str = "") -> str:
        with self._lock:
            self.calls += 1
        if self.fail_on is not None and self.fail_on in raw_text:
            raise LLMClientError("boom")
        self.barrier.wait()
        return f"---\ntype: Fact\ndescription: extracted\ntags: [t-{raw_text.strip()[:3]}]\n---\n\nExtracted: {raw_text.strip()}"


def _write_many(root: Path, layout: dict[str, list[str]]) -> None:
    for folder, names in layout.items():
        (root / folder).mkdir(parents=True, exist_ok=True)
        for name in names:
            (root / folder / name).write_text(f"content of {name}", encoding="utf-8")


def _snapshot(root: Path) -> dict[str, str]:
    """Every generated markdown file by relative path, without the run's own timestamps."""
    return {
        str(path.relative_to(root)): "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("timestamp:")
        )
        for path in sorted(root.rglob("*.md"))
        if ".okf-transcripts" not in path.parts
    }


def test_documents_of_one_folder_are_extracted_at_the_same_time(tmp_path: Path) -> None:
    _write_many(tmp_path, {"mail": ["a.txt", "b.txt", "c.txt"]})
    client = _SlowStubLLMClient(parties=3)

    result = ingest_folder(str(tmp_path), client=client, jobs=3)  # type: ignore[arg-type]

    assert client.calls == 3  # the barrier only releases when all three ran together
    assert result.skipped == []
    aggregate = (tmp_path / "mail" / "mail.md").read_text(encoding="utf-8")
    assert all(f"{name}.txt" in aggregate for name in "abc")
    # Sections keep file order regardless of which extraction finished first.
    assert aggregate.index("a.txt") < aggregate.index("b.txt") < aggregate.index("c.txt")


def test_different_folders_are_ingested_at_the_same_time(tmp_path: Path) -> None:
    _write_many(tmp_path, {"one": ["a.txt"], "two": ["b.txt"], "three": ["c.txt"]})
    client = _SlowStubLLMClient(parties=3)

    result = ingest_folder(str(tmp_path), client=client, jobs=3)  # type: ignore[arg-type]

    assert client.calls == 3
    assert sorted(path.name for path in result.written_paths if path.parent != tmp_path) == [
        "one.md",
        "three.md",
        "two.md",
    ]


def test_parallel_ingest_writes_the_same_files_as_sequential(tmp_path: Path) -> None:
    layout = {"a": ["1.txt", "2.txt", "3.txt"], "a/sub": ["4.txt", "5.txt"], "b": ["6.txt"], "c": ["7.txt", "8.txt"]}
    sequential, parallel = tmp_path / "seq" / "docs", tmp_path / "par" / "docs"  # same root name in both
    _write_many(sequential, layout)
    _write_many(parallel, layout)

    seq_result = ingest_folder(str(sequential), client=_StubLLMClient(), jobs=1)  # type: ignore[arg-type]
    par_result = ingest_folder(str(parallel), client=_StubLLMClient(), jobs=4)  # type: ignore[arg-type]

    assert _snapshot(sequential) == _snapshot(parallel)
    assert [p.relative_to(parallel) for p in par_result.written_paths] == [
        p.relative_to(sequential) for p in seq_result.written_paths
    ]
    assert (parallel / ".okf-transcripts" / "a" / "1.txt.txt").is_file()


def test_shared_folder_page_keeps_every_document_and_hash_under_parallel_ingest(tmp_path: Path) -> None:
    names = [f"doc{index}.txt" for index in range(8)]
    _write_many(tmp_path, {"shared": names})
    ingest_folder(str(tmp_path), client=_StubLLMClient(), jobs=1)  # type: ignore[arg-type]
    (tmp_path / "shared" / "doc3.txt").write_text("changed", encoding="utf-8")
    (tmp_path / "shared" / "doc6.txt").write_text("changed too", encoding="utf-8")
    (tmp_path / "shared" / "new.txt").write_text("brand new", encoding="utf-8")

    client = _StubLLMClient()
    ingest_folder(str(tmp_path), client=client, jobs=4)  # type: ignore[arg-type]

    assert client.calls == 3  # only the two changed documents and the new one
    text = (tmp_path / "shared" / "shared.md").read_text(encoding="utf-8")
    for name in [*names, "new.txt"]:
        assert f"_Source: {name}_" in text
    assert "Extracted: changed too" in text
    assert "Extracted: content of doc0.txt" in text
    existing = load_existing_summary(tmp_path / "shared" / "shared.md")
    assert existing is not None
    assert sorted(existing.frontmatter.source_hashes) == sorted([*names, "new.txt"])


def test_a_failing_document_does_not_affect_its_parallel_siblings(tmp_path: Path) -> None:
    _write_many(tmp_path, {"mail": ["ok1.txt", "bad.txt", "ok2.txt"]})
    (tmp_path / "mail" / "bad.txt").write_text("this one is BAD", encoding="utf-8")
    client = _SlowStubLLMClient(parties=2, fail_on="BAD")

    result = ingest_folder(str(tmp_path), client=client, jobs=3)  # type: ignore[arg-type]

    assert [path.name for path, _reason in result.skipped] == ["bad.txt"]
    text = (tmp_path / "mail" / "mail.md").read_text(encoding="utf-8")
    assert "_Source: ok1.txt_" in text
    assert "_Source: ok2.txt_" in text
    assert "_Source: bad.txt_" not in text


def test_jobs_below_one_runs_sequentially(tmp_path: Path) -> None:
    _write_many(tmp_path, {"mail": ["a.txt", "b.txt"]})
    client = _StubLLMClient()

    ingest_folder(str(tmp_path), client=client, jobs=0)  # type: ignore[arg-type]

    assert client.calls == 2


class _PeakStubLLMClient(_StubLLMClient):
    """Records how many extractions overlap."""

    def __init__(self, delay: float = 0.03) -> None:
        super().__init__()
        self.delay = delay
        self.running = 0
        self.peak = 0
        self._lock = threading.Lock()

    def extract_structured(self, raw_text: str, context: str = "") -> str:
        with self._lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
        time.sleep(self.delay)
        with self._lock:
            self.running -= 1
        return super().extract_structured(raw_text, context)


def test_folders_times_documents_never_exceed_the_job_budget(tmp_path: Path) -> None:
    _write_many(tmp_path, {f"f{n}": [f"d{m}.txt" for m in range(3)] for n in range(3)})
    client = _PeakStubLLMClient()

    ingest_folder(str(tmp_path), client=client, jobs=2)  # type: ignore[arg-type]

    assert client.calls == 9
    assert client.peak == 2


def test_a_failing_folder_keeps_the_others_and_still_writes_rollups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_many(tmp_path, {"bad": ["a.txt"], "good": ["b.txt"], "good/inner": ["c.txt"]})
    real = ingest_module._ingest_directory

    def _fail_for_bad(directory: Path, *args: object, **kwargs: object) -> None:
        if directory.name == "bad":
            raise RuntimeError("folder exploded")
        real(directory, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ingest_module, "_ingest_directory", _fail_for_bad)

    with pytest.raises(RuntimeError, match="folder exploded"):
        ingest_folder(str(tmp_path), client=_StubLLMClient(), jobs=3)  # type: ignore[arg-type]

    assert (tmp_path / "good" / "good.md").is_file()
    assert (tmp_path / "good" / "inner" / "inner.md").is_file()
    assert "inner" in (tmp_path / "good" / "good.md").read_text(encoding="utf-8")  # roll-up was written


def test_extraction_workers_are_stopped_when_assembling_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_many(tmp_path, {"mail": ["a.txt", "b.txt", "c.txt", "d.txt"]})

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("write failed")

    monkeypatch.setattr(ingest_module, "write_facts_file", _boom)

    with pytest.raises(RuntimeError, match="write failed"):
        ingest_folder(str(tmp_path), client=_PeakStubLLMClient(delay=0.1), derive_per_file=True, jobs=2)  # type: ignore[arg-type]

    assert [t.name for t in threading.enumerate() if t.name.startswith("ThreadPoolExecutor")] == []
