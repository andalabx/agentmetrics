import { useEffect, useState } from "react";
import { updateMe, rotateKey } from "../api/auth";
import { setStoredKey } from "../api/client";
import Seo from "../components/Seo";
import ApiKeys from "../components/ApiKeys";
import AppLayout from "../components/layout/AppLayout";
import { useAuth } from "../context/AuthContext";
import { PageHeader, Card, Button, Skeleton } from "../components/ui";

const input =
  "h-8 w-full max-w-xs rounded-lg border border-[var(--border-strong)] bg-transparent px-2.5 text-[13px] text-t1 focus:border-accent focus:outline-none";

function Row({ label, children }) {
  return (
    <div className="flex flex-col gap-1 border-b border-[var(--border-muted)] px-4 py-3 last:border-0 sm:flex-row sm:items-center sm:justify-between">
      <span className="text-[13px] text-t2">{label}</span>
      <div className="text-[13px] text-t1">{children}</div>
    </div>
  );
}

function Profile({ org }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(org?.company_name || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [shown, setShown] = useState(null);

  useEffect(() => {
    if (org?.company_name) setValue(org.company_name);
  }, [org?.company_name]);

  const name = shown ?? org?.company_name;

  const save = async () => {
    const trimmed = value.trim();
    if (!trimmed || trimmed === name) {
      setEditing(false);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const { data } = await updateMe({ company_name: trimmed });
      setShown(data.company_name);
      setEditing(false);
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to save");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Workspace" pad={false}>
      <div className="mt-2">
        <Row label="Name">
          {editing ? (
            <span className="flex items-center gap-2">
              <input
                autoFocus
                value={value}
                onChange={(e) => setValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") save();
                  if (e.key === "Escape") setEditing(false);
                }}
                className={input}
              />
              <Button variant="primary" onClick={save} disabled={saving}>
                Save
              </Button>
              <Button
                onClick={() => {
                  setEditing(false);
                  setValue(name || "");
                  setError(null);
                }}
              >
                Cancel
              </Button>
            </span>
          ) : (
            <span className="flex items-center gap-3">
              {name}
              <button onClick={() => setEditing(true)} className="text-xs text-t3 hover:text-t1">
                Edit
              </button>
            </span>
          )}
          {error && <p className="mt-1 text-xs text-danger">{error}</p>}
        </Row>
        <Row label="Email">{org?.email}</Row>
      </div>
    </Card>
  );
}

function ApiKey() {
  const [confirming, setConfirming] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [error, setError] = useState(null);
  const [newKey, setNewKey] = useState(null);
  const [copied, setCopied] = useState(false);

  const rotate = async () => {
    setRotating(true);
    setError(null);
    try {
      const { data } = await rotateKey();
      setStoredKey(data.api_key);
      setNewKey(data.api_key);
      setConfirming(false);
      setCopied(false);
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to rotate key.");
    } finally {
      setRotating(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(newKey);
    } finally {
      setCopied(true);
    }
  };

  return (
    <Card title="API key">
      <p className="font-mono text-[13px] text-t2">am_••••••••••••••••••••</p>

      {newKey && (
        <div className="mt-4 rounded-lg border border-[var(--border-strong)] p-3">
          <p className="text-xs text-t2">Shown once. Copy it now.</p>
          <div className="mt-2 flex items-center gap-2">
            <code className="flex-1 break-all rounded-md bg-[var(--surface-2)] px-2.5 py-2 font-mono text-xs text-t1">
              {newKey}
            </code>
            <Button onClick={copy}>{copied ? "Copied" : "Copy"}</Button>
          </div>
          <Button className="mt-3" onClick={() => setNewKey(null)}>
            Done
          </Button>
        </div>
      )}

      {error && <p className="mt-3 text-xs text-danger">{error}</p>}

      {!newKey && (
        <div className="mt-4">
          {confirming ? (
            <div className="rounded-lg border border-danger/30 p-3">
              <p className="text-[13px] text-t1">
                Rotating invalidates the current key. SDKs using it stop working until updated.
              </p>
              <div className="mt-3 flex gap-2">
                <button
                  onClick={rotate}
                  disabled={rotating}
                  className="inline-flex h-8 items-center rounded-lg bg-danger px-3 text-[13px] font-medium text-white hover:opacity-90 disabled:opacity-50"
                >
                  {rotating ? "Rotating…" : "Rotate key"}
                </button>
                <Button
                  onClick={() => {
                    setConfirming(false);
                    setError(null);
                  }}
                >
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <Button onClick={() => setConfirming(true)}>Rotate key</Button>
          )}
        </div>
      )}
    </Card>
  );
}

export default function AccountPage() {
  const { org, loading, refreshOrg } = useAuth();
  const seo = (
    <Seo
      title="Account | AgentMetrics"
      description="Workspace profile."
      path="/account"
      app
      robots="noindex,nofollow"
    />
  );
  const wrap = "mx-auto flex max-w-3xl flex-col gap-4 px-4 py-6 sm:px-6";

  if (loading) {
    return (
      <AppLayout>
        {seo}
        <div className={wrap}>
          <Skeleton className="h-24" />
          <Skeleton className="h-24" />
        </div>
      </AppLayout>
    );
  }

  if (!org) {
    return (
      <AppLayout>
        {seo}
        <div className={wrap}>
          <Card>
            <p className="text-[13px] text-t2">Could not reach the backend.</p>
            <Button className="mt-3" variant="primary" onClick={refreshOrg}>
              Retry
            </Button>
          </Card>
        </div>
      </AppLayout>
    );
  }

  return (
    <AppLayout>
      {seo}
      <div className={wrap}>
        <PageHeader title="Account" />
        <Profile org={org} />
        <ApiKey />
        <ApiKeys />
      </div>
    </AppLayout>
  );
}
