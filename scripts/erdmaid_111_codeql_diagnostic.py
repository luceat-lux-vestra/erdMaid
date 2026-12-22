"""Produce sanitized v1.1.1 diagnostic evidence; never authorize publication.

Raw build/CodeQL output exists only inside this run’s temporary directory.
Remove this one-off workflow and helper after 1.1.1 or native Kotlin support.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from release_codeql_verdict import check

SOURCE = "265f7368ba5d5951d5b52ff2301fd07b4d3d1cce"
TREE = "f7b49bcd02d31d67e97f6f76c2266d57041c8f0d"
REPO = "luceat-lux-vestra/erdMaid"
NATIVE_JDK_VERSION = "25.0.5+1.2"  # Historical comparator, not the active JDK selector.
BUNDLE = "2.27.7"
BUNDLE_SHA = "9796271edcf3707a876d7c72bd89c15b126bc95d1e0d23997bf2f3283bf7e309"
ARCHIVE = "codeql-bundle-java-linux64.tar.zst"
BUNDLE_URL = f"https://github.com/github/codeql-action/releases/download/codeql-bundle-v{BUNDLE}/{ARCHIVE}"
COMPILER = "2.4.21"
BUILDSCRIPT = "build.gradle.kts"
OLD = b'    id("org.jetbrains.kotlin.jvm") version "2.5.0"\n'
NEW = b'    id("org.jetbrains.kotlin.jvm") version "2.4.21"\n'
MARKER = b"ERDMAID_DIAGNOSTIC_COMPILER=2.4.21"
SUITE = "codeql/java-queries:codeql-suites/java-code-scanning.qls"
COVERAGE_QUERY = """import java
from Element e
where e.fromSource() and
  e.getFile().getRelativePath().regexpMatch("(.*/)?src/main/.*[.](kt|java)")
