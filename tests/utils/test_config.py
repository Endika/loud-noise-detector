import json
import os
import tempfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
import yaml
from pytest import MonkeyPatch

from loud_noise_detector.utils.config import Config


@pytest.fixture
def temp_yaml_config() -> Generator[str, None, None]:
    config_data = {
        "threshold": 0.2,
        "cooldown_seconds": 10,
        "seconds_to_record": 10,
        "keep_files": False,
        "verbose": True,
        "language": "es",
    }

    with tempfile.NamedTemporaryFile(
        suffix=".yaml", delete=False, mode="w"
    ) as temp:
        yaml.dump(config_data, temp)
        temp_path = temp.name

    yield temp_path

    os.unlink(temp_path)


@pytest.fixture
def temp_json_config() -> Generator[str, None, None]:
    config_data = {
        "threshold": 0.3,
        "cooldown_seconds": 15,
        "seconds_to_record": 15,
        "keep_files": True,
        "verbose": False,
        "language": "en",
    }

    with tempfile.NamedTemporaryFile(
        suffix=".json", delete=False, mode="w"
    ) as temp:
        json.dump(config_data, temp)
        temp_path = temp.name

    yield temp_path

    os.unlink(temp_path)


class TestConfig:
    def test_default_config(self) -> None:
        config = Config()
        expected_defaults = {
            "threshold": 0.1,
            "cooldown_seconds": 5,
            "seconds_to_record": 5,
            "pre_buffer_seconds": 2,
            "rate": 44100,
            "channels": 1,
            "format": 8,
            "chunk_size": 1024,
            "keep_files": True,
            "verbose": False,
            "language": "en",
            "timestamp_format": "%Y%m%d_%H%M%S",
            "notifier_options": {},
        }
        for attr, value in expected_defaults.items():
            assert getattr(config, attr) == value
        assert config.logger.name == "loud_noise_detector"

    @pytest.mark.parametrize(
        "config_fixture,expected_values",
        [
            (
                "temp_yaml_config",
                {"threshold": 0.2, "cooldown_seconds": 10, "language": "es"},
            ),
            (
                "temp_json_config",
                {"threshold": 0.3, "cooldown_seconds": 15, "language": "en"},
            ),
        ],
    )
    def test_config_file_loading(
        self,
        request: Any,
        config_fixture: str,
        expected_values: dict[str, Any],
    ) -> None:
        config = Config(request.getfixturevalue(config_fixture))
        for key, value in expected_values.items():
            assert getattr(config, key) == value

    @pytest.mark.parametrize(
        "scenario,setup,key,expected",
        [
            (
                "found_key",
                {"mock_json": {"listening": "Escuchando ruidos fuertes..."}},
                "listening",
                "Escuchando ruidos fuertes...",
            ),
            (
                "missing_key",
                {"mock_json": {"listening": "Escuchando ruidos fuertes..."}},
                "unknown_key",
                "unknown_key",
            ),
            ("missing_file", {"raise_error": True}, "some_key", "some_key"),
        ],
    )
    def test_get_localized_text_scenarios(
        self,
        monkeypatch: MonkeyPatch,
        scenario: str,
        setup: dict[str, Any],
        key: str,
        expected: str,
    ) -> None:
        if setup.get("raise_error", False):

            def mock_open(*args: Any, **kwargs: Any) -> Any:
                raise FileNotFoundError()

            monkeypatch.setattr("builtins.open", mock_open)
        else:
            mock_translations = setup.get("mock_json", {})

            def mock_open(*args: Any, **kwargs: Any) -> Any:
                class MockFile:
                    def __enter__(self) -> Any:
                        return self

                    def __exit__(self, *args: Any, **kwargs: Any) -> None:
                        pass

                    def read(self) -> str:
                        return json.dumps(mock_translations)

                return MockFile()

            monkeypatch.setattr("builtins.open", mock_open)

        config = Config()
        config.language = "es"

        assert config.get_localized_text(key) == expected

    def test_get_localized_text_reads_each_language_once(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        config = Config()
        config.language = "es"
        assert config.get_localized_text("listening") == (
            "Escuchando ruidos fuertes..."
        )
        config.language = "en"
        assert config.get_localized_text("listening") == (
            "Listening for loud noises..."
        )

        def unreadable(*args: Any, **kwargs: Any) -> Any:
            raise OSError("translations re-read")

        monkeypatch.setattr("builtins.open", unreadable)

        assert config.get_localized_text("stopping") == (
            "Stopping audio detection"
        )
        config.language = "es"
        assert config.get_localized_text("stopping") == (
            "Deteniendo la detección de audio"
        )

    @pytest.mark.parametrize(
        "attribute,value",
        [
            ("threshold", 0.5),
            ("cooldown_seconds", 10),
            (
                "notifier_options",
                {"slack": {"token": "test_token", "channel": "test_channel"}},
            ),
        ],
    )
    def test_config_attributes(self, attribute: str, value: Any) -> None:
        config = Config()

        assert hasattr(config, attribute)

        original_value = getattr(config, attribute)

        setattr(config, attribute, value)

        assert getattr(config, attribute) == value

        if original_value != value:
            assert getattr(config, attribute) != original_value

    def test_yml_extension_is_read_as_yaml(self, tmp_path: Path) -> None:
        path = tmp_path / "config.yml"
        path.write_text("threshold: 0.7\n")

        assert Config(str(path)).threshold == 0.7

    @pytest.mark.parametrize(
        "config_file,content,reason",
        [
            (".yaml", "invalid: yaml: content: :", None),
            (".json", "{invalid json content", None),
            (".txt", "some content", "Unsupported config file format: "),
            ("noextension", "", "Unsupported config file format: "),
        ],
    )
    def test_invalid_config_files_keep_defaults_and_log_the_failure(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        config_file: str,
        content: str,
        reason: str | None,
    ) -> None:
        path = str(tmp_path / f"config{config_file}")
        with open(path, "w") as f:
            f.write(content)

        config = Config(path)

        assert config.threshold == 0.1
        assert config.language == "en"
        prefix = f"Failed to load configuration from {path}: "
        message = caplog.records[-1].getMessage()
        assert message.startswith(prefix)
        if reason:
            assert message == f"{prefix}{reason}{path}"

    def test_unreadable_translations_log_the_language_and_return_the_key(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = Config()
        config.language = "xx"

        assert config.get_localized_text("listening") == "listening"
        assert (
            caplog.records[-1]
            .getMessage()
            .startswith("Could not load translations for 'xx': ")
        )

    def test_translations_are_read_as_utf8(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        encodings: list[str | None] = []
        real_open = open

        def spy(*args: Any, **kwargs: Any) -> Any:
            encodings.append(kwargs.get("encoding"))
            return real_open(*args, **kwargs)

        monkeypatch.setattr("builtins.open", spy)
        config = Config()
        config.language = "es"

        config.get_localized_text("listening")

        assert encodings == ["utf-8"]


class TestConfigBenchmarks:
    @pytest.mark.parametrize(
        "config_fixture,expected_values,file_type",
        [
            ("temp_yaml_config", {"threshold": 0.2, "language": "es"}, "YAML"),
            ("temp_json_config", {"threshold": 0.3, "language": "en"}, "JSON"),
        ],
    )
    def test_benchmark_load_config(
        self,
        request: Any,
        config_fixture: str,
        expected_values: dict[str, Any],
        file_type: str,
        benchmark: Any,
    ) -> None:
        def load_config() -> Config:
            return Config(request.getfixturevalue(config_fixture))

        benchmark.extra_info["file_type"] = file_type
        result = benchmark(load_config)

        for key, value in expected_values.items():
            assert getattr(result, key) == value

    def test_benchmark_get_localized_text(
        self,
        monkeypatch: MonkeyPatch,
        benchmark: Any,
    ) -> None:
        mock_translations = {
            "listening": "Escuchando ruidos fuertes...",
            "detected": "Ruido fuerte detectado",
            "saved": "Grabación guardada en {path}",
            "notify": "Enviando notificación...",
        }

        def mock_open(*args: Any, **kwargs: Any) -> Any:
            class MockFile:
                def __enter__(self) -> Any:
                    return self

                def __exit__(self, *args: Any, **kwargs: Any) -> None:
                    pass

                def read(self) -> str:
                    return json.dumps(mock_translations)

            return MockFile()

        monkeypatch.setattr("builtins.open", mock_open)

        config = Config()
        config.language = "es"

        keys = list(mock_translations.keys()) + ["unknown_key"]

        def get_texts() -> list[str]:
            results = []
            for key in keys:
                results.append(config.get_localized_text(key))
            return results

        benchmark.extra_info["num_keys"] = len(keys)
        results = benchmark(get_texts)

        assert len(results) == len(keys)
        assert results[0] == "Escuchando ruidos fuertes..."
        assert results[-1] == "unknown_key"
