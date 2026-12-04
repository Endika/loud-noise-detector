#!/usr/bin/env python3
import argparse
import os
import sys

from dotenv import load_dotenv

from loud_noise_detector.detector.audio_detector import AudioDetector
from loud_noise_detector.notifiers.base import BaseNotifier
from loud_noise_detector.notifiers.slack import SlackNotifier
from loud_noise_detector.recorders.wave_recorder import WaveRecorder
from loud_noise_detector.utils.config import Config
from loud_noise_detector.utils.logger import setup_logger

load_dotenv()


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Loud Noise Detector")
    parser.add_argument(
        "--config",
        type=str,
        default="config/default_config.yaml",
        help="Path to configuration file",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="Enable verbose output"
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        type=str,
        default="data/recordings",
        help="Directory to save recordings",
    )
    parser.add_argument(
        "--threshold",
        "-t",
        type=float,
        help="RMS threshold to trigger detection",
    )
    parser.add_argument(
        "--language",
        "-l",
        type=str,
        choices=["en", "es"],
        help="Language for messages",
    )
    parser.add_argument(
        "--no-keep-files",
        action="store_true",
        dest="delete_files",
        help=(
            "Delete recording files after sending; they are kept if no "
            "notifier delivers them"
        ),
    )
    return parser.parse_args()


def load_config(args: argparse.Namespace) -> Config:
    config = Config(args.config)
    config.verbose = args.verbose or config.verbose
    if args.language is not None:
        config.language = args.language
    if args.delete_files:
        config.keep_files = False
    if args.threshold is not None:
        config.threshold = args.threshold
    return config


def main() -> int:
    args = parse_arguments()
    config = load_config(args)

    logger = setup_logger(config.verbose)
    config.logger = logger

    output_dir = args.output_dir or "data/recordings"
    os.makedirs(output_dir, exist_ok=True)

    recorder = WaveRecorder(
        output_dir=output_dir, temporary=not config.keep_files
    )

    notifiers: list[BaseNotifier] = []
    if slack_notifier := SlackNotifier.create_if_configured(config):
        notifiers.append(slack_notifier)

    detector = AudioDetector(config, [recorder], notifiers)

    try:
        detector.start()
    except KeyboardInterrupt:
        logger.info("Program terminated by user")
    except Exception as e:
        logger.error(f"Error: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())  # pragma: no cover
