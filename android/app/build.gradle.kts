plugins {
    id("com.android.application")
}

android {
    namespace = "io.github.j_zero.kramkiste"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.j_zero.kramkiste"
        minSdk = 29          // Android 10: photos and PDFs go through MediaStore, no storage permission needed
        targetSdk = 36
        versionCode = 3
        versionName = "0.2.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
dependencies {
    // Google's code scanner: a ready-made scan screen, needs no camera permission and no https.
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
}
