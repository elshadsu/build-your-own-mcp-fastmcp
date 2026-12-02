"""The triage prompt, through FastMCP's in-process client."""
from __future__ import annotations

import re

import pytest
from mcp import MCPError

TOOL_ORDER = ["list_logs", "summarize_logs", "group_lines", "timeline", "search_logs", "read_lines", "save_finding"]
GIVEN = {"symptom": "checkout was slow", "path": "app.log", "since": "2026-01-15T10:00", "until": "2026-01-15T11:00"}


async def triage(client, **arguments) -> str:
    result = await client.get_prompt("triage", arguments)
    assert len(result.messages) == 1
    message = result.messages[0]
    assert message.role == "user" and message.content.type == "text"
    return message.content.text


async def test_the_prompt_is_listed_with_a_description_and_four_described_arguments(client):
    (prompt,) = [p for p in await client.list_prompts() if p.name == "triage"]
    assert prompt.description.strip()
    arguments = {a.name: a for a in prompt.arguments}
    assert {name: bool(a.required) for name, a in arguments.items()} == {
        "symptom": True, "path": False, "since": False, "until": False,
    }
    assert all((a.description or "").strip() for a in arguments.values())


async def test_the_text_repeats_every_argument_with_its_value_as_given(client):
    text = await triage(client, **GIVEN)
    for name, value in GIVEN.items():
        assert value in text, f"the {name} {value!r} is not in the prompt"


async def test_the_text_with_only_a_symptom_repeats_it_and_names_the_whole_log_root(client):
    text = await triage(client, symptom="the nightly job did not run")
    assert "the nightly job did not run" in text and "the whole log root" in text
    assert "Since:" not in text and "Until:" not in text


async def test_an_empty_path_means_the_whole_log_root(client):
    assert "Path: the whole log root" in await triage(client, symptom="slow", path="")


@pytest.mark.parametrize("arguments", [GIVEN, {"symptom": "slow"}], ids=["every-argument", "symptom-only"])
async def test_the_seven_tools_are_named_in_the_order_of_an_investigation(client, arguments):
    text = await triage(client, **arguments)
    first_mentions = [(re.search(rf"\b{name}\b", text).start(), name) for name in TOOL_ORDER]
    assert [name for _, name in sorted(first_mentions)] == TOOL_ORDER


async def test_the_text_tells_the_agent_how_to_reason(client):
    text = (await triage(client, symptom="slow")).lower()
    for phrase in ("quiet window", "steady across days", "agree on time", "cite a file and a line", "don't show"):
        assert phrase in text, f"the guide lacks {phrase!r}"


async def test_the_text_names_no_host_date_address_or_message_of_any_log(client):
    text = await triage(client, symptom="slow")
    assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text), "an address"
    assert not re.search(r"\b(?:19|20)\d\d[-/]\d\d", text), "a date"
    assert not re.search(r"\b[a-z]+-\d{1,3}\b", text), "a host-like name"


async def test_a_missing_symptom_is_refused(client):
    with pytest.raises(MCPError):  # a JSON-RPC error; its message is masked like any unexpected error
        await client.get_prompt("triage", {"path": "app.log"})


async def test_an_unknown_prompt_is_refused(client):
    with pytest.raises(MCPError):
        await client.get_prompt("no-such-prompt", {})
