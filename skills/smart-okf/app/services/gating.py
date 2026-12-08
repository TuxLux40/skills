"""Ingest gating: keep junk out of extraction, keep low-value docs out of deep analysis.

Two independent decisions, deterministic and free (no LLM call — pattern/keyword only):

- **exclude** (`is_excluded`): the file is not ingested at all. For documents that carry
  no durable personal facts worth extracting — manuals, terms of service, marketing.
- **deprioritize** (`is_deprioritized`): the file/folder is ingested normally (transcript +
  derive + aggregate) but kept out of the expensive cross-folder `synthesize` pass. The default
  stance is *eager*: anything matching a built-in trivial-name keyword or a user
  low-priority pattern is deprioritized unless the user explicitly marked it priority — so
  budget goes to documents that actually describe the user's affairs, not boilerplate that
  happened to land in the tree.

An optional LLM-classifier fallback (`classify_relevance_llm`) exists for the ambiguous
case a filename can't settle, but it is opt-in: deterministic rules run first and decide
the vast majority for free; the model is only consulted when explicitly enabled.
"""

import re
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import PurePosixPath

DEFAULT_TRIVIAL_KEYWORDS: frozenset[str] = frozenset(
    {
        # German
        "agb",
        "bedienungsanleitung",
        "gebrauchsanweisung",
        "handbuch",
        "widerruf",
        "widerrufsbelehrung",
        "datenschutzerklaerung",
        "datenschutzerklärung",
        "nutzungsbedingungen",
        "werbung",
        "prospekt",
        "katalog",
        # English
        "manual",
        "userguide",
        "user-guide",
        "terms",
        "termsofservice",
        "tos",
        "privacy",
        "privacypolicy",
        "withdrawal",
        "cancellationpolicy",
        "advertisement",
        "advertising",
        "catalog",
        "catalogue",
        "brochure",
        "newsletter",
        "flyer",
        # French
        "manueldutilisation",
        "modedemploi",
        "conditionsgenerales",
        "conditionsgénérales",
        "cgu",
        "cgv",
        "politiquedeconfidentialite",
        "politiquedeconfidentialité",
        "retractation",
        "rétractation",
        "publicite",
        "publicité",
        "prospectus",
        "infolettre",
        # Spanish
        "manualdeusuario",
        "terminosycondiciones",
        "términosycondiciones",
        "condicionesdeuso",
        "politicadeprivacidad",
        "políticadeprivacidad",
        "derechodedesistimiento",
        "publicidad",
        "catalogo",
        "catálogo",
        "folleto",
        "boletin",
        "boletín",
        # Italian
        "manualedistruzioni",
        "terminicondizioni",
        "condizionidiutilizzo",
        "informativaprivacy",
        "dirittodirecesso",
        "recesso",
        "pubblicita",
        "pubblicità",
        "opuscolo",
        "volantino",
        # Dutch
        "handleiding",
        "gebruiksaanwijzing",
        "algemenevoorwaarden",
        "privacybeleid",
        "herroepingsrecht",
        "reclame",
        "catalogus",
        "nieuwsbrief",
    }
)
"""Filename/path substrings that mark a document as boilerplate — deprioritized eagerly
(kept out of `synthesize`) even when the user listed no patterns. Covers German, English,
French, Spanish, Italian, and Dutch, since documents may arrive in any of those. Deliberately
conservative: these words rarely appear in documents carrying personal facts (contracts,
letters, statements), so a match is a strong low-value signal — generic short words that
could collide with real folder/file names (e.g. a bare "folder") are intentionally left out.
Never used to *exclude* from ingest (too risky to silently drop a file on a keyword) — only
to deprioritize."""


@dataclass
class GatingRules:
    """Resolved gating configuration for one ingest/synthesis run."""

    exclude_patterns: list[str] = field(default_factory=list)
    """Glob patterns (matched against the root-relative POSIX path and the bare filename).
    A match means the file is never ingested."""

    low_priority_patterns: list[str] = field(default_factory=list)
    """Glob patterns that deprioritize a file/folder (ingested, but excluded from synthesis)."""

    priority_patterns: list[str] = field(default_factory=list)
    """Glob patterns that force priority — always deep-analyzed, overriding both the
    low-priority patterns and the built-in trivial-name heuristic."""

    local_only_patterns: list[str] = field(default_factory=list)
    """Glob patterns for sensitive files that only a local model may read."""

    remote_llm: bool = False
    """Whether the extractor sends text to a remote model; activates `local_only_patterns`."""

    boilerplate_patterns: list[str] = field(default_factory=list)
    """Extra glob patterns for boilerplate (transcribed, pointer only in the aggregate)."""

    fact_check_patterns: list[str] = field(default_factory=list)
    """Extra glob patterns that put a document in fact-check scope."""

    health_folders: list[str] = field(default_factory=list)
    """Health folders that are only filed (no cloud OCR/extraction) while `health_cloud` is false."""

    health_cloud: bool = True
    """Per-user switch: whether health documents may be processed by a cloud model."""

    trivial_keywords: frozenset[str] = DEFAULT_TRIVIAL_KEYWORDS
    """Built-in low-value keyword set for eager deprioritization; override to disable/extend."""


def _matches_any(relative_path: str, patterns: list[str]) -> bool:
    """True if the root-relative POSIX path or its bare filename matches any glob pattern."""
    name = PurePosixPath(relative_path).name
    return any(fnmatch(relative_path, pattern) or fnmatch(name, pattern) for pattern in patterns)


