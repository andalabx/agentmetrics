import asyncio
import enum
import sys
import types
from types import SimpleNamespace

import pytest

from agentmetrics.tracker import (
    _patch_anthropic,
    _patch_cohere,
    _patch_google,
    _patch_langchain,
    _patch_litellm,
    _patch_llamaindex,
    _patch_mistral,
    _patch_openai,
)


class Fakes:
    # Stand-ins for libraries that are not installed. Every parent module is made too, because
    # Python looks them up when it imports `a.b.c`.
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.modules = {}

    def add(self, dotted, **attrs):
        parts = dotted.split(".")
        for i in range(1, len(parts) + 1):
            name = ".".join(parts[:i])
            if name not in self.modules:
                module = types.ModuleType(name)
                self.modules[name] = module
                self.monkeypatch.setitem(sys.modules, name, module)
                if i > 1:
                    setattr(self.modules[".".join(parts[: i - 1])], parts[i - 1], module)
        self.modules[dotted].__dict__.update(attrs)
        return self.modules[dotted]


@pytest.fixture
def fakes(monkeypatch):
    return Fakes(monkeypatch)


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))


def chunks(*usages):
    return [SimpleNamespace(usage=u) for u in usages]


def openai_like(fakes, resp, stream_chunks=()):
    class Completions:
        calls = 0

        def create(self, *a, **kw):
            Completions.calls += 1
            return iter(stream_chunks) if kw.get("stream") else resp

    class AsyncCompletions:
        calls = 0

        async def create(self, *a, **kw):
            AsyncCompletions.calls += 1
            if kw.get("stream"):

                async def agen():
                    for c in stream_chunks:
                        yield c

                return agen()
            return resp

    fakes.add(
        "openai.resources.chat.completions",
        Completions=Completions,
        AsyncCompletions=AsyncCompletions,
    )
    return Completions, AsyncCompletions


class BrokenUsage:
    # A response whose usage cannot be read, as a library change might cause.
    model = "m"

    @property
    def usage(self):
        raise TypeError("usage changed shape")


class TestOpenAI:
    def usage(self):
        return SimpleNamespace(prompt_tokens=11, completion_tokens=3)

    def test_a_call_reports_its_tokens_and_returns_the_answer_untouched(self, fakes):
        resp = SimpleNamespace(model="gpt-4o", usage=self.usage())
        Completions, _ = openai_like(fakes, resp)
        seen = Recorder()
        assert _patch_openai(seen) is True
        assert Completions().create(model="gpt-4o") is resp
        assert seen.calls == [(("gpt-4o", 11, 3), {})]

    def test_an_async_call_is_reported_too(self, fakes):
        resp = SimpleNamespace(model="gpt-4o", usage=self.usage())
        _, AsyncCompletions = openai_like(fakes, resp)
        seen = Recorder()
        _patch_openai(seen)
        assert asyncio.run(AsyncCompletions().create(model="gpt-4o")) is resp
        assert seen.calls == [(("gpt-4o", 11, 3), {})]

    def test_a_streamed_call_is_reported_when_the_stream_ends(self, fakes):
        last = SimpleNamespace(usage=SimpleNamespace(input_tokens=8, output_tokens=2))
        Completions, AsyncCompletions = openai_like(
            fakes, None, [SimpleNamespace(usage=None), last]
        )
        seen = Recorder()
        _patch_openai(seen)
        assert list(Completions().create(model="m", stream=True))[-1] is last
        assert seen.calls == [(("m", 8, 2), {})]

        async def read():
            return [c async for c in await AsyncCompletions().create(model="m", stream=True)]

        asyncio.run(read())
        assert len(seen.calls) == 2

    def test_patching_twice_does_not_wrap_twice(self, fakes):
        resp = SimpleNamespace(model="m", usage=self.usage())
        Completions, _ = openai_like(fakes, resp)
        seen = Recorder()
        assert _patch_openai(seen) and _patch_openai(seen)
        Completions().create(model="m")
        assert len(seen.calls) == 1 and Completions.calls == 1

    def test_a_response_we_cannot_read_never_causes_a_second_model_call(self, fakes):
        # Calling the model again would bill the user twice for one answer.
        bad = BrokenUsage()
        Completions, AsyncCompletions = openai_like(fakes, bad)
        _patch_openai(Recorder())
        assert Completions().create(model="m") is bad
        assert Completions.calls == 1
        assert asyncio.run(AsyncCompletions().create(model="m")) is bad
        assert AsyncCompletions.calls == 1


