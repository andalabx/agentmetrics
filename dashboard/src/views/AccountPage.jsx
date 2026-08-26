import { useEffect, useState } from "react";
import { updateMe, rotateKey } from "../api/auth";
import { setStoredKey } from "../api/client";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { useAuth } from "../context/AuthContext";

function Section({ eyebrow, title, description, children, tone = "default" }) {
  const toneClass = tone === "danger" ? "border-danger/25" : "border-[var(--border)]";
  return (
    <section className={`rounded-sm border ${toneClass} bg-[var(--surface)]`}>
      <div className="border-b border-[var(--border)] px-5 py-4">
        <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">{eyebrow}</div>
        <h2 className="mt-2 text-lg font-medium text-[var(--text-1)]">{title}</h2>
        {description ? <p className="mt-2 max-w-3xl text-sm leading-6 text-[var(--text-2)]">{description}</p> : null}
      </div>
      <div className="px-5 py-5">{children}</div>
    </section>
  );
}

function StatCard({ label, value, hint }) {
  return (
    <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-4">
      <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">{label}</div>
      <div className="mt-2 text-xl font-semibold text-[var(--text-1)]">{value}</div>
      {hint ? <div className="mt-1 text-sm text-[var(--text-2)]">{hint}</div> : null}
    </div>
  );
}

function ActionButton({ children, tone = "default", className = "", ...props }) {
  const base = "rounded-sm px-4 py-2 text-sm font-medium transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50";
  const toneClass = tone === "danger"
    ? "border border-danger/25 bg-danger/[0.08] text-danger"
    : tone === "primary"
      ? "bg-accent text-[var(--accent-txt)]"
      : "border border-[var(--border)] text-[var(--text-2)] hover:text-[var(--text-1)]";
  return <button className={`${base} ${toneClass} ${className}`.trim()} {...props}>{children}</button>;
}

function ProfileSection({ org }) {
  const [editingName, setEditingName] = useState(false);
  const [nameValue, setNameValue] = useState(org?.company_name || "");
  const [nameSaving, setNameSaving] = useState(false);
  const [nameError, setNameError] = useState(null);
  const [displayName, setDisplayName] = useState(null);

  useEffect(() => {
    if (org?.company_name) setNameValue(org.company_name);
  }, [org?.company_name]);

  const shownName = displayName ?? org?.company_name ?? "Unnamed workspace";

  const handleSaveName = async () => {
    const trimmed = nameValue.trim();
    if (!trimmed || trimmed === shownName) {
      setEditingName(false);
      setNameValue(shownName);
      return;
    }
    setNameSaving(true);
    setNameError(null);
    try {
      const { data } = await updateMe({ company_name: trimmed });
      setDisplayName(data.company_name);
      setEditingName(false);
    } catch (err) {
      setNameError(err.response?.data?.detail || "Failed to save workspace name.");
    } finally {
      setNameSaving(false);
    }
  };

  return (
    <Section
      eyebrow="Workspace profile"
      title="Identity"
      description="Manage the workspace name shown across the dashboard and keep the primary admin contact visible."
    >
      <div className="grid gap-4 md:grid-cols-2">
        <div className="rounded-sm border border-[var(--border)] bg-[var(--surface-2)]/60 p-4">
          <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Workspace name</div>
          {editingName ? (
            <div className="mt-3 space-y-3">
              <input
                autoFocus
                value={nameValue}
                onChange={(e) => setNameValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleSaveName();
                  if (e.key === "Escape") {
                    setEditingName(false);
                    setNameValue(shownName);
                    setNameError(null);
                  }
                }}
                className="w-full rounded-sm border border-[var(--border-strong)] bg-[var(--surface)] px-3 py-2 text-sm text-[var(--text-1)]"
                aria-label="Workspace name"
              />
              {nameError ? <div className="text-sm text-danger">{nameError}</div> : null}
              <div className="flex flex-wrap gap-2">
                <ActionButton onClick={handleSaveName} disabled={nameSaving} tone="primary">
                  {nameSaving ? "Saving..." : "Save name"}
                </ActionButton>
                <ActionButton
                  onClick={() => {
                    setEditingName(false);
                    setNameValue(shownName);
                    setNameError(null);
                  }}
                >
                  Cancel
                </ActionButton>
              </div>
            </div>
          ) : (
            <div className="mt-3 flex items-start justify-between gap-3">
              <div>
                <div className="text-lg font-medium text-[var(--text-1)]">{shownName}</div>
                <div className="mt-1 text-sm text-[var(--text-2)]">Used in workspace labels and account surfaces.</div>
              </div>
              <ActionButton onClick={() => setEditingName(true)} className="shrink-0">
                Edit
              </ActionButton>
            </div>
          )}
        </div>

        <div className="rounded-sm border border-[var(--border)] bg-[var(--surface-2)]/60 p-4">
          <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Admin email</div>
          <div className="mt-3 text-lg font-medium text-[var(--text-1)] break-all">{org?.email || "—"}</div>
          <div className="mt-1 text-sm text-[var(--text-2)]">Primary contact for this workspace.</div>
        </div>
      </div>
    </Section>
  );
}

