package com.storyforge.lite.settings

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import android.util.Log
import com.storyforge.lite.core.TextSafety
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.StoryForgePaths
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.contentOrNull
import java.io.File
import java.io.FileOutputStream
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class PurposeConfig(
    val purpose: String,
    val provider: String,
    val protocol: String?,
    val baseUrl: String,
    val apiKey: String,
    val model: String,
    val authHeader: String,
)

/**
 * PC-compatible model_settings schema v2 (six purposes), encrypted with an Android Keystore AES-GCM key.
 * Plaintext keys never leave the native process and are never returned by the local API.
 */
class ModelSettingsStore(private val paths: StoryForgePaths) {
    private val lock = Any()
    private val json = Json { ignoreUnknownKeys = true }
    private var cache: JsonObject? = null

    fun load(): JsonObject = synchronized(lock) {
        cache ?: loadFromDisk().also { cache = it }
    }

    fun publicSnapshot(): JsonObject = synchronized(lock) {
        val settings = load()
        val purposes = settings["purposes"] as? JsonObject ?: JsonObject(emptyMap())
        val list = buildJsonArray {
            ModelCatalog.purposes.forEach { meta ->
                val entry = purposes[meta.key] as? JsonObject ?: ModelCatalog.defaultEntry(meta)
                val apiKey = entry.str("api_key")
                val configured = apiKey.isNotBlank() && entry.str("model").isNotBlank() && entry.str("base_url").isNotBlank()
                add(buildJsonObject {
                    put("purpose", meta.key)
                    put("label", meta.label)
                    put("kind", meta.kind)
                    put("provider", entry.str("provider").ifBlank { meta.provider })
                    put("protocol", entry.strOrNull("protocol") ?: meta.protocol ?: "")
                    put("base_url", entry.str("base_url"))
                    put("model", entry.str("model"))
                    put("auth_header", authHeaderFor(entry.str("provider").ifBlank { meta.provider }))
                    put("api_key_set", apiKey.isNotBlank())
                    put("api_key_masked", TextSafety.maskSecret(apiKey))
                    put("configured", configured)
                    put("updated_at", entry["updated_at"] ?: JsonNull)
                    put("default_base_url", meta.defaultBaseUrl)
                    put("default_model", meta.defaultModel)
                })
            }
        }
        val dashscopeMasked = listOf("director", "editor", "vision", "embedding")
            .mapNotNull { key -> (purposes[key] as? JsonObject)?.str("api_key")?.takeIf { it.isNotBlank() } }
            .firstOrNull()
        val mimoMasked = listOf("asr", "tts")
            .mapNotNull { key -> (purposes[key] as? JsonObject)?.str("api_key")?.takeIf { it.isNotBlank() } }
            .firstOrNull()
        val configuredCount = ModelCatalog.purposes.count { meta ->
            val entry = purposes[meta.key] as? JsonObject ?: return@count false
            entry.str("api_key").isNotBlank() && entry.str("model").isNotBlank() && entry.str("base_url").isNotBlank()
        }
        buildJsonObject {
            put("schema_version", 2)
            put("purposes", list)
            put("configured_count", configuredCount)
            put("quick", buildJsonObject {
                put("dashscope_api_key_set", dashscopeMasked != null)
                put("dashscope_api_key_masked", TextSafety.maskSecret(dashscopeMasked.orEmpty()))
                put("mimo_api_key_set", mimoMasked != null)
                put("mimo_api_key_masked", TextSafety.maskSecret(mimoMasked.orEmpty()))
            })
            put("embedding_dim_locked", ModelCatalog.EMBEDDING_DIM)
            put("storage", "应用私有目录 · Android Keystore AES-GCM 加密")
        }
    }

    fun getParams(purpose: String): JsonObject = synchronized(lock) {
        val purposes = load()["purposes"] as? JsonObject ?: return@synchronized JsonObject(emptyMap())
        val entry = purposes[purpose] as? JsonObject ?: return@synchronized JsonObject(emptyMap())
        entry["params"] as? JsonObject ?: JsonObject(emptyMap())
    }

    fun getPurpose(purpose: String): PurposeConfig? = synchronized(lock) {
        val meta = ModelCatalog.byKey[purpose] ?: return null
        val purposes = load()["purposes"] as? JsonObject ?: return null
        val entry = purposes[purpose] as? JsonObject ?: return null
        val provider = entry.str("provider").ifBlank { meta.provider }
        PurposeConfig(
            purpose = purpose,
            provider = provider,
            protocol = entry.strOrNull("protocol") ?: meta.protocol,
            baseUrl = entry.str("base_url"),
            apiKey = entry.str("api_key"),
            model = entry.str("model"),
            authHeader = authHeaderFor(provider),
        )
    }

