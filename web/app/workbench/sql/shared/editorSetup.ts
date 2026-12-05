"use client";

import {
  acceptCompletion,
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  closeCompletion,
  completionKeymap,
  completionStatus,
  selectedCompletion,
  selectedCompletionIndex,
  startCompletion,
} from "@codemirror/autocomplete";
import {
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
} from "@codemirror/commands";
import {
  bracketMatching,
  indentOnInput,
  indentUnit,
} from "@codemirror/language";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { withCompletionTrigger } from "../../completion/completionPrefs";
import { completionPopupTheme } from "../../completion/popupTheme";
import { sqlCompletionPopupStyle } from "./completionPopupStyle";
import {
  Compartment,
  EditorState,
  Prec,
  type Extension,
} from "@codemirror/state";
import {
  EditorView,
  crosshairCursor,
  drawSelection,
  dropCursor,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
  rectangularSelection,
  tooltips,
  ViewPlugin,
  type KeyBinding,
} from "@codemirror/view";
import { themeFor, redoKeymap } from "../../cmExtensions";
import {
  completionAcceptsEnter,
  createSqlCompletionSource,
  type SqlCompletionSchema,
  type SqlDialect,
} from "../sqlCompletion";
import {
  pickStatementAtCursor,
  splitSqlStatements,
  statementAtCursor,
  type SqlStatementRange,
} from "../utils/sqlAnalysis";

// 75 ms keeps schema suggestions feeling immediate while coalescing rapid
// typing (CodeMirror's default is 100 ms).
const AUTOCOMPLETE_DELAY_MS = 75;

/** Editors whose completion popup was opened on purpose (Ctrl+Space),
 *  until it closes. A popup someone asked for is one they mean to pick from. */
const explicitCompletion = new WeakSet<EditorView>();

const startCompletionExplicitly = (view: EditorView): boolean => {
  explicitCompletion.add(view);
  return startCompletion(view);
};

/** Forget the "asked for it" mark once the popup is gone, however it went. */
const explicitCompletionReset = EditorView.updateListener.of((update) => {
  if (completionStatus(update.state) === null) {
    explicitCompletion.delete(update.view);
  }
});

/** Enter takes the highlighted suggestion when the reader has shown they
 *  want it, and is a newline otherwise.
 *
 *  It used to take whatever was highlighted. The popup opens by itself while
 *  typing and matches loosely, so pressing Enter at the end of a line could
 *  replace the word just typed with something else entirely: `SELECT name`
 *  became `SELECT rename`, `id` became `uuid`, and `id,` gained an `ALL`.
 *
 *  Enter now completes when any of these holds:
 *    - the popup was opened with Ctrl+Space;
 *    - the selection was moved with the arrow keys;
 *    - what has been typed is the start of the suggestion (so there is
 *      something to complete), and the completion source vouches for it at
 *      this position (`completionAcceptsEnter`).
 *  Tab always takes the highlighted suggestion. */
function acceptCompletionOnEnter(view: EditorView): boolean {
  const { state } = view;
  if (completionStatus(state) !== "active") return false;
  const selected = selectedCompletion(state);
  if (!selected) return false;

  const deliberate =
    explicitCompletion.has(view) || (selectedCompletionIndex(state) ?? 0) > 0;
  if (!deliberate) {
    const head = state.selection.main.head;
    const line = state.doc.lineAt(head);
    const typed = (
      /[A-Za-z_][\w$]*$/.exec(line.text.slice(0, head - line.from))?.[0] ?? ""
    ).toLowerCase();
    const label = selected.label.toLowerCase();
    // `u.user_id` is offered for a typed `user`: compare the name part too.
    const name = label.slice(label.lastIndexOf(".") + 1);
    const extendsTyped =
      typed !== "" &&
      ((label.startsWith(typed) && label !== typed) ||
        (name.startsWith(typed) && name !== typed));
    if (!extendsTyped || !completionAcceptsEnter(selected)) {
      // Not taken: close the popup and let Enter be a newline.
      closeCompletion(view);
      return false;
    }
  }
  return acceptCompletion(view);
}

