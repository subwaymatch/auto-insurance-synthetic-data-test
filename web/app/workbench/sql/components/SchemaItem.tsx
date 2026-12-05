"use client";

import { memo, useState, useCallback, useMemo, useRef, useEffect } from "react";
import { Popover } from "@base-ui/react/popover";
import { ContextMenu } from "@base-ui/react/context-menu";
import { Menu } from "@base-ui/react/menu";
import {
  ChevronDown,
  ChevronRight,
  MoreHorizontal,
  Plus,
  Search,
  Table,
  View,
} from "lucide-react";
import { IoLink } from "react-icons/io5";
import { MdOutlineKey } from "react-icons/md";
import type { ForeignKeyInfo, TableColumnInfo } from "../../runtime/types";
import { SINGLE_CLICK_DELAY_MS } from "../constants";

// ─── Column text truncation helpers ─────────────────────────────────

/** Compute column name/type character limits from the current viewport width.
 *  Defined outside the hook so it is not recreated on every render. */
function computeTreeColThresholds() {
  if (typeof window === "undefined") return { nameMax: 18, typeMax: 9 };
  const nameMax = Math.round(12 + window.innerWidth / 256);
  const typeMax = Math.round(6 + window.innerWidth / 512);
  return { nameMax, typeMax };
}

/** Character thresholds for column names/types that scale with window
 *  width. At ~1024 px the name threshold is 16 chars (12 + width/256), +1
 *  per extra 256 px; the type threshold starts at 8 and grows half as fast
 *  since type strings are short. */
function useTreeColThresholds(): { nameMax: number; typeMax: number } {
  const [thresholds, setThresholds] = useState(computeTreeColThresholds);
  useEffect(() => {
    const handler = () => setThresholds(computeTreeColThresholds());
    window.addEventListener("resize", handler, { passive: true });
    return () => window.removeEventListener("resize", handler);
  }, []);
  return thresholds;
}

/** Renders `text` inside a `<span className={className}>`. When the text
 *  exceeds `maxLen` characters it is visually truncated with an ellipsis
 *  and a hover popover shows the full text. */
