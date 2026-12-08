import { useCallback, useEffect, useState } from "react";
import {
  getChannels,
  createChannel,
  updateChannel,
  deleteChannel,
  testChannel,
} from "../api/channels";
import { useToast } from "../context/ToastContext";
import { Card, Button, Dot, Empty, Skeleton } from "./ui";

// The guide ships with the repository, so the link points at the copy on GitHub.
const GUIDE_URL =
  "https://github.com/andalabx/agentmetrics/blob/main/docs/alerts.md#set-up-a-notification-channel";

const input =
  "h-9 w-full rounded-lg border border-[var(--border)] bg-transparent px-3 text-[13px] text-t1 placeholder:text-t3 focus:border-accent focus:outline-none";

function MailIcon({ className }) {
  return (
    <svg
      className={className}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.6}
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M3.5 6.5h17v11h-17zM3.5 7l8.5 6 8.5-6"
      />
    </svg>
  );
}

// Official marks live in /logos; the monochrome Slack mark is inverted on the dark theme.
const TYPES = {
  slack: { label: "Slack", logo: "/logos/slack.svg", invert: true },
  discord: { label: "Discord", logo: "/logos/discord.svg" },
  telegram: { label: "Telegram", logo: "/logos/telegram.svg" },
  email: { label: "Email" },
};

function TypeIcon({ type, className = "h-4 w-4" }) {
  const t = TYPES[type];
  if (!t.logo) return <MailIcon className={`${className} text-t2`} />;
  return <img src={t.logo} alt="" className={`${className} ${t.invert ? "dark:invert" : ""}`} />;
}

const FIELDS = {
  slack: [
    {
      key: "webhook_url",
      label: "Webhook URL",
      placeholder: "https://hooks.slack.com/services/…",
      mono: true,
    },
  ],
  discord: [
    {
      key: "webhook_url",
      label: "Webhook URL",
      placeholder: "https://discord.com/api/webhooks/…",
      mono: true,
    },
  ],
  telegram: [
    { key: "bot_token", label: "Bot token", placeholder: "123456789:AA…", mono: true },
    { key: "chat_id", label: "Chat ID", placeholder: "-1001234567890 or @channel", mono: true },
  ],
  email: [{ key: "to", label: "Recipients", placeholder: "you@example.com, team@example.com" }],
};

const HELP = {
  slack: "Slack → Apps → Incoming Webhooks → Add to a channel.",
  discord: "Channel settings → Integrations → Webhooks → New webhook.",
  telegram: "Create a bot with @BotFather, send it a message, then use that chat's ID.",
  email: "Sent through the SMTP server configured for AgentMetrics.",
};

function ago(iso) {
  if (!iso) return null;
  const s = Math.floor((Date.now() - new Date(iso)) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function target(channel) {
  const c = channel.config;
  if (channel.type === "email") return (c.to || []).join(", ");
  if (channel.type === "telegram") return `${c.bot_token} → ${c.chat_id}`;
  return c.webhook_url;
}

function Toggle({ on, onChange, disabled, label }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={onChange}
      disabled={disabled}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50 ${on ? "bg-accent" : "bg-[var(--border-strong)]"}`}
    >
      <span
        className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${on ? "left-[18px]" : "left-0.5"}`}
      />
    </button>
  );
}

function Status({ channel }) {
  if (channel.last_status === "error") {
    return (
      <span
        className="inline-flex items-center gap-1.5 text-xs text-danger"
        title={channel.last_error}
      >
        <Dot tone="bad" />
        <span className="max-w-[360px] truncate">{channel.last_error || "Failed"}</span>
      </span>
    );
  }
  if (channel.last_status === "ok") {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-t3">
        <Dot tone="ok" />
        Delivered {ago(channel.last_sent_at)}
      </span>
    );
  }
  return <span className="text-xs text-t3">Not tested</span>;
}

function ChannelRow({ channel, onChange, onRemove, onTest }) {
  const [busy, setBusy] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };
  return (
    <li
      className={`flex flex-col gap-2 border-b border-[var(--border-muted)] px-4 py-3 last:border-0 sm:flex-row sm:items-center sm:gap-4 ${channel.enabled ? "" : "opacity-50"}`}
    >
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <TypeIcon type={channel.type} className="h-5 w-5 shrink-0" />
        <div className="min-w-0">
          <p className="truncate text-[13px] text-t1">{channel.name}</p>
          <p className="truncate font-mono text-[11px] text-t3">{target(channel)}</p>
        </div>
      </div>
      <Status channel={channel} />
      <div className="flex items-center justify-end gap-3">
        <Button disabled={busy} onClick={() => run(() => onTest(channel))}>
          {busy ? "Sending…" : "Test"}
        </Button>
        <Toggle
          on={channel.enabled}
          label={channel.enabled ? "Pause channel" : "Enable channel"}
          onChange={() => run(() => onChange(channel, { enabled: !channel.enabled }))}
          disabled={busy}
        />
        <button
          onClick={() =>
            window.confirm(`Delete "${channel.name}"?`) && run(() => onRemove(channel))
          }
          title="Delete"
          aria-label="Delete"
          className="rounded-md p-1.5 text-t3 hover:bg-[var(--surface-2)] hover:text-danger"
        >
          <svg
            className="h-3.5 w-3.5"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={1.8}
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M19 7l-.9 12.1A2 2 0 0116.1 21H7.9a2 2 0 01-2-1.9L5 7m5 4v6m4-6v6M9 7h6m-7 0a1 1 0 011-1h4a1 1 0 011 1"
            />
          </svg>
        </button>
      </div>
    </li>
  );
}