class TestAnthropic:
    def make(self, fakes, resp, stream_chunks=()):
        class Messages:
            calls = 0

            def create(self, *a, **kw):
                Messages.calls += 1
                return iter(stream_chunks) if kw.get("stream") else resp

        class AsyncMessages:
            calls = 0

            async def create(self, *a, **kw):
                AsyncMessages.calls += 1
                return resp

        fakes.add("anthropic.resources.messages", Messages=Messages, AsyncMessages=AsyncMessages)
        return Messages, AsyncMessages

    def test_cache_tokens_are_reported_too(self, fakes):
        usage = SimpleNamespace(
            input_tokens=10,
            output_tokens=4,
            cache_read_input_tokens=7,
            cache_creation_input_tokens=2,
        )
        resp = SimpleNamespace(model="claude-opus-4", usage=usage)
        Messages, AsyncMessages = self.make(fakes, resp)
        seen = Recorder()
        assert _patch_anthropic(seen) is True
        assert Messages().create(model="claude-opus-4") is resp
        assert asyncio.run(AsyncMessages().create(model="claude-opus-4")) is resp
        expected = (("claude-opus-4", 10, 4), {"cache_read": 7, "cache_write": 2})
        assert seen.calls == [expected, expected]

    def test_a_stream_is_reported_at_its_end_and_patching_twice_is_safe(self, fakes):
        last = SimpleNamespace(usage=SimpleNamespace(input_tokens=6, output_tokens=1))
        Messages, _ = self.make(fakes, None, [last])
        seen = Recorder()
        assert _patch_anthropic(seen) and _patch_anthropic(seen)
        assert list(Messages().create(model="m", stream=True)) == [last]
        assert seen.calls == [(("m", 6, 1), {})]

    def test_a_response_we_cannot_read_never_causes_a_second_model_call(self, fakes):
        bad = BrokenUsage()
        Messages, AsyncMessages = self.make(fakes, bad)
        _patch_anthropic(Recorder())
        assert Messages().create(model="m") is bad and Messages.calls == 1
        assert asyncio.run(AsyncMessages().create(model="m")) is bad and AsyncMessages.calls == 1


class TestLiteLLM:
    def make(self, fakes, resp, stream_chunks=()):
        calls = {"sync": 0, "async": 0}

        def completion(*a, **kw):
            calls["sync"] += 1
            return iter(stream_chunks) if kw.get("stream") else resp

        async def acompletion(*a, **kw):
            calls["async"] += 1
            if kw.get("stream"):

                async def agen():
                    for c in stream_chunks:
                        yield c

                return agen()
            return resp

        module = fakes.add("litellm", completion=completion, acompletion=acompletion)
        return module, calls

    def test_sync_async_and_streamed_calls_are_reported(self, fakes):
        resp = SimpleNamespace(
            model="gpt-4o-mini", usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2)
        )
        last = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=9, completion_tokens=3))
        module, _ = self.make(fakes, resp, [last])
        seen = Recorder()
        assert _patch_litellm(seen) is True
        assert module.completion(model="gpt-4o-mini") is resp
        assert asyncio.run(module.acompletion(model="gpt-4o-mini")) is resp
        assert list(module.completion(model="m", stream=True)) == [last]

        async def read():
            return [c async for c in await module.acompletion(model="m", stream=True)]

        asyncio.run(read())
        assert [c[0] for c in seen.calls] == [
            ("gpt-4o-mini", 4, 2),
            ("gpt-4o-mini", 4, 2),
            ("m", 9, 3),
            ("m", 9, 3),
        ]

    def test_patching_twice_and_unreadable_responses_are_harmless(self, fakes):
        bad = BrokenUsage()
        module, calls = self.make(fakes, bad)
        seen = Recorder()
        assert _patch_litellm(seen) and _patch_litellm(seen)
        assert module.completion(model="m") is bad and calls["sync"] == 1
        assert asyncio.run(module.acompletion(model="m")) is bad and calls["async"] == 1
        assert seen.calls == []


