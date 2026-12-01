# Contributing

This is a public repository of agent skills. Every change must keep it safe to publish.

## Safety checklist

Before you commit, confirm each point:

- [ ] **No secrets.** No tokens, passwords, API keys, private keys, `.env` files or session data.
- [ ] **No real names or personal data.** No real person names, private domains, addresses, document numbers or account IDs. Examples use fictional data (`example.com`, `contoso.com`, `MUSTER`).
- [ ] **No host-specific values.** Use placeholders such as `$FLIPPER_STUFF_DIR` and document them in the skill.
- [ ] **License.** The repository is MIT (`LICENSE`). Third-party material keeps its own license, noted inside the skill folder (for example CC-BY-SA).
- [ ] **Version.** Bump `version` in the skill frontmatter or its changelog when behavior changes. The root plugin version lives in the manifests under `.claude-plugin/`, `.codex-plugin/`, `.cursor-plugin/`, `.grok-plugin/`.
- [ ] **No hidden install scripts.** No postinstall hooks, no automatic credential collection, no network calls the skill does not explain, no destructive commands without explicit user confirmation.
- [ ] **Commit identity.** Commit as `TuxLux40 <122551310+TuxLux40@users.noreply.github.com>`. Do not commit with a private or work email.

## Skill rules

- One folder per skill under `skills/<name>/`. The folder name, the frontmatter `name` and any nested plugin manifest `name` are identical (lowercase letters, digits, hyphens).
- `SKILL.md` starts with YAML frontmatter containing `name` and `description`. The description says when to use the skill and is at most 1024 characters. Use a folded scalar (`description: >-`) if it contains `: `.
- Keep `SKILL.md` under 500 lines. Move long details to `references/`.
- Each skill has a short `README.md` with a one-line install command.
- A new skill is added to the table in `README.md`, to `skills.sh.json` and, if relevant, to the keywords in the plugin manifests.
- GitHub Actions workflows live only in the root `.github/workflows/`. Workflows nested in a skill folder never run.

## Validate locally

```bash
pip install pyyaml
python scripts/validate_skills.py
```

The same check runs in CI (`.github/workflows/validate.yml`) on every push and pull request to `master`.
