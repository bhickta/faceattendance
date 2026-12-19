package com.bhickta.faceattendance.vision

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class FaceTemplate(
    val personId: String,
    val displayName: String,
    val templateVersion: String,
    val embedding: FloatArray,
)

data class BiometricRoster(
    val version: String,
    val modelVersion: String,
    val templates: List<FaceTemplate>,
    val matrix: TemplateMatrix = if (templates.isEmpty()) TemplateMatrix.empty() else TemplateMatrix.build(templates),
) {
    val size: Int get() = matrix.size

    fun withMatrixOnly(): BiometricRoster = BiometricRoster(version, modelVersion, emptyList(), matrix)
}

/** Pure roster delta/full application helpers used by sync and unit tests. */
object RosterApply {
    fun applyDelta(
        current: BiometricRoster?,
        version: String,
        modelVersion: String,
        added: List<FaceTemplate>,
        removed: List<String>,
    ): BiometricRoster {
        require(version.isNotBlank())
        require(modelVersion.isNotBlank())
        if (current != null) {
            require(current.modelVersion == modelVersion) { "Model version changed; full sync required" }
        }
        val templates = LinkedHashMap<String, FaceTemplate>()
        val existingTemplates = when {
            current == null -> emptyList()
            current.templates.isNotEmpty() -> current.templates
            else -> current.matrix.toTemplates()
        }
        existingTemplates.forEach { templates[it.personId] = it }
        removed.forEach { templates.remove(it) }
        val seenAdded = HashSet<String>()
        added.forEach { template ->
            require(seenAdded.add(template.personId)) { "Duplicate person id in delta: ${template.personId}" }
            validateTemplate(template)
            require(current == null || current.modelVersion == modelVersion)
            templates[template.personId] = template
        }
        return BiometricRoster(version, modelVersion, templates.values.toList())
    }

    fun buildFull(version: String, modelVersion: String, templates: List<FaceTemplate>): BiometricRoster {
        require(version.isNotBlank())
        require(modelVersion.isNotBlank())
        val ids = HashSet<String>()
        templates.forEach { template ->
            require(ids.add(template.personId)) { "Duplicate person id in roster: ${template.personId}" }
            validateTemplate(template)
        }
        return BiometricRoster(version, modelVersion, templates)
    }

    private fun validateTemplate(template: FaceTemplate) {
        require(template.personId.isNotBlank() && template.displayName.isNotBlank())
        require(template.templateVersion.isNotBlank())
        require(template.embedding.size == BiometricRosterStore.EMBEDDING_SIZE)
        require(template.embedding.all(Float::isFinite))
        require(CosineMatcher.norm(template.embedding) > 0.99f)
    }
}

class BiometricRosterStore(context: Context) {
    private val legacyFile = AtomicFile(context.filesDir.resolve("biometric_roster_v1.enc"))
    private val file = AtomicFile(context.filesDir.resolve("biometric_roster_v2.enc"))
    private val keyStore = KeyStore.getInstance(ANDROID_KEY_STORE).apply { load(null) }
    @Volatile private var cached: BiometricRoster? = null

    @Synchronized
    fun get(): BiometricRoster? {
        cached?.let { return it }
        if (file.baseFile.exists()) {
            runCatching {
                decodeChunksV2(decryptChunks(file.readFully()))
            }.getOrNull()?.also {
                val cachedValue = it.withMatrixOnly()
                cached = cachedValue
                return cachedValue
            }
        }
        if (!legacyFile.baseFile.exists()) return null
        return runCatching { decodeLegacy(decryptLegacy(legacyFile.readFully())) }
            .getOrNull()
            ?.also {
                val cachedValue = it.withMatrixOnly()
                cached = cachedValue
            }
            ?.withMatrixOnly()
    }

    @Synchronized
    fun save(roster: BiometricRoster) {
        validate(roster)
        val encrypted = encryptChunks(RosterFormat.encodeChunks(roster))
        val stream = file.startWrite()
        try {
            stream.write(encrypted)
            file.finishWrite(stream)
            cached = roster.withMatrixOnly()
            legacyFile.baseFile.delete()
        } catch (error: Throwable) {
            file.failWrite(stream)
            throw error
        }
    }

    private fun validate(roster: BiometricRoster) {
        require(roster.version.isNotBlank())
        require(roster.modelVersion == OfflineBiometricEngine.MODEL_VERSION)
        val matrix = roster.matrix
        require(matrix.personIds.distinct().size == matrix.size)
        for (index in 0 until matrix.size) {
            require(matrix.personIds[index].isNotBlank())
            require(matrix.displayNames[index].isNotBlank())
            require(matrix.templateVersions[index].isNotBlank())
        }
    }

