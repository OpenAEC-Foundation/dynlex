#!/usr/bin/env bash
set -euo pipefail

if [[ "$GITHUB_REF" != "refs/heads/master" ]]; then
    echo "Extension releases must run from master, not $GITHUB_REF." >&2
    exit 1
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
requested_version="$(node "$root/scripts/update-version.mjs" --validate "$REQUESTED_VERSION")"
package_version="$(node "$root/scripts/update-version.mjs" --check)"
if [[ "$requested_version" != "$package_version" ]]; then
    echo "Approved version $requested_version does not match package version $package_version." >&2
    exit 1
fi

tag="v$requested_version"
source_sha="$(git rev-parse HEAD)"
tag_sha="$(git rev-parse "refs/tags/$tag^{commit}")"
if [[ "$source_sha" != "$tag_sha" ]]; then
    echo "Extension source $source_sha does not match release tag $tag ($tag_sha)." >&2
    exit 1
fi

release_state="$(gh api -H 'X-GitHub-Api-Version: 2026-03-10' \
    "repos/$GITHUB_REPOSITORY/releases/tags/$tag" \
    --jq '[.tag_name, .draft, .immutable] | @tsv')"
if [[ "$release_state" != "$tag"$'\tfalse\ttrue' ]]; then
    echo "Extension $requested_version requires its published immutable native release." >&2
    exit 1
fi
printf 'Verified extension source %s at %s after native publication.\n' "$tag" "$source_sha"
