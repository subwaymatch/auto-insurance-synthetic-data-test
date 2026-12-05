// The data model page's ER diagram: every table with its key columns (or all of them), and a line for every
// foreign key, laid out by ELK's layered algorithm with orthogonal edges. Adapted from Dataslope's
// ErDiagramPane (MIT), as the SQL viewer is: the same nodes, ports and ELK routing, and a table clicked to
// highlight its links, without the SQL viewer's table actions, and drawn in the site's colors.
import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import {
  Background,
  Controls,
  Handle,
  Panel,
  Position,
  ReactFlow,
  type Edge,
  type EdgeProps,
  type EdgeTypes,
  type Node,
  type NodeProps,
  type NodeTypes,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import ELK from "elkjs/lib/elk.bundled.js";
import type { ElkEdgeSection, ElkExtendedEdge, ElkNode } from "elkjs";
import { ArrowUpRight, Table } from "lucide-react";
import { IoLink } from "react-icons/io5";
import { MdOutlineKey } from "react-icons/md";
import type { ErColumn, ErTable } from "./types";

// ---------------------------------------------------------------------------- sizes (they match site.css)

const NODE_W = 272;
const BORDER = 1;
const HEADER_H = 38;
const ROW_H = 24;
const ROWS_PAD = 4;      // above the first column row and below the last
const FOOTER_H = 24;     // "+ n more columns"

function nodeHeight(rows: number, hidden: number): number {
  return 2 * BORDER + HEADER_H + 2 * ROWS_PAD + Math.max(rows, 1) * ROW_H + (hidden > 0 ? FOOTER_H : 0);
}

/** A column row's vertical middle, from the top of its node: where its ports sit. */
function rowY(i: number): number {
  return BORDER + HEADER_H + ROWS_PAD + i * ROW_H + ROW_H / 2;
}

// ---------------------------------------------------------------------------- what a table shows

type Mode = "keys" | "all";

interface TableView {
  table: ErTable;
  shown: ErColumn[];
  hidden: number;
}

/** In "keys" mode a table shows its primary key, its foreign keys and the columns other tables' keys point to. */
function views(tables: ErTable[], mode: Mode): TableView[] {
  const pointedTo = new Set<string>();
  for (const t of tables) for (const c of t.columns) if (c.fk) pointedTo.add(`${c.fk.table}.${c.fk.column}`);
  return tables.map((table) => {
    const shown = mode === "all"
      ? table.columns
      : table.columns.filter((c) => c.pk || c.fk || pointedTo.has(`${table.name}.${c.name}`));
    return { table, shown, hidden: table.columns.length - shown.length };
  });
}

// ---------------------------------------------------------------------------- selection

interface Selection {
  table: string | null;
  tables: Set<string>;
  edges: Set<string>;
  /** "table.column" of every column at either end of a highlighted line */
  columns: Set<string>;
}

const NO_SELECTION: Selection = { table: null, tables: new Set(), edges: new Set(), columns: new Set() };
const SelectionContext = createContext<Selection>(NO_SELECTION);

// ---------------------------------------------------------------------------- nodes

interface TableNodeData extends TableView {
  [key: string]: unknown;
}

const handleId = (column: string, side: "left" | "right") => `${column}::${side}`;

function TableNode({ data }: NodeProps) {
  const { table, shown, hidden } = data as TableNodeData;
  const selection = useContext(SelectionContext);
  const faded = selection.table !== null && !selection.tables.has(table.name);
  const rows = table.rows === null ? "" : table.rows.toLocaleString("en-US");
  return (
    <div className={`er-node${faded ? " er-node--faded" : ""}${selection.table === table.name ? " er-node--selected" : ""}`}>
      <div className="er-node-header">
        <Table size={13} className="er-node-icon" aria-hidden="true" />
        <span className="er-node-name">{table.name}</span>
        <span className="er-node-rows" title={`${rows} rows`}>{rows}</span>
        <Link
          to={`/data-dictionary/${table.name}/`}
          className="er-node-open nodrag nopan"
          title={`Open ${table.name} in the data dictionary`}
          aria-label={`Open ${table.name} in the data dictionary`}
          onClick={(e) => e.stopPropagation()}
        >
          <ArrowUpRight size={14} aria-hidden="true" />
        </Link>
      </div>
      <div className="er-node-columns">
        {shown.map((c) => {
          const lit = selection.columns.has(`${table.name}.${c.name}`);
          const tip = [c.name, c.type, c.pk ? "primary key" : "", c.fk ? `→ ${c.fk.table}.${c.fk.column}` : ""]
            .filter(Boolean).join(" · ");
          return (
            <div key={c.name} className={`er-row${lit ? " er-row--lit" : ""}`} title={tip}>
              <Handle id={handleId(c.name, "left")} type="target" position={Position.Left} className="er-handle" isConnectable={false} />
              <span className="er-row-keys">
                {c.pk ? <MdOutlineKey className="er-key er-key--pk" aria-label="Primary key" /> : null}
                {c.fk ? <IoLink className="er-key er-key--fk" aria-label="Foreign key" /> : null}
              </span>
              <span className="er-row-name">{c.name}</span>
              <span className="er-row-type">{c.type}</span>
              <Handle id={handleId(c.name, "right")} type="source" position={Position.Right} className="er-handle" isConnectable={false} />
            </div>
          );
        })}
      </div>
      {hidden > 0 ? <div className="er-node-more">+ {hidden} more column{hidden === 1 ? "" : "s"}</div> : null}
    </div>
  );
}

const nodeTypes: NodeTypes = { table: TableNode };

// ---------------------------------------------------------------------------- edges

interface KeyEdgeData {
  path: string;
  title: string;
  [key: string]: unknown;
}

/** A foreign key, drawn on ELK's route: one bar at the column pointed to, a crow's foot at the key's own table. */
function KeyEdge({ id, data }: EdgeProps) {
  const selection = useContext(SelectionContext);
  const { path, title } = data as KeyEdgeData;
  if (!path) return null;
  const state = selection.table === null ? "" : selection.edges.has(id) ? "lit" : "dim";
  const marker = state ? `-${state}` : "";
  return (
    <g className={`er-edge${state ? ` er-edge--${state}` : ""}`}>
      <path className="er-edge-hit" d={path}>
        <title>{title}</title>
      </path>
      <path
        className="er-edge-line"
        d={path}
        markerStart={`url(#er-one${marker})`}
        markerEnd={`url(#er-many${marker})`}
      />
    </g>
  );
}

const edgeTypes: EdgeTypes = { key: KeyEdge };

/** The line ends, in three colors: as drawn, highlighted and faded. Markers take their color where they are
 *  defined, so each state has its own. */
function Markers() {
  return (
    <svg className="er-markers" aria-hidden="true" width="0" height="0">
      <defs>
        {["", "-lit", "-dim"].map((s) => (
          <g key={s}>
            {/* the end at the column pointed to (the path's start, so the marker is turned to face the table) */}
            <marker id={`er-one${s}`} className={`er-marker${s}`} viewBox="0 0 14 14" refX="14" refY="7"
              markerWidth="14" markerHeight="14" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
              <path d="M8 2V12" />
            </marker>
            {/* the end at the foreign key's own table: many rows can point to one */}
            <marker id={`er-many${s}`} className={`er-marker${s}`} viewBox="0 0 14 14" refX="14" refY="7"
              markerWidth="14" markerHeight="14" markerUnits="userSpaceOnUse" orient="auto">
              <path d="M3 7L14 1.5M3 7H14M3 7L14 12.5" />
            </marker>
          </g>
        ))}
      </defs>
    </svg>
  );
}

// ---------------------------------------------------------------------------- layout

const elk = new ELK();

function portId(table: string, column: string, side: "W" | "E"): string {
  return `${table}\u0000${column}\u0000${side}`;
}

function sectionsToPath(sections: ElkEdgeSection[] | undefined): string {
  if (!sections?.length) return "";
  const points = sections.flatMap((s, i) => [...(i === 0 ? [s.startPoint] : []), ...(s.bendPoints ?? []), s.endPoint]);
  return points.map((p, i) => `${i ? "L" : "M"}${p.x} ${p.y}`).join("");
}

interface KeyLink {
  id: string;
  child: string;
  column: string;
  parent: string;
  parentColumn: string;
}

function keyLinks(tables: ErTable[]): KeyLink[] {
  const names = new Set(tables.map((t) => t.name));
  return tables.flatMap((t) =>
    t.columns
      .filter((c) => c.fk && names.has(c.fk.table))
      .map((c) => ({
        id: `${t.name}.${c.name}->${c.fk!.table}.${c.fk!.column}`,
        child: t.name,
        column: c.name,
        parent: c.fk!.table,
        parentColumn: c.fk!.column,
      })),
  );
}

/** ELK lays the tables out left to right, each table pointed to ahead of the tables whose keys point to it, and
 *  routes each line from its column's port on one table to the column's port on the other. */
async function layout(tables: ErTable[], mode: Mode): Promise<{ nodes: Node[]; edges: Edge[] }> {
  const tv = views(tables, mode);
  const links = keyLinks(tables);
  const children: ElkNode[] = tv.map(({ table, shown, hidden }) => ({
    id: table.name,
    width: NODE_W,
    height: nodeHeight(shown.length, hidden),
    layoutOptions: { "elk.portConstraints": "FIXED_POS" },
    ports: shown.flatMap((c, i) => [
      { id: portId(table.name, c.name, "W"), x: 0, y: rowY(i), width: 0, height: 0 },
      { id: portId(table.name, c.name, "E"), x: NODE_W, y: rowY(i), width: 0, height: 0 },
    ]),
  }));
  const edges: ElkExtendedEdge[] = links.map((l) => ({
    id: l.id,
    sources: [portId(l.parent, l.parentColumn, "E")],
    targets: [portId(l.child, l.column, "W")],
  }));
  const graph = await elk.layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.edgeRouting": "ORTHOGONAL",
      // Tighter than Dataslope's spacing, and network-simplex placement: with 43 tables the whole diagram
      // then fits the frame at about twice the zoom.
      "elk.spacing.nodeNode": "28",
      "elk.spacing.edgeEdge": "6",
      "elk.layered.spacing.nodeNodeBetweenLayers": "56",
      "elk.layered.spacing.edgeNodeBetweenLayers": "16",
      "elk.layered.spacing.edgeEdgeBetweenLayers": "6",
      "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
    },
    children,
    edges,
  });
  const byName = new Map(tv.map((v) => [v.table.name, v]));
  const nodes: Node[] = (graph.children ?? []).map((n) => ({
    id: n.id,
    type: "table",
    position: { x: n.x ?? 0, y: n.y ?? 0 },
    initialWidth: n.width,
    initialHeight: n.height,
    data: byName.get(n.id)! as TableNodeData,
  }));
  const byId = new Map(links.map((l) => [l.id, l]));
  const rfEdges: Edge[] = (graph.edges ?? []).flatMap((e) => {
    const l = byId.get(e.id);
    if (!l) return [];
    return [{
      id: l.id,
      type: "key",
      source: l.parent,
      sourceHandle: handleId(l.parentColumn, "right"),
      target: l.child,
      targetHandle: handleId(l.column, "left"),
      data: {
        path: sectionsToPath((e as ElkExtendedEdge).sections),
        title: `${l.child}.${l.column} → ${l.parent}.${l.parentColumn}`,
      } satisfies KeyEdgeData,
    }];
  });
  return { nodes, edges: rfEdges };
}

