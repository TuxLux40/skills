"""Document ingest helpers shared by CLI and agents.

Writes one aggregate OKF markdown file per folder (non-recursive: a folder's aggregate
covers only the files directly inside it, not files in subfolders) rather than one
companion per source document, to keep folders with many documents from becoming
cluttered with individual `.md` files.

Ingest is incremental: each aggregate stores a SHA-256 per source file in its
`source_hashes` frontmatter. On re-ingest, unchanged files reuse their existing body
section without an LLM call; a folder whose files are all unchanged is skipped entirely.
"""

import contextlib
import hashlib
import os
import re
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from app.config import resolve_document_root
from app.constants import (
    CHUNK_CHAR_THRESHOLD,
    FACTS_DIR_NAME,
    FOLDER_INDEX_OKF_TYPE,
    FOLDER_SUMMARY_OKF_TYPE,
    IMAGE_DOCUMENT_SUFFIXES,
    LLM_LOG_FILENAME,
    MATTERS_DIR_NAME,
    RESERVED_CONCEPT_FILENAMES,
    ROLLUP_HEADING,
    TRANSCRIPTS_DIR_NAME,
)
from app.exceptions import DocumentIngestError, LLMClientError
from app.models.okf import OKFDocument, OKFFrontmatter
from app.services.chunking import chunk_text
from app.services.fact_verification import FactVerificationResult, verify_extraction
from app.services.gating import (
    GatingRules,
    is_blocked_for_remote,
    is_boilerplate,
    is_excluded,
    is_health_document,
    needs_fact_check,
)
from app.services.llm_client import LLMClient
from app.services.pdf_vision import transcribe_pdf_with_vision
from app.services.transcription import _raise_if_encrypted, is_supported_document, transcribe_file
from app.services.transcription_options import DEFAULT_TRANSCRIPTION, LIGHT_TRANSCRIPTION, TranscriptionOptions
from app.types import FrontmatterPatch

_SOURCE_MARKER_PATTERN = re.compile(r"^_Source: (?P<name>.+)_$", re.MULTILINE)
_ROLLUP_SECTION_PATTERN = re.compile(re.escape(ROLLUP_HEADING) + r"\n.*?(?=\n## |\Z)", re.DOTALL)


DEFAULT_JOBS = 4
"""Default number of documents/folders ingested at the same time (`--jobs`)."""


@dataclass
class IngestFolderResult:
    """Summary of a folder ingest run."""

    root: Path
    written_paths: list[Path] = field(default_factory=list)
    unchanged_dirs: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    removed_paths: list[Path] = field(default_factory=list)
    flagged: list[tuple[Path, str]] = field(default_factory=list)
    """Files whose extraction was written but failed fact verification — the section is
    kept (never silently dropped) and marked in the aggregate body with a
    `_Verification: FLAGGED — <reason>_` line; this list is the same information for a
    CLI/caller summary without re-parsing every aggregate."""
    health_backlog: list[str] = field(default_factory=list)
    """Root-relative paths of health documents that were only filed (`health.cloud: false`)."""
    case_links: list[str] = field(default_factory=list)
    """Automatic case links made this run, one short line each (`<aggregate> -> matters/<slug>.md`)."""

    def merge(self, other: "IngestFolderResult") -> None:
        """Append another result's entries (used to join per-folder results in a stable order)."""
        self.written_paths.extend(other.written_paths)
        self.unchanged_dirs.extend(other.unchanged_dirs)
        self.skipped.extend(other.skipped)
        self.removed_paths.extend(other.removed_paths)
        self.flagged.extend(other.flagged)
        self.health_backlog.extend(other.health_backlog)

    @property
    def exit_code(self) -> int:
        """Process exit code for CLI callers: 1 bad root, 2 partial (skips/flags), 0 clean.

        Nonzero on skips or flags so cron/scheduled runs go red instead of silently
        "green" while files fail to ingest or fail fact verification.
        """
        if not self.root.is_dir():
            return 1
        if self.skipped or self.flagged:
            return 2
        return 0


def apply_ingest_defaults(
    document: OKFDocument,
    file_path: Path,
    root: Path,
) -> OKFDocument:
    """Fill missing provenance fields without mutating the input document."""
    relative_source = str(file_path.relative_to(root))
    frontmatter_updates: FrontmatterPatch = {}

    if not document.frontmatter.source:
        frontmatter_updates["source"] = relative_source
    if not document.frontmatter.title:
        frontmatter_updates["title"] = file_path.stem.replace("_", " ").title()

    if not frontmatter_updates:
        return document

    updated_frontmatter = document.frontmatter.model_copy(update=frontmatter_updates)
    return document.model_copy(update={"frontmatter": updated_frontmatter})


def folder_summary_path(directory: Path) -> Path:
    """Return the aggregate markdown path for a folder: `<folder>/<folder-name>.md`."""
    return directory / f"{directory.name}.md"


