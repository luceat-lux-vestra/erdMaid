import java.io.DataInputStream
import java.time.LocalDateTime
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import java.time.format.DateTimeFormatter
import org.gradle.jvm.toolchain.JavaLanguageVersion
import org.jetbrains.changelog.Changelog
import org.jetbrains.changelog.markdownToHTML
import org.jetbrains.intellij.platform.gradle.IntelliJPlatformType
import org.jetbrains.intellij.platform.gradle.TestFrameworkType

repositories {
    intellijPlatform {
        defaultRepositories()
    }

    mavenCentral {
        content {
            // Keep JetBrains-only IDE/Platform groups out of Maven Central so shared
            // CI runners do not exhaust Maven Central rate limits (HTTP 429) on
            // lookups that belong exclusively to JetBrains repositories, while still
            // allowing Maven Central artifacts such as org.jetbrains.intellij.plugins:verifier-cli.
            excludeGroupByRegex("com\\.jetbrains\\.intellij(\\..*)?")
            excludeGroup("idea")
            excludeGroup("com.jetbrains.rd")
            excludeGroup("com.jetbrains.infra")
        }
    }
}

plugins {
    id("org.jetbrains.kotlin.jvm") version "2.4.21"
    id("org.jetbrains.intellij.platform") version "2.20.1"
    id("org.jetbrains.changelog") version "2.5.0"
    id("org.jetbrains.kotlinx.kover") version "0.9.11" // Code coverage reporting.
}

val buildTimestampVersion: String = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yy.MM.dd.HHmmss"))
val resolvedPluginVersion = providers.gradleProperty("buildVersion").orElse(buildTimestampVersion)
version = resolvedPluginVersion.get()

// The build JDK follows the selected CI LTS (the Gradle daemon runs on it).
// The plugin bytecode/API target is independently constrained by the oldest
// supported IntelliJ Platform, not by the newest JDK installed on a runner.
val pluginJavaRelease = providers.gradleProperty("pluginJavaRelease").map(String::toInt).get()
val actualBuildJava = JavaVersion.current().majorVersion.toInt()
val resolvedBuildJava = providers.environmentVariable("JAVA_LTS_MAJOR").orNull?.toInt() ?: actualBuildJava
check(actualBuildJava == resolvedBuildJava && resolvedBuildJava >= pluginJavaRelease) {
    "Gradle JVM $actualBuildJava does not satisfy selected build JDK $resolvedBuildJava and plugin target $pluginJavaRelease"
}
logger.lifecycle("Java build JDK: $resolvedBuildJava; IntelliJ plugin target: $pluginJavaRelease")
kotlin {
    jvmToolchain(resolvedBuildJava)
    compilerOptions {
        jvmTarget.set(JvmTarget.fromTarget(pluginJavaRelease.toString()))
        freeCompilerArgs.add("-Xjdk-release=$pluginJavaRelease")
    }
}
tasks.withType<JavaCompile>().configureEach {
    sourceCompatibility = pluginJavaRelease.toString()
    targetCompatibility = pluginJavaRelease.toString()
    options.release.set(pluginJavaRelease)
}

// Check real compiler output independently of compiler configuration.
val verifyPluginBytecodeTarget = tasks.register("verifyPluginBytecodeTarget") {
    group = "verification"
    description = "Reject main plugin class files newer than the supported IDE JVM"
    dependsOn(tasks.named("classes"))
    val classes = sourceSets.named("main").map { it.output.classesDirs }
    inputs.files(classes)
    inputs.property("pluginJavaRelease", pluginJavaRelease)
    doLast {
        val classFiles = classes.get().asFileTree.matching { include("**/*.class") }.files
        check(classFiles.isNotEmpty()) { "No main plugin class files to verify" }
        val maximumMajor = pluginJavaRelease + 44
        classFiles.forEach { file ->
            DataInputStream(file.inputStream().buffered()).use { input ->
                check(input.readInt() == 0xCAFEBABE.toInt()) { "Invalid JVM class file: $file" }
                val minor = input.readUnsignedShort()
                val major = input.readUnsignedShort()
                check(major <= maximumMajor && minor != 65535) {
                    "Class $file requires unsupported JVM class version $major.$minor (max $maximumMajor)"
                }
            }
        }
        logger.lifecycle("Verified ${classFiles.size} main plugin classes for JVM target $pluginJavaRelease")
    }
}
tasks.named("buildPlugin").configure { dependsOn(verifyPluginBytecodeTarget) }

// Starter/Driver follows the maintained 2026.3 IntelliJ Platform dependency.
// Keep process-level evidence on the same released platform as compile/test and Host API gates.

