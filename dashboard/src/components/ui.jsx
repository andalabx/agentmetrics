// Shared primitives. Every page builds from these so spacing, radius and type stay consistent.
import PropTypes from "prop-types";
import { Link } from "react-router-dom";

export function PageHeader({ title, children }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold tracking-tight text-t1">{title}</h1>
      {children && <div className="flex items-center gap-2">{children}</div>}
    </div>
  );
}
PageHeader.propTypes = { title: PropTypes.string.isRequired, children: PropTypes.node };

export function Card({ title, action, children, footer, className = "", pad = true }) {
  return (
    <section className={`rounded-xl border border-[var(--border)] bg-surface ${className}`}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 px-4 pt-3.5">
          <h2 className="text-[13px] font-medium text-t2">{title}</h2>
          {action}
        </header>
      )}
      <div className={pad ? "p-4" : ""}>{children}</div>
      {footer && (
        <footer className="flex justify-end border-t border-[var(--border)] px-4 py-2.5">
          {footer}
        </footer>
      )}
    </section>
  );
}
Card.propTypes = {
  title: PropTypes.string,
  action: PropTypes.node,
  children: PropTypes.node,
  footer: PropTypes.node,
  className: PropTypes.string,
  pad: PropTypes.bool,
};

// Healthy is neutral: color is spent only on things that need a look.
const TONES = {
  ok: "bg-[var(--text-3)]",
  warn: "bg-cost",
  bad: "bg-danger",
  live: "bg-accent",
  idle: "bg-[var(--border-strong)]",
};
export function Dot({ tone = "ok", pulse = false }) {
  return (
    <span className="relative inline-flex h-2 w-2 shrink-0">
      {pulse && (
        <span
          className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${TONES[tone]}`}
        />
      )}
      <span className={`relative inline-flex h-2 w-2 rounded-full ${TONES[tone]}`} />
    </span>
  );
}
Dot.propTypes = { tone: PropTypes.string, pulse: PropTypes.bool };

export function Stat({ label, value, delta, tone, to }) {
  const color = tone === "bad" ? "text-danger" : tone === "warn" ? "text-cost" : "text-t1";
  const body = (
    <>
      <p className="text-xs text-t2">{label}</p>
      <p className={`mt-1 font-mono text-2xl font-medium tabular-nums tracking-tight ${color}`}>
        {value}
      </p>
      {delta != null && (
        <p className="mt-0.5 font-mono text-[11px] tabular-nums text-t3">{delta}</p>
      )}
    </>
  );
  // A stat with a destination is a whole-tile link: a hover tint shows it is clickable, never an underline.
  if (to) {
    return (
      <Link
        to={to}
        className="block min-w-0 px-4 py-3.5 no-underline transition-colors hover:bg-[var(--surface-2)] focus-visible:bg-[var(--surface-2)] focus-visible:outline-none"
      >
        {body}
      </Link>
    );
  }
  return <div className="min-w-0 px-4 py-3.5">{body}</div>;
}
Stat.propTypes = {
  label: PropTypes.string.isRequired,
  value: PropTypes.node.isRequired,
  delta: PropTypes.node,
  tone: PropTypes.string,
  to: PropTypes.string,
};

// A $0 total with runs behind it means every model was free or missing from the price table, so
// say that instead of showing a bare $0.
export function Spend({ cost, runs, format }) {
  if (!cost && runs > 0) return <span className="text-base text-t2">free or unpriced</span>;
  return format(cost);
}
Spend.propTypes = {
  cost: PropTypes.number,
  runs: PropTypes.number,
  format: PropTypes.func.isRequired,
};

export function StatStrip({ children }) {
  return (
    <div className="grid grid-cols-2 divide-x divide-y divide-[var(--border)] overflow-hidden rounded-xl border border-[var(--border)] bg-surface md:grid-cols-4 md:divide-y-0">
      {children}
    </div>
  );
}
StatStrip.propTypes = { children: PropTypes.node };

export function Button({ variant = "ghost", className = "", ...props }) {
  const v =
    variant === "primary"
      ? "bg-t1 text-[var(--bg)] hover:opacity-90"
      : "border border-[var(--border)] text-t2 hover:bg-[var(--surface-2)] hover:text-t1";
  return (
    <button
      {...props}
      className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[13px] font-medium transition-colors disabled:opacity-50 ${v} ${className}`}
    />
  );
}
Button.propTypes = { variant: PropTypes.string, className: PropTypes.string };

// Facts about one thing in a single line, set apart by a thin rule instead of a dot.
export function Meta({ items, className = "" }) {
  const shown = items.filter(Boolean);
  return (
    <span className={`flex flex-wrap items-center gap-y-1 ${className}`}>
      {shown.map((item, i) => (
        <span
          key={i}
          className={`inline-flex items-center ${i > 0 ? "ml-3 border-l border-[var(--border-strong)] pl-3" : ""}`}
        >
          {item}
        </span>
      ))}
    </span>
  );
}
Meta.propTypes = { items: PropTypes.array.isRequired, className: PropTypes.string };

// A small label that sets one fact apart, such as an area.
export function Tag({ children }) {
  return (
    <span className="inline-flex h-5 items-center rounded-md border border-[var(--border)] px-1.5 text-[11px] font-medium text-t2">
      {children}
    </span>
  );
}
Tag.propTypes = { children: PropTypes.node };

// The button at the foot of a card that opens the full list, after the part you can read here.
export function ViewAll({ to, label }) {
  return (
    <Link
      to={to}
      className="inline-flex h-7 items-center rounded-md border border-[var(--border-strong)] px-3 text-xs font-medium text-t1 no-underline transition-colors hover:bg-[var(--surface-2)]"
    >
      {label}
    </Link>
  );
}
ViewAll.propTypes = { to: PropTypes.string.isRequired, label: PropTypes.string.isRequired };

// An on/off switch. Color is the accent only; the label says what it does.
export function Switch({ checked, onChange, label, disabled = false }) {
  return (
    <button
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${checked ? "bg-accent" : "bg-[var(--border-strong)]"}`}
    >
      <span
        className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${checked ? "left-[18px]" : "left-0.5"}`}
      />
    </button>
  );
}
Switch.propTypes = {
  checked: PropTypes.bool,
  onChange: PropTypes.func,
  label: PropTypes.string,
  disabled: PropTypes.bool,
};

export function Tabs({ value, onChange, items }) {
  return (
    <div className="inline-flex rounded-lg border border-[var(--border)] p-0.5">
      {items.map((it) => (
        <button
          key={it.id}
          onClick={() => onChange(it.id)}
          className={`rounded-md px-2.5 py-1 text-[13px] font-medium transition-colors ${
            value === it.id ? "bg-[var(--surface-2)] text-t1" : "text-t2 hover:text-t1"
          }`}
        >
          {it.label}
          {it.count != null && (
            <span className="ml-1.5 font-mono text-[11px] text-t3">{it.count}</span>
          )}
        </button>
      ))}
    </div>
  );
}
Tabs.propTypes = { value: PropTypes.string, onChange: PropTypes.func, items: PropTypes.array };

export function Empty({ children }) {
  return <p className="py-8 text-center text-[13px] text-t3">{children}</p>;
}
Empty.propTypes = { children: PropTypes.node };

export function Skeleton({ className = "" }) {
  return <div className={`shimmer rounded-lg ${className}`} />;
}
Skeleton.propTypes = { className: PropTypes.string };

export const th = "px-4 py-2 text-left text-xs font-medium text-t3";
export const td = "px-4 py-2.5 text-[13px] text-t1";
