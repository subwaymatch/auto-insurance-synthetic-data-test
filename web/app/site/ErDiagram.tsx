import { lazy, Suspense, useEffect, useState } from "react";
import type { ErTable } from "./types";

/** Where a page's Markdown places the ER diagram (site/content/data-model.md). */
export const ER_DIAGRAM_MARKER = "<!-- er-diagram -->";

// React Flow and the ELK layout measure the page, so the canvas renders in the browser only (a .client module,
// which also keeps it out of the Worker bundle), loaded when the page first shows it.
const ErDiagramCanvas = lazy(() => import("./ErDiagramCanvas.client"));

function Placeholder() {
  return <div className="er-placeholder">Laying out the tables…</div>;
}

/** Every table with its columns and every foreign key, drawn with React Flow and laid out by ELK. */
export function ErDiagram({ tables }: { tables: ErTable[] }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return (
    <figure className="er-diagram">
      <div className="er-frame">
        {mounted ? (
          <Suspense fallback={<Placeholder />}>
            <ErDiagramCanvas tables={tables} />
          </Suspense>
        ) : (
          <Placeholder />
        )}
      </div>
    </figure>
  );
}
