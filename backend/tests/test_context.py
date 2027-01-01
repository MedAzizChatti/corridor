from datetime import UTC, datetime

from app.agent.context import ArtifactRef, Turn, WorldHeader, build_messages

NOW = datetime(2026, 10, 29, 14, 0, tzinfo=UTC)
WORLD = WorldHeader("Atlas Distribution", NOW, "America/New_York", "imperial", "dispatcher")


def test_first_message_has_only_the_system_prompt_and_the_question() -> None:
    messages = build_messages(WORLD, [], "Any storms?")
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "Atlas Distribution" in messages[0]["content"]
    assert "2026-10-29T14:00:00+00:00" in messages[0]["content"]
    assert messages[-1]["content"] == "Any storms?"


def test_a_past_turn_carries_artifact_references_and_their_time() -> None:
    refs = [ArtifactRef("a_17", "shipments", "6 shipments cross SANDY-WIND")]
    turn = Turn("Which deliveries are affected?", "Six are.", NOW, refs)

    _, user, assistant, _ = build_messages(WORLD, [turn], "Reroute them")

    assert user == {"role": "user", "content": "Which deliveries are affected?"}
    assert "a_17 (shipments): 6 shipments cross SANDY-WIND" in assistant["content"]
    assert "2026-10-29T14:00:00+00:00" in assistant["content"]


def test_only_the_last_ten_turns_are_kept() -> None:
    turns = [Turn(f"q{i}", f"a{i}", NOW) for i in range(12)]
    messages = build_messages(WORLD, turns, "now")
    assert len(messages) == 1 + 2 * 10 + 1
    assert messages[1]["content"] == "q2"
