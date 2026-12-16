package com.spacewar.test

class MainActivity : android.app.Activity() {
    private external fun probe(): Int
    override fun onCreate(state: android.os.Bundle?) {
        super.onCreate(state)
        System.loadLibrary("spacewarprobe")
        val version = probe()
        check(version >= 29)
        setContentView(android.widget.TextView(this).apply { text = "ARM64 JNI: API $version" })
    }
}
