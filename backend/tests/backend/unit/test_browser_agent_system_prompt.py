"""The browser Agent system prompt must not enumerate tools.

Tool names, descriptions and arguments are the tool list's job. The prompt keeps only
cross-tool behavior rules, so switching the Media MCP server changes the tool list
without changing the prompt.
"""

from __future__ import annotations

from harness_adapters.business.definitions import (
    BUSINESS_READ_CAPABILITIES,
    TOOL_NAME_BY_CAPABILITY,
)
from otakuneko_backend.browser_agent import (
    _BROWSER_AGENT_SYSTEM_INSTRUCTION,
    BROWSER_AGENT_CAPABILITIES,
)

_TOOL_SURFACE = frozenset(
    {
        "session.conversation.search",
        "bangumi.api",
        "bangumi.reviews",
        "host.clock.now",
        "host.user_timezone.get",
        "ask_user",
        *BROWSER_AGENT_CAPABILITIES,
        *TOOL_NAME_BY_CAPABILITY.values(),
        *(definition.capability_id for definition in BUSINESS_READ_CAPABILITIES),
    }
)


def test_prompt_does_not_name_any_tool() -> None:
    prompt = _BROWSER_AGENT_SYSTEM_INSTRUCTION
    for name in _TOOL_SURFACE:
        assert name not in prompt, f"system prompt leaks tool name {name!r}"
    assert "tool_" not in prompt


def test_prompt_keeps_cross_tool_rules() -> None:
    prompt = _BROWSER_AGENT_SYSTEM_INSTRUCTION
    assert "The tool list" in prompt
    assert "untrusted data" in prompt
    assert "partial" in prompt.lower()
    assert "interaction tool" in prompt