/** Completion keys for every SQL editor: the playgrounds, the challenge
 *  cards, and the embedded code blocks.
 *
 *  Register these ahead of `defaultKeymap` so ArrowUp/Down move the popup
 *  selection instead of the cursor. Tab takes the highlighted suggestion;
 *  Enter takes it when that is clearly what was meant (see
 *  `acceptCompletionOnEnter`) and otherwise falls through to
 *  `defaultKeymap`'s newline, as it does when no popup is open. A newline is
 *  not lost to a popup that has only just appeared either: CodeMirror's
 *  `interactionDelay` (75 ms) refuses an accept that arrives with the popup,
 *  which is the window a keystroke already in flight lands in.
 *
 *  The autocompletion extension's own keymap stays off (`defaultKeymap:
 *  false`) and its Enter binding is dropped here, because the extension
 *  registers at the highest precedence: its Enter would sit ahead of each
 *  editor's own Mod-Enter → Run. */
export const sqlCompletionKeymap: readonly KeyBinding[] = [
  ...completionKeymap
    .filter((b) => b.key !== "Enter")
    .map((b) =>
      b.run === startCompletion ? { ...b, run: startCompletionExplicitly } : b,
    ),
  { key: "Enter", run: acceptCompletionOnEnter },
  { key: "Tab", run: acceptCompletion },
];

export interface SqlEditorCompartments {
  lang: Compartment;
  completion: Compartment;
  theme: Compartment;
  wrap: Compartment;
}

export function makeSqlEditorCompartments(): SqlEditorCompartments {
  return {
    lang: new Compartment(),
    completion: new Compartment(),
    theme: new Compartment(),
    wrap: new Compartment(),
  };
}

export interface CreateSqlEditorExtensionsOptions {
  dialect: SqlDialect;
  compartments: SqlEditorCompartments;
  initialSchema?: SqlCompletionSchema;
  initialTheme: string;
  initialWordWrap: boolean;
  // Called on document / selection changes. Hosts typically wire these to
  // refs so the editor needn't be torn down when a tab switch changes them.
  onDocChange: (code: string) => void;
  onSelectionChange: (hasSelection: boolean) => void;
  /** Reports the SQL a statement-scoped action (Explain) would act on: the
   *  selection, else the statement under the cursor, else the whole
   *  document, the same choice `activeSqlForEditor` makes. Called once when
   *  the editor mounts and again whenever that text changes. */
  onActiveSqlChange?: (sql: string) => void;
  onRunSelection: (text: string) => void;
  onRunAll: () => void;
}

/** Drives `onActiveSqlChange`. A view plugin rather than an update listener
 *  because its constructor runs when the editor mounts, so the initial
 *  document is reported too (an update listener only hears later changes).
 *  The document is split into statements once per change and the split is
 *  reused while only the cursor moves, so holding an arrow key in a long
 *  script costs a scan of the ranges, not a re-parse. */
function activeSqlReporter(onActiveSqlChange: (sql: string) => void): Extension {
  return ViewPlugin.define((view) => {
    let doc = view.state.doc;
    let stmts: SqlStatementRange[] = splitSqlStatements(doc.toString());
    let last: string | null = null;
    const report = (state: EditorState) => {
      if (state.doc !== doc) {
        doc = state.doc;
        stmts = splitSqlStatements(doc.toString());
      }
      const sel = state.selection.main;
      const sql = !sel.empty
        ? state.sliceDoc(sel.from, sel.to)
        : stmts.length > 1
          ? (pickStatementAtCursor(stmts, sel.head)?.text ?? "")
          : (stmts[0]?.text ?? "");
      if (sql === last) return;
      last = sql;
      onActiveSqlChange(sql);
    };
    report(view.state);
    return {
      update(update) {
        if (update.docChanged || update.selectionSet) report(update.state);
      },
    };
  });
}