def hash_file(file_path: Path) -> str:
    """Return the streaming SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def transcript_path(file_path: Path, root: Path) -> Path:
    """Return the raw-transcript sidecar path for a source file: `<root>/.okf-transcripts/<relpath>.txt`."""
    relative = file_path.relative_to(root)
    return root / TRANSCRIPTS_DIR_NAME / relative.parent / f"{relative.name}.txt"


def write_transcript(file_path: Path, root: Path, raw_text: str) -> None:
    """Store the full raw extracted text so OCR/extraction never has to repeat.

    Aggregates are curated LLM output; the transcript is the lossless record agents
    (or a future re-ingest with a better model) can reuse without touching the original.
    """
    target = transcript_path(file_path, root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw_text, encoding="utf-8")


def transcribe_document(
    file_path: Path,
    root: Path,
    client: LLMClient,
    *,
    options: TranscriptionOptions = DEFAULT_TRANSCRIPTION,
) -> str:
    """Transcribe one document and store the raw transcript (`<root>/.okf-transcripts/<relpath>.txt`).

    OCR always happens for every document (spec 2.2.0); only what follows — fact extraction, fact
    check — depends on the document kind.
    """
    context = str(file_path.relative_to(root))
    vision_model = getattr(client, "vision_model", None)
    if file_path.suffix.lower() in IMAGE_DOCUMENT_SUFFIXES and vision_model is not None:
        raw_text = client.describe_image(file_path, context=context)
    elif file_path.suffix.lower() == ".pdf" and options.pdf_vision and vision_model is not None:
        _raise_if_encrypted(file_path)
        raw_text = transcribe_pdf_with_vision(
            file_path, lambda png, label: client.transcribe_page_image(png, context=label), context=context
        )
    else:
        raw_text = transcribe_file(file_path, options)
    if not raw_text.strip():
        raise DocumentIngestError(f"No extractable text in {file_path}")
    write_transcript(file_path, root, raw_text)
    return raw_text


@dataclass
class ExtractionOutcome:
    """One document's extraction, plus whether the fact check ran."""

    document: OKFDocument
    verification: FactVerificationResult
    checked: bool = False
    boilerplate: bool = False
    raw_text: str = ""


def extract_document(
    file_path: Path,
    root: Path,
    client: LLMClient,
    *,
    options: TranscriptionOptions = DEFAULT_TRANSCRIPTION,
    verify_client: LLMClient | None = None,
    chunk_chars: int = CHUNK_CHAR_THRESHOLD,
    rules: GatingRules | None = None,
) -> ExtractionOutcome:
    """Transcribe and structure one document into an OKF document (no aggregate write).

    Documents too large for a single LLM call are chunked (`chunk_text`) and extracted
    per chunk, then merged (`merge_chunk_documents`) — this always returns exactly one
    document, preserving the one-file-one-aggregate-section invariant regardless of how
    many LLM calls it took.

    Boilerplate (see `gating.is_boilerplate`) is only transcribed: no extraction, no fact check.
    The fact check (a second LLM pass against the raw text already read, never a second OCR) runs
    only for contracts, official notices and invoices (`gating.needs_fact_check`). It only marks
    issues; it never holds a write back.
    """
    gating_rules = rules or GatingRules()
    relative = str(file_path.relative_to(root))
    raw_text = transcribe_document(file_path, root, client, options=options)
    if is_boilerplate(relative, gating_rules):
        return ExtractionOutcome(
            document=apply_ingest_defaults(
                OKFDocument(frontmatter=OKFFrontmatter(type="Boilerplate", description=None, source=None), body=""),
                file_path,
                root,
            ),
            verification=FactVerificationResult(passed=True),
            boilerplate=True,
            raw_text=raw_text,
        )

    chunks = chunk_text(raw_text, chunk_chars)
    documents: list[OKFDocument] = []
    for chunk in chunks:
        # Neither the file name nor a "part i/n" label goes into the extraction prompt: the model echoes both
        # into the page ("Dateiname", "Teil 2/3"), and fact verification then flags them as not in the source.
        # The `source` field is filled from the path in code.
        chunk_context = ""
        extracted_markdown = client.extract_structured(chunk, context=chunk_context)
        try:
            documents.append(OKFDocument.from_markdown(extracted_markdown))
        except Exception as error:
            raise DocumentIngestError(f"Failed to parse OKF markdown for {file_path}") from error

    document = merge_chunk_documents(documents)
    document = apply_ingest_defaults(document, file_path, root)
    checked = needs_fact_check(relative, gating_rules, document.frontmatter.type)
    verification = (
        verify_extraction(raw_text, document.body, verify_client or client)
        if checked
        else FactVerificationResult(passed=True)
    )
    return ExtractionOutcome(document=document, verification=verification, checked=checked, raw_text=raw_text)


def merge_identifiers(*maps: dict[str, list[str]]) -> dict[str, list[str]]:
    """Union identifier maps: keys sorted, values per key sorted and deduplicated.

    Deterministic so re-ingest of the same inputs produces identical frontmatter (no Git churn).
    """
    merged: dict[str, set[str]] = {}
    for mapping in maps:
        for key, values in mapping.items():
            bucket = merged.setdefault(key, set())
            for value in values:
                if value:
                    bucket.add(value)
    return {key: sorted(values) for key, values in sorted(merged.items()) if values}


def merge_chunk_documents(documents: list[OKFDocument]) -> OKFDocument:
    """Merge multiple chunk-extracted documents (one file, split across LLM calls) into one.

    Prefer first-chunk identity (letterhead/subject usually lives at the top). Empty
    title/description/source on the first chunk are filled from later chunks when present.
    Tags are the ordered union across all chunks. Identifiers are the sorted, deduplicated
    union of every chunk's `identifiers` map. Bodies concatenate in chunk order.
    """
    if not documents:
        raise ValueError("merge_chunk_documents requires at least one document")
    if len(documents) == 1:
        return documents[0]

    tags: list[str] = []
    for document in documents:
        for tag in document.frontmatter.tags:
            if tag not in tags:
                tags.append(tag)

    identifiers = merge_identifiers(*(document.frontmatter.identifiers for document in documents))

    updates: FrontmatterPatch = {"tags": tags, "identifiers": identifiers}
    base = documents[0].frontmatter
    for field_name in ("title", "description", "source"):
        if getattr(base, field_name):
            continue
        for document in documents[1:]:
            value = getattr(document.frontmatter, field_name)
            if value:
                updates[field_name] = value
                break

    frontmatter = base.model_copy(update=updates)
    body = "\n\n".join(document.body for document in documents if document.body.strip())
    return OKFDocument(frontmatter=frontmatter, body=body)


