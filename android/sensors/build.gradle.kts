plugins {
    id("com.android.application") version "8.9.2"
    id("org.jetbrains.kotlin.android") version "2.1.20"
}

android {
    namespace = "dev.marvin.sensors"
    compileSdk = 35
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    defaultConfig {
        applicationId = "dev.marvin.sensors"
        minSdk = 29
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
        manifestPlaceholders["host"] = "dev.marvin.app"
    }
    buildTypes {
        create("home") {
            initWith(getByName("release"))
            applicationIdSuffix = ".debug"
            isDebuggable = false
            signingConfig = signingConfigs.getByName("debug")
            manifestPlaceholders["host"] = "dev.marvin.app.debug"
        }
        debug {
            applicationIdSuffix = ".debug"
            manifestPlaceholders["host"] = "dev.marvin.app.debug"
        }
    }
    sourceSets["main"].aidl.srcDir("../module-api")
    buildFeatures { aidl = true }
}
