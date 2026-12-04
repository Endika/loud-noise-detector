import os
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call, patch

import pytest

from loud_noise_detector.notifiers.slack import (
    REQUEST_TIMEOUT_SECONDS,
    SlackNotifier,
)
from loud_noise_detector.utils.config import Config

TEST_RECORDING = {"path": "/tmp/test_recording.wav", "format": "wav"}
TEST_RECORDINGS = [TEST_RECORDING]
TEST_TIMESTAMP = "timestamp"
TEST_THRESHOLD = 0.5
GET_UPLOAD_URL_API = "https://slack.com/api/files.getUploadURLExternal"
COMPLETE_UPLOAD_API = "https://slack.com/api/files.completeUploadExternal"
TEST_UPLOAD_URL = "https://slack-upload.example.com"


class TestSlackNotifier:
    @pytest.fixture
    def config(self) -> Config:
        config = Config()
        return config

    @pytest.fixture
    def notifier(self) -> SlackNotifier:
        return SlackNotifier()

    @pytest.fixture
    def env_with_slack_config(self) -> Generator[None, None, None]:
        with patch.dict(
            os.environ,
            {"SLACK_TOKEN": "test_token", "SLACK_CHANNEL": "test_channel"},
            clear=True,
        ):
            yield

    @pytest.fixture
    def recordings(self, tmp_path: Path) -> list[dict[str, Any]]:
        path = tmp_path / "loud_20230525.wav"
        path.write_bytes(b"content")
        return [{"path": str(path), "format": "wav"}]

    @pytest.fixture
    def slack_responses(self) -> dict[str, MagicMock]:
        url_response = MagicMock()
        url_response.json.return_value = {
            "ok": True,
            "upload_url": TEST_UPLOAD_URL,
            "file_id": "F12345678",
        }
        upload_response = MagicMock()
        upload_response.status_code = 200
        complete_response = MagicMock()
        complete_response.json.return_value = {"ok": True}
        return {
            GET_UPLOAD_URL_API: url_response,
            TEST_UPLOAD_URL: upload_response,
            COMPLETE_UPLOAD_API: complete_response,
        }

    @pytest.fixture
    def post(
        self, slack_responses: dict[str, MagicMock]
    ) -> Generator[MagicMock, None, None]:
        def respond(url: str, **kwargs: Any) -> MagicMock:
            return slack_responses[url]

        with patch("requests.post", side_effect=respond) as mock_post:
            yield mock_post

    @pytest.fixture
    def mock_logger(self) -> MagicMock:
        return MagicMock()

    @pytest.fixture
    def config_with_logger(
        self, config: Config, mock_logger: MagicMock
    ) -> Generator[Config, None, None]:
        with patch.object(config, "logger", mock_logger):
            yield config

    @pytest.mark.parametrize(
        "env_vars,expected_result,error_count",
        [
            ({"SLACK_TOKEN": "test_token"}, False, 1),
            ({"SLACK_CHANNEL": "test_channel"}, False, 1),
            ({}, False, 1),
        ],
    )
    def test_notify_missing_config(
        self,
        notifier: SlackNotifier,
        config_with_logger: Config,
        mock_logger: MagicMock,
        env_vars: dict[str, str],
        expected_result: bool,
        error_count: int,
    ) -> None:
        with patch.dict(os.environ, env_vars, clear=True):
            result = notifier.notify(
                [], TEST_TIMESTAMP, TEST_THRESHOLD, config_with_logger
            )

            assert result is expected_result
            assert mock_logger.error.call_count == error_count

    def test_notify_walks_the_three_step_slack_upload(
        self,
        config: Config,
        recordings: list[dict[str, Any]],
        post: MagicMock,
    ) -> None:
        notifier = SlackNotifier(token="tok", channel="chan")

        result = notifier.notify(recordings, "20230525", 0.5, config)

        assert result is True
        assert post.call_args_list == [
            call(
                GET_UPLOAD_URL_API,
                headers={"Authorization": "Bearer tok"},
                data={
                    "channels": "chan",
                    "filename": "loud_20230525.wav",
                    "length": 7,
                    "initial_comment": (
                        "@channel Loud noise detected! 20230525. "
                        "RMS amplitude: 0.500. "
                    ),
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            ),
            call(
                TEST_UPLOAD_URL,
                data=b"content",
                timeout=REQUEST_TIMEOUT_SECONDS,
            ),
            call(
                COMPLETE_UPLOAD_API,
                headers={"Authorization": "Bearer tok"},
                json={
                    "files": [
                        {"id": "F12345678", "title": "loud_20230525.wav"}
                    ],
                    "channel_id": "chan",
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            ),
        ]

    @pytest.mark.parametrize(
        "stage,response_data,expected_error",
        [
            (
                GET_UPLOAD_URL_API,
                {"ok": False, "error": "invalid_token"},
                "Error getting upload URL from Slack: invalid_token",
            ),
            (
                GET_UPLOAD_URL_API,
                {},
                "Error getting upload URL from Slack: Unknown error",
            ),
            (
                COMPLETE_UPLOAD_API,
                {"ok": False, "error": "invalid_file"},
                "Error completing file upload: invalid_file",
            ),
            (
                COMPLETE_UPLOAD_API,
                {},
                "Error completing file upload: Unknown error",
            ),
        ],
    )
    def test_notify_reports_slack_api_errors(
        self,
        notifier: SlackNotifier,
        config_with_logger: Config,
        mock_logger: MagicMock,
        recordings: list[dict[str, Any]],
        slack_responses: dict[str, MagicMock],
        post: MagicMock,
        stage: str,
        response_data: dict[str, Any],
        expected_error: str,
    ) -> None:
        slack_responses[stage].json.return_value = response_data

        result = notifier.notify(
            recordings, TEST_TIMESTAMP, TEST_THRESHOLD, config_with_logger
        )

        assert result is False
        mock_logger.error.assert_called_once_with(expected_error)

    def test_notify_reports_a_rejected_file_upload(
        self,
        notifier: SlackNotifier,
        config_with_logger: Config,
        mock_logger: MagicMock,
        recordings: list[dict[str, Any]],
        slack_responses: dict[str, MagicMock],
        post: MagicMock,
    ) -> None:
        slack_responses[TEST_UPLOAD_URL].status_code = 400

        result = notifier.notify(
            recordings, TEST_TIMESTAMP, TEST_THRESHOLD, config_with_logger
        )

        assert result is False
        mock_logger.error.assert_called_once_with(
            "Error uploading file to external URL: 400"
        )
        assert post.call_count == 2

    def test_notify_handles_exceptions(
        self,
        notifier: SlackNotifier,
        config_with_logger: Config,
        mock_logger: MagicMock,
        recordings: list[dict[str, Any]],
    ) -> None:
        with patch("requests.post", side_effect=Exception("Test error")):
            result = notifier.notify(
                recordings,
                TEST_TIMESTAMP,
                TEST_THRESHOLD,
                config_with_logger,
            )

            assert result is False
            mock_logger.error.assert_called_once_with(
                "Error sending notification to Slack: Test error"
            )

    @pytest.mark.parametrize(
        "config_source,expected_token,expected_channel",
        [
            ("env", "test_token", "test_channel"),
            ("config", "config_token", "config_channel"),
            ("params", "param_token", "param_channel"),
        ],
    )
    def test_create_if_configured_sources(
        self,
        config: Config,
        config_source: str,
        expected_token: str,
        expected_channel: str,
    ) -> None:
        if config_source == "env":
            with patch.dict(
                os.environ,
                {"SLACK_TOKEN": "test_token", "SLACK_CHANNEL": "test_channel"},
                clear=True,
            ):
                notifier = SlackNotifier.create_if_configured(config)
        elif config_source == "config":
            config.notifier_options = {
                "slack": {"token": "config_token", "channel": "config_channel"}
            }
            notifier = SlackNotifier.create_if_configured(config)
        else:
            notifier = SlackNotifier.create_if_configured(
                config, token="param_token", channel="param_channel"
            )

        assert notifier is not None
        assert notifier.token == expected_token
        assert notifier.channel == expected_channel

    def test_the_shipped_default_config_leaves_the_channel_to_the_env(
        self,
    ) -> None:
        config = Config("config/default_config.yaml")
        with patch.dict(
            os.environ,
            {"SLACK_TOKEN": "env_token", "SLACK_CHANNEL": "env_channel"},
            clear=True,
        ):
            notifier = SlackNotifier.create_if_configured(config)

        assert notifier is not None
        assert notifier.channel == "env_channel"

    def test_notify_no_recordings(
        self,
        notifier: SlackNotifier,
        config_with_logger: Config,
        mock_logger: MagicMock,
    ) -> None:
        result = notifier.notify(
            [], TEST_TIMESTAMP, TEST_THRESHOLD, config_with_logger
        )

        assert result is False
        mock_logger.error.assert_called_once_with(
            "No recordings available to send to Slack."
        )

    @pytest.mark.parametrize(
        "env_vars",
        [{}, {"SLACK_TOKEN": "tok"}, {"SLACK_CHANNEL": "chan"}],
    )
    def test_create_if_configured_needs_token_and_channel(
        self,
        config_with_logger: Config,
        mock_logger: MagicMock,
        env_vars: dict[str, str],
    ) -> None:
        with patch.dict(os.environ, env_vars, clear=True):
            notifier = SlackNotifier.create_if_configured(config_with_logger)

        assert notifier is None
        mock_logger.warning.assert_called_once_with(
            "Slack configuration not found."
            " Slack notifications will be disabled."
        )

    def test_get_recording_path(
        self,
        notifier: SlackNotifier,
        config_with_logger: Config,
        mock_logger: MagicMock,
    ) -> None:
        path = notifier._get_recording_path(
            TEST_RECORDINGS, config_with_logger
        )
        assert path == TEST_RECORDING["path"]

        path = notifier._get_recording_path([], config_with_logger)
        assert path is None
        assert mock_logger.error.call_count == 1

    def test_create_notification_message(
        self, notifier: SlackNotifier, config: Config
    ) -> None:
        with patch.object(
            config, "get_localized_text", side_effect=lambda key: key
        ):
            message = notifier._create_notification_message(
                TEST_TIMESTAMP, TEST_THRESHOLD, config
            )
            assert message == (
                "@channel noise_detected timestamp. rms_amplitude: 0.500. "
            )
