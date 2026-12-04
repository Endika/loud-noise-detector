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

    def test_short_flags_match_the_long_ones(self) -> None:
        argv = ["main.py", "-v", "-o", "out", "-t", "0.4", "-l", "es"]
        with patch("sys.argv", argv):
            args = parse_arguments()

        assert args.verbose is True
        assert args.output_dir == "out"
        assert args.threshold == 0.4
        assert args.language == "es"

    def test_language_must_be_a_shipped_translation(self) -> None:
        with patch("sys.argv", ["main.py", "--language", "fr"]):
            with pytest.raises(SystemExit):
                parse_arguments()

    def test_help_describes_every_option(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("COLUMNS", "300")
        with patch("sys.argv", ["main.py", "--help"]):
            with pytest.raises(SystemExit):
                parse_arguments()

        lines = capsys.readouterr().out.splitlines()
        assert "Loud Noise Detector" in lines
        for text in (
            "Path to configuration file",
            "Enable verbose output",
            "Directory to save recordings",
            "RMS threshold to trigger detection",
            "Language for messages",
            "Delete recording files after sending; they are kept if no "
            "notifier delivers them",
        ):
            assert any(line.endswith(text) for line in lines)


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

    @pytest.mark.parametrize(
        "flag,file_verbose,expected",
        [
            (False, False, False),
            (True, False, True),
            (False, True, True),
            (True, True, True),
        ],
    )
    def test_verbose_comes_from_the_flag_or_the_file(
        self, tmp_path: Path, flag: bool, file_verbose: bool, expected: bool
    ) -> None:
        path = tmp_path / "config.yaml"
        path.write_text(f"verbose: {str(file_verbose).lower()}\n")
        argv = ["--config", str(path)] + (["--verbose"] if flag else [])

        assert self._load(*argv).verbose is expected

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


@pytest.fixture
def setup_mocks() -> Generator[dict, None, None]:
    mocks = {}

    with (
        patch("loud_noise_detector.main.Config") as mock_config_class,
        patch("loud_noise_detector.main.setup_logger") as mock_setup_logger,
        patch("loud_noise_detector.main.WaveRecorder") as mock_recorder_class,
        patch("loud_noise_detector.main.AudioDetector") as mock_detector_class,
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
        mocks["setup_logger"] = mock_setup_logger
        mocks["recorder_class"] = mock_recorder_class

        yield mocks


class TestMainFunction:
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

    @pytest.mark.parametrize("verbose", [False, True])
    def test_logger_is_set_up_from_verbose_and_shared_with_config(
        self, setup_mocks: dict, verbose: bool
    ) -> None:
        setup_mocks["config"].verbose = verbose

        with patch("sys.argv", ["main.py"]):
            main()

        setup_mocks["setup_logger"].assert_called_once_with(verbose)
        assert setup_mocks["config"].logger is setup_mocks["logger"]

    def test_empty_output_dir_falls_back_to_the_default(
        self, setup_mocks: dict
    ) -> None:
        with patch("sys.argv", ["main.py", "--output-dir", ""]):
            main()

        setup_mocks["makedirs"].assert_called_once_with(
            "data/recordings", exist_ok=True
        )

    @pytest.mark.parametrize("notifier_configured", [True, False])
    def test_main_with_slack_configuration(
        self,
        setup_mocks: dict,
        notifier_configured: bool,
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
            assert call_args[2] == (
                [mock_slack] if notifier_configured else []
            )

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
    def test_main_keyboard_interrupt(
        self,
        setup_mocks: dict,
    ) -> None:
        setup_mocks["detector"].start.side_effect = KeyboardInterrupt()

        with patch("sys.argv", ["main.py"]):
            result = main()

            assert result == 0
            setup_mocks["logger"].info.assert_called_once_with(
                "Program terminated by user"
            )
            setup_mocks["detector_class"].assert_called_once()

    def test_main_exception(
        self,
        setup_mocks: dict,
    ) -> None:
        setup_mocks["detector"].start.side_effect = Exception("Test error")

        with patch("sys.argv", ["main.py"]):
            result = main()

            assert result == 1
            setup_mocks["logger"].error.assert_called_once_with(
                "Error: Test error"
            )
            setup_mocks["detector_class"].assert_called_once()