class TestOtherProviders:
    def test_google(self, fakes):
        class GenerativeModel:
            model_name = "gemini-1.5-pro"
            calls = 0

            def generate_content(self, *a, **kw):
                GenerativeModel.calls += 1
                return resp

        resp = SimpleNamespace(
            usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=5)
        )
        fakes.add("google.generativeai", GenerativeModel=GenerativeModel)
        seen = Recorder()
        assert _patch_google(seen) and _patch_google(seen)
        assert GenerativeModel().generate_content("hi") is resp
        assert seen.calls == [(("gemini-1.5-pro", 12, 5), {})]

    def test_google_does_not_call_the_model_again_when_usage_is_unreadable(self, fakes):
        class GenerativeModel:
            model_name = "g"
            calls = 0

            def generate_content(self, *a, **kw):
                GenerativeModel.calls += 1

                class Bad:
                    @property
                    def usage_metadata(self):
                        raise TypeError("odd")

                return Bad()

        fakes.add("google.generativeai", GenerativeModel=GenerativeModel)
        _patch_google(Recorder())
        GenerativeModel().generate_content("hi")
        assert GenerativeModel.calls == 1

    def test_cohere(self, fakes):
        tokens = SimpleNamespace(input_tokens=20, output_tokens=6)
        resp = SimpleNamespace(meta=SimpleNamespace(tokens=tokens))

        class Client:
            calls = 0

            def chat(self, *a, **kw):
                Client.calls += 1
                return resp

        fakes.add("cohere", Client=Client)
        seen = Recorder()
        assert _patch_cohere(seen) and _patch_cohere(seen)
        assert Client().chat(message="hi") is resp
        assert Client().chat(message="hi", model="command-r-plus") is resp
        assert [c[0] for c in seen.calls] == [("command-r", 20, 6), ("command-r-plus", 20, 6)]

    def test_cohere_does_not_call_the_model_again_when_usage_is_unreadable(self, fakes):
        class Client:
            calls = 0

            def chat(self, *a, **kw):
                Client.calls += 1

                class Bad:
                    @property
                    def meta(self):
                        raise TypeError("odd")

                return Bad()

        fakes.add("cohere", Client=Client)
        _patch_cohere(Recorder())
        Client().chat(message="hi")
        assert Client.calls == 1

    def test_mistral(self, fakes):
        resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=2))

        class MistralClient:
            calls = 0

            def chat(self, *a, **kw):
                MistralClient.calls += 1
                return resp if MistralClient.calls < 10 else None

        fakes.add("mistralai.client", MistralClient=MistralClient)
        seen = Recorder()
        assert _patch_mistral(seen) and _patch_mistral(seen)
        assert MistralClient().chat(messages=[]) is resp
        assert seen.calls == [(("mistral-small-latest", 7, 2), {})]

    def test_mistral_does_not_call_the_model_again_when_usage_is_unreadable(self, fakes):
        class MistralClient:
            calls = 0

            def chat(self, *a, **kw):
                MistralClient.calls += 1

                class Bad:
                    @property
                    def usage(self):
                        raise TypeError("odd")

                return Bad()

        fakes.add("mistralai.client", MistralClient=MistralClient)
        _patch_mistral(Recorder())
        MistralClient().chat(messages=[])
        assert MistralClient.calls == 1

    @pytest.mark.parametrize(
        ("patch", "library"),
        [
            (_patch_litellm, "litellm"),
            (_patch_anthropic, "anthropic"),
            (_patch_openai, "openai"),
            (_patch_google, "google"),
            (_patch_cohere, "cohere"),
            (_patch_mistral, "mistralai"),
            (_patch_langchain, "langchain_core"),
            (_patch_llamaindex, "llama_index"),
        ],
    )
    def test_a_library_that_is_not_installed_is_skipped(self, monkeypatch, patch, library):
        monkeypatch.setitem(sys.modules, library, None)
        assert patch(Recorder()) is False