    @Throws(IllegalArgumentException::class)
    fun update(request: JsonObject): JsonObject = synchronized(lock) {
        val current = normalize(load())
        val purposes = LinkedHashMap<String, JsonObject>()
        (current["purposes"] as? JsonObject)?.forEach { (key, value) ->
            if (value is JsonObject) purposes[key] = value
        }
        var changed = false
        val now = TimeUtil.nowIso()

        fun applyKey(keys: Set<String>, rawKey: String) {
            val key = rawKey.trim()
            if (key.isBlank()) return
            if (key.length > 4096) throw IllegalArgumentException("API Key 过长，请检查输入")
            keys.forEach { purpose ->
                val existing = purposes[purpose] ?: return@forEach
                purposes[purpose] = JsonObject(existing + mapOf(
                    "api_key" to JsonPrimitive(key),
                    "updated_at" to JsonPrimitive(now),
                    "source" to JsonPrimitive("settings"),
                ))
            }
            changed = true
        }

        val quick = request["quick"] as? JsonObject
        if (quick != null) {
            applyKey(ModelCatalog.dashscopePurposeKeys, quick.str("dashscope_api_key"))
            applyKey(ModelCatalog.mimoPurposeKeys, quick.str("mimo_api_key"))
        }

        val entries = request["purposes"] as? JsonArray
        if (entries != null) {
            for (element in entries) {
                val item = element as? JsonObject ?: throw IllegalArgumentException("用途配置格式不正确")
                val purpose = item.str("purpose")
                val meta = ModelCatalog.byKey[purpose] ?: throw IllegalArgumentException("未知的模型用途：$purpose")
                val existing = purposes[purpose] ?: ModelCatalog.defaultEntry(meta)
                var entryChanged = false
                val updates = LinkedHashMap<String, JsonElement>()
                updates.putAll(existing)

                val provider = item.strOrNull("provider")?.trim()?.takeIf { it.isNotEmpty() }
                if (provider != null) {
                    updates["provider"] = JsonPrimitive(provider)
                    entryChanged = true
                }

                val protocol = item.strOrNull("protocol")?.trim()?.takeIf { it.isNotEmpty() }
                if (protocol != null) {
                    if (purpose != "embedding") {
                        if (protocol != (meta.protocol ?: "")) throw IllegalArgumentException("仅向量用途可设置 protocol")
                    } else if (protocol !in setOf("dashscope_native", "openai")) {
                        throw IllegalArgumentException("向量协议只能是 dashscope_native 或 openai")
                    }
                    updates["protocol"] = JsonPrimitive(protocol)
                    entryChanged = true
                }

                item.strOrNull("base_url")?.let { raw ->
                    val normalized = raw.trim().trimEnd('/')
                    if (normalized.isBlank()) throw IllegalArgumentException("base_url 不能为空")
                    if (!normalized.startsWith("http://") && !normalized.startsWith("https://")) {
                        throw IllegalArgumentException("base_url 必须以 http:// 或 https:// 开头")
                    }
                    updates["base_url"] = JsonPrimitive(normalized)
                    entryChanged = true
                }
                item.strOrNull("model")?.let { raw ->
                    val model = raw.trim()
                    if (model.isBlank()) throw IllegalArgumentException("模型名不能为空")
                    updates["model"] = JsonPrimitive(model)
                    entryChanged = true
                }
                if (item.boolOrFalse("clear_api_key")) {
                    updates["api_key"] = JsonPrimitive("")
                    entryChanged = true
                } else {
                    val rawKey = item.str("api_key")
                    if (rawKey.isNotBlank()) {
                        if (rawKey.length > 4096) throw IllegalArgumentException("API Key 过长，请检查输入")
                        updates["api_key"] = JsonPrimitive(rawKey.trim())
                        entryChanged = true
                    }
                }
                if (entryChanged) {
                    updates["updated_at"] = JsonPrimitive(now)
                    val keyBlank = (updates["api_key"] as? JsonPrimitive)?.contentOrNull.isNullOrBlank()
                    updates["source"] = JsonPrimitive(if (keyBlank) "none" else "settings")
                    purposes[purpose] = JsonObject(updates)
                    changed = true
                }
            }
        }
        if (!changed) return publicSnapshot()

        val updated = JsonObject(
            current.toMutableMap().apply {
                put("purposes", JsonObject(purposes))
            },
        )
        persist(normalize(updated))
        return publicSnapshot()
    }

