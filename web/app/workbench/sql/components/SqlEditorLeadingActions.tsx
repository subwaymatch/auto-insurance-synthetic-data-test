"use client";

import { useId, useRef, useState, type ReactNode } from "react";
import { Popover } from "@base-ui/react/popover";
import { History, ListTree, Wand2 } from "lucide-react";

export interface SqlEditorLeadingActionsProps {
  loaded: boolean;
  isFormatting: boolean;
  onFormat: () => void;
  onOpenHistory: () => void;
  /** Something is in the history tab: a past run or a saved query. With
   *  neither, History is disabled and says why. */
  hasHistory: boolean;
  /** A query is running. Explain waits for it, since the engine runs one
   *  statement at a time. */
  running: boolean;
  /** Why the SQL Explain would act on has no plan (`explainBlocker` in
   *  utils/explain.ts), or null when it has one. */
  explainBlocker: string | null;
  /** Show the execution plan (EXPLAIN) for the selection, the statement at
   *  the cursor, or the whole query. */
  onExplain: () => void;
}

const NO_HISTORY_REASON =
  "No query history yet. Run a query and it will show up here.";

const FORMAT_SPINNER = (
  <svg
    viewBox="0 0 13 13"
    width={13}
    height={13}
    className="run-btn-spinner"
    aria-hidden="true"
  >
    <circle
      cx="6.5"
      cy="6.5"
      r="5"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeDasharray="15 9"
    />
  </svg>
);

/** The tooltip a button shows while it is icon-only. On desktop the button
 *  carries its own label, so `sqlPlayground.css` hides this popup there and
 *  it only ever appears at the mobile breakpoint, where the label is hidden.
 *  A `reason` tooltip (why the button is disabled) is the exception, shown at
 *  every width, since the label cannot say it. */
function CornerTooltip({
  children,
  reason = false,
}: {
  children: ReactNode;
  reason?: boolean;
}) {
  return (
    <Popover.Portal>
      <Popover.Positioner
        sideOffset={6}
        align="center"
        side="bottom"
        className="sql-corner-positioner"
      >
        <Popover.Popup
          className={`bui-popup sql-corner-popover${
            reason ? " sql-corner-popover--reason" : ""
          }`}
        >
          {children}
        </Popover.Popup>
      </Popover.Positioner>
    </Popover.Portal>
  );
}

/** History and Explain. While `blockedReason` is set the button is
 *  `aria-disabled` rather than `disabled`: a disabled button receives no
 *  pointer events, so it could never open the tooltip that says why. It
 *  stays focusable and carries the reason as its accessible description.
 *
 *  A mouse already sees the reason on hover, so a mouse click does nothing:
 *  handing it to the popover would pin the tooltip open after the pointer
 *  left, beside the next one hovered. A tap or a key press has no hover, so
 *  those open the tooltip instead. */
function CornerAction({
  icon,
  label,
  ariaLabel,
  tooltip,
  blockedReason,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  ariaLabel: string;
  tooltip: string;
  blockedReason: string | null;
  onClick: () => void;
}) {
  const reasonId = useId();
  const blocked = blockedReason !== null;
  const lastPointerType = useRef<string | null>(null);
  return (
    <Popover.Root>
      <Popover.Trigger
        openOnHover
        delay={150}
        closeDelay={100}
        render={(triggerProps) => (
          <button
            {...triggerProps}
            type="button"
            className="sql-editor-corner-btn"
            aria-label={ariaLabel}
            aria-disabled={blocked || undefined}
            aria-describedby={blocked ? reasonId : undefined}
            onPointerDown={(event) => {
              lastPointerType.current = event.pointerType;
              triggerProps.onPointerDown?.(event);
            }}
            onClick={(event) => {
              if (!blocked) {
                onClick();
                return;
              }
              // `detail` is 0 for a click synthesised from Enter or Space.
              const fromMouse =
                event.detail !== 0 && lastPointerType.current === "mouse";
              if (!fromMouse) triggerProps.onClick?.(event);
            }}
          >
            {icon}
            <span className="sql-editor-corner-label">{label}</span>
          </button>
        )}
      />
      {blocked && (
        <span id={reasonId} hidden>
          {blockedReason}
        </span>
      )}
      <CornerTooltip reason={blocked}>
        {blocked ? (
          <>
            {/* Names the button where it is icon-only (mobile); hidden
                beside the desktop label. */}
            <span className="sql-corner-popover-name">{label}: </span>
            {blockedReason}
          </>
        ) : (
          tooltip
        )}
      </CornerTooltip>
    </Popover.Root>
  );
}

/** Format, Query history and Explain, pinned to the left end of the toolbar
 *  under the editor (`SqlEditorToolbar`'s `leadingActions`). Shared by the
 *  SQLite, PostgreSQL and DuckDB playgrounds, which used to carry three
 *  identical copies of this markup. */
export function SqlEditorLeadingActions({
  loaded,
  isFormatting,
  onFormat,
  onOpenHistory,
  hasHistory,
  running,
  explainBlocker,
  onExplain,
}: SqlEditorLeadingActionsProps) {
  const [formatTooltipOpen, setFormatTooltipOpen] = useState(false);
  const explainReason = !loaded
    ? "The database is still loading."
    : running
      ? "Wait for the running query to finish."
      : explainBlocker;

  return (
    <div className="sql-editor-corner-actions">
      <Popover.Root
        // Kept shut while formatting: the click that starts a format would
        // otherwise leave the tooltip hanging over the spinner.
        open={isFormatting ? false : formatTooltipOpen}
        onOpenChange={setFormatTooltipOpen}
      >
        <Popover.Trigger
          openOnHover
          delay={150}
          closeDelay={100}
          render={(triggerProps) => (
            <button
              {...triggerProps}
              type="button"
              className="sql-editor-corner-btn"
              aria-label="Format code"
              aria-busy={isFormatting}
              disabled={!loaded || isFormatting}
              onClick={onFormat}
            >
              {isFormatting ? (
                FORMAT_SPINNER
              ) : (
                <Wand2 size={13} aria-hidden="true" />
              )}
              <span className="sql-editor-corner-label">Format</span>
            </button>
          )}
        />
        <CornerTooltip>Format code</CornerTooltip>
      </Popover.Root>
      <CornerAction
        icon={<History size={13} aria-hidden="true" />}
        label="History"
        ariaLabel="View Query History"
        tooltip="Query history"
        blockedReason={hasHistory ? null : NO_HISTORY_REASON}
        onClick={onOpenHistory}
      />
      <CornerAction
        icon={<ListTree size={13} aria-hidden="true" />}
        label="Explain"
        ariaLabel="Explain query plan"
        tooltip="Explain query plan"
        blockedReason={explainReason}
        onClick={onExplain}
      />
    </div>
  );
}
