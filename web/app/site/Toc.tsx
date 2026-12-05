import { useEffect, useRef, useState } from "react";

/** "On this page", highlighting the section being read. */
export function Toc({ entries }: { entries: { id: string; name: string }[] }) {
  const [current, setCurrent] = useState<string | null>(null);
  const ids = useRef(entries.map((e) => e.id));
  ids.current = entries.map((e) => e.id);

  useEffect(() => {
    if (!("IntersectionObserver" in window)) return;
    const headings = ids.current.map((id) => document.getElementById(id)).filter(Boolean) as HTMLElement[];
    const observer = new IntersectionObserver(
      () => {
        let now: string | null = null;
        for (const h of headings) if (h.getBoundingClientRect().top < 140) now = h.id;
        setCurrent(now);
      },
      { rootMargin: "0px 0px -60% 0px" },
    );
    headings.forEach((h) => observer.observe(h));
    return () => observer.disconnect();
  }, [entries]);

  return (
    <aside className="toc" aria-label="On this page">
      <nav>
        <p className="toc-title">On this page</p>
        <ul>
          {entries.map((h) => (
            <li key={h.id}>
              <a href={`#${h.id}`} className={current === h.id ? "current" : undefined}
                dangerouslySetInnerHTML={{ __html: h.name }} />
            </li>
          ))}
        </ul>
      </nav>
    </aside>
  );
}
