import { useEffect, useState } from "react";
import { setStoredKey } from "../api/client";
import client from "../api/client";

function Wordmark() {
  return (
    <div className="select-none text-center text-[28px] font-bold tracking-[-0.04em] text-[var(--text-1)]">
      AgentMetrics
    </div>
  );
}

function ErrorText({ error }) {
  if (!error) return null;
  return <p className="mt-4 text-center text-[12px] leading-5 text-red-300">{error}</p>;
}

export default function SetupPage() {
  const [key, setKey] = useState("");
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    document.documentElement.classList.add("dark");
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const trimmed = key.trim();
    if (!trimmed) {
      setError("Paste the API key first.");
      return;
    }

    setError(null);
    setLoading(true);
    try {
      setStoredKey(trimmed);
      await client.get("/auth/me");
      window.location.href = "/";
    } catch (err) {
      setStoredKey("");
      const status = err.response?.status;
      setError(
        status === 401
          ? "That API key was rejected. Use the current key printed by the server."
          : "Could not reach the AgentMetrics API. Start the backend, then try again."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-shell flex min-h-screen items-center justify-center bg-bg px-6 py-10 text-[var(--text-1)]">
      <div className="w-full max-w-[384px] rounded-[2px] border border-[var(--border-strong)] bg-[rgba(30,27,25,0.92)] px-8 py-11 shadow-none">
        <Wordmark />

        <p className="mx-auto mt-9 max-w-[270px] text-center text-[15px] leading-8 text-[var(--text-2)]">
          Your API key connects this dashboard to every agent you run.
        </p>

        <form onSubmit={handleSubmit} className="mt-10">
          <label htmlFor="api-key" className="block text-[12px] font-semibold uppercase tracking-[0.16em] text-[var(--text-3)]">
            API KEY
          </label>

          <input
            id="api-key"
            type="password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="am_..."
            autoFocus
            autoComplete="off"
            spellCheck={false}
            className="mt-3 h-[44px] w-full rounded-[3px] border border-accent bg-[#0b0908] px-4 text-[15px] text-[var(--text-1)] placeholder:text-[#5e564d]"
          />

          <button
            type="submit"
            disabled={loading}
            className="mt-4 flex h-[40px] w-full items-center justify-center rounded-[3px] bg-accent text-[18px] font-semibold text-[var(--accent-txt)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading ? "Connecting..." : "Connect"}
          </button>
        </form>

        <ErrorText error={error} />

        <p className="mx-auto mt-7 max-w-[250px] text-center text-[12px] leading-6 text-[var(--text-3)]">
          First time? Run <code className="rounded-[2px] border border-[var(--border)] bg-[#0e0c0b] px-1.5 py-0.5 font-mono text-[12px] text-accent">agentmetrics-server</code>. Your key appears in the terminal.
        </p>
      </div>
    </div>
  );
}
