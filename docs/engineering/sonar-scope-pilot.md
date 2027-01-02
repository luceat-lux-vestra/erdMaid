# Sonar scope migration pilot (no upload)

## Why

The existing automatic SonarCloud analysis of `luceat-lux-vestra_erdMaid` at
`c779901b3bae981b3d9ef588e1a674d9672c1b5e` recognizes the standard Gradle
main/test Kotlin source sets and XML. The maintained integration-test Kotlin
source set and Python/JavaScript CI and diagnostic scripts are outside that
scope. [Sonar's automatic analysis limitations](https://docs.sonarsource.com/sonarqube-cloud/analyzing-source-code/automatic-analysis.md)
explain why a JVM repository's nonstandard roots need CI-based analysis.

The pilot uses the released Sonar Gradle plugin only with `-I`; ordinary Gradle
build/test/release behavior and the current automatic analysis stay unchanged.
It explicitly classifies nonstandard test code as test (not production LOC or
coverage), and does not change the quality gate or any rule profile/exclusion
settings in the cloud. The existing native Merge Gate remains authoritative;
this preflight is advisory, not release/publication evidence.

## Local/hosted no-upload check

```bash
./gradlew --no-daemon -I gradle/sonar-analysis.init.gradle \
  check compileIntegrationTestKotlin sonarScopePlan
```

The task inspects the real scanner's property provider, requires nonempty JVM
class/test inputs, and emits selected scope properties only. It does not execute
`sonar` or supply any `SONAR_TOKEN`. The scope task is ordered after the requested
native checks and integration compilation and requires their nonempty Kover
report; the hosted workflow additionally verifies the report at completion. Compiling integration tests does not execute their IDE
processes, which remain owned by the existing independent Starter route.

## Later cutover (not part of this pilot)

1. Confirm exact hosted preflight success, source/test census and runtime cost.
   Preserve the existing Sonar automatic analysis, native CI and branch rules.
2. Establish a separately owner-approved analysis-only credential. SonarCloud
   [Scoped Organization Tokens](https://docs.sonarsource.com/sonarqube-cloud/administering-sonarcloud/managing-organization/scoped-organization-tokens)
   are Team/Enterprise-only. A free-tier personal token inherits its user's
   permissions; a project-only analysis identity and permission are therefore
   preferable to an owner's broad administrative token, subject to availability.
   Register the credential directly as the repository Actions secret
   `SONAR_TOKEN`; never place it in source, logs or command-line arguments.
3. Prepare a reviewed native CI analysis workflow. Keep `pull_request` (never
   `pull_request_target`); no secret exposure to fork/Dependabot/untrusted PR
   code. Use exact checkout and full Git history, pinned existing actions,
   repository-read GitHub token, native `check compileIntegrationTestKotlin`
   before analysis, then `./gradlew --no-daemon -I gradle/sonar-analysis.init.gradle sonar`
   with the secret supplied to that step only. Verify scope, analysis identity,
   Kover import and actual new-code gate against the expected project. The
   preflight alone is not a successful cloud analysis.
4. [The two analysis methods are mutually exclusive](https://docs.sonarsource.com/sonarqube-cloud/analyzing-source-code/automatic-analysis.md#conflict-with-ci-based-analysis).
   Do not upload a CI result while automatic analysis is enabled. After the
   reviewed workflow and credential are ready, have the owner approve a bounded
   per-project cutover: disable automatic analysis only for this project,
   immediately run one exact protected-main CI analysis, verify result and
   maintained-source/test coverage including previously omitted paths. Restore
   automatic analysis and disable CI submission if the first actual scan fails,
   mapping/coverage is wrong, or the credential/entitlement is unavailable.

No other project, production code, review-bot settings or publication authority
is changed by this pilot.