function ApiKeySection() {
  const [confirmingRotate, setConfirmingRotate] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [rotateError, setRotateError] = useState(null);
  const [newKey, setNewKey] = useState(null);
  const [copied, setCopied] = useState(false);
  const [dismissed, setDismissed] = useState(false);

  const handleRotate = async () => {
    setRotating(true);
    setRotateError(null);
    try {
      const { data } = await rotateKey();
      setStoredKey(data.api_key);
      setNewKey(data.api_key);
      setConfirmingRotate(false);
      setCopied(false);
      setDismissed(false);
    } catch (err) {
      setRotateError(err.response?.data?.detail || "Failed to rotate key. Please try again.");
    } finally {
      setRotating(false);
    }
  };

  const handleCopy = async () => {
    if (!newKey) return;
    try {
      await navigator.clipboard.writeText(newKey);
      setCopied(true);
    } catch {
      setCopied(true);
    }
  };

  return (
    <Section
      eyebrow="Authentication"
      title="API key"
      description="Rotate the workspace key only if it is compromised or you need to deliberately replace downstream credentials."
      tone={confirmingRotate ? "danger" : "default"}
    >
      <div className="space-y-4">
        <div className="rounded-sm border border-[var(--border)] bg-[var(--surface-2)]/60 p-4">
          <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Current key</div>
          <div className="mt-3 font-mono text-sm text-[var(--text-1)]">am_••••••••••••••••••••</div>
          <div className="mt-1 text-sm text-[var(--text-2)]">The full key is never shown again after rotation.</div>
        </div>

        {newKey && !dismissed ? (
          <div className="rounded-sm border border-accent/25 bg-accent/[0.08] p-4">
            <div className="text-[11px] uppercase tracking-[0.16em] text-accent">New key ready</div>
            <div className="mt-3 flex flex-col gap-3 lg:flex-row lg:items-start">
              <code className="block flex-1 overflow-x-auto rounded-sm border border-accent/20 bg-[var(--surface)] px-3 py-3 font-mono text-xs leading-6 text-[var(--text-1)] break-all">
                {newKey}
              </code>
              <ActionButton onClick={handleCopy} tone="primary" className="shrink-0">
                {copied ? "Copied" : "Copy key"}
              </ActionButton>
            </div>
            <div className="mt-3 text-sm text-danger">This value is shown once. Copy it now and update every integration using the old key.</div>
            <div className="mt-3">
              <ActionButton onClick={() => { setNewKey(null); setDismissed(true); setCopied(false); }}>
                I copied it
              </ActionButton>
            </div>
          </div>
        ) : null}

        {dismissed ? (
          <div className="rounded-sm border border-accent/20 bg-accent/[0.06] px-4 py-3 text-sm text-accent">
            Key rotated successfully.
          </div>
        ) : null}

        {rotateError ? <div className="text-sm text-danger">{rotateError}</div> : null}

        {!newKey && !dismissed ? (
          confirmingRotate ? (
            <div className="rounded-sm border border-danger/25 bg-danger/[0.06] p-4">
              <div className="text-sm font-medium text-[var(--text-1)]">Rotate API key?</div>
              <div className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">
                This invalidates the current key immediately. Any SDK, script, or integration still using the old key will stop working until updated.
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <ActionButton onClick={handleRotate} disabled={rotating} tone="danger">
                  {rotating ? "Rotating..." : "Yes, rotate key"}
                </ActionButton>
                <ActionButton onClick={() => { setConfirmingRotate(false); setRotateError(null); }}>
                  Cancel
                </ActionButton>
              </div>
            </div>
          ) : (
            <ActionButton onClick={() => setConfirmingRotate(true)} tone="danger">
              Rotate key
            </ActionButton>
          )
        ) : null}
      </div>
    </Section>
  );
}

export default function AccountPage() {
  const { org, loading, refreshOrg } = useAuth();

  return (
    <AppLayout>
      <Seo title="Account | AgentMetrics" description="Workspace profile." path="/account" app robots="noindex,nofollow" />

      <div className="px-5 py-5 sm:px-7 lg:px-10 lg:py-6">
        <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h1 className="text-[34px] font-semibold tracking-tight text-[var(--text-1)]">Account</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">Manage workspace identity, admin contact details, and API access from a single place.</p>
          </div>
          <div className="text-sm text-[var(--text-3)]">Workspace settings</div>
        </div>

        {loading ? (
          <div className="grid gap-4 md:grid-cols-3">
            {[...Array(3)].map((_, i) => (
              <div key={i} className="animate-pulse rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-4">
                <div className="h-3 w-24 rounded bg-[var(--surface-2)]" />
                <div className="mt-3 h-6 w-40 rounded bg-[var(--surface-2)]" />
                <div className="mt-2 h-4 w-32 rounded bg-[var(--surface-2)]" />
              </div>
            ))}
          </div>
        ) : !org ? (
          <section className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-5 py-10 text-center">
            <div className="text-lg font-medium text-[var(--text-1)]">Could not reach the backend</div>
            <div className="mt-2 text-sm text-[var(--text-2)]">Refresh the workspace profile and try again.</div>
            <div className="mt-5">
              <ActionButton onClick={refreshOrg} tone="primary">Retry</ActionButton>
            </div>
          </section>
        ) : (
          <>
            <section className="grid gap-4 xl:grid-cols-3 md:grid-cols-2">
              <StatCard label="Workspace" value={org.company_name || "Unnamed workspace"} hint="Current display name" />
              <StatCard label="Admin email" value={org.email || "—"} hint="Primary account contact" />
              <StatCard label="API access" value="Active" hint="Stored key currently authenticates this dashboard" />
            </section>

            <div className="mt-6 grid gap-6 xl:grid-cols-[1fr,0.95fr]">
              <ProfileSection org={org} />
              <ApiKeySection />
            </div>
          </>
        )}
      </div>
    </AppLayout>
  );
}
