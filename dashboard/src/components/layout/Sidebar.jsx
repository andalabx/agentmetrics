import { Link, useLocation } from "react-router-dom";
import Logo from "../Logo";

const NAV_ITEMS = [
  { href: "/dashboard", label: "Overview" },
  { href: "/agents", label: "Agents" },
  { href: "/activity", label: "Activity" },
  { href: "/cost", label: "Cost" },
  { href: "/alerts", label: "Alerts" },
];

export default function Sidebar() {
  const { pathname } = useLocation();

  const isActive = (href) => {
    if (href === "/dashboard") return pathname === "/" || pathname === "/dashboard";
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  return (
    <aside className="hidden w-[168px] shrink-0 border-r border-[var(--border)] bg-transparent lg:flex lg:flex-col">
      <div className="px-5 pb-2 pt-6">
        <Link to="/dashboard" className="flex items-center gap-3 px-1">
          <Logo markSize={20} mono />
          <span className="text-[16px] font-semibold tracking-tight text-[var(--text-1)]">AgentMetrics</span>
        </Link>
      </div>

      <nav className="px-4 py-4">
        <div className="space-y-2">
          {NAV_ITEMS.map((item) => {
            const active = isActive(item.href);
            return (
              <Link
                key={item.href}
                to={item.href}
                aria-current={active ? "page" : undefined}
                className={`block px-1 py-1.5 text-[14px] tracking-[-0.01em] transition-colors ${
                  active ? "text-[var(--text-1)]" : "text-[var(--text-2)] hover:text-[var(--text-1)]"
                }`}
              >
                <span className="block truncate">{item.label}</span>
              </Link>
            );
          })}
        </div>

        <div className="mt-3 px-1">
          <Link
            to="/account"
            className={`block py-1.5 text-[14px] tracking-[-0.01em] transition-colors ${
              isActive("/account") ? "text-[var(--text-1)]" : "text-[var(--text-2)] hover:text-[var(--text-1)]"
            }`}
          >
            <span className="block truncate">Account</span>
          </Link>
        </div>
      </nav>

      <div className="mt-auto px-5 pb-6 pt-6">
        <div className="px-1 text-[10px] uppercase tracking-[0.18em] text-[var(--text-3)]">
          AgentMetrics v0.2.2
        </div>
      </div>
    </aside>
  );
}
