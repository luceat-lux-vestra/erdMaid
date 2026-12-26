package com.algorist.erdmaid.integration

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class DatabaseTreeReadinessTest {
    private val h2 = DatabaseTreeSource(
        "erdMaid H2 2.5.252", "PUBLIC", setOf("PUBLIC"), "ERDMAID_E2E_",
    )
    private val sqlite = DatabaseTreeSource("erdMaid SQLite 3.54.1.0", null, setOf("main", "erdmaid-e2e", "erdmaid-e2e.sqlite"))
    private val source = listOf(h2.name + "  1")
    private val database = source + "ERDMAID_E2E_00000000000000000000000000000000  3 of 4"
    private val schema = database + "PUBLIC"
    private val tables = schema + "tables  10"
    private val views = schema + "views  1"
    private val orders = tables + "ERDMAID_H2_ORDERS"
    private val users = tables + "ERDMAID_H2_USERS"
    private val sqliteSource = listOf(sqlite.name + "  1")
    private val sqliteSchema = sqliteSource + "main"
    private val sqliteTables = sqliteSchema + "tables  8"
    private val sqliteUsers = sqliteTables + "ERDMAID_SQLITE_USERS"
    private val readiness = DatabaseTreeReadiness(
        listOf(
            DatabaseTreeTarget(h2, DatabaseObjectGroup.TABLES, "ERDMAID_H2_ORDERS"),
            DatabaseTreeTarget(h2, DatabaseObjectGroup.TABLES, "ERDMAID_H2_USERS"),
        ),
    )

    private fun rows(vararg paths: List<String>): List<DatabaseTreeRow> =
        paths.mapIndexed { index, path -> DatabaseTreeRow(index, path) }

    @Test
    fun actualDataGripFailureSnapshotSelectsOnlyTheUnopenedPublicGroup() {
        val paths = checkNotNull(javaClass.getResourceAsStream("/fixtures/datagrip-51955523847-visible-paths.txt"))
            .bufferedReader().use { reader ->
                // The fixture brackets each actual rendered line to preserve its trailing spaces.
                reader.readLines().map { line ->
                    require(line.startsWith('[') && line.endsWith(']'))
                    line.substring(1, line.lastIndex).split(" | ")
                }
            }
        val actual = rows(*paths.toTypedArray())
        assertEquals(201, actual.size)
        assertNull(readiness.exactRows(actual), "The actual native failure must remain a failed readiness condition")
        val candidates = readiness.expansionPaths(actual)
        val group = candidates.first()
        assertEquals("PUBLIC ", group[group.lastIndex - 1])
        assertEquals("tables  10", group.last())
        assertTrue(candidates.none { path ->
            path.any { it.trim() in setOf("ERDMAID_ARCHIVE", "ERDMAID_SALES", "Database Objects", "ORDERS", "USERS") }
        })
        var live = actual
        val expanded = mutableListOf<List<String>>()
        val after = readiness.advance({ live }) { chosen ->
            expanded += chosen
            live = live + listOf(
                DatabaseTreeRow(301, chosen + "ERDMAID_H2_ORDERS"),
                DatabaseTreeRow(302, chosen + "ERDMAID_H2_USERS"),
            )
            true
        }
        assertEquals(listOf(group), expanded)
        assertEquals(listOf(301, 302), readiness.exactRows(after)?.map { it.row })
    }

    @Test
    fun delayedPublicSchemaAndGroupAreRevisitedWithFreshSnapshots() {
        var visible = rows(source, database)
        val expanded = mutableSetOf(source, database)
        assertNull(readiness.exactRows(visible))
        val noProgress = readiness.advance({ visible }) { path -> expanded.add(path) }
        assertEquals(visible, noProgress)
        // Metadata arrives after earlier depth passes; PUBLIC must now be visited.
        visible = rows(source, database, database + "ERDMAID_ARCHIVE", schema)
        var attempts = 0
        val next = readiness.advance({ visible }) { path ->
            if (!expanded.add(path)) return@advance false
            assertEquals(schema, path)
            attempts++
            visible = rows(source, database, database + "ERDMAID_ARCHIVE", schema, tables)
            true
        }
        assertEquals(1, attempts)
        assertNull(readiness.exactRows(next))
        val final = readiness.advance({ visible }) { path ->
            if (!expanded.add(path)) return@advance false
            assertEquals(tables, path)
            attempts++
            visible = rows(source, database, database + "ERDMAID_ARCHIVE", schema, tables, orders, users)
            true
        }
        assertEquals(2, attempts)
        assertNotNull(readiness.exactRows(final))
        val ready = readiness.advance({ visible }) { error("Ready state must not expand or retry") }
        assertEquals(final, ready)
    }

    @Test
    fun rowShiftRequiresCurrentUniquePathNotOldRowNumber() {
        val first = rows(source, database, schema, tables)
        val oldRow = DatabaseTreeReadiness.uniquePath(first, tables)!!.row
        assertEquals(3, oldRow)
        var current = first
        val expandedRows = mutableListOf<Int>()
        readiness.advance({ current }) { path ->
            assertEquals(tables, path)
            // An asynchronously inserted sibling invalidated the first snapshot.
            current = rows(source, database, database + "ERDMAID_ARCHIVE", schema, tables)
            val fresh = DatabaseTreeReadiness.uniquePath(current, path)!!
            assertFalse(fresh.row == oldRow)
            assertFalse(DatabaseTreeReadiness.matchesCurrentIdentity(current, path, oldRow))
            assertTrue(DatabaseTreeReadiness.matchesCurrentIdentity(current, path, fresh.row))
            assertFalse(DatabaseTreeReadiness.matchesCurrentIdentity(current, path, -1))
            // A second duplicate displayed path is ambiguous, even if the handle still maps to a row.
            assertFalse(DatabaseTreeReadiness.matchesCurrentIdentity(
                current + DatabaseTreeRow(99, path), path, fresh.row,
            ))
            expandedRows += fresh.row
            true
        }
        assertEquals(listOf(4), expandedRows)
        assertNull(DatabaseTreeReadiness.uniquePath(current + DatabaseTreeRow(99, tables), tables))
    }

    @Test
    fun absentDuplicateWrongSourceAndWrongGroupNeverCountAsReady() {
        assertNull(readiness.exactRows(rows(source, database, schema, tables)))
        assertNull(readiness.exactRows(rows(source, database, schema, tables, orders, users, users)))
        assertNull(readiness.exactRows(rows(source, database, schema, tables, orders, users, tables)))
        assertNull(readiness.exactRows(rows(source, database, schema, orders, users)))
        assertNull(readiness.exactRows(rows(source, database, schema, tables, orders, sqliteSource,
            sqliteTables + "ERDMAID_H2_USERS")))
        assertNull(readiness.exactRows(rows(source, database, schema, orders, views,
            views + "ERDMAID_H2_USERS")))
        assertNull(readiness.exactRows(rows(source, database, schema, tables, orders,
            database + "ERDMAID_SALES" + "tables 2" + "ERDMAID_H2_USERS")))
        assertNull(readiness.exactRows(rows(source, database, schema, tables, orders,
            orders + "columns 3" + "ERDMAID_H2_USERS")))
        val present = readiness.exactRows(rows(source, database, schema, tables, orders, users))!!
        val handleRows = present.map(DatabaseTreeRow::row)
        assertTrue(readiness.selectionMatches(present, handleRows, listOf(true, true), 2, listOf(users, orders)))
        assertFalse(readiness.selectionMatches(present, handleRows, listOf(true, true), 2, listOf(orders, orders)))
        // The leaf projection cannot make a wrong-origin actual handle acceptable.
        assertFalse(readiness.selectionMatches(null, handleRows, listOf(true, true), 2, listOf(orders, views + "ERDMAID_H2_USERS")))
    }

    @Test
    fun mixedDatasourceAndMixedViewTargetsKeepTheirExactIdentity() {
        val mixed = DatabaseTreeReadiness(
            listOf(
                DatabaseTreeTarget(h2, DatabaseObjectGroup.TABLES, "ERDMAID_H2_ORDERS"),
                DatabaseTreeTarget(sqlite, DatabaseObjectGroup.TABLES, "ERDMAID_SQLITE_USERS"),
            ),
        )
        val snapshot = rows(source, database, schema, tables, orders, sqliteSource, sqliteSchema, sqliteTables, sqliteUsers)
        assertEquals(listOf(4, 8), mixed.exactRows(snapshot)?.map { it.row })
        assertNull(mixed.exactRows(rows(source, database, schema, tables, orders, tables + "ERDMAID_SQLITE_USERS")))
        val mixedView = DatabaseTreeReadiness(
            listOf(
                DatabaseTreeTarget(h2, DatabaseObjectGroup.TABLES, "ERDMAID_H2_ORDERS"),
                DatabaseTreeTarget(h2, DatabaseObjectGroup.VIEWS, "ERDMAID_H2_ORDER_VIEW"),
            ),
        )
        val view = views + "ERDMAID_H2_ORDER_VIEW"
        assertNotNull(mixedView.exactRows(rows(source, database, schema, tables, orders, views, view)))
        assertNull(mixedView.exactRows(rows(source, database, schema, tables, orders, tables + "ERDMAID_H2_ORDER_VIEW")))
    }

    @Test
    fun rootHiddenSdkProjectionCannotRejectCorrectStableSelection() {
        val exact = readiness.exactRows(rows(source, database, schema, tables, orders, users))!!
        val handles = exact.map(DatabaseTreeRow::row)
        // Pinned SDK expanded paths drop a hidden root; selected paths retain it.
        val projected = listOf(listOf("hidden Swing root") + users, listOf("hidden Swing root") + orders)
        assertFalse(exact.map(DatabaseTreeRow::path).toSet() == projected.toSet())
        assertTrue(readiness.selectionMatches(exact, handles, listOf(true, true), 2, projected))
        assertFalse(readiness.selectionMatches(exact, handles.reversed(), listOf(true, true), 2, projected))
        assertFalse(readiness.selectionMatches(exact, handles, listOf(true, false), 2, projected))
        assertFalse(readiness.selectionMatches(exact, handles, listOf(true, true), 3, projected))
        assertFalse(readiness.selectionMatches(exact, listOf(handles[0], handles[0]), listOf(true, true), 2, projected))
        assertFalse(readiness.selectionMatches(exact, listOf(handles[0], -1), listOf(true, true), 2, projected))
    }

    @Test
    fun rootVisibleSdkProjectionStillRequiresFreshOriginGroupAndExactLeafSet() {
        val root = listOf("visible Swing root")
        val actual = rows(root, root + source, root + database, root + schema, root + tables, root + orders, root + users)
        val exact = readiness.exactRows(actual)!!
        val handles = exact.map(DatabaseTreeRow::row)
        // Pinned SDK expanded paths retain a visible root; selected paths drop it.
        val projected = listOf(orders, users)
        assertFalse(exact.map(DatabaseTreeRow::path).toSet() == projected.toSet())
        assertTrue(readiness.identityMatches(exact, handles))
        assertTrue(readiness.selectionMatches(exact, handles, listOf(true, true), 2, projected))
        assertFalse(readiness.selectionMatches(exact, handles, listOf(true, true), 2, listOf(orders, orders)))
        assertFalse(readiness.selectionMatches(exact, handles, listOf(true, true), 2, listOf(orders, views + "WRONG_LEAF")))
        val shifted = rows(root, root + source, root + database, root + schema, root + tables,
            root + tables + "other", root + orders, root + users)
        val current = readiness.exactRows(shifted)!!
        assertFalse(readiness.identityMatches(current, handles))
        assertTrue(readiness.selectionMatches(current, current.map(DatabaseTreeRow::row), listOf(true, true), 2, projected))
        val wrongGroup = readiness.exactRows(rows(root, root + source, root + database, root + schema,
            root + tables, root + orders, root + views, root + views + "ERDMAID_H2_USERS"))
        assertFalse(readiness.selectionMatches(wrongGroup, handles, listOf(true, true), 2, projected))
        val wrongSource = readiness.exactRows(rows(root, root + source, root + database, root + schema,
            root + tables, root + orders, root + sqliteSource, root + sqliteSchema, root + sqliteTables,
            root + sqliteTables + "ERDMAID_H2_USERS"))
        assertFalse(readiness.selectionMatches(wrongSource, handles, listOf(true, true), 2, projected))
    }

    @Test
    fun onePollExpandsAtMostOneEligibleContainerAndNeverAnObjectChild() {
        val snapshot = rows(source, database, schema, tables, orders, orders + "columns 3", views)
        val expanded = mutableListOf<List<String>>()
        repeat(3) {
            readiness.advance({ snapshot }) { path ->
                expanded += path
                true
            }
        }
        assertEquals(listOf(tables, tables, tables), expanded)
        // The surrounding actual Starter wait owns the original two-minute deadline;
        // an absent object remains unready on every poll, not a successful retry.
        assertNull(readiness.exactRows(snapshot))
    }
}