    private fun authHeaderFor(provider: String): String =
        if (provider == "xiaomimimo" || provider == "mimo") "api-key" else "bearer"

    private fun normalize(raw: JsonObject?): JsonObject {
        if (raw == null) return ModelCatalog.emptySettings()
        val existingPurposes = raw["purposes"] as? JsonObject ?: JsonObject(emptyMap())
        val normalizedPurposes = buildJsonObject {
            ModelCatalog.purposes.forEach { meta ->
                val incoming = existingPurposes[meta.key] as? JsonObject
                if (incoming == null) {
                    put(meta.key, ModelCatalog.defaultEntry(meta))
                } else {
                    val base = ModelCatalog.defaultEntry(meta)
                    val merged = LinkedHashMap<String, JsonElement>()
                    base.forEach { (k, v) -> merged[k] = v }
                    incoming.forEach { (k, v) -> merged[k] = v }
                    merged["provider"] = JsonPrimitive((merged["provider"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() } ?: meta.provider)
                    if (meta.protocol != null) {
                        merged["protocol"] = JsonPrimitive((merged["protocol"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() } ?: meta.protocol)
                    }
                    merged["base_url"] = JsonPrimitive((merged["base_url"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() } ?: meta.defaultBaseUrl)
                    merged["model"] = JsonPrimitive((merged["model"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() } ?: meta.defaultModel)
                    merged["api_key"] = JsonPrimitive((merged["api_key"] as? JsonPrimitive)?.contentOrNull.orEmpty())
                    merged["custom_model"] = JsonPrimitive((merged["custom_model"] as? JsonPrimitive)?.contentOrNull.orEmpty())
                    if (merged["params"] !is JsonObject) merged["params"] = meta.defaultParams
                    if (merged["capability_overrides"] !is JsonObject) merged["capability_overrides"] = JsonObject(emptyMap())
                    if (merged["updated_at"] == null) merged["updated_at"] = JsonNull
                    put(meta.key, JsonObject(merged))
                }
            }
        }
        return buildJsonObject {
            put("schema_version", 2)
            put("legacy_migrated_at", raw["legacy_migrated_at"] ?: JsonNull)
            put("legacy_sources", raw["legacy_sources"] as? JsonArray ?: buildJsonArray {})
            put("purposes", normalizedPurposes)
            put("asset_library", raw["asset_library"] as? JsonObject ?: ModelCatalog.emptyAssetLibrary())
        }
    }

    private fun loadFromDisk(): JsonObject {
        val file = paths.modelSettingsFile
        if (!file.isFile) return ModelCatalog.emptySettings()
        return try {
            val envelope = json.parseToJsonElement(file.readText(Charsets.UTF_8)) as JsonObject
            val iv = Base64.decode(envelope.str("iv"), Base64.NO_WRAP)
            val data = Base64.decode(envelope.str("data"), Base64.NO_WRAP)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
            val plain = cipher.doFinal(data).toString(Charsets.UTF_8)
            normalize(json.parseToJsonElement(plain) as? JsonObject)
        } catch (error: Exception) {
            Log.w(TAG, "Model settings could not be decrypted; starting from defaults", error)
            ModelCatalog.emptySettings()
        }
    }

    private fun persist(settings: JsonObject) {
        val key = getOrCreateKey()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key)
        val encrypted = cipher.doFinal(json.encodeToString(JsonObject.serializer(), settings).toByteArray(Charsets.UTF_8))
        val envelope = buildJsonObject {
            put("v", 1)
            put("iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            put("data", Base64.encodeToString(encrypted, Base64.NO_WRAP))
        }
        val temp = File(paths.modelSettingsFile.parentFile, paths.modelSettingsFile.name + ".tmp")
        FileOutputStream(temp).use { output ->
            output.write(envelope.toString().toByteArray(Charsets.UTF_8))
            output.flush()
            output.fd.sync()
        }
        if (paths.modelSettingsFile.exists()) paths.modelSettingsFile.delete()
        if (!temp.renameTo(paths.modelSettingsFile)) {
            temp.copyTo(paths.modelSettingsFile, overwrite = true)
            temp.delete()
        }
        cache = settings
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.SecretKeyEntry
        if (existing != null) return existing.secretKey
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        generator.init(spec)
        return generator.generateKey()
    }

    private companion object {
        const val TAG = "StoryForgeSettings"
        const val KEY_ALIAS = "storyforge_android_lite_model_settings"
    }
}
