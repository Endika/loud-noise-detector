import time
from datetime import datetime
from typing import Any

import pyaudio

from loud_noise_detector.detector.processors.rms_processor import RMSProcessor
from loud_noise_detector.notifiers.base import BaseNotifier
from loud_noise_detector.recorders.base import BaseRecorder
from loud_noise_detector.utils.config import Config


class AudioDetector:
    def __init__(
        self,
        config: Config,
        recorders: list[BaseRecorder],
        notifiers: list[BaseNotifier],
    ) -> None:
        self.config = config
        self.recorders = recorders
        self.notifiers = notifiers
        self._is_running = False
        self.stream: pyaudio.Stream | None = None
        self.audio: pyaudio.PyAudio | None = None
        self.rms_processor = RMSProcessor()
        self.detection_buffer: list[bytes] = []
        self.pre_buffer: list[bytes] = []
        self.last_detection_time = 0

    def setup(self) -> None:
        self.audio = pyaudio.PyAudio()
        self.stream = self.audio.open(
            format=self.config.format,
            channels=self.config.channels,
            rate=self.config.rate,
            input=True,
            frames_per_buffer=self.config.chunk_size,
        )

    def cleanup(self) -> None:
        if self.stream:
            self.stream.stop_stream()
            self.stream.close()
        if self.audio:
            self.audio.terminate()
        self._is_running = False

    def start(self) -> None:
        self._is_running = True
        self.setup()

        self.config.logger.info(self.config.get_localized_text("listening"))

        try:
            pre_buffer_chunks = int(
                self.config.pre_buffer_seconds
                * self.config.rate
                / self.config.chunk_size
            )
            self.pre_buffer = []

            while self._is_running:
                data = self._read_chunk()
                normalized_rms: float = self.rms_processor.calculate(data)

                self.pre_buffer.append(data)
                if len(self.pre_buffer) > pre_buffer_chunks:
                    self.pre_buffer.pop(0)

                if self.config.verbose:
                    print(
                        f"{self.config.get_localized_text('current_rms')}: "
                        f"{normalized_rms:.3f}",
                        end="\r",
                        flush=True,
                    )

                if self._should_detect(normalized_rms):
                    if self.config.verbose:
                        print()
                    self._handle_detection(normalized_rms, data)

        except KeyboardInterrupt:
            if self.config.verbose:
                print()
            self.config.logger.info(self.config.get_localized_text("stopping"))
        finally:
            self.cleanup()

    def _read_chunk(self) -> bytes:
        if self.stream is None:
            return b""
        data: bytes = self.stream.read(
            self.config.chunk_size, exception_on_overflow=False
        )
        return data

    def stop(self) -> None:
        self._is_running = False

    def _should_detect(self, normalized_rms: float) -> bool:
        if normalized_rms < self.config.threshold:
            return False

        current_time = time.time()
        elapsed = current_time - self.last_detection_time
        return elapsed >= self.config.cooldown_seconds

    def _handle_detection(self, normalized_rms: float, data: bytes) -> None:
        self.last_detection_time = int(time.time())
        timestamp: str = datetime.now().strftime(self.config.timestamp_format)

        self.config.logger.info(
            f"{self.config.get_localized_text('noise_detected')} "
            f"({self.config.get_localized_text('rms_amplitude')}: "
            f"{normalized_rms:.3f})"
        )

        self.detection_buffer = list(self.pre_buffer)
        self.detection_buffer.append(data)

        chunks_per_second = self.config.rate / self.config.chunk_size
        total_chunks_needed = int(
            self.config.seconds_to_record * chunks_per_second
        )

        remaining_chunks = total_chunks_needed - len(self.detection_buffer)

        for _ in range(remaining_chunks):
            if not self._is_running:
                break
            self.detection_buffer.append(self._read_chunk())

        self._save_and_notify(normalized_rms, timestamp)

    def _save_and_notify(self, normalized_rms: float, timestamp: str) -> None:
        recordings = []
        for recorder in self.recorders:
            recording = recorder.save(
                self.detection_buffer, self.config, timestamp, normalized_rms
            )
            recordings.append(recording)

        delivered = any(
            [
                self._notify(notifier, recordings, timestamp, normalized_rms)
                for notifier in self.notifiers
            ]
        )

        if self.config.keep_files:
            return

        for recording in recordings:
            if not (recording["temporary"] and recording["path"]):
                continue
            if self.notifiers and not delivered:
                self.config.logger.warning(
                    f"{self.config.get_localized_text('recording_kept')}: "
                    f"{recording['path']}"
                )
                continue
            for recorder in self.recorders:
                if recorder.remove_file(recording["path"], self.config):
                    break

    def _notify(
        self,
        notifier: BaseNotifier,
        recordings: list[dict[str, Any]],
        timestamp: str,
        normalized_rms: float,
    ) -> bool:
        try:
            sent = notifier.notify(
                recordings, timestamp, normalized_rms, self.config
            )
        except Exception as e:
            error_text = self.config.get_localized_text(
                "error_sending_notification"
            )
            self.config.logger.error(
                f"{error_text} ({type(notifier).__name__}): {e}"
            )
            return False
        if sent:
            self.config.logger.info(
                self.config.get_localized_text("notification_sent")
            )
        return sent
