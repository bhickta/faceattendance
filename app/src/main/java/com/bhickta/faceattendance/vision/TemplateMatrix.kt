package com.bhickta.faceattendance.vision

import kotlin.math.sqrt

/**
 * Contiguous pre-normalised template matrix: N rows x 256 float32 values.
 * Immutable after build so camera threads can scan it while sync swaps a reference.
 */
class TemplateMatrix private constructor(
    val personIds: Array<String>,
    val displayNames: Array<String>,
    val templateVersions: Array<String>,
    val values: FloatArray,
    val dimensions: Int,
) {
    val size: Int get() = personIds.size

    fun templateAt(index: Int): FaceTemplate {
        require(index in 0 until size)
        val offset = index * dimensions
        return FaceTemplate(
            personId = personIds[index],
            displayName = displayNames[index],
            templateVersion = templateVersions[index],
            embedding = values.copyOfRange(offset, offset + dimensions),
        )
    }

    fun toTemplates(): List<FaceTemplate> = List(size) { templateAt(it) }

    fun estimatedBytes(): Long =
        values.size.toLong() * Float.SIZE_BYTES +
            personIds.sumOf { it.length * 2L } +
            displayNames.sumOf { it.length * 2L } +
            templateVersions.sumOf { it.length * 2L } +
            size * 64L

    companion object {
        const val DIMENSIONS = 256
        const val MINIMUM_NORM = 0.99f
        const val MAXIMUM_NORM = 1.01f
        private val EMPTY_EMBEDDING = FloatArray(0)

        fun build(templates: List<FaceTemplate>): TemplateMatrix {
            val count = templates.size
            val values = FloatArray(count * DIMENSIONS)
            val ids = Array(count) { "" }
            val names = Array(count) { "" }
            val versions = Array(count) { "" }
            templates.forEachIndexed { row, template ->
                require(template.embedding.size == DIMENSIONS) {
                    "Template ${template.personId} must have $DIMENSIONS dimensions"
                }
                val norm = CosineMatcher.norm(template.embedding)
                require(norm.isFinite() && norm in MINIMUM_NORM..MAXIMUM_NORM) {
                    "Template ${template.personId} norm $norm is outside $MINIMUM_NORM..$MAXIMUM_NORM"
                }
                val offset = row * DIMENSIONS
                for (index in 0 until DIMENSIONS) {
                    values[offset + index] = (template.embedding[index] / norm)
                }
                // Verify normalisation kept the vector finite.
                var squared = 0.0
                for (index in 0 until DIMENSIONS) {
                    val value = values[offset + index]
                    require(value.isFinite()) { "Template ${template.personId} contains non-finite value" }
                    squared += value * value
                }
                require(squared > 0.0)
                ids[row] = template.personId
                names[row] = template.displayName
                versions[row] = template.templateVersion
            }
            return TemplateMatrix(ids, names, versions, values, DIMENSIONS)
        }

        fun empty(): TemplateMatrix =
            TemplateMatrix(emptyArray(), emptyArray(), emptyArray(), FloatArray(0), DIMENSIONS)

        internal fun matchedTemplate(matrix: TemplateMatrix, index: Int) = FaceTemplate(
            personId = matrix.personIds[index],
            displayName = matrix.displayNames[index],
            templateVersion = matrix.templateVersions[index],
            embedding = EMPTY_EMBEDDING,
        )

        fun estimatedNorm(values: FloatArray): Float = sqrt(values.sumOf { (it * it).toDouble() }).toFloat()
    }
}
