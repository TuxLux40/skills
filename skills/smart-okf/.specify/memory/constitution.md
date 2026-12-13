# smart-okf Constitution

## Purpose

This constitution records the vision behind `smart-okf` as Oliver stated it on 2026-12-13. It governs how agents use and develop `smart-okf`. Where older documentation, configuration or code describes a different behaviour, this constitution takes precedence and the older material is brought in line with it.

## Core Principles

### I. Agent Guideline, Not Autonomous Synthesis
`smart-okf` is no longer designed for unattended or autonomous synthesis. It is an agent guideline. Agents apply it whenever they handle and document a specific matter or case, and whenever new documents are archived. Synthesis is a deliberate step taken by an agent in context, not a background process that runs on its own.

### II. New Documents Follow a Fixed Order
When new documents are archived, agents work in exactly this order:

1. **OCR.** Run OCR and store the raw transcript directly next to the source document as a hidden file. The transcript is not placed in a subfolder.
2. **Extraction.** Extract the key details and update the folder's summary `.md`. There is one `.md` per folder, and it summarizes all documents in that folder.
3. **Synthesis (optional).** Only if needed, or if Oliver explicitly asks for it, synthesize the matter into `matters/`, the top-level folder for cases and Sachverhalte.

No step is skipped, and no later step is started before the earlier ones are done.

### III. Mirror the Document Archive
The knowledge base mirrors the folder structure of the document archive. Every archive folder has its corresponding folder summary, and every document has its raw transcript. `matters/` sits at the top level and holds the cases and Sachverhalte, which are kept separate from the folder summaries.

### IV. Linked Markdown for a Second Brain
Markdown files are cleanly interlinked with wiki links (`[[...]]`) and Markdown links. Folder summaries, transcripts and matter files point to each other where they are related, so that Obsidian builds a useful graph that works as a second brain.

### V. Configuration as Agent Instructions, with Hooks
The `smart-okf` configuration file serves as instructions for agents. Hooks ensure that the skill reliably fires in every agent harness, including Claude Code, Hermes and Grok Bot.

### VI. Health Documents Stay Local (NON-NEGOTIABLE)
Health and medical documents (`Gesundheit`) stay `cloud: false`. They are never sent to cloud models.

### VII. Manual Entries Are Preserved (NON-NEGOTIABLE)
Existing manual entries are never blindly overwritten. When an automated step touches a file that contains manual entries, those entries are kept and merged carefully.

## Governance

This constitution supersedes ad-hoc practice and older design notes for `smart-okf`. Amendments require Oliver's explicit approval and a git commit that explains the change. Changes to `smart-okf` documentation, configuration, hooks and code are checked against these principles.

**Version**: 1.0.0 | **Ratified**: 2026-12-13 | **Last Amended**: 2026-12-13
