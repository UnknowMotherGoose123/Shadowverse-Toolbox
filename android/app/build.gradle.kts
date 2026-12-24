import java.util.Properties

plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// 正式版签名：密钥和密码放在仓库外，不提交到 Git：环境变量 SVTOOLBOX_SIGNING 指定，默认是下面这个位置。
// 文件内容：storeFile=…jks 路径  storePassword=…  keyAlias=…  keyPassword=…
val signingProps = Properties().apply {
    val f = file(System.getenv("SVTOOLBOX_SIGNING") ?: "E:/AndroidDev/keystore/signing.properties")
    if (f.isFile) f.inputStream().use { load(it) }
}

android {
    namespace = "io.github.svtoolbox"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.svtoolbox"
        minSdk = 24
        targetSdk = 36
        versionCode = 43
        versionName = "2.7.3"         // 和电脑版工具箱同一个版本号
        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildFeatures {
        aidl = true
        buildConfig = true
    }

    signingConfigs {
        if (signingProps.getProperty("storeFile") != null) {
            create("release") {
                storeFile = file(signingProps.getProperty("storeFile"))
                storePassword = signingProps.getProperty("storePassword")
                keyAlias = signingProps.getProperty("keyAlias")
                keyPassword = signingProps.getProperty("keyPassword")
            }
        }
    }

    // 两个 App 共用一套代码：toolbox = 影之诗工具箱；export = 影之诗数据导出（扫描并打包怀旧服等的数据）
    flavorDimensions += "app"
    productFlavors {
        create("toolbox") {
            dimension = "app"
        }
        create("export") {
            dimension = "app"
            applicationIdSuffix = ".export"
            versionNameSuffix = "-export"
        }
    }

    buildTypes {
        getByName("release") {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }

    // 贴图编解码本地库 libsvtex.so（ASTC / ETC 等），Python 用 ctypes 调用
    ndkVersion = "29.0.14206865"
    externalNativeBuild {
        cmake {
            path = file("../native/CMakeLists.txt")
            version = "3.31.6"
        }
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true      // 本地库解压到磁盘（Python 用 ctypes 加载自编译的库要用到）
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

// 电脑版的处理代码（svwb_skinswap）原样带进 App，和 src/main/python 一起打包
val syncPcCode by tasks.registering(Sync::class) {
    from("../../svwb_skinswap") {
        include("**/*.py")                      // 子包（classic/、hotfix/ 等，2026-12-21 拆分）里的也要
        exclude("**/__pycache__/**")
        exclude("native/**")
        include("web/**")
        include("data/classic_bg.zip")
        include("data/classic_pfx.zip")
        include("data/classic_frames.zip")
        include("data/classic_frames_add.zip")   // 附加一代边框（路西法 1530，2026-12-13）
        include("data/classic_evo_voice.zip")   // 双形态语音的进化形态（圣辉女剑士，2026-12-08）
        // data/xstyles.zip（国际服联动风格）不带：手机版 2.5.3 起不提供联动风格
        include("data/wb_fx.zip")
        include("data/packed_codebooks_aoTuV_603.bin")
        include("data/native_master/**")      // 各服原版主数据（游戏里那份被别的 Mod 改过时用）
    }
    into(layout.buildDirectory.dir("pysrc/svwb_skinswap"))
}
tasks.named("preBuild") { dependsOn(syncPcCode) }
tasks.matching { it.name.endsWith("PythonSources") }.configureEach { dependsOn(syncPcCode) }

chaquopy {
    sourceSets {
        getByName("main") {
            srcDir(layout.buildDirectory.dir("pysrc"))
            srcDir("../pyvendor")          // 纯 Python 版 UnityPy（PyPI 上的新版只有带本地加速模块的包）
        }
    }
    defaultConfig {
        version = "3.13"
        extractPackages("svwb_skinswap")    // server.py 按文件路径读 web/ 下的网页，要解压到磁盘
        // 编译 Python 代码用的 Python 3.13：环境变量 SVTOOLBOX_PYTHON 指定；没指定时用作者电脑上的位置，
        // 那里也没有就不写，由 Chaquopy 自己找（系统里装了 3.13 就行）
        val py = System.getenv("SVTOOLBOX_PYTHON") ?: "E:/AndroidDev/python313/python.exe"
        if (System.getenv("SVTOOLBOX_PYTHON") != null || file(py).isFile) buildPython(py)
        pip {
            // 不让 pip 自动装依赖：UnityPy 依赖的几个贴图本地库没有安卓版，由 src/main/python 里的兼容模块代替
            options("--no-deps")
            // 版本都写死（和 2.6.8 安装包里的一样）：不写的话每次编译装到的可能不同。升级后要在真机上试
            install("attrs==26.1.0")
            install("fsspec==2026.9.0")
            install("brotli==1.1.0")
            install("lz4==4.3.3")
            install("pillow==11.0.0")
            install("numpy==1.26.2")
            install("chaquopy-openblas==0.2.20")    // numpy 的本地依赖（--no-deps 不会自动装；缺了手机上一导入 numpy 就报
            install("chaquopy-libcxx==180000")      // 「_multiarray_umath.so … namespace clns-…」，一代主战者全部失败）
            install("chaquopy-libgfortran==4.9") // openblas 自己依赖 libgfortran.so.3；缺了 openblas 加载失败，报「libopenblas.so not found」（12-06 v2.4.0 手机版启动就失败）
            install("chaquopy-libjpeg==1.5.3")     // pillow 的本地依赖（加了 --no-deps 要手动列出）
            install("chaquopy-freetype==2.9.1")
        }
    }
}

dependencies {
    implementation("dev.rikka.shizuku:api:13.1.5")
    implementation("dev.rikka.shizuku:provider:13.1.5")
}
