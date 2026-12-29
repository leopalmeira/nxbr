package com.nxbr.wallet
import android.app.Activity
import android.Manifest
import android.content.pm.PackageManager
import android.net.Uri
import android.content.Intent
import android.content.ClipData
import android.content.ContentValues
import android.provider.MediaStore
import android.nfc.NfcAdapter
import android.nfc.Tag
import android.nfc.tech.IsoDep
import android.os.Bundle
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.PermissionRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.webkit.WebResourceRequest
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.charset.StandardCharsets
import java.util.concurrent.Executors

class MainActivity : Activity() {
    private lateinit var webView: WebView
    private var nfcAdapter: NfcAdapter? = null
    private var trustedWebHost: String? = null
    private var pendingCameraPermission: PermissionRequest? = null
    private var pendingFileChooser: android.webkit.ValueCallback<Array<Uri>>? = null
    private var pendingCameraOutput: Uri? = null
    private val io = Executors.newSingleThreadExecutor()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        nfcAdapter = NfcAdapter.getDefaultAdapter(this)
        webView = WebView(this)
        webView.settings.javaScriptEnabled = true
        webView.settings.domStorageEnabled = true
        webView.settings.allowFileAccess = false
        webView.settings.allowContentAccess = false
        val url = BuildConfig.NXBR_WEB_URL.trim()
        trustedWebHost = runCatching { android.net.Uri.parse(url).host }.getOrNull()
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                view: WebView?,
                filePathCallback: android.webkit.ValueCallback<Array<Uri>>?,
                fileChooserParams: FileChooserParams?
            ): Boolean {
                // WebView não abre <input type="file"> sem este callback.
                // O atributo capture="environment" do HTML solicita a câmera traseira.
                pendingFileChooser?.onReceiveValue(null)
                pendingFileChooser = filePathCallback
                return try {
                    val params = fileChooserParams
                        ?: throw IllegalStateException("Parâmetros da câmera indisponíveis.")
                    // capture="environment": abre diretamente a câmera traseira.
                    if (params.isCaptureEnabled &&
                        params.acceptTypes.any { it.isBlank() || it.contains("image", ignoreCase = true) }) {
                        val values = ContentValues().apply {
                            put(MediaStore.Images.Media.DISPLAY_NAME, "nxbr-" + System.currentTimeMillis() + ".jpg")
                            put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
                            put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/NXBR")
                        }
                        val output = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
                            ?: throw IllegalStateException("Não foi possível preparar o arquivo da fotografia.")
                        pendingCameraOutput = output
                        val cameraIntent = Intent(MediaStore.ACTION_IMAGE_CAPTURE).apply {
                            putExtra(MediaStore.EXTRA_OUTPUT, output)
                            clipData = ClipData.newUri(contentResolver, "NXBR camera photo", output)
                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
                        }
                        val cameraApps = packageManager.queryIntentActivities(cameraIntent, 0)
                        if (cameraApps.isEmpty()) {
                            // Alguns aparelhos não têm app de câmera padrão registrado.
                            // Nesse caso, abre o seletor do Android em vez de deixar o botão sem resposta.
                            startActivityForResult(params.createIntent(), FILE_CHOOSER_REQUEST_CODE)
                        } else {
                            cameraApps.forEach { info ->
                                grantUriPermission(
                                    info.activityInfo.packageName,
                                    output,
                                    Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                                )
                            }
                            startActivityForResult(cameraIntent, FILE_CHOOSER_REQUEST_CODE)
                        }
                    } else {
                        startActivityForResult(params.createIntent(), FILE_CHOOSER_REQUEST_CODE)
                    }
                    true
                } catch (_: Exception) {
                    pendingCameraOutput?.let { runCatching { contentResolver.delete(it, null, null) } }
                    pendingCameraOutput = null
                    pendingFileChooser?.onReceiveValue(null)
                    pendingFileChooser = null
                    false
                }
            }

            override fun onPermissionRequest(request: PermissionRequest) {
                runOnUiThread {
                    val origin = request.origin
                    val trusted = origin.scheme == "https" && origin.host == trustedWebHost
                    val wantsCamera = request.resources.contains(PermissionRequest.RESOURCE_VIDEO_CAPTURE)
                    if (!trusted || !wantsCamera) { request.deny(); return@runOnUiThread }
                    if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                        request.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
                    } else {
                        pendingCameraPermission = request
                        requestPermissions(arrayOf(Manifest.permission.CAMERA), CAMERA_REQUEST_CODE)
                    }
                }
            }
        }
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val target = request?.url ?: return true
                // Keep the NXBR app inside its trusted HTTPS origin. APK downloads and
                // other external HTTPS destinations must open in Android's browser;
                // silently returning true here used to cancel the GitHub APK redirect.
                if (target.scheme == "https" && target.host == trustedWebHost) return false
                if (target.scheme == "https") {
                    return try {
                        startActivity(Intent(Intent.ACTION_VIEW, target).addCategory(Intent.CATEGORY_BROWSABLE))
                        true
                    } catch (_: Exception) {
                        true
                    }
                }
                // Never hand non-HTTPS links to another application.
                return true
            }
        }
        webView.addJavascriptInterface(NxBrNfcJavascriptBridge(), "NxBrNfcNative")
        setContentView(webView)
        if (url.startsWith("https://")) webView.loadUrl(url) else webView.loadData(
            "<html><meta name='viewport' content='width=device-width,initial-scale=1'><body style='font:16px sans-serif;padding:24px'><h2>NxBr Android</h2><p>Configure nxbrWebUrl com a URL HTTPS da aplicação NxBr ao compilar. Depois de abrir uma vez online, o shell PWA poderá ser usado offline.</p></body></html>",
            "text/html", "UTF-8"
        )
    }

    @Deprecated("Usado pelo retorno do seletor de arquivos do WebView.")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: android.content.Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == FILE_CHOOSER_REQUEST_CODE) {
            val callback = pendingFileChooser
            pendingFileChooser = null
            val cameraUri = pendingCameraOutput
            pendingCameraOutput = null
            val selected = if (resultCode == RESULT_OK) {
                when {
                    cameraUri != null -> arrayOf(cameraUri)
                    data?.data != null -> arrayOf(data.data!!)
                    else -> WebChromeClient.FileChooserParams.parseResult(resultCode, data)
                }
            } else {
                cameraUri?.let { runCatching { contentResolver.delete(it, null, null) } }
                null
            }
            callback?.onReceiveValue(selected)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == CAMERA_REQUEST_CODE) {
            val pending = pendingCameraPermission
            pendingCameraPermission = null
            if (grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                pending?.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
            } else pending?.deny()
        }
    }

    override fun onDestroy() {
        nfcAdapter?.disableReaderMode(this)
        io.shutdownNow()
        webView.removeJavascriptInterface("NxBrNfcNative")
        webView.destroy()
        super.onDestroy()
    }

    private inner class NxBrNfcJavascriptBridge {
        @JavascriptInterface fun isAvailable(): Boolean =
            nfcAdapter?.isEnabled == true && packageManager.hasSystemFeature("android.hardware.nfc") &&
                packageManager.hasSystemFeature("android.hardware.nfc.hce")

        @JavascriptInterface fun publish(kind: String, envelopeJson: String): Boolean = try {
            val envelope = JSONObject(envelopeJson)
            require(envelope.optInt("version") == 1 && envelope.optString("kind") == kind && envelope.has("token"))
            NfcCardService.setPayload(kind, envelopeJson)
            true
        } catch (_: Exception) { false }

        @JavascriptInterface fun startReader(requestId: String, expectedKind: String) {
            if (expectedKind != "CHARGE" && expectedKind != "PAYMENT") {
                complete(requestId, null, "Tipo de leitura NFC inválido."); return
            }
            val adapter = nfcAdapter
            if (adapter == null || !adapter.isEnabled) {
                complete(requestId, null, "Ative o NFC nas configurações do aparelho."); return
            }
            runOnUiThread {
                try {
                    adapter.enableReaderMode(this@MainActivity, { tag ->
                        io.execute { readFromTag(tag, requestId, expectedKind) }
                    }, NfcAdapter.FLAG_READER_NFC_A or NfcAdapter.FLAG_READER_NFC_B or NfcAdapter.FLAG_READER_SKIP_NDEF_CHECK, null)
                } catch (err: Exception) {
                    complete(requestId, null, err.message ?: "Não foi possível iniciar o leitor NFC.")
                }
            }
        }
    }

    private fun readFromTag(tag: Tag, requestId: String, expectedKind: String) {
        var iso: IsoDep? = null
        try {
            iso = IsoDep.get(tag) ?: throw IllegalStateException("O aparelho próximo não oferece NFC ISO-DEP/HCE.")
            iso.timeout = 5000
            iso.connect()
            val aid = byteArrayOf(0xF0.toByte(), 0x4E, 0x58, 0x42, 0x52, 0x01)
            val select = byteArrayOf(0x00, 0xA4.toByte(), 0x04, 0x00, aid.size.toByte()) + aid + byteArrayOf(0x00)
            ensureSuccess(iso.transceive(select), "O aparelho próximo não reconheceu a NxBr.")
            val output = ByteArrayOutputStream()
            var offset = 0
            while (true) {
                if (offset > 0xFFFF) throw IllegalStateException("Pacote NFC excedeu o limite do protocolo.")
                val command = byteArrayOf(0x80.toByte(), 0xCA.toByte(), ((offset shr 8) and 0xFF).toByte(), (offset and 0xFF).toByte(), 0x00)
                val chunk = responseData(iso.transceive(command))
                output.write(chunk)
                offset += chunk.size
                if (chunk.size < 220) break
                if (output.size() > 48 * 1024) throw IllegalStateException("Pacote NFC grande demais.")
            }
            val json = String(output.toByteArray(), StandardCharsets.UTF_8)
            val envelope = JSONObject(json)
            if (envelope.optInt("version") != 1 || envelope.optString("kind") != expectedKind || !envelope.has("token")) {
                throw IllegalStateException("Pacote NFC não corresponde à operação esperada.")
            }
            complete(requestId, json, null)
        } catch (err: Exception) {
            complete(requestId, null, err.message ?: "Falha na comunicação NFC.")
        } finally {
            try { iso?.close() } catch (_: Exception) {}
            runOnUiThread { nfcAdapter?.disableReaderMode(this) }
        }
    }

    private fun responseData(response: ByteArray): ByteArray {
        if (response.size < 2) throw IllegalStateException("Resposta NFC incompleta.")
        val sw1 = response[response.size - 2].toInt() and 0xFF
        val sw2 = response[response.size - 1].toInt() and 0xFF
        if (sw1 != 0x90 || sw2 != 0x00) throw IllegalStateException("Aparelho próximo recusou leitura NFC (status %02X%02X).".format(sw1, sw2))
        return response.copyOfRange(0, response.size - 2)
    }

    private fun ensureSuccess(response: ByteArray, message: String) {
        if (response.size < 2 || (response[response.size - 2].toInt() and 0xFF) != 0x90 ||
            (response.last().toInt() and 0xFF) != 0x00) throw IllegalStateException(message)
    }

    private fun complete(requestId: String, payload: String?, error: String?) {
        val idJs = JSONObject.quote(requestId)
        val payloadJs = JSONObject.quote(payload ?: "")
        val errorJs = JSONObject.quote(error ?: "")
        runOnUiThread {
            webView.evaluateJavascript("window.NxBrNfc && window.NxBrNfc._complete($idJs,$payloadJs,$errorJs);", null)
        }
    }
    companion object { private const val CAMERA_REQUEST_CODE = 8102; private const val FILE_CHOOSER_REQUEST_CODE = 8103 }
}
