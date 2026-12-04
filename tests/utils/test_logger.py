import logging
import re

import pytest

from loud_noise_detector.utils.logger import setup_logger


class TestLogger:
    def test_setup_logger_default(self) -> None:
        logger = setup_logger()

        assert logger.name == "loud_noise_detector"
        assert logger.level == logging.INFO
        assert len(logger.handlers) == 1
        assert isinstance(logger.handlers[0], logging.StreamHandler)
        assert logger.handlers[0].level == logging.INFO

    def test_setup_logger_verbose(self) -> None:
        logger = setup_logger(verbose=True)

        assert logger.name == "loud_noise_detector"
        assert logger.level == logging.DEBUG
        assert len(logger.handlers) == 1
        assert isinstance(logger.handlers[0], logging.StreamHandler)
        assert logger.handlers[0].level == logging.DEBUG

    def test_messages_go_to_stdout_with_time_level_and_text(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        setup_logger().info("hello")

        assert re.fullmatch(
            r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} - INFO - hello\n",
            capsys.readouterr().out,
        )
