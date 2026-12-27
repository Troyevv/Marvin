plugins {
    id("com.android.application") version "8.9.2"
    id("org.jetbrains.kotlin.android") version "2.1.20"
    id("org.jetbrains.kotlin.plugin.compose") version "2.1.20"
}

android {
    // Desktop and Android use the very same complete resident and scene packs.
    sourceSets["main"].assets.srcDir("../../src/marvin/ui/pets/assets")
    sourceSets["main"].java.srcDir("../shared")
    namespace = "dev.marvin.app"
    compileSdk = 35
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    defaultConfig {
        applicationId = "dev.marvin.app"
        minSdk = 29
        targetSdk = 35
        testInstrumentationRunner = "dev.marvin.app.UpdateTest"
        versionCode = 16
        versionName = "0.11.0"
    }
    buildTypes {
        debug { applicationIdSuffix = ".debug" }
        create("home") {
            // Keep the installed preview's package and local certificate on upgrade.
            initWith(getByName("release"))
            applicationIdSuffix = ".debug"
            isDebuggable = false
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += "release"
        }
    }
    sourceSets["main"].aidl.srcDir("../module-api")
    buildFeatures {
        compose = true
        buildConfig = true
        aidl = true
    }
}

// Exercise a lower installed version only on the isolated CI emulator.
androidComponents.onVariants(androidComponents.selector().withBuildType("debug")) { variant ->
    if (providers.gradleProperty("updateTest").isPresent) {
        variant.outputs.forEach { it.versionCode.set(2) }
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.04.01"))
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.compose.material3:material3")
    implementation("com.google.zxing:core:3.5.3")
}