BOILERPLATE_MARKER = "_Boilerplate:"


def render_boilerplate_section(file_path: Path, root: Path) -> str:
    """One-line pointer for a boilerplate document: where its transcript can be read."""
    transcript = transcript_path(file_path, root).relative_to(root).as_posix()
    return (
        f"## {file_path.stem.replace('_', ' ')}\n\n_Source: {file_path.name}_\n\n"
        f"{BOILERPLATE_MARKER} filed and transcribed only, no fact extraction — read the transcript: `{transcript}`_"
    )


def render_section(file_path: Path, document: OKFDocument, verification: FactVerificationResult | None = None) -> str:
    """Render one source document's body section for the folder aggregate.

    Headings inside the document body are demoted one level (capped at h6) so the
    aggregate's `## <document>` sections stay the only h2s — `parse_existing_sections`
    splits on h2, and un-demoted inner h2s would fragment a section and silently
    truncate it on incremental re-ingest.

    A failed `verification` is rendered inline as a `_Verification: FLAGGED — <reason>_`
    line, right under `_Source:` — visible to anyone reading the aggregate directly
    (human or agent), not only to whoever happens to check `IngestFolderResult.flagged`.
    The section is still written either way: a flagged extraction might still contain
    real, useful facts, and this project's convention is to surface a problem rather
    than silently drop the data (same principle as keeping a stale section when
    re-extraction fails outright).
    """
    heading = document.frontmatter.title or file_path.name
    body = re.sub(r"^(#{1,5}) ", r"#\1 ", document.body, flags=re.MULTILINE)
    verification_line = (
        f"_Verification: FLAGGED — {verification.issue}_\n\n"
        if verification is not None and not verification.passed
        else ""
    )
    return f"## {heading}\n\n_Source: {file_path.name}_\n\n{verification_line}{body}"


def parse_existing_sections(summary: OKFDocument) -> dict[str, str]:
    """Map source filename -> full body section from an existing aggregate.

    Sections are `## ...` blocks carrying an `_Source: <filename>_` marker line; the
    marker (not the heading) identifies the source file, since headings come from
    LLM-extracted titles that may change between runs.
    """
    sections: dict[str, str] = {}
    blocks = re.split(r"(?=^## )", summary.body, flags=re.MULTILINE)
    for block in blocks:
        marker = _SOURCE_MARKER_PATTERN.search(block)
        if marker:
            sections[marker.group("name")] = block.strip()
    return sections


