# The words in alert messages: what each metric says, how the threshold reads, and the
# agent-down texts. These are what people read in Slack, Discord, Telegram and email.

import pytest
from app.services import monitoring_service as ms
from app.services import notifiers


def rule(**over):
    base = {
        "name": "Many runs failing",
        "metric": "error_rate",
        "operator": "gt",
        "agent_id": None,
        "window_minutes": 60,
    }
    return {**base, **over}


@pytest.mark.parametrize(
    ("minutes", "words"),
    [
        (1, "1 minute"),
        (6, "6 minutes"),
        (60, "60 minutes"),
        (119, "119 minutes"),
        (120, "2 hours"),
        (1440, "24 hours"),
        (60 * 48, "2 days"),
        (7 * 1440, "7 days"),
    ],
)
def test_a_length_of_time_is_in_words(minutes, words):
    assert notifiers.span(minutes) == words


@pytest.mark.parametrize(
    ("metric", "actual", "threshold", "summary"),
    [
        (
            "error_rate",
            0.4,
            0.1,
            "40% of runs failed in the last 60 minutes. The threshold is 10%.",
        ),
        (
            "error_rate",
            0.125,
            0.1,
            "12.5% of runs failed in the last 60 minutes. The threshold is 10%.",
        ),
        (
            "duration_ms",
            61500,
            60000,
            "95% of runs finished within 61.5 seconds in the last 60 minutes. "
            "The threshold is 60 seconds.",
        ),
        (
            "duration_ms",
            850,
            500,
            "95% of runs finished within 850 ms in the last 60 minutes. The threshold is 500 ms.",
        ),
        (
            "cost_usd",
            7.2,
            5,
            "You spent $7.20 in the last 60 minutes. The threshold is $5.00.",
        ),
        (
            "run_count",
            620,
            500,
            "620 runs started in the last 60 minutes. The threshold is 500.",
        ),
        (
            "run_count",
            1,
            0,
            "1 run started in the last 60 minutes. The threshold is 0.",
        ),
        (
            "loop_count",
            140,
            100,
            "Agents repeated the same tool call 3 times in a row, 140 times in the last "
            "60 minutes. The threshold is 100.",
        ),
        (
            "secrets_blocked_count",
            12,
            0,
            "12 secrets were removed from run text in the last 60 minutes. The threshold is 0.",
        ),
        (
            "secrets_blocked_count",
            1,
            0,
            "1 secret was removed from run text in the last 60 minutes. The threshold is 0.",
        ),
    ],
)
def test_each_metric_reads_as_one_plain_sentence(metric, actual, threshold, summary):
    message = notifiers.build_message(rule(metric=metric), actual, threshold)
    assert message.summary == summary


@pytest.mark.parametrize(
    ("operator", "ending"),
    [
        ("gt", "The threshold is 10%."),
        ("gte", "The threshold is 10% or more."),
        ("lt", "The alert fires when it drops below 10%."),
        ("lte", "The alert fires when it drops to 10% or less."),
    ],
)
def test_the_threshold_says_which_way_it_fires(operator, ending):
    message = notifiers.build_message(rule(operator=operator), 0.4, 0.1)
    assert message.summary.endswith(ending)


def test_the_title_names_the_agent_or_says_all_agents():
    everyone = notifiers.build_message(rule(), 0.4, 0.1)
    assert everyone.title == "Many runs failing on all agents"
    assert everyone.scope == "Agents: all" and everyone.link_text == "Open the alerts page"
    one = notifiers.build_message(rule(agent_id="aboki"), 0.4, 0.1)
    assert one.title == "Many runs failing on aboki"
    assert one.scope == "Agent: aboki" and one.link_text == "See the runs"
    assert one.url.endswith("/agents/aboki")


def test_a_long_window_is_in_hours():
    message = notifiers.build_message(rule(window_minutes=1440), 0.4, 0.1)
    assert "in the last 24 hours." in message.summary


def test_the_test_message_has_no_numbers_to_mistake_for_a_problem():
    message = notifiers.test_message()
    assert message.title == "Test message"
    assert message.summary == (
        "This is a test from AgentMetrics. If you can read it, this channel works."
    )


def test_the_quiet_agent_message():
    message = ms._message("aboki", "alert", 6, 5)
    assert message.title == "aboki stopped reporting"
    assert message.summary == (
        "Nothing has been heard from aboki for 6 minutes. The threshold is 5 minutes."
    )
    assert message.note == (
        "It may have crashed or lost its connection. If you stopped it on purpose, "
        "you can ignore this."
    )
    assert message.link_text == "Open the agent" and message.kind == "silent"


def test_the_recovery_message():
    message = ms._message("aboki", "recovered", 12, 5)
    assert message.title == "aboki is back"
    assert message.summary == "aboki reported again after 12 minutes of silence."
    assert message.note == "" and message.kind == "recovered"
