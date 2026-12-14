// The header: the team's logo, then Areas, Trends, the theme switch and New chat, all the same height.
// On a phone, Areas and Trends do not fit next to the rest at 320 px with finger-sized targets, so they sit behind
// a menu button there (styles.css shows one or the other); the theme switch and New chat stay in view.
import { useEffect, useRef, useState } from "react";
import Logo from "./Logo.jsx";
import ThemeToggle from "./ThemeToggle.jsx";

const MenuIcon = () => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2"
       strokeLinecap="round" aria-hidden="true" focusable="false"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
);
const PlusIcon = () => (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.4"
       strokeLinecap="round" aria-hidden="true" focusable="false"><path d="M12 5v14M5 12h14" /></svg>
);

export default function SiteHeader({ busy, theme, onToggleTheme, onNewChat, onAreas }) {
  const [menu, setMenu] = useState(false);
  const menuRef = useRef(null);

  // the menu closes on Escape and on a click anywhere else
  useEffect(() => {
    if (!menu) return undefined;
    const onKey = (e) => { if (e.key === "Escape") setMenu(false); };
    const onDown = (e) => { if (!menuRef.current?.contains(e.target)) setMenu(false); };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown);
    return () => { document.removeEventListener("keydown", onKey); document.removeEventListener("pointerdown", onDown); };
  }, [menu]);

  const links = (onPick) => (
    <>
      <a className="nav-link" href="#areas" onClick={() => { onAreas?.(); onPick?.(); }}>Areas</a>
      <a className="nav-link" href="#trends" onClick={() => onPick?.()}>Trends</a>
    </>
  );

  return (
    <header className="site-header">
      <div className="site-header-inner">
        <a className="brand" href="/"><Logo busy={busy} /></a>
        <nav className="site-nav" aria-label="Site">
          <div className="nav-links">{links()}</div>
          <div className="nav-menu" ref={menuRef}>
            <button type="button" className="icon-btn nav-menu-btn" aria-label="Menu" aria-expanded={menu}
                    aria-controls="nav-menu" onClick={() => setMenu((m) => !m)}>
              <MenuIcon />
            </button>
            {menu && <div id="nav-menu" className="nav-menu-list">{links(() => setMenu(false))}</div>}
          </div>
          <ThemeToggle theme={theme} onToggle={onToggleTheme} />
          <button type="button" className="btn nav-btn" onClick={onNewChat} aria-label="New chat">
            <PlusIcon />
            <span className="nav-btn-text">New chat</span>
          </button>
        </nav>
      </div>
    </header>
  );
}
