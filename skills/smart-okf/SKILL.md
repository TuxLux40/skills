---
name: smart-okf
description: Ingest and query a local-first OKF knowledge base of personal documents. Turns folders of PDFs, docx, eml, csv, xlsx and txt files into one aggregate Markdown file per folder with an OpenAI-compatible LLM, then answers questions from those aggregates. Use when the user asks to ingest, OCR or index their documents, rebuild the knowledge base, or asks something their documents answer ("what does my ISP contract say", "find my insurance policy number"), even without naming OKF or smart-okf.
author: TuxLux40
license: MIT
repository: https://github.com/TuxLux40/skills
version: 2.2.0
keywords: [documents, knowledge-base, okf, ocr, rag, markdown, local-first]
---
# smart-okf — personal document knowledge base

OKF (Open Knowledge Format) knowledge base for personal document folders. Each folder gets **one
aggregate markdown file** (`<folder>/<folder-name>.md`) for every supported file directly inside
it — non-recursive; subfolders get their own aggregate.

**Core purpose:**

- **Aggregates = library of atomic facts** (IDs, date ranges, amounts, provenance)
- **Synthesis (roadmap) = librarian** — same story across folders, conflicts, patterns, next steps
- **Retrieval ladder (below) = how agents must use that library** — not one topical folder and hope

Honcho-as-architecture is out; Honcho-as-inspiration for smarter passes over MDs is in. Extract
runs via the ingest script (local or hosted model); query prefers MDs + transcripts + git.

Five operations, each callable on its own after the first onboarding:

1. **file** — name and place a new document in the archive (generic conventions below; personal
   extras live in a private notepad, not in this repo).
2. **ocr** (transcribe) — turn one file into a raw text transcript. Office and HTML files should be
   converted to text first; scanned PDFs still need OCR or a vision model.
3. **ingest** — extract facts from transcripts into the folder aggregate. Prefer `--file RELPATH`
   for one new or changed document (`scripts/ingest_folder.py --file …`). Unchanged siblings stay
   as they are. `--only FOLDER` still limits a run to one folder tree.
4. **synthesize** — cross-folder reasoning into `synthesis.md` and `matters/*.md`. **Only run this
   when the user asks.** Do not start it automatically after ingest.
5. **query** — retrieve from aggregates, then transcripts, then (if they exist) matter files.

**This skill is a pure agent skill.** It works as a planned prompt that the calling agent follows
and runs on demand. It is not a mechanical cronjob, and nothing in it schedules itself.

**Onboarding** is first-run only and writes the root config (hosts, flags, excludes) to
`<root>/.smart-okf/config.yaml`. That config must **not** prescribe or hardcode an LLM model.
Model selection belongs to the calling agent, which passes it per run with `--model` /
`--vision-model` or the `SMART_OKF_LLM_MODEL` / `SMART_OKF_VISION_MODEL` environment variables.
Personal naming rules, excludes and case notes belong in a
**private notepad** (a markdown sketchbook next to that config or in the operator's private
repo). Agents read the notepad before filing or proposing a case. Do not put personal paths,
identifiers or family data into this public skill.

### File step (generic conventions)

- Pattern: `YYYY-MM-DD--Short_Title_PROVENANCE.ext`. The date is the document's own date, not the
  import day. The provenance suffix is the issuing body in UPPERCASE and is part of the name.
  Do not repeat the issuer in the title. Unknown date: `UNDATED--…`.
- Prefer existing folders; do not create a subfolder for one or two files. Split a folder only
  when a group of documents will keep growing.
- After a rename or move, the next ingest must see the new path (`sources:` in the aggregate).
- Each transcribed document gets a raw transcript; all documents in a folder share one aggregate
  markdown file. A typical deployment keeps those generated files in a vault that mirrors the
  archive folders (transcripts in `transcripts/`, not as sidecars in the original archive).
- The folder aggregate holds a short summary, a brief orientation and links to any related
  matter files. Conclusions and the case narrative live in `matters/<slug>.md` (`type: Matter`).
- Case links are **automatic**: ingest links a changed aggregate to existing `matters/*.md` files
  (already listed there, or sharing a reference number) and prints one short line per link in the
  run report. No proposal, no waiting for approval.
