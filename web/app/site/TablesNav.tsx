import { useEffect, useRef } from "react";
import { Link } from "react-router";

/** The list of every table beside the dictionary. Starts closed on narrow screens. */
export function TablesNav({ groups, current }: { groups: Record<string, string[]>; current: string | null }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (ref.current && window.matchMedia("(max-width: 1000px)").matches) ref.current.open = false;
  }, [current]);
  return (
    <nav className="tables-nav" aria-label="Tables">
      <details className="tables-nav-inner" open ref={ref}>
        <summary>All tables</summary>
        <Link className={"all" + (current === null ? " active" : "")} to="/data-dictionary/">Overview and search</Link>
        {Object.entries(groups).map(([group, names]) => (
          <div key={group} style={{ display: "contents" }}>
            <p className="tables-nav-group">{group}</p>
            {names.map((name) => (
              <Link key={name} to={`/data-dictionary/${name}/`}
                className={current === name ? "active" : undefined}
                aria-current={current === name ? "page" : undefined}>
                {name}
              </Link>
            ))}
          </div>
        ))}
      </details>
    </nav>
  );
}
