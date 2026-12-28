"""Generic agent system prompts: rules that the LLM cannot infer from the tool metadata alone."""

from pathlib import Path

import pytest

PROMPT_DIR = Path(__file__).resolve().parent.parent / "agents" / "generic_agent"


@pytest.mark.parametrize("prompt_file", ["mcp_toolbox_restricted_prompt.md", "mcp_toolbox_unrestricted_prompt.md"])
def test_prompts_carry_the_contributor_roles_rule(prompt_file):
    prompt = (PROMPT_DIR / prompt_file).read_text(encoding="utf-8")
    lines = prompt.splitlines()
    start = next(i for i, line in enumerate(lines) if "The people attached to a publication hold different roles" in line)
    vocabulary, usage, presentation = lines[start:start + 3]
    assert "`ctb` is not a role in itself" in vocabulary
    assert 'publications-by-theme with `roles` set to "aut,ctb"' in usage
    assert "name the role" in presentation
    # the rules follow the one that sends thematic questions to publications-by-theme
    assert prompt.index("always call publications-by-theme") < prompt.index(vocabulary)


def test_restricted_prompt_carries_the_project_rules():
    prompt = (PROMPT_DIR / "mcp_toolbox_restricted_prompt.md").read_text(encoding="utf-8")
    projects = prompt[prompt.index("Research projects:"):]
    for tool in (
        "search-projects-by-name",
        "projects-by-theme",
        "get-project",
        "list-person-projects",
        "list-organization-unit-projects",
        "list-projects-by-organization",
    ):
        assert tool in projects
    # a subject is searched in publications and projects at once
    assert "always call publications-by-theme and projects-by-theme together first" in prompt
    # hidden data must not be reported as missing data
    assert "Access to projects is restricted" in projects
    assert "say that none is accessible to the user, not that there is none" in projects
