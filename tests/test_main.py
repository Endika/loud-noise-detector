import os
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from loud_noise_detector.main import load_config, main, parse_arguments
from loud_noise_detector.utils.config import Config


class TestArgumentParsing:
    def test_parse_arguments_default(self) -> None:
        with patch("sys.argv", ["main.py"]):
            args = parse_arguments()
            assert args.config == "config/default_config.yaml"
            assert args.verbose is False
            assert args.output_dir == "data/recordings"
            assert args.threshold is None
            assert args.language is None
            assert args.delete_files is False

    def test_parse_arguments_custom(self) -> None:
        test_args = [
            "main.py",
            "--config",
            "custom_config.yaml",
            "--verbose",
            "--output-dir",
            "custom/dir",
            "--threshold",
            "0.3",
            "--language",
            "es",
            "--no-keep-files",
        ]
        with patch("sys.argv", test_args):
            args = parse_arguments()
            assert args.config == "custom_config.yaml"
            assert args.verbose is True
            assert args.output_dir == "custom/dir"
            assert args.threshold == 0.3
            assert args.language == "es"
            assert args.delete_files is True


class TestLoadConfig:
    @pytest.fixture
    def config_file(self, tmp_path: Path) -> str:
        path = tmp_path / "config.yaml"
        path.write_text("language: es\nthreshold: 0.2\n")
        return str(path)

    def _load(self, *argv: str) -> Config:
        with patch("sys.argv", ["main.py", *argv]):
            return load_config(parse_arguments())

    def test_config_file_language_is_used(self, config_file: str) -> None:
        assert self._load("--config", config_file).language == "es"

    def test_language_flag_wins_over_config_file(
        self, config_file: str
    ) -> None:
        config = self._load("--config", config_file, "--language", "en")
        assert config.language == "en"

    def test_language_defaults_without_flag_or_file(
        self, tmp_path: Path
    ) -> None:
        missing = str(tmp_path / "missing.yaml")
        assert self._load("--config", missing).language == "en"

    def test_threshold_flag_wins_over_config_file(
        self, config_file: str
    ) -> None:
        assert self._load("--config", config_file).threshold == 0.2
        config = self._load("--config", config_file, "--threshold", "0")
        assert config.threshold == 0.0


class TestMainFunction:
    @pytest.fixture
    def setup_mocks(self) -> Generator[dict, None, None]:
        mocks = {}

        with (
            patch("loud_noise_detector.main.Config") as mock_config_class,
            patch(
                "loud_noise_detector.main.setup_logger"
            ) as mock_setup_logger,
            patch(
                "loud_noise_detector.main.WaveRecorder"
            ) as mock_recorder_class,
            patch(
                "loud_noise_detector.main.AudioDetector"
            ) as mock_detector_class,
            patch("os.makedirs") as mock_makedirs,
        ):
            mocks["config"] = MagicMock()
            mocks["config"].verbose = False
            mocks["config"].language = "en"
            mocks["config"].keep_files = True
            mock_config_class.return_value = mocks["config"]

            mocks["logger"] = MagicMock()
            mock_setup_logger.return_value = mocks["logger"]

            mocks["recorder"] = MagicMock()
            mock_recorder_class.return_value = mocks["recorder"]

            mocks["detector"] = MagicMock()
            mock_detector_class.return_value = mocks["detector"]

            mocks["makedirs"] = mock_makedirs
            mocks["detector_class"] = mock_detector_class
            mocks["recorder_class"] = mock_recorder_class

            yield mocks

    def test_main_success(
        self,
        setup_mocks: dict,
    ) -> None:
        with patch("sys.argv", ["main.py"]):
            with patch.dict(os.environ, {}, clear=True):
                result = main()

                assert result == 0
                setup_mocks["detector_class"].assert_called_once()
                setup_mocks["detector"].start.assert_called_once()

    @pytest.mark.parametrize(
        "notifier_configured,expected_notifiers", [(True, 1), (False, 0)]
    )
    def test_main_with_slack_configuration(
        self,
        setup_mocks: dict,
        notifier_configured: bool,
        expected_notifiers: int,
    ) -> None:
        mock_slack = MagicMock() if notifier_configured else None

        with (
            patch(
                "loud_noise_detector.main.SlackNotifier.create_if_configured",
                return_value=mock_slack,
            ),
            patch("sys.argv", ["main.py"]),
        ):
            result = main()

            assert result == 0
            setup_mocks["detector_class"].assert_called_once()

            call_args = setup_mocks["detector_class"].call_args[0]
            assert call_args[0] == setup_mocks["config"]
            assert call_args[1] == [setup_mocks["recorder"]]
            assert len(call_args[2]) == expected_notifiers

    @pytest.mark.parametrize(
        "args,expected_config,makedirs_call",
        [
            (["--threshold", "0.5"], {"threshold": 0.5}, "data/recordings"),
            (["--output-dir", "custom/output"], {}, "custom/output"),
            (["--no-keep-files"], {"keep_files": False}, "data/recordings"),
        ],
    )
    def test_main_with_command_line_args(
        self,
        setup_mocks: dict,
        args: list[str],
        expected_config: dict[str, Any],
        makedirs_call: str,
    ) -> None:
        with patch("sys.argv", ["main.py"] + args):
            result = main()

            assert result == 0

            for key, value in expected_config.items():
                assert getattr(setup_mocks["config"], key) == value

            setup_mocks["makedirs"].assert_called_once_with(
                makedirs_call, exist_ok=True
            )

            setup_mocks["detector_class"].assert_called_once()
            setup_mocks["detector"].start.assert_called_once()

            if "--no-keep-files" in args:
                setup_mocks["recorder_class"].assert_called_with(
                    output_dir=makedirs_call, temporary=True
                )


class TestMainErrorHandling:
    @pytest.fixture
    def setup_mocks(self) -> Generator[dict, None, None]:
        mocks = {}

        with (
            patch("loud_noise_detector.main.Config") as mock_config_class,
            patch(
                "loud_noise_detector.main.setup_logger"
            ) as mock_setup_logger,
            patch(
                "loud_noise_detector.main.WaveRecorder"
            ) as mock_recorder_class,
            patch(
                "loud_noise_detector.main.AudioDetector"
            ) as mock_detector_class,
            patch("os.makedirs") as mock_makedirs,
        ):
            mocks["config"] = MagicMock()
            mocks["config"].verbose = False
            mocks["config"].language = "en"
            mocks["config"].keep_files = True
            mock_config_class.return_value = mocks["config"]

            mocks["logger"] = MagicMock()
            mock_setup_logger.return_value = mocks["logger"]

            mocks["recorder"] = MagicMock()
            mock_recorder_class.return_value = mocks["recorder"]

            mocks["detector"] = MagicMock()
            mock_detector_class.return_value = mocks["detector"]

            mocks["makedirs"] = mock_makedirs
            mocks["detector_class"] = mock_detector_class

            yield mocks

    def test_main_keyboard_interrupt(
        self,
        setup_mocks: dict,
    ) -> None:
        setup_mocks["detector"].start.side_effect = KeyboardInterrupt()

        with patch("sys.argv", ["main.py"]):
            result = main()

            assert result == 0
            setup_mocks["logger"].info.assert_called_once()
            setup_mocks["detector_class"].assert_called_once()

    def test_main_exception(
        self,
        setup_mocks: dict,
    ) -> None:
        setup_mocks["detector"].start.side_effect = Exception("Test error")

        with patch("sys.argv", ["main.py"]):
            result = main()

            assert result == 1
            setup_mocks["logger"].error.assert_called_once()
            setup_mocks["detector_class"].assert_called_once()
