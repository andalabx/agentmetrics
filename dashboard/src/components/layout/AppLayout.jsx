import { useEffect } from "react";
import { Link } from "react-router-dom";
import Logo from "../Logo";
import Sidebar from "./Sidebar";

export default function AppLayout({ children }) {
  useEffect(() => {
    document.documentElement.classList.add("dark");
  }, []);

  return (
    <div className="min-h-screen bg-bg text-[var(--text-1)]">
      <header className="border-b border-[var(--border)] bg-bg/96 backdrop-blur-sm lg:hidden">
        <div className="flex min-h-[56px] items-center px-5 sm:px-7">
          <Link to="/dashboard" className="flex shrink-0 items-center gap-3">
            <Logo markSize={20} mono />
            <span className="text-[16px] font-semibold tracking-tight text-[var(--text-1)]">AgentMetrics</span>
          </Link>
        </div>
      </header>

      <div className="flex min-h-[calc(100vh-56px)] lg:min-h-screen">
        <Sidebar />
        <main className="min-w-0 flex-1">{children}</main>
      </div>
    </div>
  );
}
