#!/usr/bin/env bash
# Offline end-to-end regression controls for the shared lint entry point.
# The caller passes the same release archives already downloaded and verified
# by the real lint run; the fixture runs do not fetch anything from the network.
set -euo pipefail
umask 077
if [[ "$#" != 2 || ! -f "$1" || ! -f "$2" ]]; then
  echo 'Usage: test-script-lint.sh <verified Ruff archive> <verified Oxlint archive>' >&2
  exit 1
fi
root=$(git rev-parse --show-toplevel)
ruff_archive=$(cd "$(dirname "$1")" && printf '%s/%s\n' "$PWD" "$(basename "$1")")
oxlint_archive=$(cd "$(dirname "$2")" && printf '%s/%s\n' "$PWD" "$(basename "$2")")
real_tar=$(command -v tar)
real_uname=$(command -v uname)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/erdmaid-script-lint-tests.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
fixture="$scratch/fixture repo"
mock_bin="$scratch/bin"
mkdir -p "$fixture/.github/scripts" "$fixture/src dir" "$mock_bin" "$scratch/git-template"
cp "$root/.github/scripts/check-script-lint.sh" "$fixture/.github/scripts/check-script-lint.sh"

# Wrappers exist only on the subprocess PATH of this disposable fixture.
cat > "$mock_bin/curl" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
output=''
url=''
while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --output) output=$2; shift 2 ;;
    https://*) url=$1; shift ;;
    *) shift ;;
  esac
done
test -n "$output"
case "$url" in
  https://github.com/astral-sh/ruff/releases/download/*/ruff-*.tar.gz)
    tool=ruff; archive=$LINT_FIXTURE_RUFF ;;
  https://github.com/oxc-project/oxc/releases/download/*/oxlint-*.tar.gz)
    tool=oxlint; archive=$LINT_FIXTURE_OXLINT ;;
  *) echo 'Unexpected fixture download URL' >&2; exit 97 ;;
esac
printf '%s\n' "$tool" >> "$LINT_FIXTURE_CURL_LOG"
if [[ "$LINT_FIXTURE_CORRUPT" == "$tool" ]]; then
  printf '%s\n' 'corrupt archive fixture' > "$output"
else
  cp "$archive" "$output"
fi
SH
cat > "$mock_bin/tar" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$LINT_FIXTURE_TAR_LOG"
exec "$LINT_FIXTURE_REAL_TAR" "$@"
SH
cat > "$mock_bin/uname" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
if [[ "$LINT_FIXTURE_UNSUPPORTED" == true ]]; then
  case "$1" in
    -s) printf '%s\n' 'UnsupportedOS' ;;
    -m) printf '%s\n' 'unsupported-arch' ;;
    *) exit 98 ;;
  esac
else
  exec "$LINT_FIXTURE_REAL_UNAME" "$@"
fi
SH
chmod +x "$mock_bin/curl" "$mock_bin/tar" "$mock_bin/uname"

# Git-local overrides can redirect init/add/index/object writes to a caller's
# repository. Remove every inherited Git variable only in fixture subshells.
isolate_fixture_git() {
  local name
  for name in "${!GIT_@}"; do
    unset "$name"
  done
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
}

# Exercise the same isolation helper with representative inherited overrides.
# The paths are inert scratch sentinels; no Git command uses these overrides.
(
  export GIT_DIR="$scratch/sentinel.git" GIT_WORK_TREE="$scratch/sentinel"
  export GIT_INDEX_FILE="$scratch/sentinel.index" GIT_OBJECT_DIRECTORY="$scratch/sentinel.objects"
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=fixture
  isolate_fixture_git
  for name in "${!GIT_@}"; do
    case "$name" in
      GIT_CONFIG_GLOBAL|GIT_CONFIG_NOSYSTEM) ;;
      *) echo "Unexpected fixture Git environment: $name" >&2; exit 1 ;;
    esac
  done
)

python_hidden='.github/scripts/fixture with spaces.py'
python_plain='src dir/control.py'
js_hidden='.github/scripts/fixture with spaces.cjs'
js_plain='src dir/control.mjs'
printf 'value = 1\n' > "$fixture/$python_hidden"
printf 'value = 2\n' > "$fixture/$python_plain"
# A quoted spelling is not a directive; the real JavaScript parser must
# distinguish it from a suppression comment rather than matching raw text.
printf 'module.exports = "/* eslint-disable no-unreachable */";\n' > "$fixture/$js_hidden"
printf 'export const value = "/* oxlint-disable no-unreachable */";\n' > "$fixture/$js_plain"
# Untracked invalid files must not be swept up by a directory-based scan.
printf 'broken = nonexistent_name\n' > "$fixture/untracked.py"
printf 'const broken = 1; const broken = 2;\n' > "$fixture/untracked.mjs"
(
  cd "$fixture"
  isolate_fixture_git
  git init --quiet --template="$scratch/git-template"
  git add -- .github/scripts/check-script-lint.sh "$python_hidden" "$python_plain" "$js_hidden" "$js_plain"
)