class TestFrameworks:
    def test_langchain_reports_the_usage_in_each_generation(self, fakes):
        class BaseCallbackHandler:
            pass

        class Manager:
            def __init__(self):
                self.handlers = []

            def add_handler(self, handler):
                self.handlers.append(handler)

        manager = Manager()
        fakes.add("langchain_core.callbacks.base", BaseCallbackHandler=BaseCallbackHandler)
        fakes.add("langchain_core.callbacks.manager", get_callback_manager=lambda: manager)
        seen = Recorder()
        assert _patch_langchain(seen) is True
        [handler] = manager.handlers
        generation = SimpleNamespace(
            generation_info={
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
                "model_name": "m",
            }
        )
        handler.on_llm_end(SimpleNamespace(generations=[[generation], [SimpleNamespace()]]))
        assert seen.calls == [(("m", 5, 2), {})]
        # a response of an unexpected shape does not raise
        handler.on_llm_end(SimpleNamespace())
        assert len(seen.calls) == 1

    def test_langchain_still_patches_when_the_manager_refuses_a_handler(self, fakes):
        class Manager:
            def add_handler(self, handler):
                raise RuntimeError("closed")

        fakes.add("langchain_core.callbacks.base", BaseCallbackHandler=type("B", (), {}))
        fakes.add("langchain_core.callbacks.manager", get_callback_manager=lambda: Manager())
        assert _patch_langchain(Recorder()) is True

    def test_llamaindex_reports_llm_events_and_ignores_the_rest(self, fakes):
        class CBEventType(enum.Enum):
            LLM = "llm"
            OTHER = "other"

        class EventPayload(enum.Enum):
            RESPONSE = "response"

        class CallbackManager:
            def __init__(self):
                self.handlers = []

            def add_handler(self, handler):
                self.handlers.append(handler)

        fakes.add("llama_index.core.callbacks.base", CallbackManager=CallbackManager)
        fakes.add("llama_index.core.callbacks.base_handler", BaseCallbackHandler=type("H", (), {}))
        fakes.add(
            "llama_index.core.callbacks.schema", CBEventType=CBEventType, EventPayload=EventPayload
        )
        settings = SimpleNamespace(callback_manager=None)
        fakes.add("llama_index.core", Settings=settings)
        seen = Recorder()
        assert _patch_llamaindex(seen) is True
        [handler] = settings.callback_manager.handlers

        resp = SimpleNamespace(
            raw={"usage": {"prompt_tokens": 9, "completion_tokens": 1}},
            additional_kwargs={"model": "m"},
        )
        handler.on_event_end(CBEventType.LLM, {EventPayload.RESPONSE: resp})
        handler.on_event_end(CBEventType.OTHER, {EventPayload.RESPONSE: resp})
        handler.on_event_end(CBEventType.LLM, {EventPayload.RESPONSE: SimpleNamespace(raw=5)})
        handler.start_trace("t")
        handler.end_trace("t", {})
        handler.on_event_start(CBEventType.LLM)
        assert seen.calls == [(("m", 9, 1), {})]

    def test_llamaindex_adds_its_handler_to_an_existing_manager(self, fakes):
        class CallbackManager:
            def __init__(self):
                self.handlers = []

            def add_handler(self, handler):
                self.handlers.append(handler)

        existing = CallbackManager()
        fakes.add("llama_index.core.callbacks.base", CallbackManager=CallbackManager)
        fakes.add("llama_index.core.callbacks.base_handler", BaseCallbackHandler=type("H", (), {}))
        fakes.add(
            "llama_index.core.callbacks.schema",
            CBEventType=type("C", (), {"LLM": "llm"}),
            EventPayload=type("E", (), {"RESPONSE": "response"}),
        )
        settings = SimpleNamespace(callback_manager=existing)
        fakes.add("llama_index.core", Settings=settings)
        assert _patch_llamaindex(Recorder()) is True
        assert len(existing.handlers) == 1 and settings.callback_manager is existing