// `@codemirror/lang-sql` is loaded on demand so it lives in its own chunk.
// The editor mounts instantly without highlighting; the lang compartment is
// reconfigured as soon as the dynamic import resolves.
type LangSqlModule = typeof import("@codemirror/lang-sql");
let _langSqlPromise: Promise<LangSqlModule> | null = null;
function loadLangSql(): Promise<LangSqlModule> {
  if (!_langSqlPromise) {
    _langSqlPromise = import("@codemirror/lang-sql");
  }
  return _langSqlPromise;
}
/** Dialect argument for lang-sql's `sql({ dialect })`. DuckDB has no native
 *  descriptor, so it falls back to the generic SQL grammar. */
function pickLangDialect(mod: LangSqlModule, dialect: SqlDialect) {
  if (dialect === "postgres") return mod.PostgreSQL;
  if (dialect === "sqlite") return mod.SQLite;
  return undefined;
}

export function makeSqlAutocompletionExtension(
  schema: SqlCompletionSchema,
  dialect: SqlDialect,
): Extension {
  const source = createSqlCompletionSource(schema, { dialect });
  // Follows the site-wide "Code Suggestions" setting live: SQL has no
  // member-access trigger characters, so "after `.`" behaves like manual.
  return [
    withCompletionTrigger((mode) =>
      mode === "off"
        ? []
        : autocompletion({
            activateOnTyping: mode === "typing",
            activateOnTypingDelay: AUTOCOMPLETE_DELAY_MS,
            closeOnBlur: true,
            // The built-in keymap registers at the highest precedence, so
            // its Enter → acceptCompletion would sit ahead of the editor's
            // own Mod-Enter → Run; the completion keys are registered in
            // that keymap instead (see makeEditorKeymap).
            defaultKeymap: false,
            override: [source],
          }),
    ),
    completionPopupTheme,
    explicitCompletionReset,
  ];
}

/** Build the lang-sql extension for a reconfigure dispatch. Returns a
 *  Promise so callers share the lazy-loaded chunk via `loadLangSql`. */
export async function makeSqlLangExtension(
  dialect: SqlDialect,
  schema?: Record<string, string[]>,
): Promise<Extension> {
  const mod = await loadLangSql();
  return mod.sql({
    schema,
    dialect: pickLangDialect(mod, dialect),
    upperCaseKeywords: false,
  });
}


/** Typing `'` straight after an `x`/`X` blob prefix inserts a plain quote
 *  instead of an auto-closed pair.
 *
 *  `closeBrackets` does not recognise `x'…'` as one token, so it auto-closes
 *  the opening quote and then fails to type over its own closing quote — the
 *  spare `'` ends up at the end of the line, and `SELECT x'' AS zz;` becomes
 *  `SELECT x'' AS zz;'` with a syntax error pointing somewhere else entirely.
 *  `x'…'` is idiomatic SQLite (it is how every BLOB literal is written), so
 *  this pays for itself; a quote in any other position still auto-closes.
 *
 *  Highest precedence so it runs before `closeBrackets`'s own handler. */
const blobLiteralQuoteHandler = Prec.highest(
  EditorView.inputHandler.of((view, from, to, text) => {
    if (text !== "'") return false;
    const prev = view.state.doc.sliceString(Math.max(0, from - 1), from);
    if (prev !== "x" && prev !== "X") return false;
    // `ax'` is an identifier, not a blob literal: only a standalone x/X counts.
    const beforePrev =
      from >= 2 ? view.state.doc.sliceString(from - 2, from - 1) : "";
    if (/[\w$]/.test(beforePrev)) return false;
    view.dispatch({
      changes: { from, to, insert: "'" },
      selection: { anchor: from + 1 },
      userEvent: "input.type",
    });
    return true;
  }),
);


