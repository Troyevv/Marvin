plugins {
    id("com.android.application") version "8.9.2"
    id("org.jetbrains.kotlin.android") version "2.1.20"
}

android {
    sourceSets["main"].java.srcDir("../shared")
    namespace = "dev.marvin.lab"
    compileSdk = 35
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    defaultConfig {
        applicationId = "dev.marvin.lab"
        minSdk = 35
        targetSdk = 35
        versionCode = 1
        versionName = "0.1-lab"
    }
}

dependencies {
    implementation("com.google.zxing:core:3.5.3")
}