function TruncatedText({
  text,
  className,
  maxLen,
}: {
  text: string;
  className?: string;
  maxLen: number;
}) {
  const isTruncated = text.length > maxLen;
  const display = isTruncated ? text.slice(0, maxLen) + "…" : text;

  if (!isTruncated) {
    return <span className={className}>{text}</span>;
  }

  return (
    <Popover.Root>
      <Popover.Trigger
        openOnHover
        delay={180}
        closeDelay={80}
        nativeButton={false}
        render={(props) => (
          <span {...props} className={className}>
            {display}
          </span>
        )}
      />
      <Popover.Portal>
        <Popover.Positioner
          className="sql-tree-popover-positioner"
          sideOffset={4}
          side="right"
        >
          <Popover.Popup className="bui-popup sql-tree-popover">
            {text}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}

export interface SchemaItemProps {
  name: string;
  kind: "table" | "view";
  expanded: boolean;
  columns: TableColumnInfo[] | undefined;
  foreignKeys: ForeignKeyInfo[] | undefined;
  onToggleExpanded: (name: string) => void;
  onPreview: (name: string, kind: "table" | "view") => void;
  /** Tables open the Modify Structure drawer; views still use the
   *  read-only "View Structure" PRAGMA path because their structure
   *  is derived from their CREATE VIEW statement, not editable. */
  onModifyStructure?: (name: string) => void;
  onStructure?: (name: string, kind: "table" | "view") => void;
  /** Tables only, opens the Add Row drawer. */
  onAddRow?: (name: string) => void;
  onCount: (name: string, kind: "table" | "view") => void;
  onCopy: (name: string) => void;
  /** Tables only, Truncate is meaningless on a view. */
  onTruncate?: (name: string) => void;
  /** Omit to hide Drop (Lakefront's database is read-only). */
  onDrop?: (name: string, kind: "table" | "view") => void;
  onViewDDL: (name: string, kind: "table" | "view") => void;
  /** Omit to hide the Export submenu. */
  onExport?: (
    name: string,
    format: "csv" | "json" | "sql" | "parquet" | "xlsx",
  ) => void;
  /** Lakefront: opens the table's page in the data dictionary. */
  onOpenDocs?: (name: string) => void;
  onGetRowCount: (name: string) => number | Promise<number>;
}

export const SchemaItem = memo(SchemaItemImpl);

function SchemaItemImpl({
  name,
  kind,
  expanded,
  columns,
  foreignKeys,
  onToggleExpanded,
  onPreview,
  onModifyStructure,
  onStructure,
  onAddRow,
  onCount,
  onCopy,
  onTruncate,
  onDrop,
  onViewDDL,
  onExport,
  onOpenDocs,
  onGetRowCount,
}: SchemaItemProps) {
  const { nameMax, typeMax } = useTreeColThresholds();
  const [exportRowCount, setExportRowCount] = useState<number | null>(null);
  const ensureRowCount = useCallback(() => {
    if (exportRowCount === null) {
      void Promise.resolve(onGetRowCount(name)).then(setExportRowCount);
    }
  }, [exportRowCount, onGetRowCount, name]);

  // Hover-to-open state for the Export submenu.
  const [exportOpen, setExportOpen] = useState(false);
  const exportCloseTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const handleExportPointerEnter = useCallback(() => {
    if (exportCloseTimer.current) {
      clearTimeout(exportCloseTimer.current);
      exportCloseTimer.current = null;
    }
    ensureRowCount();
    setExportOpen(true);
  }, [ensureRowCount]);
  const handleExportPointerLeave = useCallback(() => {
    exportCloseTimer.current = setTimeout(() => setExportOpen(false), 120);
  }, []);
  const EntityIcon = kind === "view" ? View : Table;
  const pkCount = useMemo(
    () => (columns ?? []).filter((c) => c.pk > 0).length,
    [columns],
  );
  const fkByCol = useMemo(() => {
    const m = new Map<string, ForeignKeyInfo>();
    for (const fk of foreignKeys ?? []) m.set(fk.from, fk);
    return m;
  }, [foreignKeys]);
  // Click vs. double-click disambiguation. The native browser fires a
  // `click` event for each press inside a double-click, so without a
  // delay a double-click would also toggle the row's expanded state.
  const clickTimerRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (clickTimerRef.current !== null) {
        window.clearTimeout(clickTimerRef.current);
        clickTimerRef.current = null;
      }
    };
  }, []);
  // Detect when the entity name is visually clipped so the hover tooltip can
  // lead with the full name. The ResizeObserver catches window resizes and
  // sidebar drag-resizes alike.
  const nameRef = useRef<HTMLSpanElement>(null);
  const [nameTruncated, setNameTruncated] = useState(false);
  useEffect(() => {
    const el = nameRef.current;
    if (!el) return;
    const measure = () => setNameTruncated(el.scrollWidth > el.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [name]);
  const handleSingleClick = useCallback(() => {
    if (clickTimerRef.current !== null) {
      window.clearTimeout(clickTimerRef.current);
    }
    clickTimerRef.current = window.setTimeout(() => {
      clickTimerRef.current = null;
      onToggleExpanded(name);
    }, SINGLE_CLICK_DELAY_MS);
  }, [name, onToggleExpanded]);
  const handleDoubleClick = useCallback(() => {
    if (clickTimerRef.current !== null) {
      window.clearTimeout(clickTimerRef.current);
      clickTimerRef.current = null;
    }
    onPreview(name, kind);
  }, [name, kind, onPreview]);
  const baseHint = `Double-click to preview, click to ${expanded ? "collapse" : "expand"}`;
  // Lead with the full name when the row label is clipped.
  const itemHint = nameTruncated ? `${name}, ${baseHint}` : baseHint;
  return (
    <div className="sql-tree-entity">
      <ContextMenu.Root>
        <ContextMenu.Trigger
          render={(props) => (
            <div {...props} className="sql-tree-entity-trigger">
              <div className="sql-tree-item-row">
                <button
                  type="button"
                  className="sql-tree-item"
                  onClick={handleSingleClick}
                  onDoubleClick={handleDoubleClick}
                  aria-expanded={expanded}
                  title={itemHint}
                >
                  <span className="sql-tree-chevron" aria-hidden="true">
                    {expanded ? (
                      <ChevronDown size={12} />
                    ) : (
                      <ChevronRight size={12} />
                    )}
                  </span>
                  <EntityIcon size={12} aria-hidden="true" />
                  <span ref={nameRef} className="sql-tree-item-name">
                    {name}
                  </span>
                </button>
                <Popover.Root>
                  <Popover.Trigger
                    openOnHover
                    delay={120}
                    closeDelay={80}
                    render={(btnProps) => (
                      <button
                        type="button"
                        {...btnProps}
                        className="sql-tree-entity-action-btn"
                        onClick={() => onPreview(name, kind)}
                        aria-label="View data"
                      >
                        <Search size={12} aria-hidden="true" />
                      </button>
                    )}
                  />
                  <Popover.Portal>
                    <Popover.Positioner
                      className="sql-tree-popover-positioner"
                      sideOffset={6}
                      align="start"
                    >
                      <Popover.Popup className="bui-popup sql-tree-popover">
                        View data
                      </Popover.Popup>
                    </Popover.Positioner>
                  </Popover.Portal>
                </Popover.Root>
                {kind === "table" && onAddRow && (
                  <Popover.Root>
                    <Popover.Trigger
                      openOnHover
                      delay={120}
                      closeDelay={80}
                      render={(btnProps) => (
                        <button
                          type="button"
                          {...btnProps}
                          className="sql-tree-entity-action-btn"
                          onClick={() => onAddRow(name)}
                          aria-label="Add row"
                        >
                          <Plus size={12} aria-hidden="true" />
                        </button>
                      )}
                    />
                    <Popover.Portal>
                      <Popover.Positioner
                        className="sql-tree-popover-positioner"
                        sideOffset={6}
                        align="start"
                      >
                        <Popover.Popup className="bui-popup sql-tree-popover">
                          Add row
                        </Popover.Popup>
                      </Popover.Positioner>
                    </Popover.Portal>
                  </Popover.Root>
                )}
                {/* The row's actions (structure, DDL, export, drop…) lived
                    only behind a right-click, which nothing on the page
                    hinted at and a touch screen cannot do. This opens the
                    same menu, by sending the row the event a right-click
                    would, so there is one menu to maintain. */}
                <button
                  type="button"
                  className="sql-tree-entity-action-btn sql-tree-entity-more-btn"
                  aria-label={`More actions for ${name}`}
                  aria-haspopup="menu"
                  title="More actions"
                  onClick={(event) => {
                    const rect = event.currentTarget.getBoundingClientRect();
                    event.currentTarget
                      .closest(".sql-tree-entity-trigger")
                      ?.dispatchEvent(
                        new MouseEvent("contextmenu", {
                          bubbles: true,
                          cancelable: true,
                          clientX: rect.left,
                          clientY: rect.bottom,
                        }),
                      );
                  }}
                >
                  <MoreHorizontal size={13} aria-hidden="true" />
                </button>
              </div>
              {expanded && (
                <ul className="sql-tree-columns" role="list">
                  {columns === undefined ? (
                    <li className="sql-tree-column-loading">Loading…</li>
                  ) : columns.length === 0 ? (
                    <li className="sql-tree-column-loading">No columns.</li>
                  ) : (
                    columns.map((c) => {
                      const fk = fkByCol.get(c.name);
                      return (
                        // Its own context menu, and `stopPropagation` so the
                        // event doesn't reach the table's trigger wrapping this
                        // list — right-clicking a column used to open the
                        // *table's* menu (Truncate, Drop Table…), which reads
                        // as if those actions applied to the column.
                        <ContextMenu.Root key={c.cid}>
                          <ContextMenu.Trigger
                            render={(triggerProps) => (
                        <li
                          {...triggerProps}
                          className="sql-tree-column"
                          onContextMenu={(e) => {
                            e.stopPropagation();
                            triggerProps.onContextMenu?.(e);
                          }}
                        >
                          <span className="sql-tree-column-icons">
                            {c.pk > 0 && (
                              <Popover.Root>
                                <Popover.Trigger
                                  openOnHover
                                  delay={150}
                                  closeDelay={100}
                                  className="sql-tree-column-pk"
                                  aria-label={
                                    pkCount > 1
                                      ? "Composite primary key"
                                      : "Primary key"
                                  }
                                >
                                  <MdOutlineKey size={11} aria-hidden="true" />
                                </Popover.Trigger>
                                <Popover.Portal>
                                  <Popover.Positioner
                                    sideOffset={6}
                                    side="right"
                                    className="sql-key-icon-popover-positioner"
                                  >
                                    <Popover.Popup className="bui-popup sql-key-icon-popover">
                                      <MdOutlineKey
                                        size={11}
                                        className="sql-key-icon-popover-icon"
                                        aria-hidden="true"
                                      />
                                      <span>
                                        {pkCount > 1
                                          ? "Composite primary key"
                                          : "Primary key"}
                                      </span>
                                    </Popover.Popup>
                                  </Popover.Positioner>
                                </Popover.Portal>
                              </Popover.Root>
                            )}
                            {fk && (
                              <Popover.Root>
                                <Popover.Trigger
                                  openOnHover
                                  delay={150}
                                  closeDelay={100}
                                  className="sql-tree-column-fk"
                                  aria-label={`Foreign key → ${fk.table}.${fk.to}`}
                                >
                                  <IoLink size={12} aria-hidden="true" />
                                </Popover.Trigger>
                                <Popover.Portal>
                                  <Popover.Positioner
                                    sideOffset={6}
                                    side="right"
                                    className="sql-key-icon-popover-positioner"
                                  >
                                    <Popover.Popup className="bui-popup sql-key-icon-popover">
                                      <IoLink
                                        size={12}
                                        className="sql-key-icon-popover-icon"
                                        aria-hidden="true"
                                      />
                                      <span>Foreign key</span>
                                    </Popover.Popup>
                                  </Popover.Positioner>
                                </Popover.Portal>
                              </Popover.Root>
                            )}
                          </span>
                          <TruncatedText
                            text={c.name}
                            className="sql-tree-column-name"
                            maxLen={nameMax}
                          />
                          <TruncatedText
                            text={c.type || "—"}
                            className="sql-tree-column-type"
                            maxLen={typeMax}
                          />
                        </li>
                            )}
                          />
                          <ContextMenu.Portal>
                            <ContextMenu.Positioner sideOffset={6}>
                              <ContextMenu.Popup className="bui-popup examples-dropdown sql-ctx-menu">
                                <div className="ctx-table-name">
                                  {name}.{c.name}
                                  <span className="ctx-table-type">
                                    {c.type || "—"}
                                  </span>
                                </div>
                                <ContextMenu.Item
                                  className="example-item"
                                  onClick={() => onCopy(c.name)}
                                >
                                  <div className="ex-title">Copy Name</div>
                                </ContextMenu.Item>
                                {onModifyStructure && (
                                  // Rename / change type / drop all live in
                                  // the structure editor, which validates and
                                  // applies them in one transaction.
                                  <ContextMenu.Item
                                    className="example-item"
                                    onClick={() => onModifyStructure(name)}
                                  >
                                    <div className="ex-title">
                                      Edit Column in Structure…
                                    </div>
                                  </ContextMenu.Item>
                                )}
                              </ContextMenu.Popup>
                            </ContextMenu.Positioner>
                          </ContextMenu.Portal>
                        </ContextMenu.Root>
                      );
                    })
                  )}
                </ul>
              )}
            </div>
          )}
        />
        <ContextMenu.Portal>
          <ContextMenu.Positioner sideOffset={6}>
            <ContextMenu.Popup className="bui-popup examples-dropdown sql-ctx-menu">
              <div className="ctx-table-name">
                <EntityIcon size={12} className="ctx-name-icon" aria-hidden="true" />
                {name}
              </div>
              <ContextMenu.Item
                className="example-item"
                onClick={() => onPreview(name, kind)}
              >
                <div className="ex-title">View Data</div>
              </ContextMenu.Item>
              {kind === "table" && onAddRow && (
                <ContextMenu.Item
                  className="example-item"
                  onClick={() => onAddRow(name)}
                >
                  <div className="ex-title">Add Row</div>
                </ContextMenu.Item>
              )}
              {kind === "table" && onModifyStructure ? (
                <ContextMenu.Item
                  className="example-item"
                  onClick={() => onModifyStructure(name)}
                >
                  <div className="ex-title">View/Edit Structure</div>
                </ContextMenu.Item>
              ) : (
                onStructure && (
                  <ContextMenu.Item
                    className="example-item"
                    onClick={() => onStructure(name, kind)}
                  >
                    <div className="ex-title">View Structure</div>
                  </ContextMenu.Item>
                )
              )}
              <ContextMenu.Item
                className="example-item"
                onClick={() => onCount(name, kind)}
              >
                <div className="ex-title">Count Rows</div>
              </ContextMenu.Item>
              <ContextMenu.Item
                className="example-item"
                onClick={() => onViewDDL(name, kind)}
              >
                <div className="ex-title">View DDL</div>
              </ContextMenu.Item>
              <ContextMenu.Item
                className="example-item"
                onClick={() => onCopy(name)}
              >
                <div className="ex-title">Copy Name</div>
              </ContextMenu.Item>
              {onOpenDocs && (
                <ContextMenu.Item
                  className="example-item"
                  onClick={() => onOpenDocs(name)}
                >
                  <div className="ex-title">Open in Data Dictionary</div>
                </ContextMenu.Item>
              )}
              {onExport && (
              <Menu.Root open={exportOpen} onOpenChange={setExportOpen}>
                <Menu.Trigger
                  className="example-item ctx-export-trigger ctx-export-trigger-bordered"
                  onPointerEnter={handleExportPointerEnter}
                  onPointerLeave={handleExportPointerLeave}
                >
                  <div className="ex-title ctx-export-title">
                    Export
                    <ChevronRight size={10} className="ctx-export-arrow" />
                  </div>
                </Menu.Trigger>
                <Menu.Portal>
                  <Menu.Positioner side="right" align="start" sideOffset={4}>
                    <Menu.Popup
                      className="bui-popup examples-dropdown sql-ctx-menu export-dropdown"
                      onPointerEnter={handleExportPointerEnter}
                      onPointerLeave={handleExportPointerLeave}
                    >
                      {exportRowCount !== null && (
                        <div className="sql-result-export-group-label">
                          {exportRowCount.toLocaleString()} rows
                        </div>
                      )}
                      <Menu.Item
                        className="example-item export-item"
                        onClick={() => onExport(name, "csv")}
                      >
                        <div className="export-item-text">
                          <div className="ex-title">
                            CSV <span className="ext-badge">.csv</span>
                          </div>
                          <div className="ex-desc">Comma-separated values</div>
                        </div>
                      </Menu.Item>
                      <Menu.Item
                        className="example-item export-item"
                        onClick={() => onExport(name, "json")}
                      >
                        <div className="export-item-text">
                          <div className="ex-title">
                            JSON <span className="ext-badge">.json</span>
                          </div>
                          <div className="ex-desc">Array of row objects</div>
                        </div>
                      </Menu.Item>
                      <Menu.Item
                        className="example-item export-item"
                        onClick={() => onExport(name, "sql")}
                      >
                        <div className="export-item-text">
                          <div className="ex-title">
                            SQL <span className="ext-badge">.sql</span>
                          </div>
                          <div className="ex-desc">INSERT statements</div>
                        </div>
                      </Menu.Item>
                      <Menu.Item
                        className="example-item export-item"
                        onClick={() => onExport(name, "parquet")}
                      >
                        <div className="export-item-text">
                          <div className="ex-title">
                            Parquet <span className="ext-badge">.parquet</span>
                          </div>
                          <div className="ex-desc">Apache Parquet binary</div>
                        </div>
                      </Menu.Item>
                      <Menu.Item
                        className="example-item export-item"
                        onClick={() => onExport(name, "xlsx")}
                      >
                        <div className="export-item-text">
                          <div className="ex-title">
                            Excel <span className="ext-badge">.xlsx</span>
                          </div>
                          <div className="ex-desc">
                            Excel workbook (single sheet)
                          </div>
                        </div>
                      </Menu.Item>
                    </Menu.Popup>
                  </Menu.Positioner>
                </Menu.Portal>
              </Menu.Root>
              )}
              {/* Destructive actions sit apart from the rest and look it. */}
              {((kind === "table" && onTruncate) || onDrop) && (
                <div className="ctx-separator" role="separator" />
              )}
              {kind === "table" && onTruncate && (
                <ContextMenu.Item
                  className="example-item sql-ctx-danger"
                  onClick={() => onTruncate(name)}
                >
                  <div className="ex-title">Truncate</div>
                </ContextMenu.Item>
              )}
              {onDrop && (
                <ContextMenu.Item
                  className="example-item sql-ctx-danger"
                  onClick={() => onDrop(name, kind)}
                >
                  <div className="ex-title">
                    Drop {kind === "view" ? "View" : "Table"}
                  </div>
                </ContextMenu.Item>
              )}
            </ContextMenu.Popup>
          </ContextMenu.Positioner>
        </ContextMenu.Portal>
      </ContextMenu.Root>
    </div>
  );
}
