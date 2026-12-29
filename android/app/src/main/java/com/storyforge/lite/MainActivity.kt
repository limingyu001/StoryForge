package com.storyforge.lite

import android.Manifest
import android.annotation.SuppressLint
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import androidx.lifecycle.lifecycleScope
import com.storyforge.lite.render.WorkbenchPreviewController
import com.storyforge.lite.server.LocalServerManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * P1 shell: waits for the process-scoped loopback Ktor server, then loads its one-time bootstrap
 * URL. A process restart always creates a new port and token; old WebView state is never restored.
 */
class MainActivity : ComponentActivity() {
    private lateinit var root: FrameLayout
    private lateinit var loadingView: LinearLayout
    private lateinit var loadingText: TextView
    private lateinit var errorView: LinearLayout
    private lateinit var errorText: TextView
    private var webView: WebView? = null
    private var fileChooserCallback: ValueCallback<Array<Uri>>? = null
    private lateinit var previewController: WorkbenchPreviewController

    @Volatile
    private var activeBootstrapUrl: String? = null

    private val notificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { }

    private val mediaPicker = registerForActivityResult(
        ActivityResultContracts.PickMultipleVisualMedia(10),
    ) { uris ->
        val callback = fileChooserCallback
        fileChooserCallback = null
        callback?.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (BuildConfig.DEBUG) {
            WebView.setWebContentsDebuggingEnabled(true)
        }
        root = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0F1115"))
        }
        loadingView = buildLoadingView()
        errorView = buildErrorView()
        root.addView(loadingView)
        root.addView(errorView)
        setContentView(root)

        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout(),
            )
            view.updatePadding(left = bars.left, top = bars.top, right = bars.right, bottom = bars.bottom)
            insets
        }

        previewController = WorkbenchPreviewController(this, root, (application as StoryForgeApp).container)

        onBackPressedDispatcher.addCallback(
            this,
            object : OnBackPressedCallback(true) {
                override fun handleOnBackPressed() {
                    val current = webView
                    if (current != null && current.canGoBack()) {
                        current.goBack()
                    } else {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                    }
                }
            },
        )

        requestNotificationPermissionOnce()
        loadServerAndPage()
    }

    /** Ask once so the analysis foreground-service notification is visible on Android 13+. */
    private fun requestNotificationPermissionOnce() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val prefs = getSharedPreferences("sf_prefs", MODE_PRIVATE)
        if (prefs.getBoolean("notif_asked", false)) return
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) return
        prefs.edit().putBoolean("notif_asked", true).apply()
        runCatching { notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS) }
    }

    override fun onResume() {
        super.onResume()
        val app = application as StoryForgeApp
        app.container.serverManager.onResume()
        if (activeBootstrapUrl != null && webView != null && errorView.visibility != View.VISIBLE) {
            webView?.evaluateJavascript(
                "window.dispatchEvent(new CustomEvent('storyforge:resume'))",
                null,
            )
        }
    }

    override fun onStop() {
        if (::previewController.isInitialized) previewController.onStop()
        super.onStop()
    }

    override fun onDestroy() {
        if (::previewController.isInitialized) previewController.destroy()
        fileChooserCallback?.onReceiveValue(null)
        fileChooserCallback = null
        val current = webView
        webView = null
        if (current != null) {
            runCatching { (current.parent as? ViewGroup)?.removeView(current) }
            runCatching { current.destroy() }
        }
        super.onDestroy()
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun ensureWebView(): WebView {
        webView?.let { return it }
        val view = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0F1115"))
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                allowFileAccess = false
                allowContentAccess = false
                mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                cacheMode = WebSettings.LOAD_DEFAULT
                mediaPlaybackRequiresUserGesture = false
                builtInZoomControls = false
                displayZoomControls = false
                setSupportMultipleWindows(false)
                javaScriptCanOpenWindowsAutomatically = false
            }
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                    val url = request?.url ?: return true
                    return !(url.scheme == "http" && url.host == "127.0.0.1")
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    if (view === webView && url != null && url.startsWith("http://127.0.0.1:")) {
                        showContent()
                    }
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?,
                ) {
                    if (view === webView && request?.isForMainFrame == true) {
                        val description = error?.description?.toString().orEmpty().ifBlank { "网络错误" }
                        showError("页面加载失败：" + description)
                    }
                }

                override fun onRenderProcessGone(view: WebView?, detail: android.webkit.RenderProcessGoneDetail?): Boolean {
                    if (view === webView) {
                        root.post { recreateWebViewAfterRendererGone() }
                    }
                    return true
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onShowFileChooser(
                    webView: WebView?,
                    filePathCallback: ValueCallback<Array<Uri>>?,
                    fileChooserParams: FileChooserParams?,
                ): Boolean {
                    fileChooserCallback?.onReceiveValue(null)
                    fileChooserCallback = filePathCallback
                    return try {
                        mediaPicker.launch(
                            PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo),
                        )
                        true
                    } catch (_: Exception) {
                        fileChooserCallback = null
                        false
                    }
                }
            }
        }
        view.addJavascriptInterface(NativeBridge(this@MainActivity), "SFNative")
        root.addView(
            view,
            0,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            ),
        )
        webView = view
        return view
    }

    private fun loadServerAndPage() {
        showLoading("正在启动本地服务…")
        val container = (application as StoryForgeApp).container
        lifecycleScope.launch {
            val state = withContext(Dispatchers.IO) {
                container.serverManager.awaitReady(15_000)
            }
            when (state) {
                is LocalServerManager.State.Ready -> {
                    activeBootstrapUrl = state.bootstrapUrl
                    showLoading("正在加载页面…")
                    ensureWebView().loadUrl(state.bootstrapUrl)
                }
                is LocalServerManager.State.Failed -> showError(state.message)
                else -> showError("本地服务启动超时，请点击重试")
            }
        }
    }

    /** Minimal JS bridge for launching native preview/self-check screens; only local origin pages are loaded. */
    inner class NativeBridge(private val activity: MainActivity) {
        @JavascriptInterface
        fun openPreview(projectId: String, bgmEnabled: Boolean) {
            if (projectId.isBlank() || projectId.length > 64) return
            activity.runOnUiThread {
                runCatching {
                    activity.startActivity(
                        com.storyforge.lite.render.PreviewActivity.previewIntent(activity, projectId, bgmEnabled),
                    )
                }
            }
        }

        @JavascriptInterface
        fun openSelfCheck() {
            activity.runOnUiThread {
                runCatching { activity.startActivity(com.storyforge.lite.render.PreviewActivity.checkIntent(activity)) }
            }
        }

        // --- P5 embedded workbench preview probe bridge -------------------------------------

        @JavascriptInterface
        fun attachPreview(projectId: String, draftId: String, startPositionMs: Long, left: Double, top: Double, width: Double, height: Double) {
            if (projectId.isBlank() || projectId.length > 64) return
            if (!left.isFinite() || !top.isFinite() || !width.isFinite() || !height.isFinite()) return
            activity.previewController.attachPreview(projectId, draftId, startPositionMs, left, top, width, height)
        }

        @JavascriptInterface
        fun updatePreviewRect(left: Double, top: Double, width: Double, height: Double) {
            if (!left.isFinite() || !top.isFinite() || !width.isFinite() || !height.isFinite()) return
            activity.previewController.updatePreviewRect(left, top, width, height)
        }

        @JavascriptInterface
        fun detachPreview() {
            activity.previewController.detachPreview()
        }

        @JavascriptInterface
        fun previewPlay() {
            activity.previewController.play()
        }

        @JavascriptInterface
        fun previewPause() {
            activity.previewController.pause()
        }

        @JavascriptInterface
        fun previewSeek(positionMs: Long) {
            activity.previewController.seekTo(positionMs)
        }

        @JavascriptInterface
        fun previewSetScrubbing(enabled: Boolean) {
            activity.previewController.setScrubbing(enabled)
        }

        @JavascriptInterface
        fun previewRebuild(projectId: String, draftId: String, startPositionMs: Long) {
            if (projectId.isBlank() || projectId.length > 64) return
            activity.previewController.rebuild(projectId, draftId, startPositionMs)
        }

        @JavascriptInterface
        fun previewGetState(): String = activity.previewController.getState()

        @JavascriptInterface
        fun setPreviewTransformGestures(enabled: Boolean) {
            activity.previewController.setTransformGestures(enabled)
        }

        // --- P14 render share / save bridge ------------------------------------------------

        private fun renderFile(projectId: String, renderId: String): java.io.File? {
            if (projectId.isBlank() || projectId.length > 64) return null
            if (!Regex("^rnd_[a-f0-9]{12}$").matches(renderId)) return null
            val container = (activity.application as StoryForgeApp).container
            return container.renderManager.renderFilePath(projectId, renderId)
        }

        @JavascriptInterface
        fun shareRender(projectId: String, renderId: String): String {
            val file = renderFile(projectId, renderId) ?: return "成片不存在或尚未导出完成"
            activity.runOnUiThread {
                val result = com.storyforge.lite.render.RenderFileSharer.share(activity, file)
                if (result != "ok") {
                    android.widget.Toast.makeText(activity, result, android.widget.Toast.LENGTH_SHORT).show()
                }
            }
            return "ok"
        }

        @JavascriptInterface
        fun saveRenderToGallery(projectId: String, renderId: String): String {
            val file = renderFile(projectId, renderId) ?: return "成片不存在或尚未导出完成"
            val result = com.storyforge.lite.render.RenderFileSharer.saveToGallery(
                activity,
                file,
                "StoryForge_" + renderId + ".mp4",
            )
            return result
        }
    }

    /** Dispatches a P11 preview transform gesture (detail JSON) to the workbench page. */
    internal fun dispatchPreviewTransformEvent(detailJson: String) {
        val script = "window.dispatchEvent(new CustomEvent('sf-preview-transform',{detail:$detailJson}));"
        webView?.evaluateJavascript(script, null)
    }

    private fun retryServer() {
        showLoading("正在重启本地服务…")
        val container = (application as StoryForgeApp).container
        lifecycleScope.launch {
            val state = withContext(Dispatchers.IO) {
                container.serverManager.restart()
                container.serverManager.awaitReady(15_000)
            }
            when (state) {
                is LocalServerManager.State.Ready -> {
                    activeBootstrapUrl = state.bootstrapUrl
                    showLoading("正在加载页面…")
                    ensureWebView().loadUrl(state.bootstrapUrl)
                }
                is LocalServerManager.State.Failed -> showError(state.message)
                else -> showError("本地服务启动超时，请点击重试")
            }
        }
    }

    private fun recreateWebViewAfterRendererGone() {
        if (::previewController.isInitialized) previewController.detachPreview()
        val old = webView
        webView = null
        if (old != null) {
            runCatching { (old.parent as? ViewGroup)?.removeView(old) }
            runCatching { old.destroy() }
        }
        val bootstrap = activeBootstrapUrl
        if (bootstrap != null) {
            showLoading("正在恢复页面…")
            ensureWebView().loadUrl(bootstrap)
        } else {
            loadServerAndPage()
        }
    }

    private fun showLoading(message: String) {
        loadingText.text = message
        loadingView.visibility = View.VISIBLE
        errorView.visibility = View.GONE
        webView?.visibility = View.INVISIBLE
    }

    private fun showError(message: String) {
        errorText.text = message
        errorView.visibility = View.VISIBLE
        loadingView.visibility = View.GONE
        webView?.visibility = View.INVISIBLE
    }

    private fun showContent() {
        loadingView.visibility = View.GONE
        errorView.visibility = View.GONE
        webView?.visibility = View.VISIBLE
    }

    private fun buildLoadingView(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        setBackgroundColor(Color.parseColor("#0F1115"))
        layoutParams = FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT,
        )
        addView(ProgressBar(this@MainActivity).apply {
            isIndeterminate = true
            layoutParams = LinearLayout.LayoutParams(dp(36), dp(36))
        })
        loadingText = TextView(this@MainActivity).apply {
            setTextColor(Color.parseColor("#B8B4AA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            gravity = Gravity.CENTER
            text = "正在启动本地服务…"
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(16) }
        }
        addView(loadingText)
    }

    private fun buildErrorView(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        setPadding(dp(28), dp(28), dp(28), dp(28))
        setBackgroundColor(Color.parseColor("#0F1115"))
        visibility = View.GONE
        layoutParams = FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT,
        )
        addView(TextView(this@MainActivity).apply {
            setTextColor(Color.parseColor("#F4F1EA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 20f)
            setTypeface(typeface, Typeface.BOLD)
            gravity = Gravity.CENTER
            text = "页面没有启动"
        })
        errorText = TextView(this@MainActivity).apply {
            setTextColor(Color.parseColor("#B8B4AA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            gravity = Gravity.CENTER
            setLineSpacing(dp(4).toFloat(), 1f)
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(12) }
        }
        addView(errorText)
        addView(Button(this@MainActivity).apply {
            text = "重试"
            isAllCaps = false
            setTextColor(Color.parseColor("#0F1115"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setTypeface(typeface, Typeface.BOLD)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(14).toFloat()
                setColor(Color.parseColor("#E8B05C"))
            }
            setPadding(dp(28), dp(10), dp(28), dp(10))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(22) }
            setOnClickListener { retryServer() }
        })
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()
}