sourceSets {
    create("integrationTest") {
        compileClasspath += sourceSets.main.get().output
        runtimeClasspath += sourceSets.main.get().output
    }
}

configurations.getByName("integrationTestImplementation") {
    extendsFrom(configurations.getByName("testImplementation"))
}

// Dependencies are managed with Gradle version catalog - read more: https://docs.gradle.org/current/userguide/version_catalogs.html
dependencies {
    testImplementation("junit:junit:4.13.2")
    testImplementation(platform("com.fasterxml.jackson:jackson-bom:2.23.1"))
    testImplementation(platform("tools.jackson:jackson-bom:3.3.1"))
    testImplementation(platform("io.opentelemetry:opentelemetry-bom:1.69.0"))

    add("integrationTestImplementation", "org.junit.jupiter:junit-jupiter:6.1.3")
    // The custom integrationTest source set needs Kotlin stdlib explicitly; do not rely on
    // an unrelated library such as kotlinx-coroutines to pull it in transitively.
    add("integrationTestImplementation", kotlin("stdlib"))
    // Starter 263's host test JVM initializes CommonScope/EventsBus before the IDE process.
    // The framework excludes IDE-provided coroutines from its own executable graph, so keep
    // this explicit harness prerequisite; without it CommonScope fails on SupervisorKt.
    add("integrationTestImplementation", "org.jetbrains.kotlinx:kotlinx-coroutines-core-jvm:1.11.0")
    // Real Database Tools E2E fixture only. The H2 driver is copied into Starter's isolated
    // IDE config and registered as a local Database Tools driver; it is never shipped.
    add("integrationTestImplementation", "com.h2database:h2:2.5.252")
    // SQLite reproduces #238 against the actual JetBrains SQLite metadata adapter.
    // The default Xerial JAR includes desktop native libraries and is copied only to Starter config.
    add("integrationTestImplementation", "org.xerial:sqlite-jdbc:3.55.0.0")

    // Security-align only the process-level Starter/E2E tooling graph. These are not plugin
    // runtime dependencies; remove the constraints when JetBrains' Starter graph carries
    // equivalent-or-newer fixed versions natively.
    add("integrationTestImplementation", platform("io.netty:netty-bom:4.2.22.Final"))
    add("integrationTestImplementation", platform("com.fasterxml.jackson:jackson-bom:2.23.1"))
    add("integrationTestImplementation", platform("tools.jackson:jackson-bom:3.3.1"))
    add("integrationTestImplementation", platform("io.opentelemetry:opentelemetry-bom:1.69.0"))
    constraints {
        add("integrationTestImplementation", "org.bouncycastle:bcprov-jdk18on:1.87") {
            because("Starter tooling currently resolves a security-affected 1.84")
        }
        add("integrationTestImplementation", "org.bouncycastle:bcpkix-jdk18on:1.87") {
            because("keep Bouncy Castle Starter tooling modules version-aligned")
        }
        add("integrationTestImplementation", "org.bouncycastle:bcutil-jdk18on:1.87") {
            because("keep Bouncy Castle Starter tooling modules version-aligned")
        }
        add("integrationTestImplementation", "at.yawk.lz4:lz4-java:1.16.0") {
            because("1.11.3 includes the security fixes released in 1.11.2")
        }
        add("integrationTestImplementation", "org.jsoup:jsoup:1.24.1") {
            because("1.23.2 contains the XmlTreeBuilder resource-consumption fix commit 862ba2f")
        }
    }

    // IntelliJ Platform Gradle Plugin Dependencies Extension - read more: https://plugins.jetbrains.com/docs/intellij/tools-intellij-platform-gradle-plugin-dependencies-extension.html
    intellijPlatform {
        // Resolve an explicit released verifier, not implicit latest metadata.
        pluginVerifier("1.411")

        // Compile and run the IntelliJ unit-test framework on released IDEA 2026.3.
        // The 262 minimum remains an independent binary/Starter compatibility claim,
        // never inferred from this newer SDK or the bundled DatabaseTools API.
        intellijIdea("2026.3")

        bundledPlugins("com.intellij.database")

        testFramework(TestFrameworkType.Platform)
        testFramework(
            TestFrameworkType.Starter,
            configurationName = "integrationTestImplementation",
        )
    }
}

// IJPGP's executable resolver requires exactly one file. The all-classifier
// verifier is self-contained; resolving its POM transitives is not a CLI classpath.
configurations.named("intellijPluginVerifier") {
    isTransitive = false
}

val starterRuntimeArtifacts = configurations.named("integrationTestRuntimeClasspath").map {
    it.incoming.files
}