- If OCR or ingest fails, mark the folder aggregate (`okf_status: failed` plus reason in
  frontmatter) and tell the user immediately. Do not hide the failure in a log.

`scripts/ingest_folder.py` and `scripts/synthesize.py` are the engines for steps 3 and 4.
There is no "skip the script and extract every PDF in the chat" mode.

## Spec decisions (2.2.0)

These are the owner's decisions for how every document is processed. They are also config defaults
in `<root>/.smart-okf/config.yaml` (see [smart-okf.example.yaml](smart-okf.example.yaml)).

0. **OCR always everything, without exception.** Every document always gets a complete raw-text
   transcription (the full Rohtext), including scanned PDFs and images. No document is skipped,
   left as a placeholder, or processed only in part. Only the depth of what follows varies:
   full fact extraction, a pointer only, or filing only. After each run, confirm that every
   supported document has a non-empty transcript in `.okf-transcripts/`, and re-transcribe any
   that is missing, empty, or failed.
1. **Fact check only for contracts, official notices (Bescheide) and invoices.** The second LLM pass
   runs only for those documents (whole words or German compounds in the path, or the extracted
   `type`; `fact_check_patterns` adds more). It only **marks** issues with a
   `_Verification: FLAGGED — <reason>_` line and **never blocks a write**. `on_flagged: skip` is
   accepted for old configs but behaves like `keep`.
2. **Boilerplate** (AGB/terms, insurance conditions, product information sheets): filed and
   transcribed. The folder aggregate gets only a one-line pointer to the transcript
   (`_Boilerplate: … read the transcript: …_`). No fact extraction, no fact check. Detected by
   folder names (e.g. `AGB`, `…bedingungen`) or boilerplate words in the file name;
   `boilerplate_patterns` adds more.
3. **Case links automatically**, with a short line in the run report (see File step).
4. **Health documents are a per-user choice:**
   ```yaml
   health:
     cloud: true        # default: treated like every other document
     folders: []        # e.g. ["Gesundheit"]
   ```
   With `cloud: false`, documents in the listed folders are only filed: no cloud OCR, no
   extraction. Their paths are appended to `<root>/.smart-okf/local-backlog.txt` for later
   processing with a local model.

## Onboarding (first run)

Config lives inside each document root (`<root>/.smart-okf/config.yaml`), one per root. **Before concluding "no config yet", walk up from the current directory** (CWD, then each parent, up to `/` or a filesystem boundary) looking for `.smart-okf/config.yaml`. If none exists, or the user asks to set up a new root, read `references/onboarding.md` and follow all steps, including the git-repo check (step 6) and the optional smoke-test ingest (see **Ingest cautions**).

## Query (default operation)

Answer from existing knowledge — no extractor LLM needed for Q&A. Retrieval is **not** a
vector DB: it is **whole-tree ripgrep + read + git**, with an explicit fallback ladder.
**You must follow this ladder**; do not only open the topically named folder.

### Retrieval ladder (do this every time)

| Step | Where | Use for |
|------|--------|---------|
| 0 | **Synthesis** (`<root>/synthesis.md`, `type: Synthesis`) | Cross-folder matters, conflicts, patterns, open actions — check first for any question that could span folders; it names the aggregates to read next |
| 0.5 | **Matter files** (`<root>/matters/*.md`, `type: Matter`) | A specific cross-folder case already resolved to a dedicated file — check here when the synthesis or a shared ID points at one before reading every cited aggregate |
| 0.8 | **Navigation / roll-up** (root `README.md`; parent `## Subfolders` sections; `type: FolderIndex` files) | Orient in an unfamiliar tree — the root README lists every folder with stats, and each folder with subfolders links down to its children. Use to find *which* aggregate to read, not as a fact source (it links, never duplicates) |
| 1 | **Aggregates** (`**/*.md` with `type: FolderSummary`) | Distilled facts, tags, orientation summary, provenance — **always start here** for folder-level facts. A `_Verification: FLAGGED — <reason>_` line anywhere in the file — under a section (a per-document fact-check failure) or as a banner at the top (a folder-level heuristic failure: fabricated placeholder, missing citations, thin body) — means untrusted; confirm against the transcript. **No such line anywhere = trust the file directly, no extra check needed** (see callout below) |
| 2 | **Transcripts (mandatory fallback)** (`.okf-transcripts/`) | When MD is thin, partial, or missing a full ID/amount/quote — search here **before** re-ingest or guessing. Hidden folder; greppable; lossless raw extract |
| 3 | **Git history** | “What’s new,” same-batch uploads, ID-tagged commits months later |
| 4 | **JSONL** (`.okf-llm-log.jsonl`) | Ingest debugging only — **not** knowledge retrieval |

