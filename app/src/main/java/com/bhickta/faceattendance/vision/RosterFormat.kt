package com.bhickta.faceattendance.vision

import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Pure binary roster format v2 (no Android classes).
 *
 * Layout: magic "FAR2", header length (int), header payload
 * (roster version, model version, record count), then fixed records
 * (person id, display name, template version, 256 little-endian floats).
 * The file is split into chunks of at most 256 records so the store can
 * encrypt each chunk with its own AES-GCM IV.
 */
object RosterFormat {
    private val MAGIC = byteArrayOf('F'.code.toByte(), 'A'.code.toByte(), 'R'.code.toByte(), '2'.code.toByte())
    const val CHUNK_RECORDS = 256
    const val EMBEDDING_SIZE = 256

    fun encode(roster: BiometricRoster): ByteArray = encodeChunks(roster, CHUNK_RECORDS).reduce { a, b -> a + b }

    fun encodeChunks(roster: BiometricRoster, chunkRecords: Int = CHUNK_RECORDS): List<ByteArray> {
        require(chunkRecords >= 1)
        val header = ByteArrayBuffer().apply {
            writeString(roster.version)
            writeString(roster.modelVersion)
            writeInt(roster.templates.size)
        }.toByteArray()
        val prefix = ByteArrayBuffer().apply {
            writeBytes(MAGIC)
            writeInt(header.size)
        }.toByteArray()
        val recordBytes = roster.templates.map(::encodeRecord)
        if (recordBytes.isEmpty()) {
            return listOf(prefix + header)
        }
        val chunks = mutableListOf<ByteArray>()
        var index = 0
        var first = true
        while (index < recordBytes.size) {
            val part = ByteArrayBuffer()
            if (first) {
                part.writeBytes(prefix)
                part.writeBytes(header)
                first = false
            }
            val end = minOf(index + chunkRecords, recordBytes.size)
            for (record in index until end) {
                part.writeBytes(recordBytes[record])
            }
            chunks += part.toByteArray()
            index = end
        }
        return chunks
    }

    fun decode(bytes: ByteArray): BiometricRoster? = decodeChunks(listOf(bytes))

    fun decodeChunks(chunks: List<ByteArray>): BiometricRoster? {
        return runCatching {
            require(chunks.isNotEmpty())
            val first = ByteBuffer.wrap(chunks[0]).order(ByteOrder.LITTLE_ENDIAN)
            val magic = ByteArray(4).also(first::get)
            require(magic.contentEquals(MAGIC))
            val headerLength = first.int
            require(headerLength >= 0 && headerLength <= first.remaining())
            val headerBytes = ByteArray(headerLength).also(first::get)
            val header = ByteBuffer.wrap(headerBytes).order(ByteOrder.LITTLE_ENDIAN)
            val rosterVersion = readString(header)
            val modelVersion = readString(header)
            val count = header.int
            require(count >= 0)
            require(!header.hasRemaining())

            val templates = mutableListOf<FaceTemplate>()
            var current = first
            var chunkIndex = 0
            while (templates.size < count) {
                if (!current.hasRemaining()) {
                    chunkIndex += 1
                    require(chunkIndex < chunks.size)
                    current = ByteBuffer.wrap(chunks[chunkIndex]).order(ByteOrder.LITTLE_ENDIAN)
                    continue
                }
                templates += decodeRecord(current)
            }
            // Reject trailing data in the last chunk and any extra chunks.
            require(!current.hasRemaining())
            for (extra in chunkIndex + 1 until chunks.size) {
                require(chunks[extra].isEmpty())
            }
            val roster = BiometricRoster(
                version = rosterVersion,
                modelVersion = modelVersion,
                templates = templates,
            )
            require(templates.map(FaceTemplate::personId).distinct().size == templates.size)
            roster
        }.getOrNull()
    }

    private fun encodeRecord(template: FaceTemplate): ByteArray = ByteArrayBuffer().apply {
        writeString(template.personId)
        writeString(template.displayName)
        writeString(template.templateVersion)
        require(template.embedding.size == EMBEDDING_SIZE)
        for (value in template.embedding) {
            writeFloat(value)
        }
    }.toByteArray()

    private fun decodeRecord(buffer: ByteBuffer): FaceTemplate {
        val personId = readString(buffer)
        val displayName = readString(buffer)
        val templateVersion = readString(buffer)
        require(personId.isNotBlank() && displayName.isNotBlank() && templateVersion.isNotBlank())
        require(buffer.remaining() >= EMBEDDING_SIZE * Float.SIZE_BYTES)
        val embedding = FloatArray(EMBEDDING_SIZE) { buffer.float }
        require(embedding.all(Float::isFinite))
        return FaceTemplate(personId, displayName, templateVersion, embedding)
    }

    private fun readString(buffer: ByteBuffer): String {
        require(buffer.remaining() >= 4)
        val length = buffer.int
        require(length in 0..MAX_STRING_BYTES && length <= buffer.remaining())
        val bytes = ByteArray(length).also(buffer::get)
        return bytes.toString(Charsets.UTF_8)
    }

    private const val MAX_STRING_BYTES = 4096

    private class ByteArrayBuffer {
        private var buffer = ByteBuffer.allocate(256).order(ByteOrder.LITTLE_ENDIAN)

        private fun ensure(extra: Int) {
            if (buffer.remaining() >= extra) return
            val grown = ByteBuffer.allocate(maxOf(buffer.capacity() * 2, buffer.position() + extra))
                .order(ByteOrder.LITTLE_ENDIAN)
            buffer.flip()
            grown.put(buffer)
            buffer = grown
        }

        fun writeInt(value: Int) {
            ensure(4)
            buffer.putInt(value)
        }

        fun writeFloat(value: Float) {
            ensure(4)
            buffer.putFloat(value)
        }

        fun writeBytes(value: ByteArray) {
            ensure(value.size)
            buffer.put(value)
        }

        fun writeString(value: String) {
            val bytes = value.toByteArray(Charsets.UTF_8)
            require(bytes.size <= MAX_STRING_BYTES)
            writeInt(bytes.size)
            writeBytes(bytes)
        }

        fun toByteArray(): ByteArray = buffer.array().copyOf(buffer.position())
    }
}