    private fun encodeLegacy(roster: BiometricRoster) = JSONObject().apply {
        put("version", roster.version)
        put("model_version", roster.modelVersion)
        put("templates", JSONArray(roster.templates.map { template ->
            JSONObject().apply {
                put("person_id", template.personId)
                put("display_name", template.displayName)
                put("template_version", template.templateVersion)
                put("embedding", encodeEmbedding(template.embedding))
            }
        }))
    }.toString().toByteArray(Charsets.UTF_8)

    private fun decodeLegacy(bytes: ByteArray): BiometricRoster {
        val root = JSONObject(bytes.toString(Charsets.UTF_8))
        val items = root.getJSONArray("templates")
        return BiometricRoster(
            version = root.getString("version"),
            modelVersion = root.getString("model_version"),
            templates = List(items.length()) { index ->
                val item = items.getJSONObject(index)
                FaceTemplate(
                    personId = item.getString("person_id"),
                    displayName = item.getString("display_name"),
                    templateVersion = item.getString("template_version"),
                    embedding = decodeEmbedding(item.getString("embedding")),
                )
            },
        ).also(::validate)
    }

    private fun decodeChunksV2(plainChunks: List<ByteArray>): BiometricRoster? {
        val roster = RosterFormat.decodeChunks(plainChunks) ?: return null
        validate(roster)
        return roster
    }

    private fun encryptLegacy(plainText: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey())
        return byteArrayOf(FILE_VERSION_1) + cipher.iv + cipher.doFinal(plainText)
    }

    private fun decryptLegacy(payload: ByteArray): ByteArray {
        require(payload.size > 1 + IV_LENGTH && payload[0] == FILE_VERSION_1)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(
            Cipher.DECRYPT_MODE,
            secretKey(),
            GCMParameterSpec(128, payload.copyOfRange(1, 1 + IV_LENGTH)),
        )
        return cipher.doFinal(payload.copyOfRange(1 + IV_LENGTH, payload.size))
    }

    private fun encryptChunks(chunks: List<ByteArray>): ByteArray {
        val bytes = ByteArrayOutputStream()
        DataOutputStream(bytes).use { output ->
            output.writeByte(FILE_VERSION_2.toInt())
            output.writeInt(chunks.size)
            for (chunk in chunks) {
                val cipher = Cipher.getInstance(TRANSFORMATION)
                cipher.init(Cipher.ENCRYPT_MODE, secretKey())
                val encrypted = cipher.doFinal(chunk)
                output.writeInt(cipher.iv.size)
                output.write(cipher.iv)
                output.writeInt(encrypted.size)
                output.write(encrypted)
            }
        }
        return bytes.toByteArray()
    }

    private fun decryptChunks(payload: ByteArray): List<ByteArray> {
        val input = DataInputStream(ByteArrayInputStream(payload))
        require(input.readByte() == FILE_VERSION_2)
        val count = input.readInt()
        require(count in 0..MAXIMUM_CHUNKS)
        val chunks = ArrayList<ByteArray>(count)
        repeat(count) {
            val ivLength = input.readInt()
            require(ivLength in 1..32)
            val iv = ByteArray(ivLength).also(input::readFully)
            val encryptedLength = input.readInt()
            require(encryptedLength >= 16)
            val encrypted = ByteArray(encryptedLength).also(input::readFully)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, secretKey(), GCMParameterSpec(128, iv))
            chunks += cipher.doFinal(encrypted)
        }
        require(input.read() == -1)
        return chunks
    }

    private fun secretKey(): SecretKey {
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEY_STORE).run {
            init(
                KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                )
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .build(),
            )
            generateKey()
        }
    }

    companion object {
        const val EMBEDDING_SIZE = 256
        private const val FILE_VERSION_1: Byte = 1
        private const val FILE_VERSION_2: Byte = 2
        private const val IV_LENGTH = 12
        private const val MAXIMUM_CHUNKS = 10000
        private const val ANDROID_KEY_STORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "face_attendance_roster_v1"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"

        fun encodeEmbedding(values: FloatArray): String {
            val buffer = ByteBuffer.allocate(values.size * Float.SIZE_BYTES).order(ByteOrder.LITTLE_ENDIAN)
            values.forEach(buffer::putFloat)
            return Base64.encodeToString(buffer.array(), Base64.NO_WRAP)
        }

        fun decodeEmbedding(value: String): FloatArray {
            val bytes = Base64.decode(value, Base64.NO_WRAP)
            require(bytes.size == EMBEDDING_SIZE * Float.SIZE_BYTES)
            val buffer = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            return FloatArray(EMBEDDING_SIZE) { buffer.float }
        }
    }
}
