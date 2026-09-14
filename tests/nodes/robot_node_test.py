from unittest.mock import MagicMock

import pytest

from scrapegraphai.nodes import RobotsNode


@pytest.fixture
def mock_llm_model():
    mock_model = MagicMock()
    mock_model.model = "ollama/llama3"
    # A MagicMock is invoked via its `return_value`, not by assigning
    # `__call__` as an instance attribute -- dunder methods are looked up on
    # the type, so an instance-level `__call__` is silently ignored and
    # calling the mock would return an unrelated auto-generated MagicMock
    # instead of this string. RobotsNode pipes llm_model into an LCEL chain
    # (prompt | llm_model | output_parser), which invokes it as a plain
    # callable and expects a raw string response.
    mock_model.return_value = "yes"
    return mock_model


@pytest.fixture
def robots_node(mock_llm_model):
    return RobotsNode(
        input="url",
        output=["is_scrapable"],
        node_config={"llm_model": mock_llm_model, "headless": False},
    )


def test_robots_node_scrapable(robots_node):
    state = {"url": "https://perinim.github.io/robots.txt"}

    # Mocking AsyncChromiumLoader to return a fake robots.txt content
    robots_node.AsyncChromiumLoader = MagicMock(
        return_value=MagicMock(load=MagicMock(return_value="User-agent: *\nAllow: /"))
    )

    # Execute the node. RobotsNode.execute() returns a single updated state
    # dict (state.update(...); return state) -- not a (state, result) pair,
    # so unpacking it into two names would actually unpack the dict's KEYS.
    result_state = robots_node.execute(state)

    # Check the updated state
    assert result_state["is_scrapable"] == "yes"


def test_robots_node_not_scrapable(robots_node):
    state = {"url": "https://twitter.com/home"}

    # Mocking AsyncChromiumLoader to return a fake robots.txt content
    robots_node.AsyncChromiumLoader = MagicMock(
        return_value=MagicMock(
            load=MagicMock(return_value="User-agent: *\nDisallow: /")
        )
    )

    # Mock the LLM response to return "no"
    robots_node.llm_model.return_value = "no"

    # Execute the node and expect a ValueError because force_scraping is False by default
    with pytest.raises(ValueError):
        robots_node.execute(state)


def test_robots_node_force_scrapable(robots_node):
    state = {"url": "https://twitter.com/home"}

    # Mocking AsyncChromiumLoader to return a fake robots.txt content
    robots_node.AsyncChromiumLoader = MagicMock(
        return_value=MagicMock(
            load=MagicMock(return_value="User-agent: *\nDisallow: /")
        )
    )

    # Mock the LLM response to return "no"
    robots_node.llm_model.return_value = "no"

    # Set force_scraping to True
    robots_node.force_scraping = True

    # Execute the node (see the comment in test_robots_node_scrapable about
    # why this is a single dict, not a (state, result) pair).
    result_state = robots_node.execute(state)

    # Check the updated state
    assert result_state["is_scrapable"] == "no"


if __name__ == "__main__":
    pytest.main()
