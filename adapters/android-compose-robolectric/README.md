# Android Compose + Robolectric Adapter

This adapter enables **zero-emulator, hardware-accelerated UI screenshot diffs and semantics checks** for Android Jetpack Compose projects using Robolectric on standard JVM/Linux GitHub Actions runners (no KVM or GPU required).

> **JDK Requirement:** TinyTeam's `reusable-ci.yml` runs on **JDK 21** (required by Gradle 9 and `foojay-resolver-convention`). Locally on macOS, if `JAVA_HOME` is unset, point it to Android Studio's bundled JDK (`JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"`).

## Requirements in Your Android `:app/build.gradle.kts`
```kotlin
android {
    testOptions {
        unitTests {
            isIncludeAndroidResources = true
            all {
                it.systemProperties["robolectric.pixelCopyRenderMode"] = "hardware"
                val record = providers.gradleProperty("recordSnapshots").orElse("false").get()
                it.systemProperties["tinyteam.recordSnapshots"] = record
            }
        }
    }
}
```

## Recording vs. Verifying Golden Screenshots
- **Record / update goldens intentionally:**
  ```bash
  ./gradlew testDebugUnitTest -PrecordSnapshots=true --no-daemon
  ```
- **Verify against goldens & emit Before|After|Diff composites:**
  ```bash
  ./gradlew testDebugUnitTest --no-daemon
  python3 scripts/visual_diff.py \
    --golden app/src/test/snapshots \
    --actual app/build/outputs/snapshots \
    --out app/build/reports/ui-diffs
  ```
