"""From the model's last text to what the page shows. Pure functions."""

import json

import pytest

from app.agent.answer import View, choose_views, parse_answer

KNOWN = {"a_1": "hazards", "a_2": "shipments", "a_3": "trucks"}
MAP = {"type": "map", "artifacts": ["a_1", "a_2"]}


@pytest.mark.parametrize(
    "wrap",
    ["{}", "```json\n{}\n```", "Here you go:\n{}\nAnything else?"],
    ids=["bare", "fenced", "with chatter"],
)
def test_json_is_found_however_the_model_wraps_it(wrap: str) -> None:
    body = json.dumps({"message": "Six.", "views": [MAP]})
    answer = parse_answer(wrap.replace("{}", body))
    assert answer.message == "Six."
    assert answer.views == [MAP]


@pytest.mark.parametrize("text", ["Just text.", "Use {braces} freely.", '{"message": "cut of'])
def test_anything_else_is_a_plain_message(text: str) -> None:
    answer = parse_answer(text)
    assert (answer.message, answer.views) == (text, None)


def test_a_table_always_comes_with_its_map() -> None:
    # The evals showed the model forgetting the map in 2 of 6 tries.
    table = {"type": "table", "artifacts": ["a_2"]}
    assert choose_views([table], KNOWN, new=["a_1", "a_2"]) == [
        View(type="map", artifacts=["a_2"]),
        View.model_validate(table),
    ]


def test_valid_views_are_kept_in_order() -> None:
    wanted = [MAP, {"type": "table", "artifacts": ["a_2"]}]
    assert [v.model_dump() for v in choose_views(wanted, KNOWN, new=["a_1", "a_2"])] == wanted


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "map", "artifacts": ["a_99"]},
        {"type": "hologram", "artifacts": ["a_1"]},
        {"type": "table", "artifacts": ["a_1", "a_2"]},
        {"type": "map", "artifacts": []},
        "a_1",
    ],
    ids=["invented id", "unknown type", "table of two", "empty", "not an object"],
)
def test_one_bad_view_falls_back_to_the_default_views(bad: object) -> None:
    assert choose_views([MAP, bad], KNOWN, new=["a_1", "a_2"]) == [
        View(type="map", artifacts=["a_1", "a_2"]),
        View(type="table", artifacts=["a_2"]),
    ]


def test_no_views_given_means_defaults_but_an_empty_list_is_a_choice() -> None:
    assert choose_views(None, KNOWN, new=["a_3"]) == [
        View(type="map", artifacts=["a_3"]),
        View(type="table", artifacts=["a_3"]),
    ]
    assert choose_views([], KNOWN, new=["a_3"]) == []
    assert choose_views(None, KNOWN, new=[]) == []
