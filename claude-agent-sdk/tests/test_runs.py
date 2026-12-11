"""Real agent runs with a scripted model, covering the seams where the turn code meets the SDK."""

import base64
from pathlib import Path
from unittest.mock import patch

import agent.agent as agents_module
from agent.agent import resume_run, run_request, start_run
from agent.files import SharedMedia
from agent.sessions import AgentDeps, CodeChannelSession, RequestDeps
from tests.fake_model import FakeModel, call, say


def tool_results(messages: list[dict]) -> list[dict]:
    """The tool results in a model call's messages."""
    return [
        block
        for message in messages
        if isinstance(message["content"], list)
        for block in message["content"]
        if block.get("type") == "tool_result"
    ]


class TestRuns:
    async def test_a_command_needing_approval_pauses_and_runs_once_approved(
        self, client, tmp_path
    ):
        session = CodeChannelSession(channel_id="C_CODE", workdir=str(tmp_path))
        deps = AgentDeps(client=client, session=session)

        async with FakeModel(
            lambda n: (
                call("run_command", command="touch made") if n == 1 else say("Made it.")
            )
        ):
            outcome = await start_run([], "<@U123>: make a file", deps)
            assert outcome.needs_approval
            assert outcome.command == "touch made"
            assert not (tmp_path / "made").exists()

            resumed = await resume_run(outcome.paused, True, deps)

        assert resumed.final_output == "Made it."
        assert (tmp_path / "made").exists()

    async def test_a_denied_command_never_runs(self, client, tmp_path):
        session = CodeChannelSession(channel_id="C_CODE", workdir=str(tmp_path))
        deps = AgentDeps(client=client, session=session)

        async with FakeModel(
            lambda n: (
                call("run_command", command="touch made") if n == 1 else say("Okay.")
            )
        ) as model:
            outcome = await start_run([], "<@U123>: make a file", deps)
            resumed = await resume_run(outcome.paused, False, deps)

        assert resumed.final_output == "Okay."
        assert not (tmp_path / "made").exists()
        assert "denied" in str(tool_results(model.inputs[-1])[-1]["content"])

    async def test_a_dropped_pause_is_answered_as_not_run_next_turn(
        self, client, tmp_path
    ):
        session = CodeChannelSession(channel_id="C_CODE", workdir=str(tmp_path))
        deps = AgentDeps(client=client, session=session)

        async with FakeModel(
            lambda n: (
                call("run_command", command="touch made") if n == 1 else say("Okay.")
            )
        ) as model:
            outcome = await start_run([], "<@U123>: make a file", deps)
            # A newer message replaced the paused run instead of resuming it.
            next_turn = await start_run(outcome.history, "<@U123>: never mind", deps)

        assert next_turn.final_output == "Okay."
        assert not (tmp_path / "made").exists()
        # Closing out the old turn didn't call the model.
        assert len(model.inputs) == 2
        assert "Not run" in str(tool_results(model.inputs[-1])[-1]["content"])

    async def test_a_stopped_session_skips_tool_calls(self, client):
        session = CodeChannelSession(channel_id="C_CODE", stopped=True)
        deps = AgentDeps(client=client, session=session)
        item = {"key": "repo", "label": "repo"}

        async with FakeModel(
            lambda n: (
                call("set_context_bar", items=[item]) if n == 1 else say("Stopped.")
            )
        ):
            outcome = await start_run([], "<@U123>: go", deps)

        assert outcome.final_output == "Stopped."
        client.agents_conversations_setProperties.assert_not_called()

    async def test_running_out_of_turns_ends_with_a_message(self, client, tmp_path):
        session = CodeChannelSession(channel_id="C_CODE", workdir=str(tmp_path))
        deps = AgentDeps(client=client, session=session)

        async with FakeModel(
            lambda n: (
                call("run_command", command="pwd") if n <= 3 else say("Picked it up.")
            )
        ) as model:
            with patch.object(agents_module, "MAX_TURNS", 3):
                outcome = await start_run([], "<@U123>: go", deps)

            assert len(model.inputs) == 3
            assert "steps" in outcome.final_output
            # The turn's work stays in history for the next turn.
            await start_run(outcome.history, "<@U123>: keep going", deps)

        assert len(tool_results(model.inputs[-1])) == 3

    async def test_archiving_ends_the_turn(self, client):
        client.chat_postMessage.return_value = {"ts": "9.9"}
        session = CodeChannelSession(channel_id="C_CODE")
        deps = AgentDeps(client=client, session=session)

        async with FakeModel(
            lambda n: (
                call("archive_channel", summary="Done.") if n == 1 else say("Extra.")
            )
        ) as model:
            await start_run([], "<@U123>: we're done", deps)

        assert session.archived
        assert len(model.inputs) == 1

    async def test_creating_a_channel_ends_the_request(self, client):
        client.agents_conversations_create.return_value = {"channel_id": "C_NEW"}
        deps = RequestDeps(
            client=client,
            channel_id="C_ORIGIN",
            message_ts="1.1",
            thread_ts="1.1",
        )

        async with FakeModel(
            lambda n: (
                call("create_code_channel", title="Fix it") if n == 1 else say("Extra.")
            )
        ) as model:
            await run_request("<@U123>: fix the login test", deps)

        assert deps.code_channel_id == "C_NEW"
        assert len(model.inputs) == 1

    async def test_shared_images_and_pdfs_reach_the_model(self, client, tmp_path):
        session = CodeChannelSession(channel_id="C_CODE", workdir=str(tmp_path))
        deps = AgentDeps(client=client, session=session)
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
        pdf = "JVBERi0xLjQKMSAwIG9iajw8L1R5cGUvQ2F0YWxvZy9QYWdlcyAyIDAgUj4+ZW5kb2JqCjIgMCBvYmo8PC9UeXBlL1BhZ2VzL0tpZHNbMyAwIFJdL0NvdW50IDE+PmVuZG9iagozIDAgb2JqPDwvVHlwZS9QYWdlL1BhcmVudCAyIDAgUi9NZWRpYUJveFswIDAgNzIgNzJdPj5lbmRvYmoKdHJhaWxlcjw8L1Jvb3QgMSAwIFI+PgolJUVPRgo="
        media = [
            SharedMedia(
                name="trace.png", media_type="image/png", data=base64.b64decode(png)
            ),
            SharedMedia(
                name="design.pdf",
                media_type="application/pdf",
                data=base64.b64decode(pdf),
            ),
        ]

        async with FakeModel(lambda _n: say("A failing test.")) as model:
            outcome = await start_run([], "<@U123>: why does this fail?", deps, media)

        assert outcome.final_output == "A failing test."
        blocks = [
            block
            for message in model.inputs[0]
            if isinstance(message["content"], list)
            for block in message["content"]
        ]
        assert any(b["type"] == "image" and b["source"]["data"] == png for b in blocks)
        assert any(
            b["type"] == "document" and b["source"]["data"] == pdf for b in blocks
        )
        assert any(
            b["type"] == "text" and "why does this fail?" in b["text"] for b in blocks
        )

    async def test_file_tools_work_without_approval(self, client, tmp_path):
        session = CodeChannelSession(channel_id="C_CODE", workdir=str(tmp_path))
        deps = AgentDeps(client=client, session=session)
        steps = [
            call("write_file", path="src/hello.py", content="print('hi')\n"),
            call("edit_file", path="src/hello.py", old_text="hi", new_text="hello"),
            say("Wrote it."),
        ]

        async with FakeModel(lambda n: steps[n - 1]):
            outcome = await start_run([], "<@U123>: write hello", deps)

        assert outcome.final_output == "Wrote it."
        assert Path(tmp_path / "src" / "hello.py").read_text() == "print('hello')\n"
