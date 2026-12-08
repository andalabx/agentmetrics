// One-color mark: it takes the surrounding text color, so it works on any surface.
export default function Logo({ markSize = 24, showWordmark = false, className = "" }) {
  return (
    <div className={`flex items-center gap-2 text-t1 ${className}`}>
      <svg
        width={markSize}
        height={markSize}
        viewBox="0 0 24 24"
        fill="none"
        role="img"
        aria-label="AgentMetrics"
      >
        <path
          d="M12 3 21 12 12 21 3 12Z"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinejoin="round"
        />
        <circle cx="12" cy="12" r="2.4" fill="currentColor" />
      </svg>
      {showWordmark && (
        <span
          style={{ fontSize: markSize * 0.58, lineHeight: 1 }}
          className="select-none font-semibold tracking-tight"
        >
          AgentMetrics
        </span>
      )}
    </div>
  );
}