tasks.register("resolveStarterRuntimeClasspath") {
    group = "verification"
    description = "Strictly resolve the Starter runtime graph and artifacts without launching an IDE."
    inputs.files(starterRuntimeArtifacts).withPropertyName("starterRuntimeClasspath")
    doLast {
        val artifactCount = inputs.files.files.size
        check(artifactCount > 0) { "Starter runtime classpath has no resolved artifacts" }
        logger.lifecycle("Resolved Starter runtime: ${artifactCount} files")
    }
}

val verifyStarterSecurityGraph = tasks.register("verifyStarterSecurityGraph") {
    group = "verification"
    description = "Fail if the executable Starter/E2E runtime resolves security-stale tooling dependencies."
    // This proof intentionally resolves a live Gradle configuration during task execution.
    // Gradle recommends explicitly opting such tasks out of configuration-cache storage
    // rather than hiding serialization problems with configuration-cache warning mode.
    notCompatibleWithConfigurationCache(
        "Resolves integrationTestRuntimeClasspath at execution time for security evidence",
    )

    doLast {
        val declared = configurations.getByName("integrationTestImplementation")
        fun dependencyVersion(group: String, name: String): String =
            declared.dependencies
                .firstOrNull { it.group == group && it.name == name }
                ?.version
                ?: throw GradleException("Missing declared dependency version for $group:$name")
        fun constraintVersion(group: String, name: String): String =
            declared.dependencyConstraints
                .firstOrNull { it.group == group && it.name == name }
                ?.version
                ?: throw GradleException("Missing declared dependency constraint for $group:$name")

        // Keep dependency declarations as the single source of truth. Dependabot updates
        // those declarations; this evidence task verifies the resolved graph against them
        // instead of duplicating current versions in a second hard-coded map.
        val jackson2Version = dependencyVersion("com.fasterxml.jackson", "jackson-bom")
        val jackson3Version = dependencyVersion("tools.jackson", "jackson-bom")
        val nettyVersion = dependencyVersion("io.netty", "netty-bom")
        val expected = mapOf(
            "org.jsoup:jsoup" to constraintVersion("org.jsoup", "jsoup"),
            "com.fasterxml.jackson.core:jackson-core" to jackson2Version,
            "com.fasterxml.jackson.core:jackson-databind" to jackson2Version,
            "tools.jackson.core:jackson-core" to jackson3Version,
            "tools.jackson.core:jackson-databind" to jackson3Version,
            "io.netty:netty-handler" to nettyVersion,
            "io.netty:netty-codec-compression" to nettyVersion,
            "org.bouncycastle:bcprov-jdk18on" to constraintVersion("org.bouncycastle", "bcprov-jdk18on"),
            "org.bouncycastle:bcpkix-jdk18on" to constraintVersion("org.bouncycastle", "bcpkix-jdk18on"),
            "org.bouncycastle:bcutil-jdk18on" to constraintVersion("org.bouncycastle", "bcutil-jdk18on"),
            "at.yawk.lz4:lz4-java" to constraintVersion("at.yawk.lz4", "lz4-java"),
        )
        val resolved = configurations.getByName("integrationTestRuntimeClasspath")
            .incoming.resolutionResult.allComponents
            .mapNotNull { component ->
                component.moduleVersion?.let { id -> "${id.group}:${id.name}" to id.version }
            }
            .toMap()

        expected.forEach { (module, version) ->
            val actual = resolved[module]
                ?: throw GradleException("Starter security graph is missing expected module $module")
            if (actual != version) {
                throw GradleException(
                    "Starter security graph drift for $module: expected $version, resolved $actual",
                )
            }
        }
    }
}

intellijPlatformTesting.testIdeUi.register("integrationTest") {
    task {
        val integrationTestSourceSet = sourceSets.getByName("integrationTest")
        testClassesDirs = integrationTestSourceSet.output.classesDirs
        classpath = integrationTestSourceSet.runtimeClasspath
        javaLauncher = javaToolchains.launcherFor {
            languageVersion.set(JavaLanguageVersion.of(resolvedBuildJava))
        }
        // Starter 263 touches JDK-internal BasicFileAttributesHolder while unpacking the IDE.
        jvmArgs("--add-exports=java.base/sun.nio.fs=ALL-UNNAMED")
        // TestIdeUiTask supplies path.to.build.plugin from its buildPlugin archiveFile.
        // Do not replace it with prepareSandbox: this E2E must install the packaged ZIP.
        systemProperty("erdmaid.e2e.expectedPluginVersion", resolvedPluginVersion.get())
        dependsOn(tasks.buildPlugin, verifyStarterSecurityGraph)
        useJUnitPlatform()
        testLogging {
            events("passed", "failed")
            showStandardStreams = true
        }
    }
}