Steps 0 and 0.5 exist only after a synthesis pass has run (see **Synthesizing** below); if
`synthesis.md` is missing or older than recent ingests, offer to run it.

**Transcripts are not optional polish.** Ingest always writes them so agents never need to re-OCR for exact strings. If step 1 does not fully answer the question, you **must** run step 2.

**The whole point of this skill is that you should not have to reopen the original for every
question** — including precision-critical ones (a government form, a legal deadline, exact
employment/education date ranges for a Bürgergeld application's tabular Lebenslauf). Ingest
enforces that automatically now: contracts, Bescheide and invoices run a per-document fact check (marks only, never blocks)
(`render_section`), and every aggregate/matter write additionally runs the same heuristic checks
`validate_okf.py` uses (`validate_aggregate`) *before* the file is written — a failure on either
gets baked into the file itself as an in-body `_Verification: FLAGGED — <reason>_` line, not left
as something you'd only see by separately running a script. So: **a file with no `_Verification:
FLAGGED` line anywhere is safe to cite directly, original unopened.** Only open the original
for a file that *is* flagged (or when step 2's transcript still can't answer the question) — that
minority, not everything, is where "the aggregate said so" isn't good enough yet.

Run `uv run python scripts/validate_okf.py <root>` after ingest or synthesis passes as a tree-wide health check and to sweep up aggregates written before this guarantee
existed (old-format files with no banner even though they'd fail validation today) — not as a
per-query step. A clean `validate_okf.py` run plus zero `_Verification: FLAGGED` hits from `rg`
is what "the KB can be trusted" concretely means; it should read as confirmation, not busywork.

**Always search the entire documents root**, never just the topically-named folder. Real
processes cut across the taxonomy (benefits ↔ finances ↔ insurance ↔ providers; utility
dispute ↔ bank ↔ lawyers). Missing cross-folder IDs is the main failure mode this KB exists
to prevent.

1. **Find candidates** with ripgrep from the root:

   ```bash
   rg -l --glob '*.md' 'type: FolderSummary' /path/to/documents
   rg -i -C3 'vodafone|kündigungsfrist|aktenzeichen|vertragsnummer' /path/to/documents --glob '*.md'
   ```

2. **Read matching aggregates.** Frontmatter has `sources:`; body has orientation summary
   (folders with 2+ docs), then `## <Title>` sections with `_Source: <filename>_`. A section
   may carry a `_Verification: FLAGGED — <reason>_` line right after its `_Source:` — every
   extraction is checked against its own source before ingest writes it, and a flagged one is
   kept (not silently dropped) but should not be treated as trustworthy without checking the
   transcript/original yourself first.

3. **Fallback to transcripts** if the aggregate is thin (partial ID, missing amount, exact
   quote, “not sure”): search `.okf-transcripts/`, not the binary original and not a re-ingest
   unless the transcript is also missing:

   ```bash
   rg -i 'aktenzeichen|kundennummer|vertragsnummer' /path/to/documents/.okf-transcripts/
   ```

   Skipping this step when the MD is incomplete is a retrieval failure.

4. **Link matters over time** with IDs + git (see Change tracking). Prefer stable identifiers
   from the docs (Aktenzeichen, contract/customer/account numbers, invoice numbers, IBAN last
   4, case refs) as the join key across folders and commits:

   ```bash
   git -C /path/to/documents log --all --grep='123456789' -i
   git -C /path/to/documents log -S '123456789' -- '*.md'
   ```

5. **Answer** citing source **filenames** (provenance lines), not only the aggregate path.
   If the folder has more source files than `sources:` lists, offer re-ingest.

6. **Do not** use `.okf-llm-log.jsonl` to answer user questions about their documents.

If no aggregate exists for a relevant folder yet, offer to ingest first.

## Change tracking

The documents root is a git repo. **After every pass that touches files (ingest and synthesize), commit before moving on.** Git is the ingest/version timeline; aggregates hold the current distilled truth. Read `references/change-tracking.md` for the structured commit message format derived from the OKF frontmatter.

## Ingest

Terms used below: **transcribe** = read the raw text out of a source file (pdfplumber, marker, OCR with
OCRmyPDF or tesseract); the result is the **transcript**. **Extract** = the model pulls the facts and
identifiers out of a transcript into OKF Markdown. **Ingest** = the whole run: transcribe, extract,
verify, write the aggregate. **Synthesize** = a separate pass over all aggregates that groups the same
matter across folders and writes `synthesis.md` and `matters/` (formerly called the dream pass; the config
keys `dream_model` and `dream_host` still work).

Requires an OpenAI-compatible LLM server (LM Studio, llama.cpp `llama-server`, Ollama, vLLM).
Check reachability before starting: `curl -s $SMART_OKF_LLM_HOST/v1/models`.

**Ingest verifies the configured model is actually loaded before doing any work** (`GET
/v1/models` against `--host`, compared to `--model`) and aborts with a clear error if not —
LM Studio/Ollama serve whatever happens to be loaded regardless of what's requested by name,
so a stale or manually-swapped model would otherwise degrade every extraction in the run
silently instead of erroring. Pass `--allow-model-mismatch` to proceed anyway (not
recommended outside a deliberate one-off); this exists as an escape hatch, not a default.

```bash
cd /path/to/smart-okf   # skill root — scripts import the app/ package
SMART_OKF_LLM_HOST=http://127.0.0.1:1234 \
SMART_OKF_LLM_MODEL=gemma-4-e4b-it-qat \
uv run python scripts/ingest_folder.py /path/to/documents
```

- Supported: `.pdf`, `.txt`, `.docx`, `.eml`, `.csv`, `.xlsx`, and images (`.png`/`.jpg`/`.jpeg`,
  read-only). Images use tesseract OCR by default (text only); pass `--vision-model <name>`
  (a vision-capable model served by the same host) for handwriting transcription plus a brief
  scene description instead — useful for things like a photographed utility meter reading where
  plain OCR misses handwritten digits. No extra dependency either way (two LLM calls per image
  when vision is on: describe, then structure).
- **PDF path (default = external marker):** layout-aware markdown via `marker_single` (not a
  pip dep of this skill — install with `pipx install marker-pdf`). Marker does its own layout
  OCR; it does **not** rewrite the PDF in place. **`--no-marker`:** pdfplumber + OCRmyPDF
  (deu+eng) embeds a searchable text layer into scanned PDFs once — later ingests and PDF
  editors reuse it. Standalone images are never modified — text lives in the transcript store
  and aggregate only.
- **Every extraction writes a raw transcript** to `<root>/.okf-transcripts/<relpath>.txt` —
  the lossless full text, so OCR/extraction never needs to repeat and agents can read exact
  wording without touching originals.
- **Ingest is incremental**: each aggregate stores SHA-256 hashes of its sources in
  frontmatter (`source_hashes`). Re-runs skip unchanged files entirely — no LLM calls, no
  rewrites — so scheduled re-ingests of a mostly-static tree are cheap. Only changed, new, or
  removed files trigger work in their folder.
- **`--only <relpath>`** limits a run to one folder and its subfolders. Nothing outside it is read, rewritten or
  removed, which also keeps aggregates of other folders when only some sources are present on disk.
- **`--jobs N`** (default `SMART_OKF_JOBS` or 4; `1` = fully sequential) ingests N folders at once and extracts
  N changed documents of one folder at once; PDF pages are transcribed concurrently too
  (`SMART_OKF_PDF_VISION_PAGE_WORKERS`, default 3). Every folder aggregate is still written by one thread after
  all its documents are extracted, in file order, so the output matches a sequential run. Simultaneous LLM
  requests are capped per host (`--max-concurrent-calls`, `SMART_OKF_MAX_CONCURRENT_CALLS`, default 6): lower it
  if the API rate-limits you. `--timing` prints wall time and the summed request time per stage at the end.
  Writing the result into a shared store (a git-backed vault, a mounted share) stays with the caller: one writer
  at a time.
- Roughly one LLM call per changed source file, so a large first run takes time. Ingest one
  subfolder at a time on first runs and check output quality before continuing. Documents too
  large for a single call (over ~8000 characters of extracted text) are chunked automatically
  and merged back into one aggregate section — this is transparent, no flag needed.
- Every LLM call (chunked or not) is logged to `<root>/.okf-llm-log.jsonl`, where `<root>` is
  resolved to the true document root (the ancestor holding `.smart-okf/config.yaml`) even if
  ingest was pointed at a subfolder — one log per document root, not one per invocation, so a
  subfolder smoke test and a full-tree run share the same file instead of fragmenting it.
  Logs model, duration, retry count, success/failure. Useful for spotting a flaky backend or
  unusually slow document: `rg '"success": false' /path/to/documents/.okf-llm-log.jsonl`.
- [marker](https://github.com/datalab-to/marker)'s `marker_single` is used by default for
  layout-aware PDF extraction (tables, forms) — see Prerequisites in [README.md](README.md).
  Pass `--no-marker` to skip it and use plain pdfplumber/OCRmyPDF instead. If marker was never
  installed and `--no-marker` isn't passed, ingest explicit-fails (not a silent quality
  downgrade) — install it or add the flag.
- The run reports written aggregates, unchanged folders, skipped files, and flagged
  files/folders at the end; relay all of it to the user, not just written + skipped —
  a flagged file is exactly the "don't trust this one without checking" signal this
  KB relies on to make every unflagged file safe to cite directly.
- The calling agent runs this command on demand, for the documents or folders the task covers.
  Do not install it as a cronjob or systemd timer. The agent chooses the model for each run and
  passes it explicitly; the config file does not prescribe one.

### Ingest cautions

- Never ingest folders containing unrelated project files (web assets, git repos, media). Check
  what's in a folder before pointing ingest at a whole tree; suggest excluding junk folders.
- Aggregates are overwritten when their folder's files change — by design (rebuild from
  filesystem truth), but warn the user if they hand-edited an aggregate: manual edits survive
  only as long as no source file in that folder changes.