def is_excluded(relative_path: str, rules: GatingRules) -> bool:
    """Whether a file must not be ingested at all (matches an exclude pattern)."""
    return _matches_any(relative_path, rules.exclude_patterns)


def is_blocked_for_remote(relative_path: str, rules: GatingRules) -> bool:
    """Whether a file matches a local-only pattern while the extractor is remote."""
    return rules.remote_llm and _matches_any(relative_path, rules.local_only_patterns)


def is_deprioritized(relative_path: str, rules: GatingRules) -> bool:
    """Whether a file/folder is ingested but kept out of the deep `synthesize` pass.

    Priority patterns win over everything. Otherwise a low-priority pattern OR a built-in
    trivial-name keyword (eager default) deprioritizes it. A path with no signal at all is
    NOT deprioritized — normal documents still reach synthesis.
    """
    if _matches_any(relative_path, rules.priority_patterns):
        return False
    if _matches_any(relative_path, rules.low_priority_patterns):
        return True
    lowered = relative_path.lower()
    return any(keyword in lowered for keyword in rules.trivial_keywords)


_FACT_CHECK_STEMS: tuple[str, ...] = (
    "vertrag",
    "vertraege",
    "verträge",
    "bescheid",
    "bescheide",
    "rechnung",
    "rechnungen",
)

DEFAULT_BOILERPLATE_FOLDER_WORDS: frozenset[str] = frozenset(
    {
        "agb",
        "terms",
        "bedingungen",
        "conditions",
        "kleingedrucktes",
        "produktinfo",
        "produktinformation",
        "produktinformationen",
    }
)
"""Folder-name words that mark a folder as holding boilerplate (terms, insurance conditions,
product information sheets). Matched against whole folder names (split on non-letters) of the
file's own folder and its parents, never against file names: a file like
"Zustimmung_neue_Bedingungen_und_Preise" is a letter, not boilerplate."""

DEFAULT_BOILERPLATE_FILE_WORDS: frozenset[str] = frozenset(
    {
        "agb",
        "allgemeinegeschaeftsbedingungen",
        "allgemeinegeschäftsbedingungen",
        "geschaeftsbedingungen",
        "geschäftsbedingungen",
        "nutzungsbedingungen",
        "versicherungsbedingungen",
        "avb",
        "terms",
        "termsofservice",
        "produktinformationsblatt",
        "produktinformation",
        "produktinfo",
        "productinformationsheet",
    }
)
"""File-name words (whole words) that mark a document as boilerplate."""

DEFAULT_FACT_CHECK_WORDS: frozenset[str] = frozenset(
    {
        # contracts
        "vertrag",
        "vertraege",
        "verträge",
        "mietvertrag",
        "arbeitsvertrag",
        "kaufvertrag",
        "contract",
        "contracts",
        # official notices
        "bescheid",
        "bescheide",
        "steuerbescheid",
        "notice",
        # invoices
        "rechnung",
        "rechnungen",
        "invoice",
        "invoices",
    }
)
"""Whole words (file name, folder names, extracted `type`) that put a document in fact-check scope:
contracts, official notices (Bescheide) and invoices."""

_WORD_SPLIT = re.compile(r"[^0-9A-Za-zÀ-ÿ]+")


def _words(text: str) -> set[str]:
    return {word for word in _WORD_SPLIT.split(text.lower()) if word}


def is_boilerplate(relative_path: str, rules: GatingRules) -> bool:
    """Whether a document is boilerplate: filed and transcribed, but only a pointer in the aggregate.

    Folder names decide first (a folder called "AGB" or "Versicherungsbedingungen"); otherwise whole
    words of the file name. User `boilerplate_patterns` globs add to the built-in words.
    """
    path = PurePosixPath(relative_path)
    if _matches_any(relative_path, rules.boilerplate_patterns):
        return True
    for folder in path.parts[:-1]:
        # Compound folder names such as "Vertragsbedingungen" or "Versicherungsbedingungen" count too.
        if any(
            word in DEFAULT_BOILERPLATE_FOLDER_WORDS or word.endswith(("bedingungen", "conditions"))
            for word in _words(folder)
        ):
            return True
    return bool(_words(path.stem) & DEFAULT_BOILERPLATE_FILE_WORDS)


def needs_fact_check(relative_path: str, rules: GatingRules, document_type: str | None = None) -> bool:
    """Whether the second LLM pass (fact check) runs for this document.

    Only contracts, official notices and invoices: whole words in the path or in the extracted
    document `type`. Boilerplate never gets a fact check. User `fact_check_patterns` globs add to it.
    """
    if is_boilerplate(relative_path, rules):
        return False
    if _matches_any(relative_path, rules.fact_check_patterns):
        return True
    words = _words(relative_path)
    if document_type:
        words |= _words(document_type)
    # German compounds: Mietvertrag, Steuerbescheid, Stromrechnung. "Abrechnung" (statements) is not an invoice.
    return any(
        word in DEFAULT_FACT_CHECK_WORDS or (word.endswith(stem) and not word.endswith("abrechnung"))
        for word in words
        for stem in _FACT_CHECK_STEMS
    )


def is_health_document(relative_path: str, folders: list[str]) -> bool:
    """Whether a root-relative path lies in one of the configured health folders (or below)."""
    path = PurePosixPath(relative_path)
    for folder in folders:
        folder_path = PurePosixPath(folder.strip("/"))
        if not folder_path.parts:
            continue
        if path.parts[: len(folder_path.parts)] == folder_path.parts:
            return True
    return False
