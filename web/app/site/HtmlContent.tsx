import { useEffect, useRef } from "react";
import { useNavigate } from "react-router";

/** HTML rendered at build time from the site's Markdown. Links to other pages of the site navigate without a
 *  full page load, and the territory map (on the Illinois page) gets its toggle and tooltip. */
export function HtmlContent({ html, className, as: Tag = "div" }: {
  html: string;
  className?: string;
  as?: "div" | "section" | "article";
}) {
  const ref = useRef<HTMLElement>(null);
  const navigate = useNavigate();

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = (e.target as Element).closest?.("a");
      if (!a || a.target || a.hasAttribute("download")) return;
      const href = a.getAttribute("href");
      if (!href || !href.startsWith("/") || href.startsWith("//")) return;
      e.preventDefault();
      navigate(href);
    };
    el.addEventListener("click", onClick);
    const cleanups = [...el.querySelectorAll<HTMLElement>(".terr-figure")].map(territoryMap);
    return () => {
      el.removeEventListener("click", onClick);
      cleanups.forEach((c) => c());
    };
  }, [html, navigate]);

  return <Tag ref={ref as never} className={className} dangerouslySetInnerHTML={{ __html: html }} />;
}

/** Territory map: switch between liability and comprehensive territories, and show a ZIP code on hover. */
function territoryMap(fig: HTMLElement): () => void {
  const svg = fig.querySelector<SVGSVGElement>(".terr-map");
  const tip = fig.querySelector<HTMLElement>(".map-tip");
  const wrap = fig.querySelector<HTMLElement>(".terr-map-wrap");
  const buttons = [...fig.querySelectorAll<HTMLButtonElement>(".map-toggle button")];
  if (!svg || !tip || !wrap) return () => {};
  const onToggle = (b: HTMLButtonElement) => () => {
    svg.dataset.view = b.dataset.view;
    buttons.forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
    fig.querySelectorAll<HTMLElement>(".map-note[data-for]").forEach((n) => {
      n.hidden = n.dataset.for !== b.dataset.view;
    });
  };
  const toggles = buttons.map((b) => [b, onToggle(b)] as const);
  toggles.forEach(([b, fn]) => b.addEventListener("click", fn));
  const onMove = (e: MouseEvent) => {
    const z = (e.target as Element).closest?.<SVGPathElement>(".z");
    if (!z) {
      tip.hidden = true;
      return;
    }
    const next = z.nextElementSibling;
    if (next && next.classList.contains("z")) z.parentNode?.insertBefore(z, svg.querySelector(".county"));
    const liability = svg.dataset.view === "liability";
    const d = z.dataset;
    tip.innerHTML =
      `<b>${d.zip}</b> <span>${d.place}</span><br>` +
      (liability
        ? `Liability territory <b>${d.l}</b><br><span>Comprehensive ${d.c}</span>`
        : `Comprehensive territory <b>${d.c}</b><br><span>Liability ${d.l}</span>`);
    const box = wrap.getBoundingClientRect();
    const x = e.clientX - box.left;
    const y = e.clientY - box.top;
    tip.hidden = false;
    tip.style.left = Math.min(x + 14, box.width - tip.offsetWidth) + "px";
    tip.style.top = y + 16 + "px";
  };
  const onLeave = () => {
    tip.hidden = true;
  };
  svg.addEventListener("mousemove", onMove);
  svg.addEventListener("mouseleave", onLeave);
  return () => {
    toggles.forEach(([b, fn]) => b.removeEventListener("click", fn));
    svg.removeEventListener("mousemove", onMove);
    svg.removeEventListener("mouseleave", onLeave);
  };
}