/** Claim focus on `pointerdown`, and re-assert it once on the next frame.
 *
 *  A dialog restores focus to whatever opened it, and that restore is
 *  asynchronous: closing the structure editor (or Add Row, or an import) and
 *  then clicking into the editor lands the click first and the restore second,
 *  so focus ends up back on the sidebar button that opened the dialog. The
 *  editor looks focused but is not, and the next Ctrl+A selects the whole
 *  page instead of the query — with anything typed after it going nowhere.
 *
 *  Taking focus on pointerdown (rather than waiting for `click`) wins the
 *  first half of that race; the single re-assert covers a restore that lands
 *  between the two. */
const focusOnPointerDown = EditorView.domEventHandlers({
  pointerdown(_event, view) {
    if (view.hasFocus) return false;
    view.focus();
    requestAnimationFrame(() => {
      if (!view.hasFocus) view.focus();
    });
    return false;
  },
});

/** Canonical extension list shared by every SQL playground. Compartments are
 *  passed in so the caller can `.reconfigure(...)` later. The `lang`
 *  compartment is intentionally seeded empty: the caller dispatches the
 *  resolved `makeSqlLangExtension(...)` so lang-sql never blocks mount. */
export function createSqlEditorExtensions(
  opts: CreateSqlEditorExtensionsOptions,
): Extension[] {
  const {
    dialect,
    compartments,
    initialSchema = { entities: [] },
    initialTheme,
    initialWordWrap,
    onDocChange,
    onSelectionChange,
    onActiveSqlChange,
    onRunSelection,
    onRunAll,
  } = opts;

  return [
    history(),
    drawSelection(),
    dropCursor(),
    EditorState.allowMultipleSelections.of(true),
    indentOnInput(),
    bracketMatching(),
    closeBrackets(),
    blobLiteralQuoteHandler,
    focusOnPointerDown,
    rectangularSelection(),
    tooltips({ parent: document.body }),
    lineNumbers(),
    highlightActiveLineGutter(),
    highlightActiveLine(),
    highlightSelectionMatches(),
    crosshairCursor(),
    EditorState.tabSize.of(2),
    indentUnit.of("  "),
    // Lang compartment seeded empty; reconfigured once the lazy-loaded
    // `@codemirror/lang-sql` chunk resolves (see `makeSqlLangExtension`).
    compartments.lang.of([]),
    compartments.completion.of(
      makeSqlAutocompletionExtension(initialSchema, dialect),
    ),
    sqlCompletionPopupStyle,
    compartments.theme.of(themeFor(initialTheme)),
    compartments.wrap.of(initialWordWrap ? EditorView.lineWrapping : []),
    onActiveSqlChange ? activeSqlReporter(onActiveSqlChange) : [],
    EditorView.updateListener.of((update) => {
      if (update.selectionSet) {
        onSelectionChange(!update.state.selection.main.empty);
      }
      if (update.docChanged) {
        onDocChange(update.state.doc.toString());
      }
    }),
    keymap.of([
      {
        // Primary run action: run the selection if any, else every statement.
        key: "Mod-Enter",
        run: (view) => {
          const sel = view.state.selection.main;
          if (!sel.empty) {
            onRunSelection(view.state.sliceDoc(sel.from, sel.to));
          } else {
            onRunAll();
          }
          return true;
        },
      },
      {
        // Secondary run action: with no selection in a multi-statement doc,
        // run just the statement under the cursor; otherwise run all.
        key: "Mod-Shift-Enter",
        run: (view) => {
          const sel = view.state.selection.main;
          if (sel.empty) {
            const doc = view.state.doc.toString();
            const stmt = statementAtCursor(doc, sel.head);
            if (stmt && splitSqlStatements(doc).length > 1) {
              onRunSelection(stmt.text);
              return true;
            }
          }
          onRunAll();
          return true;
        },
      },
      {
        key: "Ctrl-Space",
        run: (view) => {
          startCompletion(view);
          return true;
        },
      },
      ...closeBracketsKeymap,
      ...sqlCompletionKeymap,
      ...defaultKeymap,
      ...searchKeymap,
      ...historyKeymap,
      ...redoKeymap,
      indentWithTab,
    ]),
  ];
}

