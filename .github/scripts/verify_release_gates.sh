#!/usr/bin/env bash
# Release gates (DEMO). Needs: git checkout with tags, gh CLI, GH_TOKEN, GITHUB_REPOSITORY.
#
# Usage: verify_release_gates.sh <mode> <ref>
#   rc-candidate <sha>      CI succeeded on the commit about to get an rc tag
#   rc           <rc_tag>   rc tag format + CI on its commit            (before edh-stage deploy)
#   promote      <rc_tag>   CI + successful edh-stage deployment         (before UAT sign-off)
#   release      <tag>      rc on same SHA + CI + edh-stage + UAT status (before edh-prod deploy)
#   redeploy     <tag>      tag was deployed successfully to edh-prod before (release rollback)
#
# REQUIRED_CHECKS: comma-separated check-run names (repository variable).
# UAT_STATUS_CREATOR: optional login that must have created the uat/approved status.
set -euo pipefail

MODE="${1:?mode required}"
REF="${2:?ref required}"
REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY required}"
REQUIRED_CHECKS="${REQUIRED_CHECKS:-guards,ci / lint,ci / unit-tests,ci / data-contracts,ci / bundle-validate (edh-stage),ci / bundle-validate (edh-prod)}"
RELEASE_RE='^v[0-9]{4}\.(1[0-2]|[1-9])\.[1-9][0-9]*$'
RC_RE='^v[0-9]{4}\.(1[0-2]|[1-9])\.[1-9][0-9]*-rc\.[1-9][0-9]*$'

fail() { echo "::error::$*"; exit 1; }
ok()   { echo "PASS: $*"; }

sha_of() { git rev-list -n 1 "refs/tags/$1" 2>/dev/null || fail "Tag $1 not found"; }

check_ci() {
  local sha=$1 name conclusion
  IFS=',' read -ra names <<< "$REQUIRED_CHECKS"
  for name in "${names[@]}"; do
    name="$(echo "$name" | sed 's/^ *//;s/ *$//')"
    conclusion="$(gh api --paginate "repos/$REPO/commits/$sha/check-runs?per_page=100" \
      --jq ".check_runs[] | select(.name == \"$name\") | .conclusion" | head -n 1)"
    [ "$conclusion" = "success" ] || fail "Required check '$name' is '${conclusion:-missing}' on $sha"
  done
  ok "all required checks succeeded on ${sha:0:12}"
}

check_deployed() {
  local sha=$1 env=$2 id state
  for id in $(gh api "repos/$REPO/deployments?sha=$sha&environment=$env&per_page=100" --jq '.[].id'); do
    state="$(gh api "repos/$REPO/deployments/$id/statuses?per_page=1" --jq '.[0].state')"
    if [ "$state" = "success" ]; then ok "${sha:0:12} was deployed successfully to $env"; return 0; fi
  done
  fail "No successful $env deployment found for $sha"
}

check_uat() {
  local sha=$1 state creator
  state="$(gh api "repos/$REPO/commits/$sha/statuses?per_page=100" \
    --jq '[.[] | select(.context == "uat/approved")][0].state // ""')"
  creator="$(gh api "repos/$REPO/commits/$sha/statuses?per_page=100" \
    --jq '[.[] | select(.context == "uat/approved")][0].creator.login // ""')"
  [ "$state" = "success" ] || fail "No UAT approval (status uat/approved) on $sha"
  if [ -n "${UAT_STATUS_CREATOR:-}" ] && [ "$creator" != "$UAT_STATUS_CREATOR" ]; then
    fail "uat/approved was created by '$creator', expected '$UAT_STATUS_CREATOR'"
  fi
  ok "UAT approved on ${sha:0:12}"
}

check_rc_on_same_sha() {
  local tag=$1 sha=$2 version
  version="${tag#v}"
  git tag --points-at "$sha" | grep -Eq "^v${version//./\\.}-rc\.[1-9][0-9]*$" \
    || fail "No rc tag of $version points at $sha – a release must reuse the approved rc commit"
  ok "release commit equals an rc commit of $version"
}

case "$MODE" in
  rc-candidate)
    check_ci "$REF" ;;
  rc)
    [[ "$REF" =~ $RC_RE ]] || fail "'$REF' is not an rc tag"
    check_ci "$(sha_of "$REF")" ;;
  promote)
    [[ "$REF" =~ $RC_RE ]] || fail "'$REF' is not an rc tag"
    SHA="$(sha_of "$REF")"; check_ci "$SHA"; check_deployed "$SHA" edh-stage ;;
  release)
    [[ "$REF" =~ $RELEASE_RE ]] || fail "'$REF' is not a release tag"
    SHA="$(sha_of "$REF")"
    check_rc_on_same_sha "$REF" "$SHA"; check_ci "$SHA"; check_deployed "$SHA" edh-stage; check_uat "$SHA" ;;
  redeploy)
    [[ "$REF" =~ $RELEASE_RE ]] || fail "'$REF' is not a release tag"
    check_deployed "$(sha_of "$REF")" edh-prod ;;
  *) fail "Unknown mode '$MODE'" ;;
esac