select e.getFile().getRelativePath() as path
"""
GRADLE_CHECK = """
allprojects { p ->
    p.tasks.matching { it.name == 'compileKotlin' }.configureEach {
        doFirst {
            def c = p.configurations.getByName('kotlinCompilerClasspath')
            def found = c.incoming.resolutionResult.allComponents.collect { it.moduleVersion }
                .findAll { it != null && it.group == 'org.jetbrains.kotlin' &&
                    it.name == 'kotlin-compiler-embeddable' }.collect { it.version }.toSet()
            if (found != (['2.4.21'] as Set)) {
                throw new GradleException('Unexpected resolved Kotlin compiler')
            }
            p.logger.lifecycle('ERDMAID_DIAGNOSTIC_COMPILER=2.4.21')
        }
    }
}
"""


class DiagnosticError(RuntimeError):
    """A fixed public reason code; never embed subprocess output."""


def require(condition: bool, label: str) -> None:
    if not condition:
        raise DiagnosticError(label)


def exact_event(values) -> str:
    event = values.get("GITHUB_SHA", "")
    require(values.get("GITHUB_REPOSITORY") == REPO
            and values.get("GITHUB_REF") == "refs/heads/main"
            and values.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and values.get("GITHUB_RUN_ATTEMPT") == "1"
            and bool(re.fullmatch(r"[0-9a-f]{40}", event)), "not-first-reviewed-main-dispatch")
    return event


def overlay(original: bytes) -> bytes:
    require(original.count(OLD) == 1 and NEW not in original, "compiler-pin-not-exact")
    return original.replace(OLD, NEW, 1)


def production_paths(paths: list[str]) -> set[str]:
    expected = {p for p in paths if re.fullmatch(r"(?:.*/)?src/main/.*[.](?:kt|java)", p)}
    require(bool(expected), "no-tracked-production-sources")
    return expected


def verify_coverage(expected: set[str], rows: list[list[str]]) -> int:
    require(bool(rows) and rows[0] == ["path"]
            and all(len(row) == 1 for row in rows[1:]), "malformed-extracted-source-list")
    actual = [row[0] for row in rows[1:]]
    require(len(actual) == len(set(actual)) and set(actual) == expected, "extracted-source-set-differs")
    return len(expected)


def run_query_suite(call, cli: str, db: Path, output: Path) -> None:
    # Use the same distinct query and SARIF stages as the native CodeQL Action.
    # The unchanged verdict requires grouped pack rules and extraction diagnostics.
    call("run-queries", cli, "database", "run-queries", "--threads=2", "--", str(db), SUITE)
    call("interpret-results", cli, "database", "interpret-results",
         "--format=sarifv2.1.0", "--sarif-category=/language:java-kotlin",
         "--sarif-group-rules-by-pack", "--sarif-include-diagnostics",
         f"--output={output}", "--threads=2", "--", str(db), SUITE)


def publish_summary(receipt: dict) -> None:
    print(json.dumps(receipt, sort_keys=True))
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            out.write("### Alternate Kotlin compiler diagnostic (not release authorization)\n\n")
            out.write("Native Kotlin 2.5.0 CodeQL is still failed in run 50902166162.\n\n")
            if not receipt["jdk_matches_native_run"]:
                out.write("Zulu JDK differs from the native run; this is not a same-JDK compiler comparison.\n\n")
            out.write("~~~json\n" + json.dumps(receipt, sort_keys=True, indent=2) + "\n~~~\n")


def verified_java(values) -> tuple[Path, str]:
    require(values.get("JAVA_LTS_MAJOR") == "25", "java-lts-major-differs")
    version = values.get("ERDMAID_SETUP_JAVA_VERSION", "")
    # setup-java supplies the concrete SemVer, including numeric build/hotfix
    # components. Keep Zulu JDK 25 GA x64 as the approved runtime boundary.
    require(bool(re.fullmatch(r"25\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*\+[1-9][0-9]*(?:\.[1-9][0-9]*)*", version)),
            "jdk-version-not-stable-25")
    toolcache = Path(values.get("RUNNER_TOOL_CACHE", ""))
    installed = Path(values.get("ERDMAID_SETUP_JAVA_PATH", ""))
    java_home = Path(values.get("JAVA_HOME", ""))
    require(all(path.is_absolute() for path in (toolcache, installed, java_home)), "jdk-provenance-differs")
    try:
        expected = toolcache.resolve(strict=True) / "Java_Zulu_jdk" / version.replace("+", "-") / "x64"
        require(installed.resolve(strict=True) == java_home.resolve(strict=True) == expected
                and expected.is_dir(), "jdk-provenance-differs")
        java = (expected / "bin" / "java").resolve(strict=True)
        active = shutil.which("java", path=values.get("PATH", ""))
        require(java.is_relative_to(expected) and active is not None
                and Path(active).resolve(strict=True) == java, "jdk-provenance-differs")
    except OSError:
        raise DiagnosticError("jdk-provenance-differs") from None
    return expected, version


def execute() -> dict:
    event = exact_event(os.environ)
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    require(run_id.isdecimal() and int(run_id) > 0, "invalid-run-identity")
    os_release = platform.freedesktop_os_release()
    require(os_release.get("ID") == "ubuntu" and os_release.get("VERSION_ID") == "26.04"
            and platform.machine() == "x86_64", "runner-image-differs")
    root = Path.cwd().resolve()
    require(root == Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True), "workspace-root-differs")
    java, jdk_version = verified_java(os.environ)
    with tempfile.TemporaryDirectory(prefix="erdmaid-111-diagnostic-") as directory:
        scratch = Path(directory)
        home = scratch / "home"
        home.mkdir(mode=0o700)
        # Public build inputs only. The build subprocess cannot inherit tokens,
        # publication credentials, developer paths, or user Gradle settings.
        env = {"PATH": os.environ["PATH"], "JAVA_HOME": str(java),
               "HOME": str(home), "GRADLE_USER_HOME": str(home / ".gradle"),
               "LANG": "C.UTF-8", "CI": "true", "JAVA_LTS_MAJOR": "25"}

        def call(label, *args, cwd=root, capture=False):
            path = scratch / (label + ".log")
            with path.open("wb") as out:
                result = subprocess.run(args, cwd=cwd, env=env, check=False,
                                        stdout=out, stderr=subprocess.STDOUT)
            require(result.returncode == 0, label + "-failed")
            return path.read_bytes() if capture else path

        def git(label, *args, cwd=root):
            return call(label, "git", *args, cwd=cwd, capture=True).decode().strip()

        require(git("event-checkout", "rev-parse", "HEAD") == event, "workflow-checkout-differs")
        call("main-ancestry", "git", "merge-base", "--is-ancestor", SOURCE, event)
        require(git("tree", "rev-parse", f"{SOURCE}^{{tree}}") == TREE, "source-tree-differs")

        path = scratch / ARCHIVE
        call("fetch-bundle", "curl", "--fail", "--silent", "--show-error",
             "--proto", "=https", "--proto-redir", "=https", "--location", "--output", str(path), BUNDLE_URL)
        with path.open("rb") as archive:
            require(hashlib.file_digest(archive, "sha256").hexdigest() == BUNDLE_SHA, "bundle-digest-differs")
        call("unpack-bundle", "tar", "--zstd", "-xf", str(path), "-C", str(scratch))
        bundle = scratch / "codeql"
        cli = str(bundle / "codeql")
        version = json.loads(call("check-bundle", cli, "version", "--format=json", capture=True))
        require(version.get("version") == BUNDLE, "effective-bundle-version-differs")

        source = scratch / "source"
        call("checkout-source", "git", "worktree", "add", "--detach", str(source), SOURCE)
        try:
            require(git("verify-checkout", "rev-parse", "HEAD", cwd=source) == SOURCE, "candidate-ref-differs")
            require(not git("clean-checkout", "status", "--porcelain", "--untracked-files=normal",
                            cwd=source), "candidate-worktree-not-clean")
            expected = production_paths(git("tracked-files", "ls-tree", "-r", "--name-only", SOURCE).splitlines())
            builds = source / BUILDSCRIPT
            original = builds.read_bytes()
            patched = overlay(original)
            builds.write_bytes(patched)
            init = scratch / "compiler.gradle"
            init.write_text(GRADLE_CHECK, encoding="utf-8")
            db = scratch / "db"
            # No build/report logs or source paths are uploaded; capture raw
            # diagnostics in this runner's private ephemeral directory.
            build = shlex.join(["./gradlew", "--no-daemon", "--no-build-cache", "--rerun-tasks",
                                "-I", str(init), "compileKotlin"])
            trace = call("trace", cli, "database", "create", str(db), "--language=java-kotlin",
                         "--source-root", str(source), "--command", build, cwd=source)
            require(MARKER in trace.read_bytes(), "resolved-compiler-not-observed")
            results = scratch / "results"
            results.mkdir()
            run_query_suite(call, cli, db, results / "result.sarif")
            verdict = check(results, "java-kotlin", SOURCE)
            require(verdict["rules"] == 76, "query-set-count-differs")

            query = scratch / "coverage"
            query.mkdir()
            (query / "qlpack.yml").write_text("name: ox0/erdmaid-111-coverage\nversion: 0.0.0\n"
                                            "dependencies:\n  codeql/java-all: '*'\n", encoding="utf-8")
            (query / "coverage.ql").write_text(COVERAGE_QUERY, encoding="utf-8")
            bqrs = scratch / "coverage.bqrs"
            call("coverage-query", cli, "query", "run", str(query / "coverage.ql"),
                 f"--database={db}", f"--search-path={bundle}", f"--output={bqrs}")
            csv_path = scratch / "coverage.csv"
            call("coverage-extract", cli, "bqrs", "decode", str(bqrs),
                 "--format=csv", f"--output={csv_path}")
            with csv_path.open(newline="", encoding="utf-8") as stream:
                extracted = verify_coverage(expected, list(csv.reader(stream)))
            require(git("overlay-path", "diff", "--no-renames", "--name-only",
                        SOURCE, "--", cwd=source) == BUILDSCRIPT and builds.read_bytes() == patched,
                    "diagnostic-worktree-differs-after-build")
            return {"schema": 1, "mode": "kotlin-compiler-overlay-diagnostic-only",
                    "release_tag": "v1.1.1", "candidate_sha": SOURCE, "candidate_tree": TREE,
                    "native_kotlin_status": "failure", "native_codeql_run_id": 50902166162,
                    "workflow_event_sha": event, "run_id": int(run_id), "run_attempt": 1,
                    "codeql": BUNDLE, "bundle_sha256": BUNDLE_SHA, "compiler": COMPILER,
                    "jdk": f"Zulu {jdk_version}", "native_jdk": f"Zulu {NATIVE_JDK_VERSION}",
                    "jdk_matches_native_run": jdk_version == NATIVE_JDK_VERSION,
                    "runner": "ubuntu-26.04-x64",
                    "query_suite": SUITE, "extracted_production_files": extracted,
                    "sarif_sha256": verdict["sarif_sha256"], "results": verdict["results"],
                    "rules": verdict["rules"], "high_or_critical": verdict["high_or_critical"]}
        finally:
            call("cleanup", "git", "worktree", "remove", "--force", str(source))


if __name__ == "__main__":
    try:
        publish_summary(execute())
    except DiagnosticError as error:
        raise SystemExit(f"Alternate diagnostic failed closed [{error}]. No release authorization.") from None
    except Exception:
        # Do not dump third-party paths or raw trace/SARIF contents.
        raise SystemExit("Alternate diagnostic failed closed. No release authorization.") from None