- In-place PDF OCR rewrites original documents. Content is preserved (OCRmyPDF only adds the
  text layer), but if the user is cautious about file mutation, mention it before the first
  ingest of a folder with scanned PDFs.
- `index.md` and `log.md` are reserved OKF filenames; a folder literally named `index` or `log`
  is skipped rather than overwriting them.

## Synthesizing (cross-folder synthesis)

The librarian pass. After ingest has built/refreshed aggregates, run:

```bash
cd /path/to/smart-okf
uv run python scripts/synthesize.py /path/to/documents
```

- Writes one `<root>/synthesis.md` (`type: Synthesis`) with exactly four sections:
  **Matters** (same real-world affair across folders, joined by IDs), **Conflicts**
  (contradicting dates/amounts/statuses between aggregates), **Patterns**, **Open actions**.
- **Two passes.** A cheap scan reads a compact digest of **every** aggregate (identity,
  tags, orientation summary, section headings — not full bodies) and produces a baseline
  report. A free, non-LLM pre-filter then groups aggregates that share a reference number
  (contract/customer/meter/case ID — 5+ digit runs, matched in filenames/tags/summaries) into
  candidate matters; only those candidate groups get a follow-up call that reads their
  **full** aggregate text and replaces the baseline's Matters/Conflicts for that part of the
  report with fact-dense, ID-exact write-ups (Patterns always stays cheap-scan). Cost scales
  with the number of candidate groups, not tree size. No shared reference numbers anywhere →
  identical to the cheap-scan-only baseline, zero extra cost.