// Realize the integrationTest task during configuration. Its registration
// lazily adds the IntelliJ Platform Starter test-framework dependency to
// integrationTestImplementation; if that first happens during execution
// (Kover artifact generation discovers test tasks), Gradle rejects mutating
// the configuration after integrationTestCompileClasspath was resolved.
tasks.named("integrationTest").get()

// Keep the ordinary required Test gate headless, but require the live-process
// test sources to compile so Starter/Driver API drift cannot silently rot.
tasks.named("check") {
    dependsOn("compileIntegrationTestKotlin", verifyStarterSecurityGraph, verifyPluginBytecodeTarget)
}

// Configure IntelliJ Platform Gradle Plugin - read more: https://plugins.jetbrains.com/docs/intellij/tools-intellij-platform-gradle-plugin-extension.html
intellijPlatform {
    pluginConfiguration {
        // Extract the <!-- Plugin description --> section from README.md and provide for the plugin's manifest
        description = providers.fileContents(layout.projectDirectory.file("README.md")).asText.map {
            val start = "<!-- Plugin description -->"
            val end = "<!-- Plugin description end -->"

            with(it.lines()) {
                if (!containsAll(listOf(start, end))) {
                    throw GradleException("Plugin description section not found in README.md:\n$start ... $end")
                }
                subList(indexOf(start) + 1, indexOf(end)).joinToString("\n").let(::markdownToHTML)
            }
        }

        val changelog = project.changelog // local variable for configuration cache compatibility
        // Get the latest available change notes from the changelog file
        changeNotes = resolvedPluginVersion.map { pluginVersion ->
            with(changelog) {
                renderItem(
                    (getOrNull(pluginVersion) ?: getUnreleased())
                        .withHeader(false)
                        .withEmptySections(false),
                    Changelog.OutputType.HTML,
                )
            }
        }

        // The compile/test SDK is 2026.3, but the declared load baseline remains
        // 2026.2 because retained verifier evidence proves compatibility on 262.
        // IJPGP otherwise derives since/until from the selected 263 SDK.
        ideaVersion {
            sinceBuild = "262"
            untilBuild = provider { null }
        }
    }

    // IJPGP-owned verifier targets are declared explicitly and independently.
    // Verify the retained 262 runtime line as well as the new 263 compile baseline;
    // a newer compile SDK does not establish backward binary compatibility.
    //
    // IJPGP 2.20.1 resolves DataGrip 2026.3 via the corrected DG release
    // catalog -> DB platform mapping. Keep the standalone, checksum-verified
    // DataGrip 2026.2.5 gate as independent older-host binary evidence.
    // Both paths verify the same packaged plugin artifact in the required CI job.
    pluginVerification {
        ides {
            create(IntelliJPlatformType.IntellijIdea, "2026.2.2")
            create(IntelliJPlatformType.IntellijIdea, "2026.3")
            create(IntelliJPlatformType.DataGrip, "2026.3")
        }
    }

    signing {
        certificateChain = providers.environmentVariable("CERTIFICATE_CHAIN")
        privateKey = providers.environmentVariable("PRIVATE_KEY")
        password = providers.environmentVariable("PRIVATE_KEY_PASSWORD")
    }

    publishing {
        token = providers.environmentVariable("PUBLISH_TOKEN")
        channels = listOf("default")
    }
}

// Configure Gradle Changelog Plugin - read more: https://github.com/JetBrains/gradle-changelog-plugin
changelog {
    groups.empty()
    repositoryUrl = providers.gradleProperty("pluginRepositoryUrl")
    versionPrefix = ""
}

tasks {
    // Apache-2.0 object-form distribution must carry the license text. Keep one
    // canonical root LICENSE and copy it into the plugin JAR at build time so
    // Marketplace/local-install ZIPs cannot drift from repository licensing.
    processResources {
        from(rootProject.file("LICENSE")) {
            into("META-INF")
        }
    }

    publishPlugin {
        dependsOn(patchChangelog)
    }
}

// Configure Kover coverage reporting (parity with MarkFlow/zMyBatis).
// Informational only: codecov.yml sets no coverage gate.
kover {
    currentProject {
        sources {
            // integrationTest is the Starter/Driver E2E harness, not production
            // code. Excluding it also keeps Kover artifact generation from
            // resolving its compile classpath (which conflicts with the lazy
            // IntelliJ Platform test-framework dependency registration).
            excludedSourceSets.add("integrationTest")
        }
        instrumentation {
            // Starter/Driver is an explicit real-IDE acceptance gate. Keep Kover's onCheck report
            // from pulling the expensive integrationTest task into ordinary check/build execution.
            disabledForTestTasks.add("integrationTest")
        }
    }
    reports {
        total {
            xml {
                onCheck = true
            }
        }
    }
}
