package com.algorist.erdmaid.integration

/** One actually rendered path. Row numbers are a snapshot, not stable identities. */
internal data class DatabaseTreeRow(val row: Int, val path: List<String>)

internal enum class DatabaseObjectGroup(val label: String) {
    TABLES("tables"),
    VIEWS("views"),
}

/** The disposable fixture's datasource, and the only schema containers it may traverse. */
internal data class DatabaseTreeSource(
    val name: String,
    val schema: String?,
    val containers: Set<String>,
    val databasePrefix: String? = null,
) {
    fun isContainer(label: String): Boolean =
        containers.any { label.matchesTreeLabel(it, ignoreCase = true) } ||
            databasePrefix?.let { label.trim().startsWith(it, ignoreCase = true) } == true
}

internal data class DatabaseTreeTarget(
    val source: DatabaseTreeSource,
    val group: DatabaseObjectGroup,
    val name: String,
)

private fun String.matchesTreeLabel(expected: String, ignoreCase: Boolean = false): Boolean =
    trim().equals(expected, ignoreCase) || trim().startsWith("$expected ", ignoreCase)

private fun List<String>.isUnder(root: List<String>): Boolean =
    size >= root.size && take(root.size) == root

/** Pure policy shared by the real Starter adapter and deterministic tree fixtures. */
internal class DatabaseTreeReadiness(private val targets: List<DatabaseTreeTarget>) {
    init {
        require(targets.isNotEmpty() && targets.map { it.name }.distinct().size == targets.size)
    }

    private fun sourceRoot(rows: List<DatabaseTreeRow>, source: DatabaseTreeSource): List<String>? =
        rows.singleOrNull { row ->
            row.path.size in 1..2 && row.path.last().matchesTreeLabel(source.name, ignoreCase = true)
        }?.path

    private fun isGroupPath(
        path: List<String>,
        root: List<String>,
        target: DatabaseTreeTarget,
    ): Boolean {
        if (!path.isUnder(root)) return false
        val relative = path.drop(root.size)
        if (relative.isEmpty() || !relative.last().matchesTreeLabel(target.group.label, ignoreCase = true)) return false
        val ancestors = relative.dropLast(1)
        return ancestors.size <= 2 &&
            ancestors.all(target.source::isContainer) &&
            (target.source.schema == null ||
                ancestors.lastOrNull()?.matchesTreeLabel(target.source.schema, ignoreCase = true) == true)
    }

    /** Preserve the old exact-one visible object requirement, also proving its source and group. */
    fun exactRows(rows: List<DatabaseTreeRow>): List<DatabaseTreeRow>? {
        val selected = targets.map { target ->
            val root = sourceRoot(rows, target.source) ?: return null
            val match = rows.singleOrNull { it.path.lastOrNull()?.matchesTreeLabel(target.name) == true }
                ?: return null
            val groupPath = match.path.dropLast(1)
            if (match.row < 0 || !isGroupPath(groupPath, root, target) || uniquePath(rows, groupPath) == null) {
                return null
            }
            match
        }
        return selected.takeIf { it.map(DatabaseTreeRow::row).distinct().size == selected.size }
    }

    /** Only visible ancestors and actual object groups; never a table child or metadata subtree. */
    fun expansionPaths(rows: List<DatabaseTreeRow>): List<List<String>> {
        val groups = mutableListOf<List<String>>()
        val containers = mutableListOf<List<String>>()
        for (source in targets.map(DatabaseTreeTarget::source).distinct()) {
            val root = sourceRoot(rows, source) ?: continue
            for (row in rows) {
                if (!row.path.isUnder(root)) continue
                val relative = row.path.drop(root.size)
                when {
                    targets.any { it.source == source && isGroupPath(row.path, root, it) } ->
                        groups += row.path
                    relative.size <= 2 && relative.all(source::isContainer) ->
                        containers += row.path
                }
            }
        }
        // Resolve again by an unambiguous full path before any expansion. Prioritize
        // visible table/view groups over walking already-open container levels.
        return (groups + containers.sortedBy { it.size }).distinct()
            .filter { path -> uniquePath(rows, path) != null }
    }

    /** At most one actual expansion per existing bounded readiness poll. */
    fun advance(
        snapshot: () -> List<DatabaseTreeRow>,
        tryExpand: (List<String>) -> Boolean,
    ): List<DatabaseTreeRow> {
        val visible = snapshot()
        if (exactRows(visible) != null) return visible
        return if (expansionPaths(visible).any(tryExpand)) snapshot() else visible
    }

    /** The actual row of each stable Swing TreePath must still bind to its fresh exact source/group/object row. */
    fun identityMatches(expected: List<DatabaseTreeRow>?, handleRows: List<Int>): Boolean =
        expected != null && expected.size == targets.size && handleRows.size == targets.size &&
            handleRows.all { it >= 0 } && handleRows.distinct().size == handleRows.size &&
            expected.map(DatabaseTreeRow::row) == handleRows

    /**
     * Stable actual Swing handles and selection count prove the entire selected set.
     * The SDK's rendered selected paths project the hidden/visible root differently
     * from its expanded paths; independently prove exact rendered leaf names, not
     * equality of renderer path lists or removal of an arbitrary ancestor.
     */
    fun selectionMatches(
        expected: List<DatabaseTreeRow>?,
        handleRows: List<Int>,
        pathSelected: List<Boolean>,
        selectionCount: Int,
        renderedSelected: List<List<String>>,
    ): Boolean =
        identityMatches(expected, handleRows) &&
            pathSelected.size == targets.size && pathSelected.all { it } &&
            selectionCount == targets.size && renderedSelected.size == targets.size &&
            targets.all { target ->
                renderedSelected.count { path -> path.lastOrNull()?.matchesTreeLabel(target.name) == true } == 1
            }

    companion object {
        fun uniquePath(rows: List<DatabaseTreeRow>, path: List<String>): DatabaseTreeRow? =
            rows.singleOrNull { it.path == path && it.row >= 0 }

        fun matchesCurrentIdentity(rows: List<DatabaseTreeRow>, path: List<String>, handleRow: Int): Boolean =
            handleRow >= 0 && uniquePath(rows, path)?.row == handleRow
    }
}