- **Each candidate group also gets its own file** — `<root>/matters/<slug>.md`
  (`type: Matter`), linking the involved aggregates plus the same deep-dive write-up. A
  stable, linkable concept per matter instead of only a paragraph in whichever `synthesis.md`
  happens to be current (this is **R2**; see step 0.5 below).
- **Incremental like ingest, per matter too**: aggregate hashes live in the synthesis
  frontmatter (whole-tree gate) *and* in each matter file's own frontmatter (per-matter gate)
  — a matter whose own aggregates are unchanged reuses its existing file and skips the
  deep-dive call even when an unrelated aggregate elsewhere triggered the run. `--force`
  re-synthesizes the whole tree anyway.
- **Synthesizer model is its own choice** (`synthesize_model`/`synthesize_host` in config,
  `SMART_OKF_SYNTHESIZE_MODEL`/`SMART_OKF_SYNTHESIZE_HOST`, or `--model`/`--host`): falls back to the
  extractor model when unset, but reasoning quality scales with model size here more than
  anywhere else — see Onboarding step 4. Remote `synthesize_host` needs `allow_remote_llm`.
  Large KBs are synthesized in batches, then consolidated — transparent, no flag.
- Run it only on demand when the user asks a
  cross-folder question and `synthesis.md` is stale/missing. Commit it with the ingest commit.
