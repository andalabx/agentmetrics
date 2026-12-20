# OpenTelemetry

AgentMetrics accepts OpenTelemetry traces, so LangChain, OpenAI Agents, Anthropic, LlamaIndex, AutoGen, CrewAI and anything else that already exports spans can report to your server. Each framework's own instrumentor produces the spans; nothing of ours goes into your agent.

## Connect

You need an AgentMetrics server and a send-only key. `agentmetrics setup --agent otel` makes the key and prints the endpoint and header to use, so you can skip step 1. See [Set up AgentMetrics](../setup.md).

1. Make a send-only key on your server under **Account**, then **Access keys**, and copy it.

2. Install the OpenTelemetry exporter in the environment your agent runs in:

   ```bash
   pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
   ```

3. Point the exporter at your server, in the environment your agent runs in:

   ```bash
   export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:8099
   export OTEL_EXPORTER_OTLP_HEADERS="x-api-key=am_your_key"
   ```

4. Turn tracing on once at startup, before your framework runs:

   ```python
   from opentelemetry import trace
   from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
   from opentelemetry.sdk.resources import Resource
   from opentelemetry.sdk.trace import TracerProvider
   from opentelemetry.sdk.trace.export import BatchSpanProcessor

   provider = TracerProvider(resource=Resource.create({"service.name": "my-agent"}))
   provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
   trace.set_tracer_provider(provider)
   ```

5. Instrument your framework with the instrumentor in the table below, then run your agent. The run appears under **Traces** in the dashboard.

The endpoint is `POST /v1/traces`, with protobuf or JSON bodies; gzip is accepted.

The agent appears under its `service.name`. Set the resource attribute `agentmetrics.agent_id` to use a different name.

## Frameworks

Each uses the [OpenInference](https://github.com/Arize-ai/openinference) instrumentor for that framework. Pass `tracer_provider=provider` so spans go to the provider above.

| Framework | Package | Instrumentor |
| --- | --- | --- |
| LangChain, LangGraph | `openinference-instrumentation-langchain` | `LangChainInstrumentor` |
| OpenAI Agents SDK | `openinference-instrumentation-openai-agents` | `OpenAIAgentsInstrumentor` |
| Anthropic | `openinference-instrumentation-anthropic` | `AnthropicInstrumentor` |
| LlamaIndex | `openinference-instrumentation-llama-index` | `LlamaIndexInstrumentor` |
| AutoGen | `openinference-instrumentation-autogen-agentchat` | `AutogenAgentChatInstrumentor` |
| CrewAI | `openinference-instrumentation-crewai`, plus the instrumentor for its model provider (for example `openinference-instrumentation-openai`) | `CrewAIInstrumentor` |

```python
from openinference.instrumentation.langchain import LangChainInstrumentor

LangChainInstrumentor().instrument(tracer_provider=provider)
```

Things to know:

- **Anthropic:** a model call with nothing around it is recorded as a run of one call. To make a loop of calls one run, wrap the loop in a span.
- **LlamaIndex:** token counts are only recorded for calls that are not streamed, and `FunctionAgent` streams by default. Pass `streaming=False` to get tokens and cost.
- **OpenAI Agents:** the SDK also sends its traces to OpenAI. Call `set_trace_processors([])` from `agents.tracing` before instrumenting if you do not want that.
- **CrewAI:** its instrumentor reports the crew, agents and tools, but the model calls underneath go through the provider's own SDK. Instrument that SDK too (`OpenAIInstrumentor` for OpenAI models) or runs will show no model, tokens or cost. CrewAI needs Python 3.10 to 3.13.
- **AutoGen:** use the model name as it appears in the price table (for example `gpt-4o-mini`) so cost can be worked out. AutoGen also emits its own OpenTelemetry spans whenever a tracer provider is set, so an agent run shows its tool and agent steps twice (once from each source). Totals are not affected.

## What becomes a run

- The root span of a trace is the **run**: its duration and outcome are the run's.
- Every span becomes a **step** under it, nested the way the spans are. Model calls, tool calls and agent hand-offs are recognized from the OpenInference and OpenTelemetry GenAI attributes; anything else is a step named after the span.
- A run's tokens, cost, model, model calls and tool calls are the sum of its steps. Spans of one trace can arrive in separate exports, in any order; the totals follow.
- A model call with no agent around it is a run of one call.
- A span that ends in an error fails the run if it is the root, and its message is stored (secrets scrubbed).

Cost is worked out by the server from the model name and tokens, the same as for every other source. Cached tokens are counted separately from input tokens so they are not billed twice.

## The Python SDK

The Python SDK uses this same path by default: `pip install agentmetrics` brings OpenTelemetry and the OpenAI and Anthropic instrumentors, and `agentmetrics.instrument()` watches them. You do not need to set up a provider yourself. Add an extra such as `agentmetrics[langchain]` for other libraries, or set `AGENTMETRICS_OTEL=0` to switch back to the built-in sender.

The JavaScript SDK does the same: it includes OpenTelemetry and the OpenAI and Anthropic instrumentors, and `agentmetrics.instrument({ openai: OpenAI, anthropic: Anthropic })` watches them. Pass what you imported, because a program that uses `import` holds a different copy of a library than the SDK finds itself. LangChain.js needs `@arizeai/openinference-instrumentation-langchain`. Set `AGENTMETRICS_OTEL=0` to switch back to the built-in sender.

## Privacy

Prompts, answers and tool arguments in span attributes are never read or stored. The Python and JavaScript SDKs also hide them before sending, so they do not even leave your program. They also send only their own key: headers the program sets for other exporters (`OTEL_EXPORTER_OTLP_HEADERS`) are never added to what goes to AgentMetrics. Only names, ids, token counts, timings, models and outcomes are kept.

## Limits

An export is limited to 1,000 spans and the usual request size cap; spans past the limit are reported back as rejected. Exports count against the same rate limit as other events.