// ---------------------------------------------------------------------------- the diagram

export default function ErDiagramCanvas({ tables }: { tables: ErTable[] }) {
  const [mode, setMode] = useState<Mode>("keys");
  const [graph, setGraph] = useState<{ mode: Mode; nodes: Node[]; edges: Edge[] } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    layout(tables, mode)
      .then((g) => {
        if (!cancelled) setGraph({ mode, ...g });
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [tables, mode]);

  const selection = useMemo<Selection>(() => {
    if (!selected || !graph) return NO_SELECTION;
    const sel: Selection = { table: selected, tables: new Set([selected]), edges: new Set(), columns: new Set() };
    for (const e of graph.edges) {
      if (e.source !== selected && e.target !== selected) continue;
      sel.edges.add(e.id);
      sel.tables.add(e.source);
      sel.tables.add(e.target);
      const [from, to] = e.id.split("->");
      sel.columns.add(from);
      sel.columns.add(to);
    }
    return sel;
  }, [selected, graph]);

  // a highlighted line is drawn above the others
  const edges = useMemo(
    () => (graph ? graph.edges.map((e) => (selection.edges.has(e.id) ? { ...e, zIndex: 1 } : e)) : []),
    [graph, selection],
  );

  if (error) return <div className="er-placeholder">The diagram could not be laid out: {error}</div>;
  if (!graph) return <div className="er-placeholder">Laying out the tables…</div>;
  const links = graph.edges.length;
  const linked = selection.edges.size;

  return (
    <SelectionContext.Provider value={selection}>
      <Markers />
      <div className="er-canvas">
        <ReactFlow
          // a new layout (keys or all columns) starts again from the whole diagram
          key={graph.mode}
          nodes={graph.nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          fitView
          fitViewOptions={{ padding: 0.04 }}
          minZoom={0.08}
          maxZoom={2}
          // ELK's routes are fixed coordinates, which would not follow a dragged table
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          // the page scrolls as usual over the diagram; Ctrl + scroll or a pinch zooms it, a drag pans it
          zoomOnScroll={false}
          preventScrolling={false}
          onNodeClick={(_e, node) => setSelected((s) => (s === node.id ? null : node.id))}
          onPaneClick={() => setSelected(null)}
        >
          <Background gap={24} size={1.2} />
          <Controls showInteractive={false} position="bottom-left" />
          <Panel position="top-right" className="er-toolbar">
            <span className="er-count">
              {tables.length} tables · {links} keys
            </span>
            <div className="er-toggle" role="group" aria-label="Columns shown">
              <button type="button" aria-pressed={mode === "keys"} onClick={() => setMode("keys")}>
                Keys
              </button>
              <button type="button" aria-pressed={mode === "all"} onClick={() => setMode("all")}>
                All columns
              </button>
            </div>
          </Panel>
        </ReactFlow>
      </div>
      <p className="er-hint" aria-live="polite">
        {selected ? (
          linked > 0 ? (
            <>
              <strong>{selected}</strong>: {linked} key{linked === 1 ? "" : "s"} to and from{" "}
              {selection.tables.size - 1} other table{selection.tables.size === 2 ? "" : "s"}. Click it again or
              the background to clear.
            </>
          ) : (
            <>
              <strong>{selected}</strong> has no keys to or from another table.
            </>
          )
        ) : (
          <>Click a table to trace its keys. Drag to move around; pinch or Ctrl + scroll to zoom.</>
        )}
      </p>
    </SelectionContext.Provider>
  );
}
