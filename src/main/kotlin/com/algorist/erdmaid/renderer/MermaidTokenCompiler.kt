package com.algorist.erdmaid.renderer

import com.algorist.erdmaid.core.CoreDiagnostic
import com.algorist.erdmaid.core.CoreDiagnostics
import com.algorist.erdmaid.core.Evidence
import com.algorist.erdmaid.core.ExportOutcome
import com.algorist.erdmaid.core.FrozenList
import com.algorist.erdmaid.core.TableId
import com.algorist.erdmaid.core.WorkCheckpoint
import com.algorist.erdmaid.semantic.ErdGraph
import com.algorist.erdmaid.semantic.ErdGraphRelation
import com.algorist.erdmaid.semantic.ErdGraphTable
import com.algorist.erdmaid.semantic.RelationMultiplicityBounds
import com.algorist.erdmaid.semantic.RelationMultiplicityMaximum
import com.algorist.erdmaid.semantic.RelationMultiplicityMinimum
import com.algorist.erdmaid.semantic.TableQualificationIntent

/** Deterministic Mermaid-safe identity token plus readable encoded display alias. */
data class MermaidEntityToken(
    val tableId: TableId,
    val id: String,
    val alias: String,
)

/**
 * Relationship-end tokens prepared from a fully known semantic multiplicity.
 *
 * [parentEnd] is the left-side marker adjacent to the parent entity and [childEnd] is the
 * right-side marker adjacent to the child entity for a future Mermaid ER edge. The relationship
 * identification connector is intentionally not serialized in this token stage.
 */
data class MermaidRelationshipToken(
    val relation: ErdGraphRelation,
    val parentEntityId: String,
    val childEntityId: String,
    val parentEnd: String,
    val childEnd: String,
)

data class MermaidTokenSet(
    val entities: FrozenList<MermaidEntityToken>,
    val relationships: FrozenList<MermaidRelationshipToken>,
)

/**
 * First renderer boundary: canonical semantic identity/multiplicity -> Mermaid-safe textual tokens.
 *
 * This does not serialize a complete erDiagram document. It deliberately stops before attributes,
 * comments, labels, relationship identification, and final line formatting so incomplete renderer
 * output cannot be published.
 */
object MermaidTokenCompiler {

    fun compile(graph: ErdGraph): ExportOutcome<MermaidTokenSet> =
        compile(graph, WorkCheckpoint.NONE)

    internal fun compile(
        graph: ErdGraph,
        checkpoint: WorkCheckpoint,
    ): ExportOutcome<MermaidTokenSet> {
        val entities = ArrayList<MermaidEntityToken>(graph.tables.size)
        val byTable = LinkedHashMap<TableId, MermaidEntityToken>(graph.tables.size)
        val idOwners = LinkedHashMap<String, TableId>(graph.tables.size)
        val aliasOwners = LinkedHashMap<String, TableId>(graph.tables.size)

        val entityIds = allocateEntityIds(graph, checkpoint)
        for (table in graph.tables) {
            checkpoint.check()
            val token = entityToken(table, entityIds.getValue(table.snapshot.id))
            val priorIdOwner = idOwners.putIfAbsent(token.id, token.tableId)
            if (priorIdOwner != null && priorIdOwner != token.tableId) {
                return degraded(
                    code = "mermaid-entity-id-collision",
                    detail = token.id,
                )
            }
            val priorAliasOwner = aliasOwners.putIfAbsent(token.alias, token.tableId)
            if (priorAliasOwner != null && priorAliasOwner != token.tableId) {
                return degraded(
                    code = "mermaid-entity-alias-collision",
                    detail = token.alias,
                )
            }
            entities += token
            byTable[token.tableId] = token
        }

        val relationships = ArrayList<MermaidRelationshipToken>(graph.relations.size)
        for (relation in graph.relations) {
            checkpoint.check()
            val semantic = relation.relation.relation
            val parent = byTable.getValue(semantic.parentTable)
            val child = byTable.getValue(semantic.childTable)

            val parentEnd = when (
                val evidence = cardinalityToken(
                    bounds = relation.multiplicity.parentsPerChild,
                    side = MermaidCardinalitySide.LEFT,
                )
            ) {
                is Evidence.Known -> evidence.value
                is Evidence.Unavailable ->
                    return ExportOutcome.Degraded(CoreDiagnostics.of(evidence.diagnostic))
            }
            val childEnd = when (
                val evidence = cardinalityToken(
                    bounds = relation.multiplicity.childrenPerParent,
                    side = MermaidCardinalitySide.RIGHT,
                )
            ) {
                is Evidence.Known -> evidence.value
                is Evidence.Unavailable ->
                    return ExportOutcome.Degraded(CoreDiagnostics.of(evidence.diagnostic))
            }

            relationships += MermaidRelationshipToken(
                relation = relation,
                parentEntityId = parent.id,
                childEntityId = child.id,
                parentEnd = parentEnd,
                childEnd = childEnd,
            )
        }

        return ExportOutcome.Complete(
            MermaidTokenSet(
                entities = FrozenList.copyOf(entities),
                relationships = FrozenList.copyOf(relationships),
            )
        )
    }

