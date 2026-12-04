"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Menu } from "@base-ui/react/menu";
import { ChevronDown, ListTree, Play, Square } from "lucide-react";
import { stopRunningQuery } from "../utils/stopQuery";

export interface SqlEditorToolbarProps {
  /** Editor actions pinned to the bar's left edge (format, query history).
   *  They are flex children of the bar rather than floated over it, so they
   *  share its vertical centre with Run and Explain at any bar height. */
  leadingActions?: ReactNode;
  loaded: boolean;
  running: boolean;
  hasEditorSelection: boolean;
  /** True when the active tab holds more than one statement, enables the
   *  "Run statement at cursor" affordance (and matches the Ctrl/⌘+Enter
   *  keymap, which runs just the statement under the cursor in that case). */
  hasMultipleStatements: boolean;
  isMac: boolean;
  onRunSelection: () => void;
  onRunStatement: () => void;
  onRunAll: () => void;
  /** Show the execution plan (EXPLAIN) for the selection / statement at the
   *  cursor / whole query. */
  onExplain: () => void;
  /** Lakefront: stops waiting for the running query. Omit to fall back to
   *  Dataslope's reload (utils/stopQuery.ts). */
  onStop?: () => void;
  /** Lakefront: tooltip for Stop when `onStop` is given. */
  stopTitle?: string;
}

const SPINNER = (
  <svg viewBox="0 0 12 12" className="run-btn-spinner">
    <circle
      cx="6"
      cy="6"
      r="4.5"
      fill="none"
      stroke="white"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeDasharray="14 8"
    />
  </svg>
);

/** `Running… 3.2s`. A long query used to show a motionless spinner with no
 *  way to tell a slow query from a hung one; the ticking count is the signal
 *  that work is still happening. Starts counting at half a second so a normal
 *  fast query doesn't flash a number. */
function RunningElapsed() {
  const [elapsedMs, setElapsedMs] = useState(0);
  useEffect(() => {
    const startedAt = performance.now();
    const id = window.setInterval(
      () => setElapsedMs(performance.now() - startedAt),
      100,
    );
    return () => window.clearInterval(id);
  }, []);
  if (elapsedMs < 500) return null;
  return (
    <span className="run-btn-elapsed"> {(elapsedMs / 1000).toFixed(1)}s</span>
  );
}

/** Stop, offered once a query has been running long enough to be worth
 *  stopping (a button that flashed up on every fast query would be noise).
 *  See utils/stopQuery.ts for what it does and why it cannot be gentler. */
function StopButton({ onStop, title }: { onStop?: () => void; title?: string }) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const id = window.setTimeout(() => setVisible(true), 1500);
    return () => window.clearTimeout(id);
  }, []);
  if (!visible) return null;
  return (
    <button
      type="button"
      className="sql-stop-btn"
      onClick={onStop ?? stopRunningQuery}
      title={
        title ??
        "Stop this query. The engine cannot be interrupted, so the page reloads and reopens your workspace from its last saved state."
      }
    >
      <Square size={10} aria-hidden="true" />
      Stop
    </button>
  );
}

interface RunMenuItem {
  label: string;
  kbd: string;
  onClick: () => void;
}

/** A split button: a primary action plus a chevron menu of related actions
 *  (each with its keyboard shortcut). Used for both "run selection" and "run
 *  statement at cursor" so the two stay visually identical. */
function RunSplit({
  running,
  disabled,
  mainLabel,
  onMain,
  items,
}: {
  running: boolean;
  disabled: boolean;
  mainLabel: string;
  onMain: () => void;
  items: RunMenuItem[];
}) {
  return (
    <div className={`run-btn-split${running ? " running" : ""}`}>
      <button
        type="button"
        className="run-btn-split-main"
        disabled={disabled}
        onClick={onMain}
      >
        {running ? SPINNER : <Play size={10} aria-hidden="true" />}
        {running ? (
          <>
            Running…
            <RunningElapsed />
          </>
        ) : (
          mainLabel
        )}
      </button>
      <span className="run-btn-split-divider" aria-hidden="true" />
      <Menu.Root>
        <Menu.Trigger
          className="run-btn-split-chevron"
          disabled={disabled}
          aria-label="Run options"
        >
          <ChevronDown size={11} aria-hidden="true" />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner sideOffset={6} align="end">
            <Menu.Popup className="bui-popup run-split-dropdown">
              {items.map((item) => (
                <Menu.Item
                  key={item.label}
                  className="run-split-item"
                  onClick={item.onClick}
                  disabled={disabled}
                >
                  <span className="run-split-item-label">{item.label}</span>
                  <span className="run-split-item-kbd">{item.kbd}</span>
                </Menu.Item>
              ))}
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
    </div>
  );
}

export function SqlEditorToolbar({
  leadingActions,
  loaded,
  running,
  hasEditorSelection,
  hasMultipleStatements,
  isMac,
  onRunSelection,
  onRunStatement,
  onRunAll,
  onExplain,
  onStop,
  stopTitle,
}: SqlEditorToolbarProps) {
  const disabled = !loaded || running;
  // ⌘/Ctrl+Enter triggers the *primary* button (shown by the kbd hint to the
  // left); the dropdown's secondary action is always ⌘/Ctrl+Shift+Enter.
  const secondaryKbd = isMac ? "⌘⇧Enter" : "Ctrl+Shift+Enter";

  return (
    <div className="sql-toolbar">
      {leadingActions}
      <div className="sql-toolbar-shortcuts">
        <span
          className="kbd-group"
          title={
            isMac
              ? "Cmd + Enter, run the selection, or all statements"
              : "Ctrl + Enter, run the selection, or all statements"
          }
        >
          <kbd className="kbd">{isMac ? "⌘" : "Ctrl"}</kbd>
          <span className="kbd-plus" aria-hidden="true">
            +
          </span>
          <kbd className="kbd">Enter</kbd>
        </span>
      </div>
      <div className="sql-toolbar-actions">
        {hasEditorSelection ? (
          <RunSplit
            running={running}
            disabled={disabled}
            mainLabel="Run Selection"
            onMain={onRunSelection}
            items={[{ label: "Run All", kbd: secondaryKbd, onClick: onRunAll }]}
          />
        ) : hasMultipleStatements ? (
          <RunSplit
            running={running}
            disabled={disabled}
            mainLabel="Run All"
            onMain={onRunAll}
            items={[
              {
                label: "Run statement at cursor",
                kbd: secondaryKbd,
                onClick: onRunStatement,
              },
            ]}
          />
        ) : (
          <button
            type="button"
            className={`run-btn${running ? " running" : ""}`}
            disabled={disabled}
            onClick={onRunAll}
          >
            {running ? SPINNER : <Play size={10} aria-hidden="true" />}
            {running ? (
              <>
                Running…
                <RunningElapsed />
              </>
            ) : (
              "Run"
            )}
          </button>
        )}
        {running ? (
          <StopButton onStop={onStop} title={stopTitle} />
        ) : (
          <button
            type="button"
            className="sql-explain-btn"
            disabled={disabled}
            onClick={onExplain}
            title="Show the execution plan (EXPLAIN) for the current statement"
          >
            <ListTree size={12} aria-hidden="true" />
            Explain
          </button>
        )}
      </div>
    </div>
  );
}
