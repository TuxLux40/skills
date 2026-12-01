# Onboarding (first run)

Moved out of `SKILL.md` to keep it short. Read this file completely on the first run in a new document root, then follow the steps in order.

Config lives *inside* each document root (`<root>/.smart-okf/config.yaml`), not in the skill
repo — one config per root, so it travels with that tree (e.g. over a private git remote)
instead of staying behind on this machine. **Before concluding "no config yet," walk up from
the current directory** (`find . -maxdepth 0 ...` won't do it — check CWD, then each parent, up
to `/` or a filesystem boundary) looking for `.smart-okf/config.yaml`. Invoked from inside a
subfolder of an already-onboarded root (e.g. Claude started directly in
`documents/apartments/`), the config lives higher up, not in CWD — treat that ancestor as the
root and skip onboarding entirely, including the git check in step 6 (a `git init` there would
nest a repo inside the real root's repo). Only if no ancestor has `.smart-okf/config.yaml`
(and no `.git` either, as a second signal) is this actually an unconfigured root. If the user's
document root has no `.smart-okf/config.yaml` yet, run this interview before doing anything
else. Each root is onboarded independently — running this again for a second, unrelated
document root (a different share, a different archive) is expected and does not touch the
first root's config. This is a conversation you conduct, not a script to invoke — walk the
user through it, don't dump all the questions at once.

**State the walk-up result out loud before asking anything** — one line: which directory you
resolved as the root, and whether a `.git` repo was found there (existing repo → will be
reused as-is, nothing gets initialized or overwritten; no repo → will offer `git init` in step
6). This is the single most common source of user anxiety here — "will my existing repo get
clobbered?" — so say it up front instead of leaving them to infer it from which bash commands
run.

**Two roles (say this once early — it answers "why a local model if Claude is driving?"):**

- **Orchestrator** = you (Claude Code / OpenWebUI / Hermes / cron): decide when to ingest and
  answer from finished `.md` files. You never send raw PDF/image bytes to a cloud model for
  extraction.
- **Extractor** = the local OpenAI-compatible model the *script* always calls
  (`llm_host` / `llm_model`). Cron and interactive agent runs behave the same because
  extraction is always that second call inside `scripts/ingest_folder.py`.

There is no "skip the script; orchestrator extracts every PDF by hand every time" mode — the
script has no callback into the live agent, and cron needs the same engine. Orchestrator and
extractor can be different models. **Privacy is a degree:** default is local/LAN extractor so
raw OCR need not enter a cloud chat; with `allow_remote_llm` you may use a hosted extractor.
At **query** time, prefer aggregates + transcripts + git even if the orchestrator is hosted —
do not re-read every original PDF for facts that were already distilled.

1. **Where tools install** — system CLIs (`rg`, `tesseract`, `gs`, `marker_single`) and the
   Python skill venv (`uv sync`) live on the **machine that runs ingest and hosts the
   extractor model**, not necessarily on a NAS that only holds the document tree. Documents
   may be remote-mounted (SSHFS/NFS); deps and GPU/CPU inference stay on the workstation.

2. **Check system prerequisites** — run each and note what's missing, don't just assume:

   ```bash
   command -v rg && command -v tesseract && command -v gs && command -v marker_single
   ```

   `rg` (ripgrep) is needed for querying; `tesseract` for image OCR; `gs` (Ghostscript) is an
   OCRmyPDF dependency for scanned-PDF OCR when `--no-marker` is used; `marker_single` is the
   default layout-aware PDF backend (tables, forms). **marker is not bundled in this repo** —
   install it *externally* the same way as tesseract: `pipx install marker-pdf` (own venv, own
   PyTorch). Its code is GPL-3.0 and model weights use a modified OpenRAIL-M license (free for
   personal/research use; commercial redistribution needs a license from datalab.to).
   `--no-marker` / `use_marker: false` skips it and uses pdfplumber+OCRmyPDF only. For
   `rg`/`tesseract`/`gs`, detect the package manager (`command -v pacman`/`apt`/`dnf`/`brew`)
   and give the exact install command. **Ask before running any install yourself.**

3. **Detect a local LLM backend** (the extractor) — probe common defaults before asking:

   ```bash
   for url in http://localhost:11434 http://127.0.0.1:1234 http://localhost:8080; do
     curl -s -m 2 "$url/v1/models" && echo " <- $url"
   done
   ```

   Ollama defaults to `:11434`, LM Studio to `:1234`, llama.cpp's `llama-server` commonly to
   `:8080`. If one responds, list its models and ask which to use for **extraction** —
   prefer a 7B+ instruction-tuned model over a 2–3B one if hardware fits; extraction quality
   (OKF structure, not missing fields) scales with model size. If none respond, ask what they
   use and where it runs. Remind them this model is the *extractor*, not the chat agent
   driving the skill.

   If the user has standalone images (photos, meter readings, scans without a PDF wrapper),
   also ask whether a listed model is vision-capable (`vl`/`vision` in the name) for
   handwriting + brief scene description (never identifies people). Optional. Written to
   `vision_model` in `.smart-okf/config.yaml` if yes. Vision + structured extraction = two LLM calls
   per image.

4. **Ask which model should synthesize** (`synthesize_model` / `synthesize_host`). The
   synthesis pass (see **Synthesizing** below) is cross-folder *reasoning* — conflicts, patterns, matter
   linking — and benefits from the smartest model available more than any other stage;
   the extractor's small fast model is often not the right choice here. Offer three
   options and explain the tradeoff:

   - **Same as extractor** (default — leave `synthesize_model` unset): fine to start, weakest
     reasoning.
   - **Bigger local model**: same or another local host (a second machine's llama.cpp,
     a GPU box on the LAN). Best quality without data leaving the network. If their
     backend lists larger models (30B+, `thinking`/`reasoner` variants), suggest one.
   - **Hosted model** (`synthesize_host` pointing at a cloud API + `allow_remote_llm: true`):
     strongest reasoning. Be explicit about what leaves the machine: not the raw
     documents, but the aggregate *digests* — distilled personal facts, names, reference
     numbers. Only with informed consent, never as a silent default.

   Synthesizing runs rarely (after ingest batches), so a slow-but-smart model costs little.

5. **Ask where this document root lives** and confirm the folder exists and looks like
   personal documents, not a code repo or media library. One config = one root = one
   independent knowledge base. A second, unrelated tree (a different share, a different
   archive) is a separate onboarding run with its own `.smart-okf/config.yaml` — there is
   no cross-root linking in smart-okf itself; that happens at query time if the orchestrator
   references multiple KBs (e.g. several OpenWebUI knowledge collections in one chat).

6. **Set up git version tracking** — check the document root:

   ```bash
   git -C /path/to/documents rev-parse --is-inside-work-tree
   ```

   If that **succeeds**, say so explicitly ("found existing git repo at `<root>` — reusing it,
   nothing will be re-initialized or overwritten") and move on to step 7; never run `git init`
   in this branch. If it **fails**, say that too ("no git repo found at `<root>`") before
   offering to `git init` it (and a first commit of whatever's already there) — this is not
   optional polish: git is the version timeline the retrieval ladder (step 3) and Change
   tracking rely on — without a repo here, "what changed since the last ingest" and "find this
   ID months later" have no history to search. Skip only if the user explicitly already tracks
   the tree elsewhere and tells you so.

7. **Ask which archival ordering principle governs** (`ordering_principle`, see
   [docs/ARCHIVAL_PRINCIPLES.md](docs/ARCHIVAL_PRINCIPLES.md)). Both the per-folder aggregate
   layer (provenance) and the cross-folder matter layer (pertinence) always run; this only
   tunes how eagerly matters form across folders:

   - **`provenance`** (default): respect the folder structure; only strong, longer shared
     IDs link documents into a cross-folder matter. Best when their folders already map to
     how they think.
   - **`pertinence`**: lean into subject-based synthesis; shorter shared IDs also form
     matters. Best when the same affair is scattered across many folders.

8. **Ask what to keep out** (gating, deterministic — no LLM). Two independent lists:
   `exclude_patterns` (glob) for documents never worth ingesting (manuals, terms of
   service, marketing — e.g. `["*handbuch*", "*/AGB/*"]`), and `low_priority_patterns` for
   things worth storing but not deep-analyzing. Built-in trivial keywords (AGB,
   Bedienungsanleitung, …) are already deprioritized eagerly, so most users need only add
   their own exceptions; `priority_patterns` forces something back into deep analysis.
   Password-protected files are always skipped and logged automatically.

   Documents over `chunk_chars` characters (default 8000, sized for small local models) are split into chunks and
   merged. With a large-context model raise it: chunking can make one part claim that something is missing
   which another part has, and fact verification then rightly flags the merged result.

   Fact verification checks every extraction against its source text. By default a flagged extraction is
   still written, with a visible `_Verification: FLAGGED` line. Set `on_flagged: skip` to hold it back
   instead: the file is reported as skipped, retried on the next run, and an earlier section of the same
   file is kept. Use it when a fabricated fact in the knowledge base is worse than a missing one. The
   extraction prompt does not receive the file name at all (a date in it is not a fact of the document),
   nor a part label for chunked documents.

   For folders that are too sensitive for a hosted model, add `local_only_patterns`: those files are
   skipped (and logged) while the extractor is remote and ingested normally once it is local, and
   an aggregate made earlier with a local model is left alone. A local proxy that forwards to a cloud
   API has a loopback hostname, so declare it with `llm_hosts_are_remote: true`; otherwise the
   hostname check cannot see it.

9. **Write `<document_root>/.smart-okf/config.yaml`** from what you learned (see
   [smart-okf.example.yaml](smart-okf.example.yaml): `llm_host`, `llm_model`, optional
   `vision_model` / `synthesize_model` / `synthesize_host` / `verify_model` / `verify_host` /
   `use_marker` / `ordering_principle` / `exclude_patterns` / `low_priority_patterns` /
   `priority_patterns` / `derive_per_file` / `generate_readme`). Plain YAML — create the
   `.smart-okf/` folder and write the file directly — there is no separate onboarding
   script for this step. The config lives in the document root itself, not the skill repo —
   it's part of that KB, not part of this install.

10. Offer a first ingest on one subfolder as a smoke test before the whole tree — see
   **Ingest cautions** below.