    internal fun entityToken(
        table: ErdGraphTable,
        id: String = "e_" + entityStem(table.snapshot.id),
    ): MermaidEntityToken = MermaidEntityToken(
        tableId = table.snapshot.id,
        id = id,
        alias = displayAlias(table),
    )

    internal fun cardinalityToken(
        bounds: RelationMultiplicityBounds,
        side: MermaidCardinalitySide,
    ): Evidence<String> {
        val minimum = when (val evidence = bounds.minimum) {
            is Evidence.Known -> evidence.value
            is Evidence.Unavailable -> return Evidence.Unavailable(
                CoreDiagnostic(
                    code = "mermaid-cardinality-unavailable",
                    detail = "minimum:${evidence.diagnostic.code}",
                )
            )
        }
        val maximum = when (val evidence = bounds.maximum) {
            is Evidence.Known -> evidence.value
            is Evidence.Unavailable -> return Evidence.Unavailable(
                CoreDiagnostic(
                    code = "mermaid-cardinality-unavailable",
                    detail = "maximum:${evidence.diagnostic.code}",
                )
            )
        }

        return Evidence.Known(cardinalityToken(minimum, maximum, side))
    }

    private fun cardinalityToken(
        minimum: RelationMultiplicityMinimum,
        maximum: RelationMultiplicityMaximum,
        side: MermaidCardinalitySide,
    ): String = when (side) {
        MermaidCardinalitySide.LEFT -> when (minimum) {
            RelationMultiplicityMinimum.ZERO -> when (maximum) {
                RelationMultiplicityMaximum.ONE -> "|o"
                RelationMultiplicityMaximum.MANY -> "}o"
            }
            RelationMultiplicityMinimum.ONE -> when (maximum) {
                RelationMultiplicityMaximum.ONE -> "||"
                RelationMultiplicityMaximum.MANY -> "}|"
            }
        }
        MermaidCardinalitySide.RIGHT -> when (minimum) {
            RelationMultiplicityMinimum.ZERO -> when (maximum) {
                RelationMultiplicityMaximum.ONE -> "o|"
                RelationMultiplicityMaximum.MANY -> "o{"
            }
            RelationMultiplicityMinimum.ONE -> when (maximum) {
                RelationMultiplicityMaximum.ONE -> "||"
                RelationMultiplicityMaximum.MANY -> "|{"
            }
        }
    }

    /**
     * ER IDs are local to one document. The semantic graph already guarantees one origin
     * and exact canonical table order, so rendered tokens need neither an origin nor
     * the full canonical identity encoded in every endpoint.
     */
    private fun allocateEntityIds(graph: ErdGraph, checkpoint: WorkCheckpoint): Map<TableId, String> {
        val names = LinkedHashMap<TableId, String>(graph.tables.size)
        val firstCatalogByStem = HashMap<String, String?>()
        val stemsWithDifferentCatalogs = HashSet<String>()
        for (table in graph.tables) {
            checkpoint.check()
            val id = table.snapshot.id
            val stem = entityStem(id)
            names[id] = stem
            if (firstCatalogByStem.containsKey(stem)) {
                if (firstCatalogByStem[stem] != id.catalog) stemsWithDifferentCatalogs += stem
            } else {
                firstCatalogByStem[stem] = id.catalog
            }
        }

        // A catalog can disambiguate duplicate schema/table stems. The second count also
        // catches a catalog-qualified stem shadowing a different ordinary schema/table.
        val finalCounts = HashMap<String, Int>()
        for (entry in names.entries) {
            checkpoint.check()
            val stem = entry.value
            val catalog = entry.key.catalog
            if (stem in stemsWithDifferentCatalogs && catalog != null) {
                entry.setValue(identifierPart(catalog, "catalog") + "_" + stem)
            }
            finalCounts[entry.value] = (finalCounts[entry.value] ?: 0) + 1
        }

        val nextSuffix = HashMap<String, Int>()
        for (entry in names.entries) {
            checkpoint.check()
            val stem = entry.value
            if (finalCounts.getValue(stem) == 1) {
                entry.setValue("e_$stem")
            } else {
                val suffix = (nextSuffix[stem] ?: 0) + 1
                nextSuffix[stem] = suffix
                // The ordinary prefix is followed by an ASCII letter or digit. The
                // e__ namespace is therefore disjoint, and the last _ binds the ordinal.
                entry.setValue("e__${stem}_$suffix")
            }
        }
        return names
    }

