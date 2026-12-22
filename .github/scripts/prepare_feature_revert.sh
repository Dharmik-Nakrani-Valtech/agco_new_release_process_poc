#!/usr/bin/env bash
# Prepare a feature rollback as a reviewable change (DEMO).
#
# Usage: prepare_feature_revert.sh <release_tag> <ticket> <next_version>
#   e.g. prepare_feature_revert.sh v2026.12.1 EDH-131 2026.12.2
#
# Creates:
#   release/<next_version>                 from <release_tag> (the live Prod release)
#   hotfix/revert-<ticket>-<next_version>  with one revert commit per feature commit
# Writes the PR title and body to $OUT_DIR/pr_title.txt and $OUT_DIR/pr_body.md.
# Pushes both branches only when PUSH=true (the workflow sets it; the local demo does not).
set -euo pipefail

TAG="${1:?release tag required}"
TICKET="${2:?ticket required}"
NEXT="${3:?next version required}"
OUT_DIR="${OUT_DIR:-.}"
TOOL="python3 $(dirname "$0")/release_tool.py"

[[ "$TICKET" =~ ^[A-Z][A-Z0-9]+-[0-9]+$ ]] || { echo "::error::Invalid ticket '$TICKET'"; exit 1; }
[[ "$TAG" =~ ^v[0-9]{4}\.(1[0-2]|[1-9])\.[1-9][0-9]*$ ]] || { echo "::error::'$TAG' is not a release tag"; exit 1; }
git rev-parse -q --verify "refs/tags/$TAG^{commit}" >/dev/null || { echo "::error::Tag $TAG not found"; exit 1; }
$TOOL check-version "$NEXT"

# Portable for macOS bash 3.2 (no mapfile). set -e stops here if the lookup fails.
FOUND="$($TOOL find-feature --tag "$TAG" --ticket "$TICKET")"
SHAS=()
while IFS= read -r line; do [ -n "$line" ] && SHAS+=("$line"); done <<< "$FOUND"
[ "${#SHAS[@]}" -gt 0 ] || { echo "::error::No commits found for $TICKET in $TAG"; exit 1; }
echo "Commits to revert for $TICKET (newest first): ${SHAS[*]}"

REL="release/$NEXT"
HOT="hotfix/revert-${TICKET}-${NEXT}"
git switch -c "$REL" "$TAG"
git switch -c "$HOT"
for sha in "${SHAS[@]}"; do
  git revert --no-edit "$sha"
done

if [ "${#SHAS[@]}" -eq 1 ]; then
  TITLE="Revert \"$(git log -1 --format=%s "${SHAS[0]}")\""
else
  TITLE="Revert \"$TICKET: all ${#SHAS[@]} commits\""
fi
{
  echo "Feature rollback of $TICKET from $TAG into release $NEXT."
  echo
  for sha in "${SHAS[@]}"; do echo "This reverts commit $sha."; done
  echo
  echo "Next: merge (squash), tag an rc for $NEXT, run UAT, then promote."
} > "$OUT_DIR/pr_body.md"
printf '%s' "$TITLE" > "$OUT_DIR/pr_title.txt"

if [ "${PUSH:-false}" = "true" ]; then
  git push origin "$REL" "$HOT"
fi
echo "Prepared $HOT -> $REL"
