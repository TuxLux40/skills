# Change tracking

Moved out of `SKILL.md` to keep it short. Read this file before every commit after an ingest or synthesize pass.

Documents root is a git repo (set up in Onboarding step 6 if it wasn't already one). **After
every pass that touches files — ingest (extract+derive+aggregate) and synthesize — commit before
moving on.** This is not a suggestion: git is the only place "what's new since the last run"
and "find this ID months later" (retrieval ladder step 3) actually live. A pass that ran but
was never committed is invisible to both.

**git = ingest/version timeline; aggregates = current distilled truth.** No changelogs inside
every `.md`. Case-event dates from the documents still live in the body as facts.

### Commit message format — derived from the OKF frontmatter shape

A commit message follows the same shape as an OKF document, so the same reflex ("where are
the identifiers, where are the sources") applies whether you're reading a `.md` or a
`git log` entry:

```
<type>: <title>

<description — one or two sentences, the why>

Folders: <relative-path-1>, <relative-path-2>, ...
IDs: <label>=<value>, <label>=<value>, ...
```

| Commit field | OKF frontmatter analog | Content |
|---|---|---|
| `<type>:` prefix | `type:` | `ingest`, `synthesize`, `fix`, `cleanup`, `feat`, `chore` |
| `<title>` | `title:` | one line, imperative, what changed |
| description paragraph | `description:` | why — what triggered this pass/fix, not a restatement of the diff |
| `Folders:` trailer | `sources:` | every top-level folder touched, relative to the document root |
| `IDs:` trailer | (new) `identifiers:` frontmatter field | every stable identifier involved, as `label=value` — same labels the extraction prompt and the identifier-loss validation check use (Kundennummer, Vertragsnummer, Aktenzeichen, Personalnummer, IBAN, …), not free-form prose |

```bash
# Good — structured, greppable, matches the aggregate's own vocabulary
git commit -m "$(cat <<'EOF'
ingest: capture missing identifiers in social_insurance and pension_insurance

Re-ingest after the extraction prompt was fixed to stop dropping footer-block
identifiers; both folders previously collapsed a second employer into the first.

Folders: insurances/social_insurance, insurances/pension_insurance
IDs: rentenversicherungsnummer=12345678X901, personalnummer=87654321, betriebsnummer=11122233, betriebsnummer=44455566
EOF
)"

# Weak — no structure, nothing greppable, indistinguishable from any other commit
git commit -m "Ingest: 2026-07-18"
```

Harvest IDs from the **new/changed aggregate sections'** `identifiers:` frontmatter (and
transcripts if that frontmatter is missing/pre-migration): contract numbers, customer
numbers, Aktenzeichen, invoice/case refs, meter IDs, etc. Same IDs should already appear
in the Markdown bodies (extraction) so `rg`, `git log --grep`, and `git log -S` all work.

Batch uploads → one commit still correlates co-arrival; **IDs in the trailer** correlate the
same matter across batches months apart (the other half of "two birds"). A commit touching
many unrelated matters (a bulk cleanup pass, say) is better split into one commit per matter
than crammed into a single `IDs:` trailer with dozens of unrelated values — the trailer stops
being a useful join key once it's everything.

```bash
git -C /path/to/documents log --stat
git -C /path/to/documents diff HEAD~1 -- '*.md'
git -C /path/to/documents log --grep='123456789' -i
```

Root-level per-matter files (**R2**, `<root>/matters/<slug>.md`) are written automatically by
the synthesis pass for any candidate group sharing a reference number — see **Synthesizing** below.
Batch commits + shared IDs still matter for cases the free grouping pre-filter misses.

**Remote / web agents:** push to a **private** remote (Gitea, GitLab, …); they read `.md` +
git history, not raw PDFs. MCP is optional glue on a clone. See
[README — Remote access via git](README.md#remote-access-via-git).
Do not put personal case details in this skill file when documenting examples.

**Consumer-only agents:** point them at the generated `scripts/dashboard.py` HTML file
instead of a raw filesystem path when an agent should only ever *read* the KB. A static
rendered page structurally can't be written back to through a "read this URL" tool the
way a mounted folder can — read-only is enforced by what the interface *is*, not by a
permission the agent has to respect. Also easier to hand an agent one link than a path
plus "and browse it non-recursively" instructions.
