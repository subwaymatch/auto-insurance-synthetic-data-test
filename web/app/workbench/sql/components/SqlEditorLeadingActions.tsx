"use client";

import { useState, type ReactNode } from "react";
import { Popover } from "@base-ui/react/popover";
import { History, Wand2 } from "lucide-react";

export interface SqlEditorLeadingActionsProps {
  loaded: boolean;
  isFormatting: boolean;
  onFormat: () => void;
  onOpenHistory: () => void;
}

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
 *  it only ever appears at the mobile breakpoint, where the label is hidden. */
function CornerTooltip({ children }: { children: ReactNode }) {
  return (
    <Popover.Portal>
      <Popover.Positioner
        sideOffset={6}
        align="center"
        side="bottom"
        className="sql-corner-positioner"
      >
        <Popover.Popup className="bui-popup sql-corner-popover">
          {children}
        </Popover.Popup>
      </Popover.Positioner>
    </Popover.Portal>
  );
}

/** Format and Query history, pinned to the left end of the toolbar under
 *  the editor (`SqlEditorToolbar`'s `leadingActions`). Shared by the SQLite,
 *  PostgreSQL and DuckDB playgrounds, which used to carry three identical
 *  copies of this markup. */
export function SqlEditorLeadingActions({
  loaded,
  isFormatting,
  onFormat,
  onOpenHistory,
}: SqlEditorLeadingActionsProps) {
  const [formatTooltipOpen, setFormatTooltipOpen] = useState(false);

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
              aria-label="View Query History"
              onClick={onOpenHistory}
            >
              <History size={13} aria-hidden="true" />
              <span className="sql-editor-corner-label">History</span>
            </button>
          )}
        />
        <CornerTooltip>Query history</CornerTooltip>
      </Popover.Root>
    </div>
  );
}
