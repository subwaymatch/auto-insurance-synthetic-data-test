// Lakefront's SQL viewer: a slimmed copy of Dataslope's SQLite workbench
// (app/_components/sql/SqlPlayground.tsx), running every query on the D1
// database through /api/query instead of on SQLite in the browser.
//
// What is kept from Dataslope: the layout and CSS, the schema sidebar, query
// tabs, the CodeMirror editor with schema-aware completion, the result grid
// (sorting, filtering, paging, column stats, download), Explain, the DDL
// viewer and query history. What is not: anything that changes the database
// (editing cells, adding rows, structure changes, imports), several databases,
// settings, the ER diagram and the boot overlay. The data is read-only, and
// the Worker refuses any statement that is not a read (workers/sqlGuard.ts).

import { startTransition, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { Toast } from "@base-ui/react/toast";
import { EditorState, type Extension } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { BookOpen, Code2, Database, Moon, Network, Sun, Table2 } from "lucide-react";

import { themeFor } from "./cmExtensions";
import { applyMode, applyThemePalette, clearThemePalette } from "./playgroundTheme";
import { RunOverlay } from "./RunOverlay";
import { fetchAllRows, fetchSchema, query, toResultSet, type SchemaResponse } from "./d1/client";
import { DdlViewerDialog } from "./sql/components/DdlViewerDialog";
import { ExplainPlanDialog } from "./sql/components/ExplainPlanDialog";
import { QueryHistoryPane } from "./sql/components/QueryHistoryPane";
import { ResultView } from "./sql/components/ResultView";
import { SchemaItem } from "./sql/components/SchemaItem";
import { SchemaLeafItem } from "./sql/components/SchemaLeafItem";
import { SchemaSection } from "./sql/components/SchemaSection";
import { SqlEditorLeadingActions } from "./sql/components/SqlEditorLeadingActions";
import { SqlEditorToolbar } from "./sql/components/SqlEditorToolbar";
import { SqlTabBar } from "./sql/components/SqlTabBar";
import { ToastList } from "./sql/components/ToastList";
import { useEditorResultsSplit } from "./sql/hooks/useEditorResultsSplit";
import { useQueryHistory } from "./sql/hooks/useQueryHistory";
import {
  createSqlEditorExtensions,
  makeSqlAutocompletionExtension,
  makeSqlEditorCompartments,
  makeSqlLangExtension,
} from "./sql/shared/editorSetup";
import type { SqlCompletionSchema } from "./sql/sqlCompletion";
import type {
  ColumnKeyHints,
  ForeignKeyInfo,
  QueryRunResult,
  QueryTab,
  ResultSetExportScope,
  ResultSetExportSnapshot,
  TableColumnInfo,
} from "./sql/types";
import { buildExplainSql, explainBlocker, formatExplainResult } from "./sql/utils/explain";
import { useHasSavedQueries } from "./sql/utils/savedQueryPresence";
import { exportResultToCsv, exportResultToJson, exportResultToSql, toFileSafeName } from "./sql/utils/exportUtils";
import { bareTableSelectSource, splitSqlStatements, statementAtCursor, stripSqlComments } from "./sql/utils/sqlAnalysis";
import type { SqlMobilePane } from "./sql/utils/mobilePane";

const KEY = (name: string) => `lakefront:sql:${name}`;
/** Rows per request while the grid's "All" view scrolls. */
const INFINITE_PAGE_SIZE = 500;
/** The most rows "Download all" fetches; the full tables are release downloads. */
const EXPORT_ROW_CAP = 50_000;
/** Rows a statement in a multi-statement run can show. */
const SCRIPT_ROW_CAP = 1000;
const MIN_RUNNING_MS = 300;

const STARTER_SQL = `-- Double-click a table in the Tables list to see its rows.
-- Run with Ctrl+Enter (Cmd+Enter on a Mac). The database is read-only.
SELECT policy_status, COUNT(*) AS policies
FROM policy
GROUP BY policy_status
ORDER BY policies DESC;
`;

const quoteIdent = (name: string) => `"${name.replace(/"/g, '""')}"`;
const stripSemicolons = (sql: string) => sql.trim().replace(/\s*;+\s*$/, "");
const isSelectLike = (sql: string) => /^\s*(select|with|values)\b/i.test(stripSqlComments(sql));

function newTabId(): string {
  return `t_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

function newTab(title: string, code: string, kind?: QueryTab["kind"]): QueryTab {
  return { id: newTabId(), title, code, pristineCode: code, kind };
}

function loadTabs(): QueryTab[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(KEY("tabs")) ?? "null") as QueryTab[] | null;
    if (Array.isArray(parsed) && parsed.length > 0) {
      return parsed
        .filter((t) => t && typeof t.id === "string" && typeof t.code === "string")
        .map((t) => ({
          id: t.id,
          title: typeof t.title === "string" ? t.title : "Query",
          code: t.code,
          pristineCode: typeof t.pristineCode === "string" ? t.pristineCode : t.code,
          kind: t.kind === "view-data" ? "view-data" : undefined,
        }));
    }
  } catch {
    // Corrupt or unavailable storage: start over.
  }
  return [newTab("Query 1", STARTER_SQL)];
}

function saveTabs(tabs: QueryTab[]) {
  try {
    localStorage.setItem(KEY("tabs"), JSON.stringify(tabs.filter((t) => t.kind !== "query-history")));
  } catch {
    // Private mode: tabs last for this visit only.
  }
}

function readNumber(key: string, fallback: number): number {
  try {
    const n = Number(localStorage.getItem(key));
    return localStorage.getItem(key) !== null && Number.isFinite(n) ? n : fallback;
  } catch {
    return fallback;
  }
}

/** The site's light/dark choice: the theme toggle's data-theme, else the OS. */
function siteIsDark(): boolean {
  const set = document.documentElement.dataset.theme;
  if (set === "dark" || set === "light") return set === "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function toggleSiteTheme() {
  const root = document.documentElement;
  root.dataset.theme = siteIsDark() ? "light" : "dark";
  try {
    localStorage.setItem("theme", root.dataset.theme);
  } catch {
    // Private mode.
  }
}

interface ExplainState {
  sql: string;
  plan: string;
}

interface DdlState {
  title: string;
  sql: string;
}

export default function LakefrontWorkbench() {
  return (
    <Toast.Provider timeout={2400}>
      <Workbench />
      <Toast.Portal>
        <Toast.Viewport className="toast-viewport">
          <ToastList />
        </Toast.Viewport>
      </Toast.Portal>
    </Toast.Provider>
  );
}

function Workbench() {
  const navigate = useNavigate();
  const toastManager = Toast.useToastManager();
  const showToast = useCallback(
    (title: string, kind: "info" | "warn" = "info") => {
      startTransition(() => {
        toastManager.add({ title, data: { kind } });
      });
    },
    [toastManager],
  );

  // ─── Theme: follows the site's light/dark toggle ─────────────────────
  const [editorTheme, setEditorTheme] = useState(() => (siteIsDark() ? "github-dark" : "github-light"));
  useEffect(() => {
    const sync = () => setEditorTheme(siteIsDark() ? "github-dark" : "github-light");
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", sync);
    document.body.classList.add("playground-active");
    return () => {
      observer.disconnect();
      media.removeEventListener("change", sync);
      document.body.classList.remove("playground-active");
      // The palette is written on <html>; the site's own pages use the same names.
      clearThemePalette();
    };
  }, []);
  useEffect(() => {
    applyThemePalette(editorTheme);
    applyMode(editorTheme);
  }, [editorTheme]);

  // ─── Schema ──────────────────────────────────────────────────────────
  const [schema, setSchema] = useState<SchemaResponse | null>(null);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    fetchSchema().then(
      (s) => live && setSchema(s),
      (e: unknown) => live && setSchemaError(e instanceof Error ? e.message : String(e)),
    );
    return () => {
      live = false;
    };
  }, []);
  const tables = useMemo(() => schema?.tables.map((t) => t.name) ?? [], [schema]);
  const views = useMemo(() => schema?.views.map((t) => t.name) ?? [], [schema]);
  const entityByName = useMemo(
    () => new Map([...(schema?.tables ?? []), ...(schema?.views ?? [])].map((e) => [e.name, e])),
    [schema],
  );
  const columnsByEntity = useMemo(() => {
    const out: Record<string, TableColumnInfo[]> = {};
    for (const [name, e] of entityByName) out[name] = e.columns.map((c) => ({ ...c, generated: null }));
    return out;
  }, [entityByName]);
  const foreignKeysByEntity = useMemo(() => {
    const out: Record<string, ForeignKeyInfo[]> = {};
    for (const [name, e] of entityByName) out[name] = e.foreignKeys;
    return out;
  }, [entityByName]);

  const [expandedEntities, setExpandedEntities] = useState<Set<string>>(() => new Set());
  const [tablesExpanded, setTablesExpanded] = useState(true);
  const [viewsExpanded, setViewsExpanded] = useState(true);
  const [indexesExpanded, setIndexesExpanded] = useState(false);
  const toggleEntityExpanded = useCallback((name: string) => {
    setExpandedEntities((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);
  const setAllExpanded = useCallback((names: string[], expand: boolean) => {
    setExpandedEntities((prev) => {
      const next = new Set(prev);
      for (const n of names) {
        if (expand) next.add(n);
        else next.delete(n);
      }
      return next;
    });
  }, []);

  // ─── Tabs ────────────────────────────────────────────────────────────
  const [tabs, setTabsState] = useState<QueryTab[]>(loadTabs);
  const tabsRef = useRef(tabs);
  const [activeTabId, setActiveTabIdState] = useState<string>(() => {
    try {
      const saved = localStorage.getItem(KEY("active-tab"));
      if (saved && tabsRef.current.some((t) => t.id === saved)) return saved;
    } catch {
      // Fall through.
    }
    return tabsRef.current[0].id;
  });
  const activeTabIdRef = useRef(activeTabId);
  const setTabs = useCallback((next: QueryTab[]) => {
    tabsRef.current = next;
    setTabsState(next);
    saveTabs(next);
  }, []);
  const setActiveTabId = useCallback((id: string) => {
    activeTabIdRef.current = id;
    setActiveTabIdState(id);
    try {
      localStorage.setItem(KEY("active-tab"), id);
    } catch {
      // Private mode.
    }
  }, []);
  const activeTab = tabs.find((t) => t.id === activeTabId) ?? tabs[0];

  const [resultsByTab, setResultsByTab] = useState<Record<string, QueryRunResult | null>>({});
  const resultsRef = useRef(resultsByTab);
  resultsRef.current = resultsByTab;
  const setResultForTab = useCallback((tabId: string, result: QueryRunResult | null) => {
    setResultsByTab((prev) => ({ ...prev, [tabId]: result }));
  }, []);
  const result = resultsByTab[activeTab.id] ?? null;

  const [globalPageSize, setGlobalPageSizeState] = useState(() => readNumber(KEY("page-size"), 100));
  const pageSizeRef = useRef(globalPageSize);
  const setGlobalPageSize = useCallback((n: number) => {
    pageSizeRef.current = n;
    setGlobalPageSizeState(n);
    try {
      localStorage.setItem(KEY("page-size"), String(n));
    } catch {
      // Private mode.
    }
  }, []);

  const { history, addHistoryEntry, clearHistory } = useQueryHistory(KEY("history"));
  // The history tab also lists saved queries, which outlive "Clear history", so History stays enabled while
  // either list has entries.
  const hasSavedQueries = useHasSavedQueries(KEY("saved-queries"));
  const [mobilePane, setMobilePane] = useState<SqlMobilePane>("editor");

  // ─── Running queries ─────────────────────────────────────────────────
  const [running, setRunning] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const stopQuery = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  interface RunOptions {
    sourceTable?: string;
    page?: number;
    /** The reader's own SQL, when `sql` is the grid's sort wrapper around it. */
    baseSql?: string;
    /** The row count, already known from an earlier page of the same query. */
    knownCount?: number;
    pageSize?: number;
    recordHistory?: boolean;
  }

  const runSqlForTab = useCallback(
    async (tabId: string, sql: string, source: string, opts: RunOptions = {}) => {
      const statements = splitSqlStatements(sql).map((s) => s.text);
      if (statements.length === 0) {
        showToast("Nothing to run, the query is empty.", "warn");
        return;
      }
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setRunning(true);
      const started = performance.now();
      const trimmed = sql.trim();
      const record = opts.recordHistory ?? true;
      let sourceTable = opts.sourceTable;
      if (!sourceTable && statements.length === 1) {
        const detected = bareTableSelectSource(statements[0]);
        if (detected && tables.includes(detected)) sourceTable = detected;
      }
      try {
        let next: QueryRunResult;
        if (statements.length === 1 && isSelectLike(statements[0])) {
          // One SELECT: page it on the server, like Dataslope's lazy pagination.
          const stmt = stripSemicolons(statements[0]);
          const setting = opts.pageSize ?? pageSizeRef.current;
          const pageSize = setting > 0 ? setting : INFINITE_PAGE_SIZE;
          const page = opts.page ?? 0;
          const res = await query(
            { sql: stmt, limit: pageSize, offset: page * pageSize, count: opts.knownCount === undefined },
            controller.signal,
          );
          const total =
            res.totalCount ?? opts.knownCount ?? res.offset + res.rows.length + (res.hasMore ? 1 : 0);
          next = {
            sets: [toResultSet(res)],
            elapsedMs: performance.now() - started,
            source,
            sourceTable,
            sourceTables: [sourceTable ?? null],
            lazySql: stmt,
            lazyBaseSql: stripSemicolons(opts.baseSql ?? stmt),
            lazyTotalCount: total,
            lazyPage: page,
            lazyPageSize: pageSize,
            lazyInfinite: setting === 0,
            querySql: stmt,
          };
        } else {
          // A script, an EXPLAIN or a PRAGMA: run each statement in turn.
          const sets: QueryRunResult["sets"] = [];
          const capped: number[] = [];
          for (const [i, stmt] of statements.entries()) {
            const res = await query({ sql: stripSemicolons(stmt), limit: SCRIPT_ROW_CAP }, controller.signal);
            sets.push(toResultSet(res));
            if (res.hasMore) capped.push(i + 1);
          }
          next = {
            sets,
            elapsedMs: performance.now() - started,
            source,
            sourceTable: statements.length === 1 ? sourceTable : undefined,
            sourceTables: statements.map((s) => {
              const t = bareTableSelectSource(s);
              return t && tables.includes(t) ? t : null;
            }),
            querySql: stripSemicolons(trimmed),
          };
          if (capped.length > 0) {
            showToast(
              `Showing the first ${SCRIPT_ROW_CAP.toLocaleString()} rows of statement ${capped.join(", ")}. Run a statement on its own to page through every row.`,
              "warn",
            );
          }
        }
        setResultForTab(tabId, next);
        if (record) {
          addHistoryEntry({ sql: trimmed, source, executedAt: Date.now(), elapsedMs: next.elapsedMs, success: true });
        }
        const wait = MIN_RUNNING_MS - (performance.now() - started);
        if (wait > 0) await new Promise((r) => setTimeout(r, wait));
      } catch (e) {
        const elapsedMs = performance.now() - started;
        if (controller.signal.aborted) {
          if (abortRef.current === controller) showToast("Stopped waiting for the query.");
        } else {
          const message = e instanceof Error ? e.message : String(e);
          setResultForTab(tabId, { sets: [], elapsedMs, error: message, source, sourceTable, querySql: trimmed });
          if (record) {
            addHistoryEntry({ sql: trimmed, source, executedAt: Date.now(), elapsedMs, success: false, error: message });
          }
        }
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
          setRunning(false);
        }
      }
    },
    [addHistoryEntry, setResultForTab, showToast, tables],
  );

  const handleLoadPage = useCallback(
    (sql: string, page: number, explicitPageSize?: number) => {
      const tabId = activeTabIdRef.current;
      const cur = resultsRef.current[tabId];
      const baseSql = cur?.lazyBaseSql ?? cur?.lazySql;
      void runSqlForTab(tabId, sql, cur?.source ?? sql, {
        sourceTable: cur?.sourceTable,
        page,
        baseSql,
        // Sorting and paging leave the count alone; only a new query changes it.
        knownCount: baseSql !== undefined ? cur?.lazyTotalCount : undefined,
        pageSize: explicitPageSize,
        recordHistory: false,
      });
    },
    [runSqlForTab],
  );

  const handleLoadMorePage = useCallback((sql: string, page: number) => {
    const tabId = activeTabIdRef.current;
    const cur = resultsRef.current[tabId];
    if (!cur?.lazySql || !cur.lazyInfinite) return;
    const pageSize = cur.lazyPageSize ?? INFINITE_PAGE_SIZE;
    const offset = page * pageSize;
    const set = cur.sets[0];
    if (!set || set.values.length !== offset) return;
    query({ sql, limit: pageSize, offset })
      .then((res) => {
        if (res.rows.length === 0) return;
        setResultsByTab((prev) => {
          const latest = prev[tabId];
          const latestSet = latest?.sets[0];
          if (!latest?.lazyInfinite || !latestSet || latestSet.values.length !== offset) return prev;
          return {
            ...prev,
            [tabId]: {
              ...latest,
              sets: [{ ...latestSet, values: [...latestSet.values, ...toResultSet(res).values] }, ...latest.sets.slice(1)],
            },
          };
        });
      })
      .catch(() => {
        // Keep the rows already shown if the next chunk fails.
      });
  }, []);

  // ─── Editor ──────────────────────────────────────────────────────────
  const editorHostRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const compartmentsRef = useRef(makeSqlEditorCompartments());
  const baseExtensionsRef = useRef<Extension[] | null>(null);
  const editorStatesRef = useRef(new Map<string, EditorState>());
  const langExtRef = useRef<Extension>([]);
  const completionExtRef = useRef<Extension | null>(null);
  const editorThemeRef = useRef(editorTheme);
  editorThemeRef.current = editorTheme;
  const [hasEditorSelection, setHasEditorSelection] = useState(false);
  // Why Explain has nothing to act on at the cursor (an empty editor, a CREATE TABLE, …), or null when it does.
  // Reported by the editor (`onActiveSqlChange`) and shown as the disabled button's tooltip.
  const [explainBlock, setExplainBlock] = useState<string | null>(null);
  const [hasMultipleStatements, setHasMultipleStatements] = useState(false);
  const isMac = useMemo(() => /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent), []);

  const runActiveTab = useCallback(() => {
    const tab = tabsRef.current.find((t) => t.id === activeTabIdRef.current);
    if (!tab) return;
    const code = tab.kind === "view-data" ? tab.code : (viewRef.current?.state.doc.toString() ?? tab.code);
    setMobilePane("results");
    void runSqlForTab(tab.id, code, tab.title);
  }, [runSqlForTab]);

  const runText = useCallback(
    (sql: string) => {
      const tab = tabsRef.current.find((t) => t.id === activeTabIdRef.current);
      if (!tab) return;
      setMobilePane("results");
      void runSqlForTab(tab.id, sql, tab.title);
    },
    [runSqlForTab],
  );

  // The editor's callbacks are bound once, so they read the latest handlers through refs.
  const runActiveTabRef = useRef(runActiveTab);
  runActiveTabRef.current = runActiveTab;
  const runTextRef = useRef(runText);
  runTextRef.current = runText;
  const codeSaveTimer = useRef<number | null>(null);

  const editorStateFor = useCallback((tab: QueryTab): EditorState => {
    const saved = editorStatesRef.current.get(tab.id);
    if (saved) return saved;
    const state = EditorState.create({ doc: tab.code, extensions: baseExtensionsRef.current ?? [] });
    editorStatesRef.current.set(tab.id, state);
    return state;
  }, []);

  // A saved state keeps the compartments it was saved with; bring them up to date.
  const refreshCompartments = useCallback((view: EditorView) => {
    const c = compartmentsRef.current;
    view.dispatch({
      effects: [
        c.theme.reconfigure(themeFor(editorThemeRef.current)),
        c.lang.reconfigure(langExtRef.current),
        ...(completionExtRef.current ? [c.completion.reconfigure(completionExtRef.current)] : []),
      ],
    });
  }, []);

  useEffect(() => {
    const host = editorHostRef.current;
    if (!host) return;
    baseExtensionsRef.current = createSqlEditorExtensions({
      dialect: "sqlite",
      compartments: compartmentsRef.current,
      initialTheme: editorThemeRef.current,
      initialWordWrap: false,
      onDocChange: (code) => {
        setHasMultipleStatements(splitSqlStatements(code).length > 1);
        const id = activeTabIdRef.current;
        const next = tabsRef.current.map((t) => (t.id === id ? { ...t, code } : t));
        tabsRef.current = next;
        if (codeSaveTimer.current !== null) window.clearTimeout(codeSaveTimer.current);
        codeSaveTimer.current = window.setTimeout(() => {
          setTabsState(tabsRef.current);
          saveTabs(tabsRef.current);
        }, 300);
      },
      onSelectionChange: setHasEditorSelection,
      onActiveSqlChange: (sql) => setExplainBlock(explainBlocker("sqlite", sql)),
      onRunSelection: (text) => runTextRef.current(text),
      onRunAll: () => runActiveTabRef.current(),
    });
    const tab = tabsRef.current.find((t) => t.id === activeTabIdRef.current) ?? tabsRef.current[0];
    const view = new EditorView({ state: editorStateFor(tab), parent: host });
    viewRef.current = view;
    setHasMultipleStatements(splitSqlStatements(tab.code).length > 1);
    void makeSqlLangExtension("sqlite").then((ext) => {
      if (viewRef.current !== view) return;
      langExtRef.current = ext;
      refreshCompartments(view);
    });
    return () => {
      if (codeSaveTimer.current !== null) {
        window.clearTimeout(codeSaveTimer.current);
        saveTabs(tabsRef.current);
      }
      editorStatesRef.current.set(activeTabIdRef.current, view.state);
      view.destroy();
      viewRef.current = null;
    };
  }, [editorStateFor, refreshCompartments]);

  // Swap the editor's document when the active tab changes.
  const shownTabRef = useRef(activeTabId);
  useEffect(() => {
    const view = viewRef.current;
    if (!view || shownTabRef.current === activeTabId) return;
    editorStatesRef.current.set(shownTabRef.current, view.state);
    shownTabRef.current = activeTabId;
    const tab = tabsRef.current.find((t) => t.id === activeTabId);
    if (!tab) return;
    view.setState(editorStateFor(tab));
    refreshCompartments(view);
    setHasEditorSelection(!view.state.selection.main.empty);
    setHasMultipleStatements(splitSqlStatements(view.state.doc.toString()).length > 1);
  }, [activeTabId, editorStateFor, refreshCompartments]);

  useEffect(() => {
    const view = viewRef.current;
    if (view) view.dispatch({ effects: compartmentsRef.current.theme.reconfigure(themeFor(editorTheme)) });
  }, [editorTheme]);

  // Schema-aware completion once the schema arrives.
  useEffect(() => {
    if (!schema) return;
    const completion: SqlCompletionSchema = { entities: [], schemas: ["main"] };
    const langSchema: Record<string, string[]> = {};
    for (const e of [...schema.tables, ...schema.views]) {
      langSchema[e.name] = e.columns.map((c) => c.name);
      completion.entities.push({
        name: e.name,
        kind: e.kind,
        columns: e.columns.map((c) => ({ name: c.name, type: c.type })),
        foreignKeys: e.foreignKeys.map((fk) => ({ column: fk.from, refEntity: fk.table, refColumn: fk.to })),
      });
    }
    completionExtRef.current = makeSqlAutocompletionExtension(completion, "sqlite");
    let cancelled = false;
    void makeSqlLangExtension("sqlite", langSchema).then((ext) => {
      if (cancelled) return;
      langExtRef.current = ext;
      const view = viewRef.current;
      if (view) refreshCompartments(view);
    });
    return () => {
      cancelled = true;
    };
  }, [schema, refreshCompartments]);

  const [isFormatting, setIsFormatting] = useState(false);
  const formatCode = useCallback(async () => {
    const view = viewRef.current;
    if (!view) return;
    const code = view.state.doc.toString();
    if (!code.trim()) return;
    setIsFormatting(true);
    try {
      const { format } = await import("sql-formatter");
      const formatted = format(code, { language: "sqlite" });
      if (formatted === code) {
        showToast("Already formatted, nothing to change.");
        return;
      }
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: formatted } });
    } catch {
      showToast("This SQL could not be formatted.", "warn");
    } finally {
      setIsFormatting(false);
    }
  }, [showToast]);

  const runCurrentSelection = useCallback(() => {
    const view = viewRef.current;
    if (!view) return;
    const sel = view.state.selection.main;
    if (!sel.empty) runText(view.state.sliceDoc(sel.from, sel.to));
  }, [runText]);

  const runStatementAtCursor = useCallback(() => {
    const view = viewRef.current;
    if (!view) return;
    const stmt = statementAtCursor(view.state.doc.toString(), view.state.selection.main.head);
    if (stmt) runText(stmt.text);
  }, [runText]);

  // ─── Tab actions ─────────────────────────────────────────────────────
  const activateTab = useCallback(
    (id: string) => {
      setActiveTabId(id);
      const tab = tabsRef.current.find((t) => t.id === id);
      // A table tab reopened from an earlier visit has no rows yet.
      if (tab?.kind === "view-data" && !resultsRef.current[id]) {
        void runSqlForTab(id, tab.code, `Table: ${tab.title}`, { sourceTable: tab.title, recordHistory: false });
      }
    },
    [runSqlForTab, setActiveTabId],
  );

  const openTab = useCallback(
    (tab: QueryTab) => {
      setTabs([...tabsRef.current, tab]);
      setActiveTabId(tab.id);
    },
    [setTabs, setActiveTabId],
  );

  const openTabAndRun = useCallback(
    (title: string, sql: string, opts: RunOptions = {}) => {
      const tab = newTab(title, sql);
      openTab(tab);
      setMobilePane("results");
      void runSqlForTab(tab.id, sql, title, opts);
    },
    [openTab, runSqlForTab],
  );

  const nextQueryTitle = useCallback(() => {
    const used = new Set(tabsRef.current.map((t) => t.title));
    let n = 1;
    while (used.has(`Query ${n}`)) n++;
    return `Query ${n}`;
  }, []);

  const addTab = useCallback(() => {
    openTab(newTab(nextQueryTitle(), ""));
    setMobilePane("editor");
    requestAnimationFrame(() => viewRef.current?.focus());
  }, [nextQueryTitle, openTab]);

  const closeTabs = useCallback(
    (ids: Set<string>) => {
      let next = tabsRef.current.filter((t) => !ids.has(t.id));
      for (const id of ids) editorStatesRef.current.delete(id);
      if (next.length === 0) next = [newTab("Query 1", "")];
      setTabs(next);
      setResultsByTab((prev) => {
        const out = { ...prev };
        for (const id of ids) delete out[id];
        return out;
      });
      if (ids.has(activeTabIdRef.current)) {
        const oldIndex = tabsRef.current.findIndex((t) => t.id === activeTabIdRef.current);
        activateTab(next[Math.min(Math.max(oldIndex, 0), next.length - 1)].id);
      }
    },
    [activateTab, setTabs],
  );

  const closeTab = useCallback((id: string) => closeTabs(new Set([id])), [closeTabs]);
  const closeOtherTabs = useCallback(
    (id: string) => closeTabs(new Set(tabsRef.current.filter((t) => t.id !== id).map((t) => t.id))),
    [closeTabs],
  );
  const closeAllTabs = useCallback(
    () => closeTabs(new Set(tabsRef.current.map((t) => t.id))),
    [closeTabs],
  );
  const renameTab = useCallback(
    (id: string, title: string) => {
      setTabs(tabsRef.current.map((t) => (t.id === id ? { ...t, title } : t)));
    },
    [setTabs],
  );
  const duplicateTab = useCallback(
    (id: string) => {
      const tab = tabsRef.current.find((t) => t.id === id);
      if (!tab) return;
      const code = editorStatesRef.current.get(id)?.doc.toString() ?? (id === activeTabIdRef.current ? viewRef.current?.state.doc.toString() : undefined) ?? tab.code;
      openTab(newTab(`${tab.title} (copy)`, code));
    },
    [openTab],
  );

  const openHistoryTab = useCallback(() => {
    const existing = tabsRef.current.find((t) => t.kind === "query-history");
    if (existing) setActiveTabId(existing.id);
    else openTab(newTab("History", "", "query-history"));
  }, [openTab, setActiveTabId]);

  // ─── Sidebar actions ─────────────────────────────────────────────────
  const previewTable = useCallback(
    (name: string, kind: "table" | "view") => {
      const sql = `SELECT * FROM ${quoteIdent(name)};`;
      setMobilePane("results");
      if (kind === "table") {
        const tab = newTab(name, sql, "view-data");
        openTab(tab);
        void runSqlForTab(tab.id, sql, `Table: ${name}`, { sourceTable: name });
      } else {
        openTabAndRun(name, sql);
      }
    },
    [openTab, openTabAndRun, runSqlForTab],
  );

  const countEntityRows = useCallback(
    (name: string) => openTabAndRun(`${name} rows`, `SELECT COUNT(*) AS rows FROM ${quoteIdent(name)};`),
    [openTabAndRun],
  );
  const describeEntity = useCallback(
    (name: string) => openTabAndRun(`${name} structure`, `PRAGMA table_info(${quoteIdent(name)});`),
    [openTabAndRun],
  );
  const copyName = useCallback(
    (name: string) => {
      navigator.clipboard.writeText(name).then(
        () => showToast(`Copied "${name}".`),
        () => showToast("Could not copy to the clipboard.", "warn"),
      );
    },
    [showToast],
  );
  const rowCounts = useRef(new Map<string, Promise<number>>());
  const getRowCount = useCallback((name: string) => {
    let pending = rowCounts.current.get(name);
    if (!pending) {
      pending = query({ sql: `SELECT COUNT(*) AS n FROM ${quoteIdent(name)}` })
        .then((res) => Number(res.rows[0]?.[0] ?? 0))
        .catch(() => {
          rowCounts.current.delete(name);
          return 0;
        });
      rowCounts.current.set(name, pending);
    }
    return pending;
  }, []);
  const openDocs = useCallback((name: string) => navigate(`/data-dictionary/${name}/`), [navigate]);

  const [ddl, setDdl] = useState<DdlState | null>(null);
  const viewDdl = useCallback(
    (name: string) => {
      const entity = entityByName.get(name);
      if (!entity) return;
      const indexSql = (schema?.indexes ?? []).filter((i) => i.table === name).map((i) => `${i.sql};`);
      setDdl({ title: name, sql: [`${entity.sql};`, ...indexSql].join("\n\n") });
    },
    [entityByName, schema],
  );
  const viewLeafDdl = useCallback(
    (name: string) => {
      const leaf = [...(schema?.indexes ?? []), ...(schema?.triggers ?? [])].find((i) => i.name === name);
      if (leaf) setDdl({ title: name, sql: `${leaf.sql};` });
    },
    [schema],
  );

  // ─── Explain ─────────────────────────────────────────────────────────
  const [explain, setExplain] = useState<ExplainState | null>(null);
  const handleExplain = useCallback(async () => {
    const view = viewRef.current;
    if (!view) return;
    const sel = view.state.selection.main;
    const doc = view.state.doc.toString();
    let target = doc;
    if (!sel.empty) target = view.state.sliceDoc(sel.from, sel.to);
    else if (splitSqlStatements(doc).length > 1) target = statementAtCursor(doc, sel.head)?.text ?? doc;
    const stmt = stripSemicolons(target);
    if (!stmt) {
      showToast("Nothing to explain, the query is empty.", "warn");
      return;
    }
    if (splitSqlStatements(stmt).length > 1) {
      showToast("Put the cursor in one statement to explain it.", "warn");
      return;
    }
    try {
      const res = await query({ sql: buildExplainSql("sqlite", stmt) });
      setExplain({ sql: stmt, plan: formatExplainResult(res.columns, res.rows) });
    } catch (e) {
      showToast(`Explain failed: ${e instanceof Error ? e.message : String(e)}`, "warn");
    }
  }, [showToast]);

  // ─── Downloads ───────────────────────────────────────────────────────
  const exportSnapshotRef = useRef<ResultSetExportSnapshot | null>(null);
  const setExportSnapshot = useCallback((s: ResultSetExportSnapshot | null) => {
    exportSnapshotRef.current = s;
  }, []);
  const handleExport = useCallback(
    async (format: "csv" | "json" | "sql" | "parquet" | "xlsx", scope: ResultSetExportScope) => {
      const cur = resultsRef.current[activeTabIdRef.current];
      const snapshot = exportSnapshotRef.current;
      if (!cur || cur.sets.length === 0) return;
      const set = (snapshot ? cur.sets[snapshot.setIndex] : null) ?? cur.sets.find((s) => s !== null);
      if (!set) return;
      const columns = snapshot?.columns ?? set.columns;
      let rows = set.values;
      if (scope === "page" && snapshot) {
        rows = snapshot.rows;
      } else if (cur.lazySql !== undefined && (snapshot?.setIndex ?? 0) === 0) {
        try {
          const all = await fetchAllRows(cur.lazySql, EXPORT_ROW_CAP);
          rows = all.result.values;
          if (all.truncated) {
            showToast(
              `Downloaded the first ${EXPORT_ROW_CAP.toLocaleString()} rows. Every table is on the Get the Data page in full.`,
              "warn",
            );
          }
        } catch (e) {
          showToast(`Download failed: ${e instanceof Error ? e.message : String(e)}`, "warn");
          return;
        }
      } else if (snapshot) {
        rows = snapshot.allRows;
      }
      const title = tabsRef.current.find((t) => t.id === activeTabIdRef.current)?.title ?? "result_set";
      const filename = `${toFileSafeName(title)} (${scope === "page" ? "current page" : "all rows"}, ${rows.length} row${rows.length === 1 ? "" : "s"}).${format}`;
      const opts = { columnTypes: set.columnTypes, tableName: cur.sourceTable ?? toFileSafeName(title), dialect: "sqlite" as const };
      if (format === "csv") exportResultToCsv(columns, rows, filename, opts);
      else if (format === "json") exportResultToJson(columns, rows, filename, opts);
      else if (format === "sql") exportResultToSql(columns, rows, filename, opts);
    },
    [showToast],
  );

  // ─── Result metadata: PK / FK icons on a table's columns ─────────────
  const tableMetaFor = useCallback(
    (name: string) => {
      const cols = columnsByEntity[name];
      const fks = foreignKeysByEntity[name];
      if (!cols && !fks) return undefined;
      const keyHints: ColumnKeyHints = {
        pk: new Set((cols ?? []).filter((c) => c.pk > 0).map((c) => c.name)),
        fk: new Map((fks ?? []).map((fk) => [fk.from, fk])),
      };
      return { keyHints };
    },
    [columnsByEntity, foreignKeysByEntity],
  );
  const resultKeyHints = useMemo(
    () => (result?.sourceTable ? tableMetaFor(result.sourceTable)?.keyHints : undefined),
    [result, tableMetaFor],
  );

  // ─── ?sql= opens a tab (the data dictionary's "Open in the SQL viewer") ──
  const handledUrlSql = useRef(false);
  useEffect(() => {
    if (handledUrlSql.current || !schema) return;
    handledUrlSql.current = true;
    const params = new URLSearchParams(window.location.search);
    const sql = params.get("sql");
    if (!sql) return;
    window.history.replaceState(window.history.state, "", window.location.pathname);
    const table = bareTableSelectSource(sql);
    openTabAndRun(table && tables.includes(table) ? table : nextQueryTitle(), sql);
  }, [schema, tables, nextQueryTitle, openTabAndRun]);

  // ─── Layout: drag handles ────────────────────────────────────────────
  const shellRef = useRef<HTMLDivElement>(null);
  const sidebarResizerRef = useRef<HTMLDivElement>(null);
  const panesRef = useRef<HTMLDivElement>(null);
  const editorPaneRef = useRef<HTMLDivElement>(null);
  const resizerRef = useRef<HTMLDivElement>(null);
  const resultsPaneRef = useRef<HTMLDivElement>(null);
  const panesSplitStyle = useEditorResultsSplit(
    { resizer: resizerRef, panes: panesRef, editorPane: editorPaneRef, resultsPane: resultsPaneRef },
    KEY("editor-split"),
  );
  useEffect(() => {
    const shell = shellRef.current;
    const resizer = sidebarResizerRef.current;
    if (!shell || !resizer) return;
    const saved = readNumber(KEY("sidebar-width"), 0);
    if (saved >= 160 && saved <= 600) shell.style.setProperty("--sql-sidebar-width", `${saved}px`);
    let dragging = false;
    let startX = 0;
    let startW = 0;
    const onDown = (e: MouseEvent) => {
      dragging = true;
      startX = e.clientX;
      startW = (shell.firstElementChild as HTMLElement | null)?.offsetWidth ?? 270;
      resizer.classList.add("dragging");
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
    };
    const onMove = (e: MouseEvent) => {
      if (!dragging) return;
      const maxW = Math.max(200, Math.min(600, shell.offsetWidth - 320));
      shell.style.setProperty("--sql-sidebar-width", `${Math.max(160, Math.min(maxW, startW + e.clientX - startX))}px`);
    };
    const onUp = () => {
      if (!dragging) return;
      dragging = false;
      resizer.classList.remove("dragging");
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      const w = (shell.firstElementChild as HTMLElement | null)?.offsetWidth;
      if (w) {
        try {
          localStorage.setItem(KEY("sidebar-width"), String(w));
        } catch {
          // Private mode.
        }
      }
    };
    resizer.addEventListener("mousedown", onDown);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      resizer.removeEventListener("mousedown", onDown);
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  }, []);

  const kind = activeTab.kind;
  const panesClass = `sql-panes${kind === "view-data" ? " sql-panes--view-data" : ""}${kind === "query-history" ? " sql-panes--query-history" : ""}`;
  const hasResults = !!result;
  const indexes = schema?.indexes ?? [];
  const triggers = schema?.triggers ?? [];

  return (
    <div className="playground-root" data-mobile-pane={mobilePane}>
      <div className="playground-app">
        <header className="playground-header">
          <Link className="lf-brand" to="/" aria-label="Lakefront home">
            <img className="lf-logo-light" src="/static/lakefront-logo.svg" alt="Lakefront" width={96} height={18} />
            <img className="lf-logo-dark" src="/static/lakefront-logo-dark.svg" alt="Lakefront" width={96} height={18} />
          </Link>
          <span className="lf-title">SQL viewer</span>
          <span className="lf-read-only">Read-only · runs on the full dataset</span>
          <div className="header-sep" />
          <nav className="lf-header-links" aria-label="Lakefront">
            <Link className="header-btn" to="/data-dictionary/">
              <BookOpen size={14} aria-hidden="true" />
              <span className="lf-link-label">Dictionary</span>
            </Link>
            <Link className="header-btn" to="/data-model/">
              <Network size={14} aria-hidden="true" />
              <span className="lf-link-label">Data model</span>
            </Link>
            <button
              type="button"
              className="header-btn"
              onClick={toggleSiteTheme}
              aria-label={editorTheme === "github-dark" ? "Switch to light theme" : "Switch to dark theme"}
              title="Switch theme"
            >
              {editorTheme === "github-dark" ? <Sun size={14} aria-hidden="true" /> : <Moon size={14} aria-hidden="true" />}
            </button>
          </nav>
        </header>

        <div className="sql-shell" ref={shellRef}>
          <aside className="sql-sidebar" aria-label="Database explorer">
            <div className="lf-sidebar-heading">
              <span>Lakefront{schema ? ` · ${tables.length} tables` : ""}</span>
              <Link to="/data-dictionary/">Dictionary</Link>
            </div>
            <div className="sql-sidebar-body">
              <div className="sql-sidebar-content">
                <div className="sql-tree">
                  {schemaError && <p className="lf-schema-error">Could not load the tables: {schemaError}</p>}
                  <SchemaSection
                    label="Tables"
                    count={tables.length}
                    expanded={tablesExpanded}
                    onToggle={() => setTablesExpanded((v) => !v)}
                    emptyMessage={schema ? "No tables." : "Loading…"}
                    allExpanded={tables.length > 0 && tables.every((n) => expandedEntities.has(n))}
                    onExpandAll={() => {
                      setTablesExpanded(true);
                      setAllExpanded(tables, true);
                    }}
                    onCollapseAll={() => setAllExpanded(tables, false)}
                  >
                    {tables.map((name) => (
                      <SchemaItem
                        key={`t-${name}`}
                        name={name}
                        kind="table"
                        expanded={expandedEntities.has(name)}
                        columns={columnsByEntity[name]}
                        foreignKeys={foreignKeysByEntity[name]}
                        onToggleExpanded={toggleEntityExpanded}
                        onPreview={previewTable}
                        onStructure={describeEntity}
                        onCount={countEntityRows}
                        onCopy={copyName}
                        onViewDDL={viewDdl}
                        onOpenDocs={openDocs}
                        onGetRowCount={getRowCount}
                      />
                    ))}
                  </SchemaSection>
                  {views.length > 0 && (
                    <SchemaSection
                      label="Views"
                      count={views.length}
                      expanded={viewsExpanded}
                      onToggle={() => setViewsExpanded((v) => !v)}
                      emptyMessage="No views."
                    >
                      {views.map((name) => (
                        <SchemaItem
                          key={`v-${name}`}
                          name={name}
                          kind="view"
                          expanded={expandedEntities.has(name)}
                          columns={columnsByEntity[name]}
                          foreignKeys={foreignKeysByEntity[name]}
                          onToggleExpanded={toggleEntityExpanded}
                          onPreview={previewTable}
                          onStructure={describeEntity}
                          onCount={countEntityRows}
                          onCopy={copyName}
                          onViewDDL={viewDdl}
                          onGetRowCount={getRowCount}
                        />
                      ))}
                    </SchemaSection>
                  )}
                  <SchemaSection
                    label="Indexes"
                    count={indexes.length}
                    expanded={indexesExpanded}
                    onToggle={() => setIndexesExpanded((v) => !v)}
                    emptyMessage={schema ? "No indexes." : "Loading…"}
                  >
                    {indexes.map((ix) => (
                      <SchemaLeafItem key={`i-${ix.name}`} name={ix.name} kind="index" onCopy={copyName} onViewDDL={viewLeafDdl} />
                    ))}
                  </SchemaSection>
                  {triggers.length > 0 && (
                    <SchemaSection label="Triggers" count={triggers.length} expanded onToggle={() => {}} emptyMessage="">
                      {triggers.map((tr) => (
                        <SchemaLeafItem key={`tr-${tr.name}`} name={tr.name} kind="trigger" onCopy={copyName} onViewDDL={viewLeafDdl} />
                      ))}
                    </SchemaSection>
                  )}
                </div>
              </div>
            </div>
          </aside>

          <div
            className="sql-sidebar-resizer"
            ref={sidebarResizerRef}
            role="separator"
            aria-orientation="vertical"
            aria-label="Drag to resize tables panel"
            title="Drag to resize"
          />

          <div className={panesClass} role="main" ref={panesRef} style={panesSplitStyle}>
            <h1 className="playground-sr-title">Lakefront SQL viewer</h1>
            <SqlTabBar
              tabs={tabs}
              activeTabId={activeTab.id}
              onTabActivate={(id) => {
                const wasActive = id === activeTabIdRef.current;
                activateTab(id);
                const tab = tabsRef.current.find((t) => t.id === id);
                if (wasActive && !tab?.kind) viewRef.current?.focus();
              }}
              onTabClose={closeTab}
              onTabRename={renameTab}
              onTabDuplicate={duplicateTab}
              onTabCloseOthers={closeOtherTabs}
              onTabCloseAll={closeAllTabs}
              onReorderTabs={setTabs}
              onAddTab={addTab}
            />

            <div
              className="sql-editor-pane"
              ref={editorPaneRef}
              style={kind === "view-data" || kind === "query-history" ? { display: "none" } : undefined}
            >
              <div className="editor-wrap" ref={editorHostRef} />
              <SqlEditorToolbar
                leadingActions={
                  <SqlEditorLeadingActions
                    loaded
                    isFormatting={isFormatting}
                    onFormat={() => void formatCode()}
                    onOpenHistory={openHistoryTab}
                    hasHistory={history.length > 0 || hasSavedQueries}
                    running={running}
                    explainBlocker={explainBlock}
                    onExplain={() => void handleExplain()}
                  />
                }
                loaded
                running={running}
                hasEditorSelection={hasEditorSelection}
                hasMultipleStatements={hasMultipleStatements}
                isMac={isMac}
                onRunSelection={runCurrentSelection}
                onRunStatement={runStatementAtCursor}
                onRunAll={runActiveTab}
                onStop={stopQuery}
                stopTitle="Stop waiting for this query. Nothing in the database changes either way."
              />
            </div>

            <div
              className="sql-resizer"
              ref={resizerRef}
              role="separator"
              aria-orientation="horizontal"
              aria-label="Drag to resize editor and results"
              title="Drag to resize"
              style={kind === "view-data" || kind === "query-history" ? { display: "none" } : undefined}
            />

            <div
              className="sql-results-pane"
              ref={resultsPaneRef}
              style={kind === "query-history" ? { display: "none" } : undefined}
            >
              <div className="sql-results-body">
                <ResultView
                  result={result}
                  loading={false}
                  engineLabel="D1"
                  keyHints={resultKeyHints}
                  sourceTable={result?.sourceTable}
                  tableMetaFor={tableMetaFor}
                  globalPageSize={globalPageSize}
                  onSetGlobalPageSize={setGlobalPageSize}
                  onLoadPage={handleLoadPage}
                  onLoadMorePage={handleLoadMorePage}
                  onExportSnapshotChange={setExportSnapshot}
                  onExportResultSet={(format, scope) => void handleExport(format, scope)}
                  exportFormats={["csv", "json", "sql"]}
                  onOpenQueryTab={(title, sql) => openTabAndRun(title, sql)}
                  onRefresh={result?.querySql ? runActiveTab : undefined}
                />
              </div>
              <RunOverlay running={running} />
            </div>

            {kind === "query-history" && (
              <div className="sql-er-pane">
                <QueryHistoryPane
                  history={history}
                  theme={editorTheme}
                  onClear={clearHistory}
                  onOpenQueryTab={(title, sql) => openTabAndRun(title, sql)}
                  savedStorageKey={KEY("saved-queries")}
                />
              </div>
            )}
          </div>
        </div>

        <nav className="sql-mobile-tabs" role="tablist" aria-label="SQL viewer section">
          {(
            [
              ["schema", "Tables", Database],
              ["editor", "Editor", Code2],
              ["results", "Results", Table2],
            ] as const
          ).map(([pane, label, Icon]) => {
            const disabled = pane === "results" && !hasResults && mobilePane !== "results";
            return (
              <button
                key={pane}
                type="button"
                role="tab"
                aria-selected={mobilePane === pane}
                disabled={disabled}
                className={`sql-mobile-tab${mobilePane === pane ? " active" : ""}${disabled ? " disabled" : ""}`}
                onClick={() => setMobilePane(pane)}
              >
                <Icon size={18} aria-hidden="true" />
                <span>{label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      <ExplainPlanDialog
        open={explain !== null}
        onOpenChange={(open) => {
          if (!open) setExplain(null);
        }}
        querySql={explain?.sql ?? ""}
        plan={explain?.plan ?? ""}
        onCopied={() => showToast("Copied the plan.")}
        onCopyFailed={() => showToast("Could not copy to the clipboard.", "warn")}
      />
      <DdlViewerDialog
        open={ddl !== null}
        onOpenChange={(open) => {
          if (!open) setDdl(null);
        }}
        title={ddl?.title ?? ""}
        sql={ddl?.sql ?? ""}
        theme={editorTheme}
        onCopied={() => showToast("Copied the DDL.")}
        onCopyFailed={() => showToast("Could not copy to the clipboard.", "warn")}
      />
    </div>
  );
}
