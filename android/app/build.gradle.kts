plugins {
    id("com.android.application") version "8.9.2"
    id("org.jetbrains.kotlin.android") version "2.1.20"
    id("org.jetbrains.kotlin.plugin.compose") version "2.1.20"
}

android {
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
        versionCode = 2
        versionName = "0.2.0-preview"
    }
    buildTypes {
        debug { applicationIdSuffix = ".debug" }
    }
    sourceSets["main"].aidl.srcDir("../module-api")
    buildFeatures {
        compose = true
        aidl = true
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.04.01"))
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.compose.material3:material3")
    implementation("com.google.zxing:core:3.5.3")
}