run_fixture() {
  local name=$1 expected=$2 corrupt=$3 unsupported=$4 status=0
  : > "$scratch/$name.curl"
  : > "$scratch/$name.tar"
  (
    cd "$fixture"
    isolate_fixture_git
    export PATH="$mock_bin:$PATH"
    export LINT_FIXTURE_RUFF="$ruff_archive" LINT_FIXTURE_OXLINT="$oxlint_archive"
    export LINT_FIXTURE_REAL_TAR="$real_tar" LINT_FIXTURE_REAL_UNAME="$real_uname"
    export LINT_FIXTURE_CURL_LOG="$scratch/$name.curl" LINT_FIXTURE_TAR_LOG="$scratch/$name.tar"
    export LINT_FIXTURE_CORRUPT="$corrupt" LINT_FIXTURE_UNSUPPORTED="$unsupported"
    bash .github/scripts/check-script-lint.sh
  ) > "$scratch/$name.log" 2>&1 || status=$?
  if [[ "$status" != "$expected" ]]; then
    cat "$scratch/$name.log" >&2
    printf 'Fixture %s returned %s, expected %s\n' "$name" "$status" "$expected" >&2
    return 1
  fi
}

require_log() {
  local name=$1 expected=$2
  if ! grep -qF "$expected" "$scratch/$name.log"; then
    cat "$scratch/$name.log" >&2
    printf 'Fixture %s is missing expected evidence: %s\n' "$name" "$expected" >&2
    return 1
  fi
}

run_fixture valid 0 none false
require_log valid 'SCRIPT_LINT_SCOPE python=2 javascript=2'
test "$(wc -l < "$scratch/valid.curl" | tr -d ' ')" = 2
test "$(wc -l < "$scratch/valid.tar" | tr -d ' ')" = 2

# R5 did not enable no-undef in the correctness category; an undefined name
# must fail without relying on syntax errors or unrelated diagnostics.
printf 'export const value = missing_js_fixture_name;\n' > "$fixture/$js_plain"
printf 'module.exports = missing_cjs_fixture_name;\n' > "$fixture/$js_hidden"
run_fixture js-undefined 1 none false
require_log js-undefined "$js_plain"
require_log js-undefined "$js_hidden"
require_log js-undefined 'eslint(no-undef)'
require_log js-undefined 'missing_js_fixture_name'
require_log js-undefined 'missing_cjs_fixture_name'

# Used directives must fail even when the normal correctness scan sees no
# errors. Exercise both supported aliases and file/line/next-line forms.
# An unrelated root config must not change the explicit checked profile.
printf '%s\n' '{"options":{"respectEslintDisableDirectives":false}}' > "$fixture/.oxlintrc.json"
printf '/* eslint-disable no-unreachable */\nexport function f() { return 1; return 2; }\n' > "$fixture/$js_plain"
printf 'function f() { return 1; return 2; } // oxlint-disable-line no-unreachable\nmodule.exports = f;\n' > "$fixture/$js_hidden"
run_fixture js-directives 1 none false
require_log js-directives 'Unused eslint-disable directive'
require_log js-directives 'Unused oxlint-disable directive'
require_log js-directives "$js_plain"
require_log js-directives "$js_hidden"
printf '/* oxlint-disable */\nexport function f() { return 1; return 2; }\n/* oxlint-enable */\n' > "$fixture/$js_plain"
printf 'function f() {\n  return 1;\n  // eslint-disable-next-line no-unreachable\n  return 2;\n}\nmodule.exports = f;\n' > "$fixture/$js_hidden"
run_fixture js-directives-paired 1 none false
require_log js-directives-paired 'Unused eslint-disable directive'
require_log js-directives-paired 'Unused oxlint-disable directive'
require_log js-directives-paired "$js_plain"
require_log js-directives-paired "$js_hidden"
printf 'export const value = 2;\n' > "$fixture/$js_plain"
rm -- "$fixture/.oxlintrc.json"

# Both actual pinned analyzers must report a tracked, whitespace-containing
# hidden file even when Ruff fails and the Python defect has a noqa comment.
printf 'bad = missing_fixture_name # noqa: F821\n' > "$fixture/$python_hidden"
printf '# ruff: noqa: F821\nother = missing_plain_name\n' > "$fixture/$python_plain"
printf 'const duplicate = 1; const duplicate = 2;\n' > "$fixture/$js_hidden"
run_fixture both-invalid 1 none false
require_log both-invalid 'SCRIPT_LINT_SCOPE python=2 javascript=2'
require_log both-invalid "$python_hidden"
require_log both-invalid "$python_plain"
require_log both-invalid 'F821 Undefined name'
require_log both-invalid 'missing_fixture_name'
require_log both-invalid 'missing_plain_name'
require_log both-invalid "$js_hidden"
# The actual JSON includes a duplicate-identifier parsing diagnostic.
require_log both-invalid 'has already been declared'

# Either corrupt archive must fail verification before even the first tar call.
for tool in ruff oxlint; do
  run_fixture "corrupt-$tool" 1 "$tool" false
  require_log "corrupt-$tool" 'Script linter archive failed pinned SHA-256 verification'
  test ! -s "$scratch/corrupt-$tool.tar"
done
test "$(cat "$scratch/corrupt-ruff.curl")" = ruff
test "$(cat "$scratch/corrupt-oxlint.curl")" = "$(printf 'ruff\noxlint')"

run_fixture unsupported 1 none true
require_log unsupported 'Unsupported script lint platform'
test ! -s "$scratch/unsupported.curl"
test ! -s "$scratch/unsupported.tar"
echo 'SCRIPT_LINT_REGRESSION_PASS isolated Git environment; valid tracked scope; ignored noqa; JavaScript undefined names and rejected suppression directives; both language failures; both checksum failures; unsupported platform'