def load_existing_summary(summary_path: Path) -> OKFDocument | None:
    """Load a previously written aggregate, or None if absent/unreadable."""
    if not summary_path.is_file():
        return None
    try:
        return OKFDocument.from_markdown(summary_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def facts_path(file_path: Path, root: Path) -> Path:
    """Return the per-file derived-facts sidecar path: `<root>/.okf-facts/<relpath>.md`."""
    relative = file_path.relative_to(root)
    return root / FACTS_DIR_NAME / relative.parent / f"{relative.name}.md"


def write_facts_file(file_path: Path, root: Path, document: OKFDocument) -> None:
    """Persist one document's extraction as a standalone facts file (opt-in per-file artifact).

    Additive only — the same facts are already in the folder aggregate; this mirrors the
    tree under `.okf-facts/` for callers who want a file per document. Hidden dir, like
    transcripts, so it never clutters the user's visible folders.
    """
    target = facts_path(file_path, root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document.to_markdown(), encoding="utf-8")


def ingest_folder(
    folder: str,
    client: LLMClient | None = None,
    *,
    options: TranscriptionOptions = DEFAULT_TRANSCRIPTION,
    verbose: bool = False,
    verify_client: LLMClient | None = None,
    rules: GatingRules | None = None,
    derive_per_file: bool = False,
    generate_readme: bool = True,
    force: bool = False,
    on_flagged: str = "keep",
    only: str | None = None,
    only_file: str | None = None,
    chunk_chars: int = CHUNK_CHAR_THRESHOLD,
    jobs: int = DEFAULT_JOBS,
) -> IngestFolderResult:
    """Ingest supported documents from a folder, writing one aggregate `.md` per subfolder.

    `verify_client` runs the mandatory post-extraction fact check (see `extract_document`)
    — pass a separate (e.g. bigger/smarter) model to check the extractor's own output with
    a different model than the one that might have made the mistake; omit it to verify
    with the same client that did the extraction.

    `rules` gates ingest: files matching an exclude pattern are skipped entirely (logged),
    for documents carrying no durable facts (manuals, terms). `derive_per_file` additionally
    writes one `.okf-facts/<file>.md` per document (the facts are always in the aggregate
    regardless). `generate_readme` refreshes the human navigation `README.md` at the root.
    `force` re-extracts every file regardless of `source_hashes` — see `_ingest_directory`.
    `only` (a path relative to the root) limits the run to that folder and its subfolders: nothing outside
    it is read, rewritten or removed as an orphan, so a root that is only partly present on disk (for
    example a tree holding just some of the sources) never loses aggregates of the other folders.
    `only_file` (a path relative to the root) limits the run to a single document: its folder aggregate is
    updated, sibling sections and hashes are left as they were, and other folders are not touched.
    `only` and `only_file` cannot be used together.
    `jobs` is how many folders are ingested at once, and how many changed documents inside one folder
    are extracted at once (LLM calls are additionally capped per host, see `LLMClient`). Every folder
    aggregate is written by exactly one thread after all of its documents were extracted, in file
    order, so the output is the same as for `jobs=1`; roll-ups and the README are written afterwards.
    """
    root = Path(folder).expanduser().resolve()
    result = IngestFolderResult(root=root)
    if not root.is_dir():
        if verbose:
            print(f"Error: {root} is not a directory")
        return result

    llm_client = client or LLMClient(log_path=root / LLM_LOG_FILENAME)
    gating_rules = rules or GatingRules()
    if verbose:
        print(f"Scanning {root}...")

    directories = [root] + sorted(
        p for p in root.rglob("*") if p.is_dir() and not any(part.startswith(".") for part in p.relative_to(root).parts)
    )
    if only is not None and only_file is not None:
        raise ValueError("`only` and `only_file` cannot be used together")
    only_file_path: Path | None = None
    if only is not None:
        scope = (root / only).resolve()
        if root != scope and root not in scope.parents:
            raise ValueError(f"`only` must point inside the root: {only}")
        if not scope.is_dir():
            raise ValueError(f"`only` folder not found: {only}")
        directories = [d for d in directories if d == scope or scope in d.parents]
    if only_file is not None:
        # Resolve only the parent: the leaf may be a symlink to the read-only source tree
        # (a staging symlink farm), and following it would reject a valid in-tree path.
        # Traversal through the parent (e.g. "../x.txt") is still caught by the check below.
        scoped = (root / only_file).parent.resolve() / Path(only_file).name
        if root != scoped.parent and root not in scoped.parents:
            raise ValueError(f"`only_file` must point inside the root: {only_file}")
        if not scoped.is_file():
            raise ValueError(f"`only_file` not found: {only_file}")
        only_file_path = scoped
        directories = [scoped.parent]
    jobs = max(1, jobs)
    # One budget for all extraction work in flight, so folders x documents cannot multiply the
    # local load (marker, OCR, page rendering) beyond `jobs`.
    extraction_slots = threading.BoundedSemaphore(jobs)

    def _run_directory(directory: Path) -> IngestFolderResult:
        directory_result = IngestFolderResult(root=root)
        _ingest_directory(
            directory,
            root,
            llm_client,
            directory_result,
            options=options,
            verbose=verbose,
            verify_client=verify_client,
            rules=gating_rules,
            derive_per_file=derive_per_file,
            force=force,
            on_flagged=on_flagged,
            chunk_chars=chunk_chars,
            only_file=only_file_path,
            jobs=jobs,
            extraction_slots=extraction_slots,
        )
        return directory_result

    # Each directory owns its aggregate, transcripts and hashes, so folders never share a file
    # while they run. Results are joined in directory order for a deterministic summary. A folder
    # that raises does not discard the others: their results are kept and the roll-ups/README are
    # still written before the first error is re-raised.
    failure: BaseException | None = None
    if jobs > 1 and len(directories) > 1:
        with ThreadPoolExecutor(max_workers=min(jobs, len(directories))) as pool:
            futures = [pool.submit(_run_directory, directory) for directory in directories]
        for future in futures:
            error = future.exception()
            if error is None:
                result.merge(future.result())
            elif failure is None:
                failure = error
    else:
        for directory in directories:
            result.merge(_run_directory(directory))

    write_rollups(root, result, verbose=verbose)

    if result.health_backlog:
        append_local_backlog(resolve_document_root(root), result.health_backlog)
    link_cases(root, result, verbose=verbose)

    if generate_readme:
        # Local import avoids a module-level cycle (navigation imports from this module).
        from app.services.navigation import write_navigation

        if write_navigation(root) is None and verbose:
            print("  Navigation README left untouched (hand-written README.md found)")

    if failure is not None:
        raise failure

    if verbose:
        print(
            f"Ingest complete. Wrote {len(result.written_paths)} aggregate(s), "
            f"{len(result.unchanged_dirs)} folder(s) unchanged."
        )

    return result


def _backfill_transcript(file_path: Path, root: Path, client: LLMClient) -> None:
    """Write a missing transcript for an already-ingested file, best-effort and read-only.

    Uses LIGHT_TRANSCRIPTION: never shells into marker, never OCR-rewrites a scanned PDF —
    a pass over an unchanged folder must not mutate its files or cold-start heavy tools.
    Images are skipped when a vision model is configured: a tesseract-only transcript
    would contradict the vision-derived aggregate section, and the vision call is not
    "cheap backfill" territory — the transcript reappears on the next real re-ingest.
    """
    if file_path.suffix.lower() in IMAGE_DOCUMENT_SUFFIXES and client.vision_model is not None:
        return
    if transcript_path(file_path, root).exists():
        return
    with contextlib.suppress(DocumentIngestError):
        write_transcript(file_path, root, transcribe_file(file_path, LIGHT_TRANSCRIPTION))


def _remove_orphan_aggregate(directory: Path, result: IngestFolderResult, *, verbose: bool) -> None:
    """Delete a stale aggregate left behind after a folder's last supported file was removed.

    Only deletes files that are verifiably our own output (`type: FolderSummary`
    frontmatter) — a hand-written markdown file that happens to share the folder's
    name is never touched. Reserved names are never aggregates, so nothing to do there.
    """
    summary_path = folder_summary_path(directory)
    if summary_path.name in RESERVED_CONCEPT_FILENAMES or not summary_path.is_file():
        return
    existing = load_existing_summary(summary_path)
    if existing is None or existing.frontmatter.type != FOLDER_SUMMARY_OKF_TYPE:
        return
    summary_path.unlink()
    result.removed_paths.append(summary_path)
    if verbose:
        print(f"  -> Removed orphan aggregate {summary_path} (no supported files left)")


def _ingest_directory(
    directory: Path,
    root: Path,
    client: LLMClient,
    result: IngestFolderResult,
    *,
    options: TranscriptionOptions,
    verbose: bool,
    verify_client: LLMClient | None = None,
    rules: GatingRules | None = None,
    derive_per_file: bool = False,
    force: bool = False,
    on_flagged: str = "keep",
    chunk_chars: int = CHUNK_CHAR_THRESHOLD,
    only_file: Path | None = None,
    jobs: int = 1,
    extraction_slots: threading.BoundedSemaphore | None = None,
) -> None:
    """Ingest the files directly inside one directory (non-recursive) into its aggregate.

    With `jobs` > 1 the documents that need extraction run concurrently first (extraction and fact
    check only write their own transcript); the aggregate is then assembled and written once, in
    file order, by this call alone, so no section, hash or tag is lost to a concurrent update.

    `force` ignores any existing `source_hashes`/sections — every file is re-extracted
    even if unchanged, e.g. after a prompt change that should apply to already-ingested
    folders too. Reused-section logic below sees an empty baseline either way, so the
    normal incremental path and the forced path are the same code, just starting cold.
    """
    gating_rules = rules or GatingRules()
    supported = sorted(f for f in directory.iterdir() if f.is_file() and is_supported_document(f))
    files: list[Path] = []
    blocked_local_only = False
    for candidate in supported:
        relative = str(candidate.relative_to(root))
        if not gating_rules.health_cloud and is_health_document(relative, gating_rules.health_folders):
            # Health documents with the per-user switch off: only filed. No OCR, no extraction; the path
            # goes to the local backlog for later processing with a local model.
            result.health_backlog.append(relative)
            blocked_local_only = True
            if verbose:
                print(f"  Health document filed only (health.cloud=false), added to local backlog: {relative}")
            continue
        if is_excluded(relative, gating_rules):
            result.skipped.append((candidate, "excluded by gating pattern (not ingested)"))
            if verbose:
                print(f"  Excluded {candidate} (gating pattern)")
            continue
        if is_blocked_for_remote(relative, gating_rules):
            result.skipped.append((candidate, "local-only pattern, extractor is remote (not ingested)"))
            blocked_local_only = True
            if verbose:
                print(f"  Held back {candidate} (local-only pattern, extractor is remote)")
            continue
        files.append(candidate)
    if not files:
        # An aggregate made earlier with a local model must survive a run with a remote one.
        # A single-file run must never delete a folder aggregate just because this file was skipped.
        if not blocked_local_only and only_file is None:
            _remove_orphan_aggregate(directory, result, verbose=verbose)
        return

    summary_path = folder_summary_path(directory)
    if summary_path.name in RESERVED_CONCEPT_FILENAMES:
        result.skipped.append(
            (directory, f"folder name {directory.name!r} would produce a reserved summary filename; rename the folder")
        )
        return

    current_hashes = {f.name: hash_file(f) for f in files}
    existing = load_existing_summary(summary_path)
    old_hashes = {} if force else (existing.frontmatter.source_hashes if existing else {})
    old_sections = {} if force else (parse_existing_sections(existing) if existing else {})

    if only_file is not None:
        target_name = only_file.name
        if (
            not force
            and existing is not None
            and current_hashes.get(target_name) == old_hashes.get(target_name)
            and target_name in old_sections
        ):
            result.unchanged_dirs.append(directory)
            _backfill_transcript(only_file, root, client)
            if verbose:
                print(f"Unchanged: {only_file}")
            return
    elif existing is not None and current_hashes == old_hashes:
        result.unchanged_dirs.append(directory)
        for file_path in files:
            _backfill_transcript(file_path, root, client)
        if verbose:
            print(f"Unchanged: {directory}")
        return

    sections: list[str] = []
    tags: list[str] = [] if existing is None or force else list(existing.frontmatter.tags)
    # Start from existing identifiers on incremental re-ingest (reused sections have no
    # per-document frontmatter to re-read); newly extracted docs union in below. Under
    # `force`, start cold — the whole point is discarding a possibly-fabricated baseline.
    identifier_maps: list[dict[str, list[str]]] = (
        [] if existing is None or force else [dict(existing.frontmatter.identifiers)]
    )
    extracted_any = False
    boilerplate_files: list[str] = []
    ingested_files: list[Path] = []

    def _extract(file_path: Path) -> ExtractionOutcome:
        with extraction_slots if extraction_slots is not None else contextlib.nullcontext():
            if verbose:
                print(f"Processing: {file_path}")
            return extract_document(
                file_path,
                root,
                client,
                options=options,
                verify_client=verify_client,
                chunk_chars=chunk_chars,
                rules=gating_rules,
            )

    def _needs_extraction(file_path: Path) -> bool:
        # Mirrors the two reuse branches of the loop below.
        if only_file is not None and file_path != only_file:
            return False
        reusable = current_hashes[file_path.name] == old_hashes.get(file_path.name)
        return not (reusable and file_path.name in old_sections)

    pool: ThreadPoolExecutor | None = None
    pending: dict[Path, Future[ExtractionOutcome]] = {}
    to_extract = [f for f in files if _needs_extraction(f)]
    if jobs > 1 and len(to_extract) > 1:
        pool = ThreadPoolExecutor(max_workers=min(jobs, len(to_extract)))
        pending = {f: pool.submit(_extract, f) for f in to_extract}
    try:
        for file_path in files:
            # Compare the in-tree paths, not the resolved targets: two staged symlinks may point
            # to the same source file, and resolving would treat the sibling as the selected file.
            if only_file is not None and file_path != only_file:
                # Leave siblings untouched on a single-file run, including their stored hashes.
                if file_path.name in old_sections and file_path.name in old_hashes:
                    sections.append(old_sections[file_path.name])
                    ingested_files.append(file_path)
                    current_hashes[file_path.name] = old_hashes[file_path.name]
                    _backfill_transcript(file_path, root, client)
                else:
                    current_hashes.pop(file_path.name, None)
                continue
            reusable = current_hashes[file_path.name] == old_hashes.get(file_path.name)
            if reusable and file_path.name in old_sections:
                sections.append(old_sections[file_path.name])
                ingested_files.append(file_path)
                _backfill_transcript(file_path, root, client)
                continue

            try:
                future = pending.get(file_path)
                outcome = future.result() if future is not None else _extract(file_path)
                document, verification = outcome.document, outcome.verification
            except Exception as error:  # noqa: BLE001 — one corrupt file must never abort the whole run
                result.skipped.append((file_path, str(error)))
                if file_path.name in old_sections and file_path.name in old_hashes:
                    # The file changed but re-extraction failed: keep the previous (stale)
                    # section and its old hash so the aggregate doesn't silently lose the
                    # document — the hash mismatch makes the next run retry extraction.
                    sections.append(old_sections[file_path.name])
                    ingested_files.append(file_path)
                    current_hashes[file_path.name] = old_hashes[file_path.name]
                else:
                    current_hashes.pop(file_path.name, None)
                if verbose:
                    print(f"  Skipped {file_path}: {error}")
                continue

            if not verification.passed:
                result.flagged.append((file_path, verification.issue))
                if verbose:
                    print(f"  Flagged {file_path}: {verification.issue}")
            if outcome.boilerplate:
                sections.append(render_boilerplate_section(file_path, root))
                boilerplate_files.append(file_path.name)
            else:
                sections.append(render_section(file_path, document, verification))
            if derive_per_file and not outcome.boilerplate:
                write_facts_file(file_path, root, document)
            ingested_files.append(file_path)
            if not outcome.boilerplate:
                extracted_any = True
            current_hashes[file_path.name] = hash_file(file_path)  # OCR may have rewritten the PDF
            for tag in document.frontmatter.tags:
                if tag not in tags:
                    tags.append(tag)
            if document.frontmatter.identifiers:
                identifier_maps.append(document.frontmatter.identifiers)
    finally:
        if pool is not None:
            pool.shutdown(cancel_futures=True)  # also on an error: no extraction keeps running

    if not ingested_files:
        if existing is not None:
            # Every file in this folder failed extraction *and* none had a reusable old
            # section to fall back on — only reachable when the existing aggregate already
            # had no real `source_hashes` for these files (a pre-existing fabricated/legacy
            # aggregate, e.g. `sources: []`) and this run couldn't fix it either. Left alone,
            # that stale file would keep looking like a normal, silent, unflagged aggregate
            # forever. Overwrite it with an explicit flag instead of leaving it untouched.
            from app.services.validation import ValidationFinding, ValidationReport, render_validation_banner

            report = ValidationReport(
                path=summary_path,
                findings=[
                    ValidationFinding(
                        text="extraction succeeded for at least one source this run",
                        passed=False,
                        evidence=(
                            f"all {len(files)} file(s) in this folder failed extraction and none had a "
                            "reusable prior section — see the skip reasons above for why"
                        ),
                    )
                ],
            )
            flagged_summary = OKFDocument(
                frontmatter=OKFFrontmatter(
                    type=FOLDER_SUMMARY_OKF_TYPE,
                    title=directory.name.replace("_", " ").title(),
                    description="Extraction failed for every source file in this folder.",
                    tags=list(existing.frontmatter.tags),
                    source=None,
                    sources=[],
                    source_hashes={},
                ),
                body=render_validation_banner(report),
            )
            summary_path.write_text(flagged_summary.to_markdown(), encoding="utf-8")
            result.flagged.append((summary_path, "extraction failed for every source file"))
            if verbose:
                print(f"  Flagged {summary_path}: extraction failed for every source file")
        return
    if not extracted_any and not boilerplate_files and existing is not None and current_hashes == old_hashes:
        result.unchanged_dirs.append(directory)
        return

    relative_dir = directory.relative_to(root)
    frontmatter = OKFFrontmatter(
        type=FOLDER_SUMMARY_OKF_TYPE,
        title=directory.name.replace("_", " ").title(),
        description=f"Aggregated extraction of {len(ingested_files)} document(s) in {relative_dir or '.'}",
        tags=tags,
        source=None,
        sources=[str(f.relative_to(root)) for f in ingested_files],
        source_hashes=current_hashes,
        identifiers=merge_identifiers(*identifier_maps),
    )
    joined_sections = "\n\n".join(sections)
    body = joined_sections
    pointer_only = bool(sections) and all(BOILERPLATE_MARKER in section for section in sections)
    try:
        # Pointer-only folders (boilerplate) hold no facts to orient about: no summary call.
        orientation = "" if pointer_only else client.summarize_sections(joined_sections)
    except LLMClientError as error:
        orientation = ""
        result.skipped.append((summary_path, f"orientation summary skipped: {error}"))
    if orientation:
        body = f"{orientation}\n\n{joined_sections}"
    summary = OKFDocument(frontmatter=frontmatter, body=body)

    # Lazy import: validation.py imports `_SOURCE_MARKER_PATTERN`/`load_existing_summary`
    # from this module, so a top-level import here would be circular. Folder-level
    # heuristic checks (fabricated placeholder, missing citations, thin body) get the
    # same `_Verification: FLAGGED` marker `render_section` already uses for a failed
    # per-document fact-check, so "no flag anywhere in the file" stays one reliable
    # trust signal instead of two (an in-body marker plus a separate script to remember
    # to run) — see `render_validation_banner`.
    from app.services.validation import render_validation_banner, validate_aggregate

    validation = validate_aggregate(summary, summary_path, transcripts_root=root / TRANSCRIPTS_DIR_NAME)
    if pointer_only:
        # A one-line pointer is short by design; the density heuristic would flag it wrongly.
        validation.findings = [f for f in validation.findings if "characters per source" not in f.text]
    if not validation.passed:
        banner = render_validation_banner(validation)
        summary = OKFDocument(frontmatter=frontmatter, body=f"{banner}\n\n{body}")
        result.flagged.append((summary_path, "; ".join(finding.text for finding in validation.failures)))
        if verbose:
            print(f"  Flagged {summary_path}: {'; '.join(finding.text for finding in validation.failures)}")

    summary_path.write_text(summary.to_markdown(), encoding="utf-8")
    result.written_paths.append(summary_path)
    if verbose:
        print(f"  -> Wrote {summary_path}")


def _folder_concept(directory: Path) -> OKFDocument | None:
    """Load a folder's own concept file if it is our output (a FolderSummary or FolderIndex)."""
    document = load_existing_summary(folder_summary_path(directory))
    if document is None or document.frontmatter.type not in {FOLDER_SUMMARY_OKF_TYPE, FOLDER_INDEX_OKF_TYPE}:
        return None
    return document


def _immediate_child_concepts(directory: Path) -> list[Path]:
    """Aggregate/index paths of the directory's immediate subfolders that have one."""
    children: list[Path] = []
    for sub in sorted(p for p in directory.iterdir() if p.is_dir() and not p.name.startswith(".")):
        if _folder_concept(sub) is not None:
            children.append(folder_summary_path(sub))
    return children


def _build_rollup_section(directory: Path, child_paths: list[Path]) -> str:
    """Build the '## Subfolders' section: links to child aggregates, one line each.

    Finding-aid principle — the parent points down to each child with a short description
    drawn from the child's own frontmatter; it never inlines or re-summarizes the child's
    content. Links are relative to the parent aggregate's own location.
    """
    lines = [ROLLUP_HEADING, ""]
    for child_path in child_paths:
        child = _folder_concept(child_path.parent)
        description = ""
        if child is not None:
            description = child.frontmatter.description or child.frontmatter.title or ""
        relative_link = child_path.relative_to(directory).as_posix()
        label = child_path.parent.name
        lines.append(f"- [{label}]({relative_link})" + (f" — {description}" if description else ""))
    return "\n".join(lines)


def _inject_rollup(body: str, section: str) -> str:
    """Replace any existing roll-up section in a body with a fresh one appended at the end."""
    stripped = _ROLLUP_SECTION_PATTERN.sub("", body).rstrip()
    return f"{stripped}\n\n{section}" if stripped else section


def write_rollups(root: Path, result: IngestFolderResult, *, verbose: bool) -> None:
    """Give every non-root folder with subfolders a roll-up index into its children.

    Core behaviour (not a toggle): the archival hierarchy is only navigable if each level
    describes the level beneath it. A folder that has its own documents gets a roll-up
    section appended to its FolderSummary; a folder with only subfolders (no documents of
    its own) gets a lightweight FolderIndex file. Neither re-extracts or inlines child
    content, and files are only rewritten when their rendered text actually changes, so
    unchanged runs stay no-ops. Processed deepest-first so child indexes exist before a
    parent links them.
    """
    directories = sorted(
        (
            p
            for p in root.rglob("*")
            if p.is_dir() and not any(part.startswith(".") for part in p.relative_to(root).parts)
        ),
        key=lambda p: len(p.relative_to(root).parts),
        reverse=True,
    )
    for directory in directories:
        summary_path = folder_summary_path(directory)
        if summary_path.name in RESERVED_CONCEPT_FILENAMES:
            continue
        child_paths = _immediate_child_concepts(directory)
        existing = _folder_concept(directory)

        if not child_paths:
            # A former pure-parent whose children are all gone: drop its stale index.
            if existing is not None and existing.frontmatter.type == FOLDER_INDEX_OKF_TYPE:
                summary_path.unlink()
                result.removed_paths.append(summary_path)
            continue

        section = _build_rollup_section(directory, child_paths)
        if existing is not None and existing.frontmatter.type == FOLDER_SUMMARY_OKF_TYPE:
            document = existing.model_copy(update={"body": _inject_rollup(existing.body, section)})
        elif existing is not None and existing.frontmatter.type == FOLDER_INDEX_OKF_TYPE:
            # Reuse the existing index (preserving its timestamp) so an unchanged run is a
            # true no-op — recreating it would stamp a fresh datetime every time.
            document = existing.model_copy(update={"body": section})
        else:
            relative_dir = directory.relative_to(root)
            frontmatter = OKFFrontmatter(
                type=FOLDER_INDEX_OKF_TYPE,
                title=directory.name.replace("_", " ").title(),
                description=f"Index of {len(child_paths)} subfolder(s) in {relative_dir or '.'}",
                source=None,
            )
            document = OKFDocument(frontmatter=frontmatter, body=section)

        rendered = document.to_markdown()
        if summary_path.is_file() and summary_path.read_text(encoding="utf-8") == rendered:
            continue
        summary_path.write_text(rendered, encoding="utf-8")
        if summary_path not in result.written_paths:
            result.written_paths.append(summary_path)
        if verbose:
            print(f"  -> Roll-up {summary_path}")


LOCAL_BACKLOG_FILENAME = "local-backlog.txt"
_BACKLOG_LOCK = threading.Lock()


def local_backlog_path(root: Path) -> Path:
    """`<root>/.smart-okf/local-backlog.txt`: health documents waiting for a local model."""
    return root / ".smart-okf" / LOCAL_BACKLOG_FILENAME


def append_local_backlog(root: Path, relative_paths: list[str]) -> None:
    """Add paths to the local backlog, keeping existing entries and avoiding duplicates."""
    target = local_backlog_path(root)
    with _BACKLOG_LOCK:
        existing: list[str] = []
        if target.is_file():
            existing = [line.strip() for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
        merged = sorted(set(existing) | set(relative_paths))
        if merged == existing:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(merged) + "\n", encoding="utf-8")


CASE_LINKS_HEADING = "## Related cases"
_CASE_LINKS_PATTERN = re.compile(re.escape(CASE_LINKS_HEADING) + r"\n.*?(?=\n## |\Z)", re.DOTALL)


def _identifier_tokens(document: OKFDocument) -> set[str]:
    from app.services.matter_grouping import extract_numeric_tokens

    values = [value for values in document.frontmatter.identifiers.values() for value in values]
    return extract_numeric_tokens(" ".join(values)) if values else set()


def _matter_index(root: Path) -> list[tuple[Path, set[str], set[str]]]:
    """Existing matter files: (path, linked aggregate paths, reference tokens)."""
    from app.services.matter_grouping import extract_numeric_tokens

    matters_dir = root / MATTERS_DIR_NAME
    if not matters_dir.is_dir():
        return []
    index: list[tuple[Path, set[str], set[str]]] = []
    for path in sorted(matters_dir.glob("*.md")):
        matter = load_existing_summary(path)
        if matter is None:
            continue
        tokens = extract_numeric_tokens(" ".join(matter.frontmatter.tags) + " " + path.stem.replace("matter-", " "))
        tokens |= _identifier_tokens(matter)
        index.append((path, set(matter.frontmatter.sources), tokens))
    return index


def link_cases(root: Path, result: IngestFolderResult, *, verbose: bool = False) -> None:
    """Link aggregates written this run to existing matter files automatically (no confirmation step).

    A link is made when the matter already lists the aggregate, or when they share a reference
    number (identifier from the aggregate frontmatter vs. the matter's tags/identifiers). The link
    goes into a `## Related cases` section at the end of the aggregate; each new link is reported as
    one short line in `result.case_links`. Aggregates that did not change this run are not touched.
    """
    matters = _matter_index(root)
    if not matters:
        return
    for aggregate in sorted(set(result.written_paths)):
        if aggregate.name in RESERVED_CONCEPT_FILENAMES or root / MATTERS_DIR_NAME in aggregate.parents:
            continue
        document = load_existing_summary(aggregate)
        if document is None or document.frontmatter.type != FOLDER_SUMMARY_OKF_TYPE:
            continue
        relative = aggregate.relative_to(root).as_posix()
        tokens = _identifier_tokens(document)
        matched = [path for path, sources, matter_tokens in matters if relative in sources or (tokens & matter_tokens)]
        if not matched:
            continue
        existing_section = _CASE_LINKS_PATTERN.search(document.body)
        known = existing_section.group(0) if existing_section else ""
        lines = [line for line in known.splitlines()[1:] if line.strip()] if known else []
        new_links: list[str] = []
        for matter_path in matched:
            link = os.path.relpath(matter_path, aggregate.parent).replace(os.sep, "/")
            entry = f"- [{matter_path.stem}]({link})"
            if entry not in lines:
                lines.append(entry)
                new_links.append(matter_path.relative_to(root).as_posix())
        if not new_links:
            continue
        section = CASE_LINKS_HEADING + "\n\n" + "\n".join(lines)
        body = _CASE_LINKS_PATTERN.sub("", document.body).rstrip()
        updated = document.model_copy(update={"body": f"{body}\n\n{section}" if body else section})
        aggregate.write_text(updated.to_markdown(), encoding="utf-8")
        for link in new_links:
            result.case_links.append(f"{relative} -> {link}")
            if verbose:
                print(f"  Case link: {relative} -> {link}")
