import { useEffect, useState } from "react";
import { Link, NavLink, useLocation } from "react-router";
import type { NavItem } from "./types";

const DownloadIcon = () => (
  // Lucide "download" icon, lucide-static 1.77.0, ISC license: https://lucide.dev/icons/download
  <svg className="lucide lucide-download" xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24"
    fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 15V3" />
    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
    <path d="m7 10 5 5 5-5" />
  </svg>
);

/** Light or dark. With no choice saved, the page follows the system setting. */
export function toggleTheme() {
  const root = document.documentElement;
  const dark = root.dataset.theme
    ? root.dataset.theme === "dark"
    : window.matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  try {
    localStorage.setItem("theme", root.dataset.theme);
  } catch {
    /* private mode */
  }
}

export function ThemeToggle({ className = "icon-button theme-toggle" }: { className?: string }) {
  return (
    <button className={className} type="button" onClick={toggleTheme}
      aria-label="Switch between light and dark mode" title="Light or dark">
      <svg className="icon-sun" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="4.2" />
        <path d="M12 2.5v2.2M12 19.3v2.2M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6" />
      </svg>
      <svg className="icon-moon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M20 14.6A8.5 8.5 0 0 1 9.4 4a8.5 8.5 0 1 0 10.6 10.6z" />
      </svg>
    </button>
  );
}

export function GitHubIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className="icon-fill">
      <path d="M12 1.6a10.4 10.4 0 0 0-3.3 20.3c.5.1.7-.2.7-.5v-1.8c-2.9.6-3.5-1.4-3.5-1.4-.5-1.2-1.1-1.5-1.1-1.5-1-.7.1-.6.1-.6 1 .1 1.6 1.1 1.6 1.1.9 1.6 2.4 1.1 3 .9.1-.7.4-1.1.7-1.4-2.3-.3-4.7-1.2-4.7-5.1 0-1.1.4-2 1.1-2.8-.1-.3-.5-1.3.1-2.8 0 0 .9-.3 2.9 1.1a10 10 0 0 1 5.2 0c2-1.4 2.9-1.1 2.9-1.1.6 1.5.2 2.5.1 2.8.7.8 1.1 1.7 1.1 2.8 0 4-2.4 4.8-4.7 5.1.4.3.7 1 .7 1.9v2.9c0 .3.2.6.7.5A10.4 10.4 0 0 0 12 1.6z" />
    </svg>
  );
}

export function SiteHeader({ nav, repo }: { nav: NavItem[]; repo: string }) {
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => setOpen(false), [pathname]);
  return (
    <header className="site-header">
      <div className="wrap header-inner">
        <Link className="brand" to="/" aria-label="Lakefront home">
          <img className="logo logo-light" src="/static/lakefront-logo.svg" alt="Lakefront" width={107} height={20} />
          <img className="logo logo-dark" src="/static/lakefront-logo-dark.svg" alt="Lakefront" width={107} height={20} />
        </Link>
        <nav id="site-nav" className={"site-nav" + (open ? " open" : "")} aria-label="Main">
          {nav.map((item) => (
            <NavLink key={item.href} to={item.href}
              className={({ isActive }) => [isActive ? "active" : "", item.button ? "nav-button" : ""].join(" ").trim()}>
              {item.button ? <DownloadIcon /> : null}
              {item.title}
            </NavLink>
          ))}
        </nav>
        <div className="header-tools">
          <ThemeToggle />
          <a className="icon-button" href={repo} aria-label="The repository on GitHub" title="GitHub">
            <GitHubIcon />
          </a>
          <button className="icon-button menu-toggle" type="button" aria-expanded={open} aria-controls="site-nav"
            aria-label="Menu" onClick={() => setOpen((o) => !o)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
          </button>
        </div>
      </div>
    </header>
  );
}

export function SiteFooter({ repo }: { repo: string }) {
  return (
    <footer className="site-footer">
      <div className="wrap footer-grid">
        <div className="footer-about">
          <img className="logo logo-light" src="/static/lakefront-logo.svg" alt="Lakefront" width={118} height={22} />
          <img className="logo logo-dark" src="/static/lakefront-logo-dark.svg" alt="Lakefront" width={118} height={22} />
          <p>
            Lakefront writes personal auto insurance in Cook, DuPage, Lake, Will, Kane, McHenry and Kendall counties.
            This site documents its data from 2022 to 2026 for teaching and analysis.
          </p>
        </div>
        <div>
          <h2>Learn</h2>
          <Link to="/company/">The company</Link>
          <Link to="/auto-insurance/">How auto insurance works</Link>
          <Link to="/illinois/">Illinois and Chicago</Link>
          <Link to="/glossary/">Glossary</Link>
        </div>
        <div>
          <h2>Data</h2>
          <Link to="/get-the-data/">Get the data</Link>
          <Link to="/data-model/">Data model</Link>
          <Link to="/data-dictionary/">Data dictionary</Link>
          <Link to="/query/">Query the data</Link>
        </div>
        <div>
          <h2>Project</h2>
          <a href={repo}>Repository</a>
          <a href={`${repo}/releases`}>Releases</a>
          <a href={`${repo}/issues`}>Report a problem</a>
        </div>
      </div>
    </footer>
  );
}
