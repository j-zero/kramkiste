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
        versionCode = 1
        versionName = "1.0"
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
// No dependencies on purpose: the app is a thin shell around the platform WebView.