- The synthesis cites aggregate paths — treat it as a **map**, not a source of truth: verify
  facts in the cited aggregate (and its transcripts) before answering from it.

After a synthesis pass, run `uv run python scripts/validate_okf.py /path/to/documents`.
`validate_okf.py` exits nonzero when anything is flagged, so a bad run surfaces instead
of quietly leaving a fabricated-looking aggregate in place until someone happens to read it.

## OpenWebUI integration

If pointing an OpenWebUI Knowledge collection at this folder tree: **sync only the `.md`
aggregates, never the raw document folder.** OpenWebUI's folder sync has no filter — it will
also pick up PDFs, images, and stray temp files it can't parse and may hang on (observed:
hung on a `.jpg` in a `temp/`-style folder). Point the sync at a filtered view instead:

```bash
find /path/to/documents -name '*.md' -not -path '*/.okf-transcripts/*'
```

or symlink/copy just the `.md` files into a separate folder OpenWebUI syncs from, keeping the
real tree (originals + aggregates) untouched.

## Conventions (short form)

- Frontmatter: `type` required (`FolderSummary` for aggregates); `sources:` lists original file
  paths relative to the ingest root — this is the provenance chain, preserve it in any edit.
- Cross-links between concepts are plain markdown links; broken links are tolerated, not errors.
- Full format rules, type vocabulary, and spec references: read [docs/OKF_SPEC.md](docs/OKF_SPEC.md)
  when authoring or editing OKF files by hand.

## Configuration

The model and host for a run come from the calling agent: CLI flags (`--model`, `--host`,
`--vision-model`) or the environment variables below. `<document_root>/.smart-okf/config.yaml`
(see [smart-okf.example.yaml](smart-okf.example.yaml)) holds hosts, flags and excludes, but must
not prescribe or hardcode `llm_model`, `vision_model`, `verify_model` or `synthesize_model`.
If no model is given anywhere, the script falls back to its built-in default, so always pass the
model explicitly.

| Variable                   | Default                  | Purpose |
| -------------------------- | ------------------------ | ------- |
| `SMART_OKF_LLM_HOST`     | `http://localhost:11434` | Extractor: OpenAI-compatible `/v1/chat/completions` server |
| `SMART_OKF_LLM_MODEL`    | `qwen2.5:3b`             | Extractor model name as the server reports it |
| `SMART_OKF_LLM_API_KEY`  | `not-needed`             | Only for servers that require auth |
| `SMART_OKF_VISION_MODEL` | unset                    | Optional vision model on the same host for images |
| `SMART_OKF_CONFIG`       | `<root>/.smart-okf/config.yaml` | Override: read config from this exact path instead |

YAML-only settings (no env var): `ordering_principle` (provenance/pertinence, see
[docs/ARCHIVAL_PRINCIPLES.md](docs/ARCHIVAL_PRINCIPLES.md)); `exclude_patterns` /
`low_priority_patterns` / `priority_patterns` (gating globs); `derive_per_file` (opt-in
`.okf-facts/` sidecars); `generate_readme` (root navigation README, default on);
`verify_model` / `verify_host` (fact-check model for contracts, Bescheide and invoices, defaults to the extractor); `health`, `boilerplate_patterns`, `fact_check_patterns` (see Spec decisions 2.2.0).

Remote (non-localhost/RFC1918) LLM hosts are refused unless `allow_remote_llm` is set — keeps
raw document text off the cloud by default. The orchestrating agent can still be a cloud model;
it only sees aggregates/transcripts you choose to open, not the ingest subprocess payload.
