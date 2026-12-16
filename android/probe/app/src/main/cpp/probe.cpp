#include <android/api-level.h>
#include <jni.h>
#ifndef __aarch64__
#error "Expected arm64-v8a"
#endif
extern "C" JNIEXPORT jint JNICALL Java_com_spacewar_test_MainActivity_probe(JNIEnv*, jobject) {
    return android_get_device_api_level();
}