    private fun entityStem(id: TableId): String {
        val name = identifierPart(id.name, "table")
        val schema = id.schema ?: return name
        return identifierPart(schema, "schema") + "_" + name
    }

    private fun identifierPart(raw: String, fallback: String): String = buildString {
        var pendingSeparator = false
        for (ch in raw) {
            if (ch in 'a'..'z' || ch in 'A'..'Z' || ch in '0'..'9') {
                if (pendingSeparator && isNotEmpty()) append('_')
                append(ch)
                pendingSeparator = false
                if (length >= MAX_ID_COMPONENT_LENGTH) break
            } else {
                pendingSeparator = true
            }
        }
    }.take(MAX_ID_COMPONENT_LENGTH).trimEnd('_').ifEmpty { fallback }

    private fun displayAlias(table: ErdGraphTable): String {
        val id = table.snapshot.id
        return when (table.qualification) {
            TableQualificationIntent.UNQUALIFIED -> encodeAliasComponent(id.name)
            TableQualificationIntent.SCHEMA ->
                listOf(encodeNullableAliasComponent(id.schema), encodeAliasComponent(id.name))
                    .joinToString(".")
            TableQualificationIntent.CATALOG_SCHEMA ->
                listOf(
                    encodeNullableAliasComponent(id.catalog),
                    encodeNullableAliasComponent(id.schema),
                    encodeAliasComponent(id.name),
                ).joinToString(".")
        }
    }

    private fun encodeNullableAliasComponent(value: String?): String =
        if (value == null) NULL_SLOT else encodeAliasComponent(value)

    private fun encodeAliasComponent(value: String): String = buildString {
        var index = 0
        while (index < value.length) {
            val codePoint = value.codePointAt(index)
            if (isUnsafeAliasCodePoint(codePoint)) {
                append("~u")
                appendCodePointHex(codePoint)
                append('~')
            } else {
                append(String(Character.toChars(codePoint)))
            }
            index += Character.charCount(codePoint)
        }
    }

    private fun isUnsafeAliasCodePoint(codePoint: Int): Boolean =
        codePoint < 0x20 ||
            codePoint == 0x7f ||
            codePoint == 0x2028 ||
            codePoint == 0x2029 ||
            codePoint in UNSAFE_ALIAS_ASCII

    private fun StringBuilder.appendCodePointHex(codePoint: Int) {
        val width = if (codePoint <= 0xffff) 4 else 6
        for (shift in (width - 1) * 4 downTo 0 step 4) {
            append(HEX[(codePoint ushr shift) and 0x0f])
        }
    }

    private fun degraded(code: String, detail: String? = null): ExportOutcome.Degraded =
        ExportOutcome.Degraded(CoreDiagnostics.of(CoreDiagnostic(code, detail)))

    private const val MAX_ID_COMPONENT_LENGTH = 40
    private val HEX = "0123456789ABCDEF".toCharArray()
    private const val NULL_SLOT = "~null~"
    private val UNSAFE_ALIAS_ASCII = setOf(
        '.'.code,
        '~'.code,
        '"'.code,
        '\\'.code,
        '%'.code,
        '{'.code,
        '}'.code,
        '['.code,
        ']'.code,
        '|'.code,
        ':'.code,
        '<'.code,
        '>'.code,
    )
}

internal enum class MermaidCardinalitySide {
    LEFT,
    RIGHT,
}
