# Tag-Based Release Management with Feature Rollback – Demo

Demo implementation of the process in *AGCO EDH – Tag-Based Release Management with
Feature-Level Rollback*: GitHub Actions + Databricks Asset Bundles.

> **Status: DEMO.** The release logic is unit-tested and runs end to end locally
> (`scripts/local_demo.sh`). The workflows have not run against a real repository or
> workspace yet. Work through the [checklist before production use](#before-production-use) first.

## What it does

```
feature/* ──PR──► test ───────────────────────────────► edh-test   (push, unchanged)
feature/* ──squash PR──► release/2026.12.1 (cut from last Prod tag)
                           │ tag v2026.12.1-rc.1 ──────► edh-stage  (UAT)
                           │ UAT rejects EDH-140 → revert 1 commit
                           │ tag v2026.12.1-rc.2 ──────► edh-stage  (UAT approves)
                           └ tag v2026.12.1 (same SHA) ► edh-prod   (gates + approval)

Release rollback : run cd-deployment on an older tag  → redeploys v2026.11.3
Feature rollback : rollback-feature.yml (v2026.12.1, EDH-131) → release/2026.12.2 → rc → v2026.12.2
```

Pushes to `stage` and `main` no longer deploy. They are kept as release history.

## Repository layout

| Path | Purpose |
|---|---|
| `.github/workflows/ci-checks.yml` | Reusable checks: lint, unit tests, data contracts, bundle validate |
| `.github/workflows/ci-release-branch.yml` | CI + guards on `release/**` PRs and pushes |
| `.github/workflows/release-management.yml` | `cut-release`, `tag-rc`, `promote` (UAT sign-off → release tag) |
| `.github/workflows/cd-deployment.yml` | Routes test / rc / release / redeploy; gates; manifest |
| `.github/workflows/reusable-databricks-deploy.yml` | One deploy for all environments; wraps your 3 scripts |
| `.github/workflows/rollback-feature.yml` | Reverts one feature into a reviewed PR |
| `.github/scripts/release_tool.py` | Tag rules, feature inventory, manifest, revert lookup |
| `.github/scripts/verify_release_gates.sh` | CI / Stage deployment / UAT checks via GitHub API |
| `.github/scripts/prepare_feature_revert.sh` | Creates the patch release branch and revert commits |
| `.github/workflows/scripts/*.sh` | **Stubs** – keep your existing scripts, do not overwrite them |
| `databricks.yml`, `resources/` | Bundle skeleton: one resource file per feature |
| `src/features/edh_123_customer_contract/` | Example feature with a runtime flag (rollback level 4) |
| `scripts/local_demo.sh` | Full release + rollback walkthrough using git only |
| `tests/` | Unit tests (stdlib `unittest`) |

## Try it locally (2 minutes)

```bash
./scripts/local_demo.sh                  # git, bash and python3 only
KEEP=1 ./scripts/local_demo.sh           # keep the demo repo to inspect tags and history
python3 -m unittest discover -s tests -t . -v
```

The demo creates three features and squash-merges them. It then:
1. Reverts one feature in UAT (rc.2).
2. Promotes the release on the same commit.
3. Rolls back a second feature as a patch release (v2026.12.2).
4. Shows the release-rollback route.
5. Re-adds the feature with a revert-of-revert.

It finishes by checking that the guards reject bad input.

## One-time setup

**1. GitHub App** (pushes tags and branches so they trigger workflows)
- Permissions: Contents read/write, Pull requests read/write.
- Install it on the repository.
- Store the app ID in the variable `RELEASE_APP_ID` and the private key in the secret `RELEASE_APP_PRIVATE_KEY`.

**2. Environments**

| Environment | Protection | Secrets |
|---|---|---|
| `edh-test` | none | `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`, `DATABRICKS_ACCOUNT_ID` |
| `edh-stage` | deployment refs: `v*.*.*` tags | same, Stage workspace |
| `edh-prod` | required reviewers, prevent self-review, deployment refs: `v*.*.*` tags | same, Prod workspace |
| `uat-signoff` | required reviewers = UAT owners (decision D1) | none |
| `ci-validate-edh-stage`, `ci-validate-edh-prod` | none | read-only service principal for `bundle validate` |

The `edh-stage` and `edh-prod` tag rules match rc tags too, but the workflow routes rc tags to `edh-stage` only.

**3. Rulesets**
- **`release/**`:**
  - require a PR and the status checks `guards`, `ci / lint`, `ci / unit-tests`, `ci / data-contracts`, `ci / bundle-validate (edh-stage)` and `ci / bundle-validate (edh-prod)`;
  - allow **squash merge only**;
  - block force-push and deletion;
  - bypass only for the release app, which creates branches.
- **Tags `v*`:** restrict creation to the release app, and block update and deletion.
- **`stage`, `main`:** require a PR and block direct pushes.

**4. Repository settings and variables**
- Squash merge commit message: **"Pull request title and description"**. This lets the manifest read the `This reverts commit …` lines from the PR body.
- `REQUIRED_CHECKS`: the check names above, comma-separated. Defaults are built into the gate script.
- `UAT_STATUS_CREATOR` (optional): the login that creates the `uat/approved` status, e.g. `github-actions[bot]`.
- `GOOGLE_SERVICE_ACCOUNT`: as in your current workflow.

**5. Retire the old workflow:** remove the push triggers for `stage` and `main` from "Deploy to Databricks" at cut-over.

## Runbook: normal release

```bash
gh workflow run release-management.yml -f action=cut-release -f version=2026.12.1
# Squash-merge each selected feature PR (title "EDH-123: ...") into release/2026.12.1
gh workflow run release-management.yml -f action=tag-rc -f version=2026.12.1
# → v2026.12.1-rc.1 deploys to edh-stage. UAT tests.
# Feature rejected? Revert its squash commit via PR into the release branch, then tag-rc again.
gh workflow run release-management.yml -f action=promote -f version=2026.12.1 -f rc=v2026.12.1-rc.2
# → uat-signoff approval → uat/approved status → tag v2026.12.1 → gates → edh-prod approval → deploy
```

After the Prod release, merge `release/2026.12.1` into `main` and `stage` for history.

## Runbook: rollback

| Need | Do this |
|---|---|
| Whole release is bad | `gh workflow run cd-deployment.yml --ref v2026.11.3` (the previous tag). Needs edh-prod approval. The tag must have been deployed to edh-prod before. |
| One feature is bad in Prod | `gh workflow run rollback-feature.yml -f release_tag=v2026.12.1 -f ticket=EDH-131 -f next_version=2026.12.2`, then squash-merge the PR, `tag-rc` and `promote` for 2026.12.2 |
| Stop a feature now | Set its flag to `false` in `src/config/<env>.json`, or pause its job (see the example feature) |
| Re-add a reverted feature | Revert the revert commit (git names it `Reapply "…"`) in the next release |

**After any feature rollback:** merge the revert into `test` and the next open release branch. Otherwise the feature returns in the next release.

## What a revert does in Databricks

- **Removed resources are deleted.** A feature's `resources/*.yml` file disappears with the revert, and `bundle deploy` then deletes that job or pipeline from the workspace.
- **Data and table schemas are not reverted.** Keep schema changes backward-compatible (expand, then contract). Fix bad data with a data-fix job or Delta time travel within the retention period.

## Before production use

- [ ] Pin every action (`actions/checkout`, `setup-python`, `create-github-app-token`, `databricks/setup-cli`) to a full commit SHA. The demo uses version tags, marked `TODO`.
- [ ] Replace the script stubs with your existing `.github/workflows/scripts/*.sh`, and merge `databricks.yml` into yours.
- [ ] Decide the UAT evidence source (D1). The demo uses `uat-signoff` environment approval plus a `uat/approved` commit status. Anyone with write access and a token could also set that status, so set `UAT_STATUS_CREATOR` and restrict tokens.
- [ ] OIDC (D6): the deploy uses your current client ID + secret. Switch to `DATABRICKS_AUTH_TYPE: github-oidc` only after verifying workload identity federation on your workspaces.
- [ ] "Last Prod tag" means the highest release tag. After a release rollback, the live version is lower than the highest tag, so cut the next release deliberately.
- [ ] Redeploy runs the workflow file stored in the old tag, so only tags created after cut-over can be redeployed this way.
- [ ] Check-run names in `REQUIRED_CHECKS` must match exactly what GitHub shows.
- [ ] Run the four rollback drills in a sandbox repository before cut-over.


EDH platform baseline
