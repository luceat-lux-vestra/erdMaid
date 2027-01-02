#!/usr/bin/env bash
# Check every tracked Python and JavaScript source with checksum-pinned local linters.
set -euo pipefail
umask 077
self_test=false
case "$#" in
  0) ;;
  1)
    if [[ "$1" != --self-test ]]; then
      echo 'Usage: check-script-lint.sh [--self-test]' >&2; exit 1
    fi
    self_test=true
    ;;
  *) echo 'Usage: check-script-lint.sh [--self-test]' >&2; exit 1 ;;
esac
cd "$(git rev-parse --show-toplevel)"

ruff_version=0.17.8
oxlint_version=1.100.0
case "$(uname -s):$(uname -m)" in
  Linux:x86_64)
    triplet=x86_64-unknown-linux-gnu
    ruff_sha=eb8f0373b712c82e328f85665d1db98ca3442c7e3a7bf6ba64bc9cbaaf94d5d5
    oxlint_sha=accb79054af9ada953d475453ec1dc465cce36e07e8c7e2c2e32017fe20e87d0
    ;;
  Linux:aarch64)
    triplet=aarch64-unknown-linux-gnu
    ruff_sha=331d7d3e4a1c2f2faf54336f796c5b77f31befd57fab370b9eeec02b29c46e19
    oxlint_sha=497cb2c5703e1ddd97c736509361982c90600570672f85ad67e2981f0ca62ea7
    ;;
  Darwin:arm64)
    triplet=aarch64-apple-darwin
    ruff_sha=4a03725c823daa642e533db3a50b8d76b11149626ec39b0bcc1ad4b356704f5b
    oxlint_sha=d2d2c88510fae0adffa7a6fa0bfd76a8dda6b955f5fd6a7c839065329ff586af
    ;;
  Darwin:x86_64)
    triplet=x86_64-apple-darwin
    ruff_sha=5e195932481573e33ff329a081bf115d0f6aa551d81375810e6a23dcdedf6fb4
    oxlint_sha=2c465e0559931ba1cb925cc21726f4c5b89db3fa2817b427e0b33c4edf3286ad
    ;;
  *) echo 'Unsupported script lint platform' >&2; exit 1 ;;
esac

scratch=$(mktemp -d "${TMPDIR:-/tmp}/erdmaid-script-lint.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT

# Resolve the full tracked inventory, including hidden CI scripts and tests.
git ls-files -z -- '*.py' > "$scratch/python-files"
git ls-files -z -- '*.js' '*.mjs' '*.cjs' > "$scratch/javascript-files"
test -s "$scratch/python-files"
test -s "$scratch/javascript-files"
python_files=()
javascript_files=()
while IFS= read -r -d '' path; do python_files+=("$path"); done < "$scratch/python-files"
while IFS= read -r -d '' path; do javascript_files+=("$path"); done < "$scratch/javascript-files"
printf 'SCRIPT_LINT_SCOPE python=%s javascript=%s\n' "${#python_files[@]}" "${#javascript_files[@]}"

fetch_verified() {
  local url=$1 archive=$2 expected=$3
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --retry 2 --max-time 90 --output "$archive" "$url"
  python3 - "$archive" "$expected" <<'PY'
import hashlib
import sys
digest = hashlib.sha256()
with open(sys.argv[1], "rb") as archive:
    while chunk := archive.read(1024 * 1024):
        digest.update(chunk)
if digest.hexdigest() != sys.argv[2]:
    raise SystemExit("Script linter archive failed pinned SHA-256 verification")
PY
}

fetch_verified "https://github.com/astral-sh/ruff/releases/download/$ruff_version/ruff-$triplet.tar.gz" \
  "$scratch/ruff.tar.gz" "$ruff_sha"
fetch_verified "https://github.com/oxc-project/oxc/releases/download/oxlint_v$oxlint_version/oxlint-$triplet.tar.gz" \
  "$scratch/oxlint.tar.gz" "$oxlint_sha"
# Extract only the expected binaries from the verified release archives.
tar -xzf "$scratch/ruff.tar.gz" -C "$scratch" "ruff-$triplet/ruff"
tar -xzf "$scratch/oxlint.tar.gz" -C "$scratch" "oxlint-$triplet"
ruff="$scratch/ruff-$triplet/ruff"
oxlint="$scratch/oxlint-$triplet"
"$ruff" --version
"$oxlint" --version

# Report both languages in one run; either failure fails native CI. No fixes/scoping exclusions.
status=0
if ! "$ruff" check --isolated --no-cache --ignore-noqa --select E4,E7,E9,F,B --output-format concise -- "${python_files[@]}"; then
  status=1
fi
# Pin the local JavaScript profile as well as the binary; repository config
# cannot change the Node environment or the suppression-directive audit.
printf '%s\n' '{"env":{"node":true},"options":{"respectEslintDisableDirectives":true}}' > "$scratch/oxlint-policy.json"
oxlint_args=(--config "$scratch/oxlint-policy.json" --deny-warnings --no-ignore --disable-nested-config --format json)
if ! "$oxlint" "${oxlint_args[@]}" -D correctness -D no-undef -- "${javascript_files[@]}"; then
  status=1
fi
# The normal correctness check must pass above. A separate zero-rule parser
# audit makes every actual suppression directive unused, including directives
# that would hide errors from the normal check. String literals are not comments.
if ! "$oxlint" "${oxlint_args[@]}" -A all -A nursery --report-unused-disable-directives-severity=error -- "${javascript_files[@]}"; then
  status=1
fi
# CI requests additive offline regression controls using the archives already
# downloaded and verified above. The normal lint result cannot be bypassed.
if [[ "$self_test" == true ]]; then
  if ! bash .github/scripts/test-script-lint.sh "$scratch/ruff.tar.gz" "$scratch/oxlint.tar.gz"; then
    status=1
  fi
fi
exit "$status"
