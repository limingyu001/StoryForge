# StoryForge Lite R8 keep rules

# WebView JS bridge: called reflectively from the web page (@JavascriptInterface).
-keepclassmembers class * {
    @android.webkit.JavascriptInterface <methods>;
}
-keep class com.storyforge.lite.MainActivity$NativeBridge { *; }

# ONNX Runtime JNI: native code resolves these Java classes by name.
-keep class ai.onnxruntime.** { *; }
-keepclasseswithmembernames class * {
    native <methods>;
}

# Optional / unused transports pulled in by Ktor.
-dontwarn io.ktor.**
-dontwarn org.slf4j.**
-dontwarn org.conscrypt.**
-dontwarn org.openjsse.**
-dontwarn org.eclipse.jetty.**
-dontwarn com.oracle.**
