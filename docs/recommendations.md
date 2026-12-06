# Recommendations

Recommendations tell you what to do, and why. Each title is the action to take. Each one comes from your own runs, says what was found, gives you a first step you can take now, and clears itself when the problem goes away.

Open **Recommendations** in the sidebar. The three most important also show on the **Overview** page, and each agent's panel shows its own top three.

## How they are found

- **Every hour,** AgentMetrics looks at the last 7 days of runs and compares them with the 7 days before. It also opens the page's list when the last check is over an hour old.
- **An agent with no runs in the last 7 days** gets no recommendation about how it performs. Turn on the [quiet-agent alert](alerts.md#know-when-an-agent-goes-quiet) to hear when an agent stops.
- **Rates need enough runs.** Failure and speed recommendations need at least 5 runs in the week, and a comparison with last week needs at least 5 or 10 runs there too.
- **A fix shows up the next day.** A recommendation is raised from the 7 days, but it clears when the last 24 hours look healthy. It closes after two checks in a row without the problem, so one quiet hour does not close it.
- **Savings are never guessed.** An estimated saving appears only when it can be worked out from your real token counts and list prices.

## What you may see

**Reliability**

| Recommendation | Appears when | First step |
| --- | --- | --- |
| Fix the new errors in *agent* | At least 3 runs failed, at least 10% of runs, and at least double last week's rate | Open the latest failed run |
| Fix the repeated errors in *agent* | At least 20% of runs failed this week and last week | Open the latest failed run |
| Stop the timeouts in *agent* | 3 or more runs timed out or were stopped | Open the slowest run |
| Fix the *tool* tool in *agent* | At least 20% of at least 10 calls to one tool failed this week | Open a failed call |
| Fix or roll back version *v* of *agent* | The newest version fails at least 20% of runs and at least double the earlier ones, over at least 8 runs each | Open the latest failed run |
| Check the host *h* running *agent* | At least 5 failures, 70% or more on one host, which fails at least 20% of its runs while the others fail under 10% | Open the latest failed run |
| Fix the failing subagents of *agent* | At least 25% of at least 10 subagents ended in error | Open a run with a failed subagent |

**Cost**

| Recommendation | Appears when | First step |
| --- | --- | --- |
| Bring down the spend on *agent* | At least 50% and at least $1 more than last week | Open the costliest run |
| Stop paying for the failed runs of *agent* | At least 20% of spend and at least $1 | Open the latest failed run |
| Start reading the prompt cache in *agent* | At least 10,000 tokens written and under 10% read back | How prompt caching works |
| Turn on the prompt cache for *agent* | A Claude agent averaging at least 5,000 input tokens per run, with cache figures reported and none used | How prompt caching works |
| Make the prompts of *agent* cacheable | An OpenAI agent averaging at least 2,000 input tokens per run, with cache figures reported and none used | How prompt caching works |
| Stop *agent* repeating the same tool call | At least 3 runs and 20 repeats of the same call 3 times in a row | Open the worst run |
| Keep the context of *agent* from filling up | An average of at least 2 compactions per run, or a reset in at least half of runs | Open a run that filled up |
| Rein in the costliest runs of *agent* | The costliest runs make up at least 25% of spend, and the costliest is at least 5 times the median | Open the costliest run |
| Find why each run of *agent* costs more | Cost per run is up at least 40% with at least 20% more input tokens, without the total rising enough for the spend recommendation | Open the costliest run |
| Try *model* for *agent* | The same tokens would cost less on a cheaper model in the same family, and runs cost over $0.05 each | See its runs |

**Speed**

| Recommendation | Appears when | First step |
| --- | --- | --- |
| Speed up *agent* | 95% of runs take at least 1.5 times as long as last week, and at least 10 seconds | Open the slowest run |
| Find why some runs of *agent* take so long | 95% of runs take at least 3 times the median and at least 30 seconds | Open the slowest run |
| Speed up the *tool* step in *agent* | One tool takes at least half of all run time, over at least 10 calls | Open the slowest call |

**Safety**

| Recommendation | Appears when | First step |
| --- | --- | --- |
| Keep secrets out of the run text of *agent* | The client removed secrets from run text in the last 24 hours | Open the runs |
| Keep personal data out of the run text of *agent* | The client removed personal data from run text in the last 24 hours | Open the runs |

**Setup**

| Recommendation | Appears when | First step |
| --- | --- | --- |
| Add a notification channel | Agents have runs and no notification channel is on | Add a channel |
| Turn on the quiet alert for *agent* | The agent ran on at least 5 of the last 7 days and has the quiet alert off | Turn on the quiet alert (one click) |
| Record the cost of *agent* | 3 or more runs and $0 in total | Open the setup steps |
| Set a retention period | The database holds over 500,000 events and nothing is deleted | Open the self-hosting guide |

The tool, version and host recommendations need your agent to send tool calls, a version and a host name. The subagent, repeat and context recommendations use figures that the Hermes and OpenClaw plugins and the SDKs send when they have them. The cache recommendations only appear when your client reports cache figures. Without them AgentMetrics cannot tell "not using the cache" from "not measured", so it says nothing.

## What each one shows

A recommendation has its own page with:

- **Why it matters,** in one sentence.
- **What we found,** the measured facts, one per line.
- **What to do,** numbered steps, a code example when there is one, and the main button.
- **How you'll know it's fixed.**

The main button goes to the place the problem can be seen, such as the latest failed run. One kind does the work itself: **Turn on the quiet alert** switches the alert on for that agent, using a threshold that fits how often it runs.

## Statuses

| Status | Meaning |
| --- | --- |
| Open | Needs a look |
| In progress | You followed its button |
| Snoozed | Hidden for 7 days. It returns if it still applies |
| Dismissed | Hidden until the problem goes away and later comes back |
| Done | The problem cleared. The **Done** tab keeps what you fixed |

## Get told about new ones

Switch on **Send new high-priority recommendations to my channels** at the top of the page. Each new high-priority recommendation is sent once to every enabled [notification channel](alerts.md#set-up-a-notification-channel), for example:

> **Fix the new errors in docs-assistant**
>
> 4 of 10 runs failed this week. Last week: 0 of 10.
>
> Open the recommendation to see what to do.

It is off until you switch it on.

## Use the API

Send your key in the `X-API-Key` header.

| Request | Does |
| --- | --- |
| `GET /v1/recommendations` | List every recommendation. Add `?agent_id=` for one agent |
| `GET /v1/recommendations/{id}` | One recommendation, with its evidence, steps and fix |
| `PATCH /v1/recommendations/{id}` | Set `status` to `open`, `in_progress`, `snoozed` or `dismissed`. For `snoozed`, add `snooze_days` (1 to 90, 7 by default) |
| `POST /v1/recommendations/{id}/apply` | Do the one-click action, for the kinds that have one |
| `GET /v1/recommendations/settings` | Whether new high-priority ones are sent to your channels |
| `PATCH /v1/recommendations/settings` | Change it with `{"notify": true}` |

Each recommendation carries separate fields for `title`, `summary`, `why`, `evidence`, `steps`, `fix`, `clears_when`, `action` and `estimated_savings_usd`, so a program or an agent can read them without parsing prose.