function AddForm({ available, onCreate, onCancel }) {
  const [type, setType] = useState("slack");
  const [name, setName] = useState("");
  const [values, setValues] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const pick = (t) => {
    setType(t);
    setValues({});
    setError(null);
  };
  const emailOff = type === "email" && !available.email;

  const submit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onCreate({ type, name: name.trim() || TYPES[type].label, config: values });
    } catch (err) {
      const d = err.response?.data?.detail;
      setError(typeof d === "string" ? d : "Could not add the channel.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="border-b border-[var(--border)] p-4">
      <div className="flex flex-wrap gap-1">
        {Object.keys(TYPES).map((t) => (
          <button
            type="button"
            key={t}
            onClick={() => pick(t)}
            className={`inline-flex items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors ${
              type === t ? "bg-[var(--surface-2)] text-t1" : "text-t2 hover:text-t1"
            }`}
          >
            <TypeIcon type={t} />
            {TYPES[t].label}
          </button>
        ))}
      </div>

      {emailOff ? (
        <p className="mt-3 text-[13px] text-t2">
          Email is not set up on this server. Set{" "}
          <code className="font-mono text-xs">AGENTMETRICS_SMTP_HOST</code>, then restart.
        </p>
      ) : (
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <label className="text-xs text-t3 sm:col-span-2">
            Name
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={TYPES[type].label}
              maxLength={100}
              className={`${input} mt-1`}
            />
          </label>
          {FIELDS[type].map((f) => (
            <label
              key={f.key}
              className={`text-xs text-t3 ${FIELDS[type].length === 1 ? "sm:col-span-2" : ""}`}
            >
              {f.label}
              <input
                required
                value={values[f.key] || ""}
                onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}
                placeholder={f.placeholder}
                autoComplete="off"
                spellCheck={false}
                className={`${input} mt-1 ${f.mono ? "font-mono text-xs" : ""}`}
              />
            </label>
          ))}
          <p className="text-xs text-t3 sm:col-span-2">{HELP[type]}</p>
        </div>
      )}

      {error && <p className="mt-3 text-[13px] text-danger">{error}</p>}
      <div className="mt-3 flex gap-2">
        <Button variant="primary" type="submit" disabled={saving || emailOff}>
          {saving ? "Adding…" : "Add and test"}
        </Button>
        <Button type="button" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export default function Channels() {
  const { addToast } = useToast();
  const [channels, setChannels] = useState([]);
  const [available, setAvailable] = useState({ email: false });
  const [loading, setLoading] = useState(true);
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    try {
      const { data } = await getChannels();
      setChannels(data.channels);
      setAvailable(data.available);
    } catch {
      // The card keeps showing what it has; the Alerts page reports API outages.
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const replace = (updated) =>
    setChannels((cs) => cs.map((c) => (c.id === updated.id ? updated : c)));

  const runTest = async (channel) => {
    try {
      const { data } = await testChannel(channel.id);
      addToast({
        type: data.ok ? "success" : "error",
        message: data.ok ? `Test sent to ${channel.name}` : `${channel.name}: ${data.error}`,
      });
    } catch (err) {
      addToast({ type: "error", message: err.response?.data?.detail || "Could not send the test" });
    }
    await load();
  };

  const create = async (body) => {
    const { data } = await createChannel(body);
    setChannels((cs) => [...cs, data]);
    setAdding(false);
    await runTest(data);
  };

  const change = async (channel, patch) => {
    const { data } = await updateChannel(channel.id, patch);
    replace(data);
  };

  const remove = async (channel) => {
    await deleteChannel(channel.id);
    setChannels((cs) => cs.filter((c) => c.id !== channel.id));
  };

  return (
    <Card
      title="Notifications"
      pad={false}
      action={!adding && <Button onClick={() => setAdding(true)}>Add channel</Button>}
    >
      <div className="mt-2">
        {adding && (
          <AddForm available={available} onCreate={create} onCancel={() => setAdding(false)} />
        )}
        {loading ? (
          <div className="p-4">
            <Skeleton className="h-10" />
          </div>
        ) : channels.length === 0 && !adding ? (
          <Empty>No channels yet. Alerts are recorded, but nobody is notified.</Empty>
        ) : (
          <ul>
            {channels.map((c) => (
              <ChannelRow
                key={c.id}
                channel={c}
                onChange={change}
                onRemove={remove}
                onTest={runTest}
              />
            ))}
          </ul>
        )}
      </div>
      <p className="border-t border-[var(--border)] px-4 py-3 text-xs text-t3">
        Not sure how to set one up?{" "}
        <a
          href={GUIDE_URL}
          target="_blank"
          rel="noreferrer"
          className="text-t2 underline decoration-dotted underline-offset-4 hover:text-t1"
        >
          Read the step-by-step setup guide
        </a>
        .
      </p>
    </Card>
  );
}
