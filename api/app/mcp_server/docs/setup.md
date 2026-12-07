# Set up AgentMetrics

One command looks at your machine, asks only what it could not tell, shows what it will do, does it, and ends by checking that it works.

```bash
pip install agentmetrics && agentmetrics setup     # Python
npx agentmetrics setup                              # Node (hands over to the Python setup when it can)
uvx agentmetrics setup                              # no install at all
```

Setup never edits your source code. It prints the two lines to add. Every file it changes is backed up first (`name.agentmetrics-bak-<time>`), and running it again changes nothing that is already right.

## What it does

1. **Looks.** Is a server running? Which Python (the server needs 3.11 or newer)? Docker Compose? Hermes, OpenClaw, a Python or JavaScript project here?
2. **Decides for you.** It starts a server if none runs and connects every agent it found. It asks one question, "What do you want to track?", and only when it found nothing to connect. MCP is never asked about: add `--mcp` when you want it.
3. **Shows the plan** and asks "Go ahead?" once. That is your chance to say no. `--dry-run` stops here and shows the exact commands.
4. **Does it**, step by step.
5. **Checks.** It sends one test run (`agentmetrics-setup`) and, for MCP, lists the tools. A failed check is an error, not a warning.

## Keys

Setup uses your main key once, to make keys that can do less:

| For | Key | Can |
| --- | --- | --- |
| Each agent and SDK | `ingest` | Send runs, and nothing else |
| MCP | `read` | Read, and nothing else |

An older server that cannot make keys gets the main key instead, with a note. The main key is found from `--key`, the key file on this machine, or a prompt.

## Where the connection is kept

Setup saves the address and key in a private file (mode 600): `~/.config/agentmetrics/connection.json`, or `%APPDATA%\agentmetrics\connection.json` on Windows. The Python and JavaScript SDKs read it, so `agentmetrics.configure()` with no arguments is enough, once for every language on the machine. Order: what the code passes, then `AGENTMETRICS_URL` and `AGENTMETRICS_API_KEY`, then the file.

## The scenarios

| # | Situation | What setup does |
| --- | --- | --- |
| 1 | New machine, Python agent, server here | Installs the server in its own environment, starts it as a service (or a background program), saves the connection, sends a test run |
| 2 | Same, JavaScript agent | Same, then installs the SDK with the package manager your lockfile shows |
| 3 | Only Node, no Python or Docker | `npx agentmetrics setup` asks for the address and key of a server that already runs, saves the connection, installs the SDK |
| 4 | Server elsewhere | `--url` and `--key`. Connects only. No server is installed |
| 5 | Hermes | Installs the plugin if missing, sets its endpoint and a send-only key, asks you to restart it |
| 6 | OpenClaw | Installs the plugin if missing, merges its entry into `openclaw.json`, restarts the gateway |
| 7 | MCP | Makes a read-only key. Hermes is wired by URL, with the key in its `.env`. OpenClaw is wired with `openclaw mcp add`. Otherwise the settings are printed for Cursor and others |
| 8 | Docker | `docker compose up -d` when Python is too old and a compose file is here (or `--docker`) |
| 9 | Run it again | Compares what is saved with what is true and skips what is right |
| 10 | No terminal (CI, scripts) | Needs `--yes` or flags; it never waits for an answer that cannot come |
| 11 | Windows and WSL | Uses `%APPDATA%`, `Scripts\` and a detached process. On WSL it warns that `localhost` reaches Windows only while a WSL session is open |

## Flags

| Flag | Meaning |
| --- | --- |
| `-y`, `--yes` | Do not ask. Use what was found and the flags |
| `--dry-run` | Show the plan, change nothing |
| `--server` / `--no-server` | Run a server here, or not |
| `--agent` | `hermes`, `openclaw`, `python`, `js`, `otel` or `none`. Repeat it for several |
| `--mcp` / `--no-mcp` | Let agents read AgentMetrics |
| `--url`, `--key` | An existing server and its main key |
| `--port` | Port for a server made here (default 8099) |
| `--no-service` | Run in the background instead of as a service |
| `--docker` / `--no-docker` | Force or refuse Docker Compose |
| `--project-dir` | The agent project (default: here) |
| `--server-spec`, `--sdk-spec`, `--npm-spec`, `--hermes-src`, `--openclaw-src` | What to install, for pre-releases and local copies (a folder or `.tgz` for the plugins) |

`npx agentmetrics setup --node-only` skips the hand-over and uses the Node-only path.

## When it stops

Setup fixes what belongs to setup itself and only suggests the rest.

**It fixes:**

- **No Python 3.11 or newer for the server.** It downloads a private Python 3.12 with `uv` into its own data folder (about 30 MB) and uses it for the server only. Nothing else on the machine changes, and the plan lists it as a step you confirm. On Debian or Ubuntu it may need `sudo apt install python3-venv` first, and it says so.
- **No service manager.** It starts the server as a background program and warns that it will not survive a reboot.
- **A server too old to make limited keys.** It uses the main key and says to update.

**It tells you what to do:**

- **Another program on the port.** It names a free port to use with `--port`.
- **A key the server does not know.** Pass `--key`.
- **A config file that is not valid JSON.** It is left alone.
- **`hermes` or `openclaw` missing from your PATH.** Add it and run setup again.
- **The OpenClaw plugin is not on ClawHub.** Pass a local copy with `--openclaw-src`.
- **Docker refuses your user** (Linux). It says to run `sudo usermod -aG docker $USER`, log in again and run setup again.
- **Python download fails and there is no Docker.** Install Docker, or use `--url` for a server that already runs.

It never installs Docker, Hermes or OpenClaw, and never stops another program.
