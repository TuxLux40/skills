# ci-disabled

These GitHub Actions workflows were moved out of `.github/workflows/`. GitHub only runs workflows from the repository root, so in this monorepo they never ran. To re-enable one, copy it to the root `.github/workflows/` and adjust paths (`working-directory`, `paths:` filters, branch `master`).
