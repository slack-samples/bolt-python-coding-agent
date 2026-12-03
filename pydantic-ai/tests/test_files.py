import base64
from unittest.mock import patch

from agent.files import MAX_FILE_BYTES, SharedFiles, SharedMedia, read_files
from tests.conftest import file_download


class TestReadFiles:
    async def test_image_goes_to_the_model_with_the_token_sent_only_to_slack(self):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
        )

        with patch("aiohttp.ClientSession.get", return_value=file_download(png)) as get:
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "trace.png",
                        "mimetype": "image/png",
                        "size": 69,
                        "url_private": "https://files.slack.com/files-pri/T123-F123/trace.png",
                    }
                ],
            )

        assert shared == SharedFiles(
            media=[SharedMedia(name="trace.png", media_type="image/png", data=png)]
        )
        assert get.call_args.args == (
            "https://files.slack.com/files-pri/T123-F123/trace.png",
        )
        assert get.call_args.kwargs == {
            "headers": {"Authorization": "Bearer xoxb-example"},
            "allow_redirects": False,
        }

    async def test_text_file_goes_in_the_prompt(self):
        with patch(
            "aiohttp.ClientSession.get",
            return_value=file_download(b"FAIL tests/test_login.py\n"),
        ):
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "build.log",
                        "mimetype": "text/plain",
                        "size": 25,
                        "url_private": "https://files.slack.com/files-pri/T123-F123/build.log",
                    }
                ],
            )

        assert shared == SharedFiles(
            text='<file name="build.log">\nFAIL tests/test_login.py\n\n</file>'
        )

    async def test_file_hosted_outside_slack_is_not_downloaded(self):
        with patch("aiohttp.ClientSession.get") as get:
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "design.pdf",
                        "mimetype": "application/pdf",
                        "mode": "external",
                        "is_external": True,
                        "url_private": "https://example.com/design.pdf",
                    }
                ],
            )

        assert shared.text == "(design.pdf wasn't read: it's hosted outside Slack)"
        get.assert_not_called()

    async def test_link_to_another_host_does_not_get_the_token(self):
        with patch("aiohttp.ClientSession.get") as get:
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "trace.png",
                        "mimetype": "image/png",
                        "url_private": "https://files.slack.com.example.com/files-pri/T123-F123/trace.png",
                    }
                ],
            )

        assert shared.text == "(trace.png wasn't read: it isn't on Slack's file host)"
        get.assert_not_called()

    async def test_file_over_the_size_limit_is_not_downloaded(self):
        with patch("aiohttp.ClientSession.get") as get:
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "recording.png",
                        "mimetype": "image/png",
                        "size": MAX_FILE_BYTES + 1,
                        "url_private": "https://files.slack.com/files-pri/T123-F123/recording.png",
                    }
                ],
            )

        assert shared.text == "(recording.png wasn't read: it's over 5 MB)"
        get.assert_not_called()

    async def test_redirected_download_is_not_followed(self):
        with patch(
            "aiohttp.ClientSession.get", return_value=file_download(b"", status=302)
        ):
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "trace.png",
                        "mimetype": "image/png",
                        "size": 69,
                        "url_private": "https://files.slack.com/files-pri/T123-F123/trace.png",
                    }
                ],
            )

        assert shared.text == (
            "(trace.png wasn't read: Slack redirected the download, which usually "
            "means the app needs reinstalling for the files:read scope)"
        )

    async def test_file_that_is_not_text_is_named_as_not_read(self):
        with patch(
            "aiohttp.ClientSession.get",
            return_value=file_download(bytes([0x50, 0x4B, 0x03, 0x04, 0xFF, 0x00])),
        ):
            shared = await read_files(
                "xoxb-example",
                [
                    {
                        "id": "F123",
                        "name": "build.zip",
                        "mimetype": "application/zip",
                        "size": 6,
                        "url_private": "https://files.slack.com/files-pri/T123-F123/build.zip",
                    }
                ],
            )

        assert shared == SharedFiles(
            text="(build.zip wasn't read: only PNG, JPEG, GIF, and WebP images, PDFs, and text files can be read)"
        )
