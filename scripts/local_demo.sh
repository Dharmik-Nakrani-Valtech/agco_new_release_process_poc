#!/usr/bin/env bash
# Local end-to-end demo of tag-based releases with feature rollback.
# Uses git only – no GitHub, no Databricks. It runs the same helper scripts as the workflows.
#
#   ./scripts/local_demo.sh            # run in a temporary folder, then clean up
#   KEEP=1 ./scripts/local_demo.sh     # keep the demo repository to inspect it
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
[ "${KEEP:-0}" = "1" ] || trap 'rm -rf "$WORK"' EXIT

export GIT_AUTHOR_NAME="demo" GIT_AUTHOR_EMAIL="demo@example.com"
export GIT_COMMITTER_NAME="demo" GIT_COMMITTER_EMAIL="demo@example.com"
TOOL="python3 .github/scripts/release_tool.py"

step() { printf '\n\033[1;34m== %s\033[0m\n' "$*"; }
show_manifest() { $TOOL manifest --tag "$1" --summary; }
feature() {  # feature <ticket> <slug> <pr>  – two commits on a feature branch
  local t=$1 slug=$2
  git switch -q -c "feature/$t" v2026.11.3
  mkdir -p "src/features/$slug" resources
  echo "print('$t step 1')" > "src/features/$slug/main.py"
  git add -A && git commit -q -m "wip $t"
  printf 'resources:\n  jobs:\n    %s:\n      name: %s\n' "$slug" "$slug" > "resources/$slug.yml"
  git add -A && git commit -q -m "wip $t job"
  git switch -q release/2026.12.1 2>/dev/null || git switch -q main
}
squash() {  # squash <ticket> <title> <pr>  – simulates "Squash and merge" of a PR
  git merge -q --squash "feature/$1" >/dev/null 2>&1
  git commit -q -m "$1: $2 (#$3)"
}

cd "$WORK"
git init -q -b main demo-repo && cd demo-repo
mkdir -p .github/scripts resources src/features
cp "$HERE/.github/scripts/release_tool.py" "$HERE/.github/scripts/prepare_feature_revert.sh" .github/scripts/
echo "base" > README.md
git add -A && git commit -q -m "Platform baseline"
git tag -a v2026.11.3 -m "Release v2026.11.3"

step "1. Current Production is v2026.11.3. Cut release/2026.12.1 from it"
git switch -q -c release/2026.12.1 "$($TOOL last-prod-tag)"
$TOOL check-base HEAD

step "2. Three features are developed (two commits each) and squash-merged: one commit per feature"
feature EDH-123 edh_123_customer_contract
feature EDH-131 edh_131_sales_summary
feature EDH-140 edh_140_churn_score
git switch -q release/2026.12.1
squash EDH-123 "customer contract" 412
squash EDH-131 "sales summary" 418
squash EDH-140 "churn score" 420
git log --oneline v2026.11.3..HEAD | sed 's/^/  /'

step "3. Tag the first release candidate -> edh-stage"
RC1="$($TOOL next-rc 2026.12.1)"; git tag -a "$RC1" -m "$RC1"; echo "  $RC1"
$TOOL classify "refs/tags/$RC1" push | sed 's/^/  /'

step "4. UAT rejects EDH-140: revert its single commit and tag the next rc"
mapfile -t SHAS < <($TOOL find-feature --tag "$RC1" --ticket EDH-140)
git revert --no-edit "${SHAS[@]}" >/dev/null
RC2="$($TOOL next-rc 2026.12.1)"; git tag -a "$RC2" -m "$RC2"; echo "  $RC2"
show_manifest "$RC2"

step "5. UAT approves $RC2: release tag v2026.12.1 on the SAME commit -> edh-prod"
git tag -a v2026.12.1 "$RC2^{commit}" -m "Release v2026.12.1"
echo "  rc commit      $(git rev-list -n1 "$RC2")"
echo "  release commit $(git rev-list -n1 v2026.12.1)"
$TOOL classify refs/tags/v2026.12.1 push | sed 's/^/  /'
show_manifest v2026.12.1

step "6. Incident: EDH-131 misbehaves in Production. Feature rollback (rollback-feature.yml logic)"
OUT_DIR="$WORK" PUSH=false .github/scripts/prepare_feature_revert.sh v2026.12.1 EDH-131 2026.12.2 | sed 's/^/  /'
echo "  PR title: $(cat "$WORK/pr_title.txt")"
git switch -q release/2026.12.2
git merge -q --squash hotfix/revert-EDH-131-2026.12.2 >/dev/null 2>&1
git commit -q -m "$(cat "$WORK/pr_title.txt") (#430)" -m "$(cat "$WORK/pr_body.md")"
RC="$($TOOL next-rc 2026.12.2)"; git tag -a "$RC" -m "$RC"
git tag -a v2026.12.2 "$RC^{commit}" -m "Release v2026.12.2"
echo "  $RC -> UAT -> v2026.12.2"
show_manifest v2026.12.2
echo "  Files removed by the rollback:"
git diff --name-status v2026.12.1 v2026.12.2 | sed 's/^/    /'

step "7. Release rollback option: redeploy a previous tag (workflow_dispatch on the tag)"
$TOOL classify refs/tags/v2026.12.1 workflow_dispatch | sed 's/^/  /'
echo "  Redeploying v2026.12.1 would bring back EDH-131 exactly as it was approved."

step "8. Re-adding EDH-131 later: revert the revert in the next release"
git switch -q -c release/2026.12.3 v2026.12.2
git revert --no-edit v2026.12.2 >/dev/null
git tag -a v2026.12.3 -m "Release v2026.12.3"
show_manifest v2026.12.3

step "9. Guards reject bad input"
for bad in "check-version 2026.12.1" "check-title add-stuff" "find-feature --tag v2026.12.2 --ticket EDH-131"; do
  if $TOOL $bad >/dev/null 2>&1; then echo "  UNEXPECTED PASS: $bad"; exit 1; else echo "  rejected as expected: $bad"; fi
done
if $TOOL classify refs/tags/RS10122026 push >/dev/null 2>&1; then exit 1; else echo "  rejected as expected: legacy tag RS10122026"; fi

step "Done"
[ "${KEEP:-0}" = "1" ] && echo "Demo repository kept at $WORK/demo-repo"
exit 0
