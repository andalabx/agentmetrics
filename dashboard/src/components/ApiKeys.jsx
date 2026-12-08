import { useCallback, useEffect, useState } from "react";
import { createKey, listKeys, revokeKey } from "../api/keys";
import { timeSince } from "../lib/helpers";
import { Button, Card, Empty, Meta, Skeleton, Tag } from "./ui";

const SCOPES = [
  {
    id: "read",
    label: "Read only",
    help: "Lets an agent read everything except keys and the audit log. Use it to connect agents with MCP.",
  },
  {
    id: "ingest",
    label: "Send events only",
    help: "Lets an agent send its runs, and nothing else.",
  },
  { id: "admin", label: "Full access", help: "Can do everything, like the main key." },
];
const SCOPE_LABEL = Object.fromEntries(SCOPES.map((s) => [s.id, s.label]));

// The guide ships with the repository, so the link points at the copy on GitHub.
const GUIDE_URL = "https://github.com/andalabx/agentmetrics/blob/main/docs/mcp.md#2-connect-it";

const input =
  "h-9 w-full rounded-lg border border-[var(--border)] bg-transparent px-3 text-[13px] text-t1 placeholder:text-t3 focus:border-accent focus:outline-none";

// One choice of access, shown with what it is for, so nothing has to be picked from a list.
function Choice({ scope, selected, onSelect }) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={() => onSelect(scope.id)}
      className={`flex flex-col gap-1 rounded-lg border p-3 text-left transition-colors ${
        selected
          ? "border-accent bg-[var(--accent-bg)]"
          : "border-[var(--border)] hover:bg-[var(--surface-2)]"
      }`}
    >
      <span className="flex items-center gap-2 text-[13px] font-medium text-t1">
        <span
          className={`flex h-3.5 w-3.5 items-center justify-center rounded-full border ${selected ? "border-accent" : "border-[var(--border-strong)]"}`}
        >
          {selected && <span className="h-1.5 w-1.5 rounded-full bg-accent" />}
        </span>
        {scope.label}
      </span>
      <span className="text-xs leading-5 text-t2">{scope.help}</span>
    </button>
  );
}

// Keys that can do less than the main key, so an agent or a report never holds one that can
// change or delete anything. The raw key is shown once, when it is made.
export default function ApiKeys() {
  const [keys, setKeys] = useState(null);
  const [name, setName] = useState("");
  const [scope, setScope] = useState("read");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [made, setMade] = useState(null);
  const [copied, setCopied] = useState(false);
  const [confirm, setConfirm] = useState(null);

  const load = useCallback(async () => {
    try {
      const { data } = await listKeys();
      setKeys(data);
    } catch {
      setKeys([]);
      setError("Failed to load keys.");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const detail = (err, fallback) =>
    typeof err.response?.data?.detail === "string" ? err.response.data.detail : fallback;

  const create = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { data } = await createKey(name.trim(), scope);
      setMade(data);
      setCopied(false);
      setName("");
      await load();
    } catch (err) {
      setError(detail(err, "Failed to create the key."));
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id) => {
    setBusy(true);
    setError(null);
    try {
      await revokeKey(id);
      setConfirm(null);
      await load();
    } catch (err) {
      setError(detail(err, "Failed to revoke the key."));
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(made.api_key);
    } finally {
      setCopied(true);
    }
  };

  return (
    <Card title="Access keys" pad={false}>
      {made && (
        <div className="mx-5 mt-4 rounded-lg border border-accent p-4">
          <p className="text-[13px] font-medium text-t1">{made.name} is ready</p>
          <p className="mt-0.5 text-xs text-t2">Shown once. Copy it now.</p>
          <div className="mt-3 flex items-center gap-2">
            <code className="flex-1 break-all rounded-md bg-[var(--surface-2)] px-3 py-2.5 font-mono text-xs text-t1">
              {made.api_key}
            </code>
            <Button onClick={copy}>{copied ? "Copied" : "Copy"}</Button>
          </div>
          <Button className="mt-3" onClick={() => setMade(null)}>
            Done
          </Button>
        </div>
      )}

      <div className="mt-3">
        {keys === null ? (
          <div className="px-5 pb-4">
            <Skeleton className="h-12" />
          </div>
        ) : keys.length === 0 ? (
          <Empty>No access keys yet</Empty>
        ) : (
          <ul>
            {keys.map((k) => (
              <li
                key={k.id}
                className="flex items-center justify-between gap-4 border-t border-[var(--border-muted)] px-5 py-4"
              >
                <div className="min-w-0">
                  <p className="text-[13px] font-medium text-t1">{k.name}</p>
                  <Meta
                    className="mt-1.5 text-xs text-t3"
                    items={[
                      <span key="p" className="font-mono">
                        {k.prefix}…
                      </span>,
                      <Tag key="s">{SCOPE_LABEL[k.scope] ?? k.scope}</Tag>,
                      k.last_used_at ? `Used ${timeSince(k.last_used_at)}` : "Never used",
                    ]}
                  />
                </div>
                {confirm === k.id ? (
                  <div className="flex shrink-0 items-center gap-2">
                    <button
                      onClick={() => revoke(k.id)}
                      disabled={busy}
                      className="inline-flex h-8 items-center rounded-lg bg-danger px-3 text-[13px] font-medium text-white hover:opacity-90 disabled:opacity-50"
                    >
                      Revoke key
                    </button>
                    <Button onClick={() => setConfirm(null)}>Cancel</Button>
                  </div>
                ) : (
                  <Button onClick={() => setConfirm(k.id)}>Revoke</Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      <form onSubmit={create} className="border-t border-[var(--border)] px-5 py-5">
        <div className="flex items-center justify-between gap-3">
          <h3 className="text-[13px] font-medium text-t1">New key</h3>
          <a
            href={GUIDE_URL}
            target="_blank"
            rel="noreferrer"
            className="text-xs text-t2 underline decoration-dotted underline-offset-4 hover:text-t1"
          >
            Connect agents with MCP
          </a>
        </div>

        <label className="mt-4 block text-xs text-t2">
          Name
          <input
            required
            maxLength={100}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Reporting agent"
            className={`${input} mt-1.5`}
          />
        </label>

        <div className="mt-4">
          <p id="access-label" className="text-xs text-t2">
            Access
          </p>
          <div
            role="radiogroup"
            aria-labelledby="access-label"
            className="mt-1.5 grid gap-2 sm:grid-cols-3"
          >
            {SCOPES.map((s) => (
              <Choice key={s.id} scope={s} selected={scope === s.id} onSelect={setScope} />
            ))}
          </div>
        </div>

        {error && <p className="mt-3 text-xs text-danger">{error}</p>}

        <div className="mt-5 flex justify-end">
          <Button type="submit" variant="primary" disabled={busy || !name.trim()}>
            Create key
          </Button>
        </div>
      </form>
    </Card>
  );
}
