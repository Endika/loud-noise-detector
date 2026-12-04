import time
from collections.abc import Callable, Generator, Iterable
from logging import Logger
from typing import Any, Protocol, cast
from unittest.mock import ANY, MagicMock, call, patch

import pytest

from loud_noise_detector.detector import audio_detector
from loud_noise_detector.detector.audio_detector import AudioDetector
from loud_noise_detector.detector.processors.rms_processor import RMSProcessor
from loud_noise_detector.notifiers.base import BaseNotifier
from loud_noise_detector.recorders.base import BaseRecorder
from loud_noise_detector.utils.config import Config

LOUD = b"\x20\x4e" * 2  # samples of 20000: normalized RMS 0.610
QUIET = b"\x00\x00" * 2
RECORDING = {"path": "/tmp/test.wav", "temporary": True}


@pytest.fixture
def config() -> Config:
    config = Config()
    config.threshold = 0.2
    config.cooldown_seconds = 2
    config.chunk_size = 1024
    config.pre_buffer_seconds = 1
    config.rate = 44100
    config.seconds_to_record = 3
    config.verbose = False
    config.logger = MagicMock(spec=Logger)
    return config


class BenchmarkFixture(Protocol):
    def __call__(self, func: Callable[[], None]) -> None:
        pass


def make_recorder(*recordings: dict[str, Any]) -> MagicMock:
    recorder = MagicMock(spec=BaseRecorder)
    recorder.save.return_value = recordings[0] if recordings else RECORDING
    recorder.remove_file.return_value = True
    return recorder


def make_notifier(outcome: bool | Exception = True) -> MagicMock:
    notifier = MagicMock(spec=BaseNotifier)
    if isinstance(outcome, Exception):
        notifier.notify.side_effect = outcome
    else:
        notifier.notify.return_value = outcome
    return notifier


@pytest.fixture
def recorders() -> list[BaseRecorder]:
    return [make_recorder()]


@pytest.fixture
def notifiers() -> list[BaseNotifier]:
    return [make_notifier()]


@pytest.fixture
def detector(
    config: Config,
    recorders: list[BaseRecorder],
    notifiers: list[BaseNotifier],
) -> Generator[AudioDetector, None, None]:
    with patch("pyaudio.PyAudio"), patch("pyaudio.Stream"):
        detector = AudioDetector(config, recorders, notifiers)
        yield detector


def feed(detector: AudioDetector, chunks: Iterable[bytes]) -> MagicMock:
    """Stream that yields the chunks, then interrupts like Ctrl+C."""
    pending = list(chunks)

    def read(*args: Any, **kwargs: Any) -> bytes:
        if not pending:
            raise KeyboardInterrupt
        return pending.pop(0)

    stream = MagicMock()
    stream.read.side_effect = read
    detector.stream = stream
    return stream


def run(detector: AudioDetector) -> None:
    with patch.object(detector, "setup"):
        detector.start()


def mock(obj: Any) -> MagicMock:
    return cast(MagicMock, obj)


def logged(logger_method: Any) -> list[str]:
    return [c.args[0] for c in mock(logger_method).call_args_list]


class TestAudioDetectorLifecycle:
    def test_initialization(
        self,
        detector: AudioDetector,
        config: Config,
        recorders: list[BaseRecorder],
        notifiers: list[BaseNotifier],
    ) -> None:
        assert detector.config == config
        assert detector.recorders == recorders
        assert detector.notifiers == notifiers
        assert detector._is_running is False
        assert detector.stream is None
        assert detector.audio is None
        assert isinstance(detector.rms_processor, RMSProcessor)
        assert detector.detection_buffer == []
        assert detector.pre_buffer == []
        assert detector.last_detection_time == 0

    def test_setup_opens_the_input_stream_with_the_config(
        self, detector: AudioDetector, config: Config
    ) -> None:
        config.format = 8
        config.channels = 2
        config.rate = 16000
        config.chunk_size = 512

        with patch("pyaudio.PyAudio") as pyaudio_class:
            detector.setup()

        audio = pyaudio_class.return_value
        audio.open.assert_called_once_with(
            format=8,
            channels=2,
            rate=16000,
            input=True,
            frames_per_buffer=512,
        )
        assert detector.audio is audio
        assert detector.stream is audio.open.return_value

    def test_cleanup_releases_the_audio_device(
        self, detector: AudioDetector
    ) -> None:
        stream = detector.stream = MagicMock()
        audio = detector.audio = MagicMock()
        detector._is_running = True

        detector.cleanup()

        assert detector._is_running is False
        stream.stop_stream.assert_called_once_with()
        stream.close.assert_called_once_with()
        audio.terminate.assert_called_once_with()

    def test_stop_ends_the_loop(self, detector: AudioDetector) -> None:
        detector._is_running = True
        detector.stop()
        assert detector._is_running is False


class TestAudioDetectorListening:
    def test_start_announces_listening_and_stopping(
        self, detector: AudioDetector, config: Config
    ) -> None:
        feed(detector, [])

        run(detector)

        assert logged(config.logger.info) == [
            "Listening for loud noises...",
            "Stopping audio detection",
        ]
        assert detector._is_running is False

    def test_start_sets_up_the_device_and_cleans_it_up(
        self, detector: AudioDetector
    ) -> None:
        feed(detector, [])

        with (
            patch.object(detector, "setup") as setup,
            patch.object(detector, "cleanup") as cleanup,
        ):
            detector.start()

        setup.assert_called_once_with()
        cleanup.assert_called_once_with()

    def test_chunks_are_read_without_raising_on_overflow(
        self, detector: AudioDetector
    ) -> None:
        stream = feed(detector, [QUIET])

        run(detector)

        assert stream.read.call_args_list[0] == call(
            1024, exception_on_overflow=False
        )

    def test_pre_buffer_keeps_only_the_latest_second_of_chunks(
        self, detector: AudioDetector, config: Config
    ) -> None:
        config.pre_buffer_seconds = 2
        config.rate = 4
        config.chunk_size = 2
        chunks = [bytes([i, 0, 0, 0]) for i in range(1, 7)]
        feed(detector, chunks)

        run(detector)

        assert detector.pre_buffer == chunks[-4:]

    def test_a_loud_chunk_triggers_a_detection_with_its_level(
        self, detector: AudioDetector
    ) -> None:
        feed(detector, [QUIET, LOUD])

        with patch.object(detector, "_handle_detection") as handle:
            run(detector)

        handle.assert_called_once_with(pytest.approx(0.610, abs=1e-3), LOUD)

    def test_no_chunks_are_read_without_a_stream(
        self, detector: AudioDetector
    ) -> None:
        detector.stream = None

        def stop_after_the_first_chunk(data: bytes) -> float:
            detector.stop()
            return 0.0

        with patch.object(
            detector.rms_processor, "calculate", stop_after_the_first_chunk
        ):
            run(detector)

        assert detector.pre_buffer == [b""]

    def test_verbose_shows_the_live_level_and_breaks_the_line_after(
        self, detector: AudioDetector, config: Config
    ) -> None:
        config.verbose = True
        feed(detector, [QUIET, LOUD])

        with (
            patch("builtins.print") as printed,
            patch.object(detector, "_handle_detection"),
        ):
            run(detector)

        assert printed.call_args_list == [
            call("Current RMS: 0.000", end="\r", flush=True),
            call("Current RMS: 0.610", end="\r", flush=True),
            call(),
            call(),
        ]

    def test_quiet_mode_prints_nothing(
        self,
        detector: AudioDetector,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        feed(detector, [QUIET, LOUD])

        with patch.object(detector, "_handle_detection"):
            run(detector)

        assert capsys.readouterr().out == ""


class TestShouldDetect:
    @pytest.fixture(autouse=True)
    def frozen_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(audio_detector.time, "time", lambda: 1000.0)

    @pytest.mark.parametrize(
        "rms,seconds_since_last,expected",
        [
            (0.19, 10, False),
            (0.2, 10, True),
            (0.3, 1, False),
            (0.3, 2, True),
            (0.3, 3, True),
        ],
    )
    def test_threshold_and_cooldown_boundaries(
        self,
        detector: AudioDetector,
        rms: float,
        seconds_since_last: int,
        expected: bool,
    ) -> None:
        detector.last_detection_time = 1000 - seconds_since_last

        assert detector._should_detect(rms) is expected


class TestHandleDetection:
    @pytest.fixture
    def small_chunks(self, config: Config) -> None:
        config.rate = 4
        config.chunk_size = 2
        config.seconds_to_record = 3

    @pytest.mark.usefixtures("small_chunks")
    def test_records_pre_buffer_trigger_and_the_rest_of_the_clip(
        self, detector: AudioDetector
    ) -> None:
        stream = detector.stream = MagicMock()
        stream.read.side_effect = [b"r1", b"r2", b"r3", b"unused"]
        detector.pre_buffer = [b"p1", b"p2"]
        detector._is_running = True

        with patch.object(detector, "_save_and_notify") as save_and_notify:
            detector._handle_detection(0.3, b"trigger")

        assert detector.detection_buffer == [
            b"p1",
            b"p2",
            b"trigger",
            b"r1",
            b"r2",
            b"r3",
        ]
        assert (
            stream.read.call_args_list
            == [call(2, exception_on_overflow=False)] * 3
        )
        save_and_notify.assert_called_once_with(0.3, ANY)

    @pytest.mark.usefixtures("small_chunks")
    def test_stops_recording_when_the_detector_is_stopped(
        self, detector: AudioDetector
    ) -> None:
        stream = detector.stream = MagicMock()
        detector._is_running = True

        def read(*args: Any, **kwargs: Any) -> bytes:
            detector.stop()
            return b"r"

        stream.read.side_effect = read

        with patch.object(detector, "_save_and_notify"):
            detector._handle_detection(0.3, b"trigger")

        assert detector.detection_buffer == [b"trigger", b"r"]
        assert stream.read.call_count == 1

    @pytest.mark.usefixtures("small_chunks")
    def test_without_a_stream_the_clip_is_padded_with_empty_chunks(
        self, detector: AudioDetector
    ) -> None:
        detector.stream = None
        detector._is_running = True
        detector.pre_buffer = [b"p1"]

        with patch.object(detector, "_save_and_notify"):
            detector._handle_detection(0.3, b"trigger")

        assert detector.detection_buffer == [
            b"p1",
            b"trigger",
            b"",
            b"",
            b"",
            b"",
        ]

    def test_the_detection_is_logged_dated_and_handed_over(
        self,
        detector: AudioDetector,
        config: Config,
        recorders: list[BaseRecorder],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class FrozenDatetime(audio_detector.datetime):
            @classmethod
            def now(cls, tz: Any = None) -> "FrozenDatetime":
                return cls(2023, 5, 25, 12, 34, 56)

        monkeypatch.setattr(audio_detector, "datetime", FrozenDatetime)
        monkeypatch.setattr(audio_detector.time, "time", lambda: 1000.7)
        detector._is_running = False

        detector._handle_detection(0.3, b"trigger")

        assert detector.last_detection_time == 1000
        assert logged(config.logger.info)[0] == (
            "Loud noise detected! (RMS amplitude: 0.300)"
        )
        mock(recorders[0].save).assert_called_once_with(
            [b"trigger"], config, "20230525_123456", 0.3
        )


class TestSaveAndNotify:
    @pytest.fixture(autouse=True)
    def buffer(self, detector: AudioDetector) -> None:
        detector.detection_buffer = [b"\x00" * 4]

    def test_every_recorder_saves_and_every_notifier_gets_the_recordings(
        self, detector: AudioDetector, config: Config
    ) -> None:
        first = make_recorder({"path": "/a.wav", "temporary": False})
        second = make_recorder({"path": "/b.wav", "temporary": False})
        notifiers = [make_notifier(True), make_notifier(False)]
        detector.recorders = [first, second]
        detector.notifiers = notifiers

        detector._save_and_notify(0.3, "ts")

        for recorder in (first, second):
            recorder.save.assert_called_once_with(
                detector.detection_buffer, config, "ts", 0.3
            )
        recordings = [
            {"path": "/a.wav", "temporary": False},
            {"path": "/b.wav", "temporary": False},
        ]
        for notifier in notifiers:
            notifier.notify.assert_called_once_with(
                recordings, "ts", 0.3, config
            )

    def test_a_delivered_notification_is_logged(
        self, detector: AudioDetector, config: Config
    ) -> None:
        detector._save_and_notify(0.3, "ts")

        assert logged(config.logger.info) == ["Notification sent successfully"]

    def test_an_undelivered_notification_is_not_announced(
        self, detector: AudioDetector, config: Config
    ) -> None:
        detector.notifiers = [make_notifier(False)]

        detector._save_and_notify(0.3, "ts")

        mock(config.logger.info).assert_not_called()

    def test_a_recorder_failure_stops_before_notifying(
        self, detector: AudioDetector
    ) -> None:
        mock(detector.recorders[0]).save.side_effect = Exception("disk full")

        with pytest.raises(Exception, match="disk full"):
            detector._save_and_notify(0.3, "ts")

        mock(detector.notifiers[0]).notify.assert_not_called()

    def test_a_failing_notifier_is_logged_and_the_next_one_still_runs(
        self, detector: AudioDetector, config: Config
    ) -> None:
        working = make_notifier(True)
        detector.notifiers = [make_notifier(Exception("boom")), working]

        detector._save_and_notify(0.3, "ts")

        assert logged(config.logger.error) == [
            "Error sending notification (MagicMock): boom"
        ]
        working.notify.assert_called_once()


class TestRecordingCleanup:
    @pytest.fixture(autouse=True)
    def delete_after_sending(
        self, detector: AudioDetector, config: Config
    ) -> None:
        config.keep_files = False
        detector.detection_buffer = [b"\x00" * 4]

    def test_keep_files_leaves_every_recording_alone(
        self, detector: AudioDetector, config: Config
    ) -> None:
        config.keep_files = True

        detector._save_and_notify(0.3, "ts")

        mock(detector.recorders[0]).remove_file.assert_not_called()

    def test_a_delivered_recording_is_removed(
        self, detector: AudioDetector, config: Config
    ) -> None:
        detector._save_and_notify(0.3, "ts")

        mock(detector.recorders[0]).remove_file.assert_called_once_with(
            "/tmp/test.wav", config
        )

    def test_one_delivering_notifier_is_enough_to_remove(
        self, detector: AudioDetector
    ) -> None:
        detector.notifiers = [
            make_notifier(Exception("boom")),
            make_notifier(),
        ]

        detector._save_and_notify(0.3, "ts")

        mock(detector.recorders[0]).remove_file.assert_called_once()

    def test_without_notifiers_recordings_are_removed(
        self, detector: AudioDetector
    ) -> None:
        detector.notifiers = []

        detector._save_and_notify(0.3, "ts")

        mock(detector.recorders[0]).remove_file.assert_called_once()

    @pytest.mark.parametrize(
        "outcomes",
        [[False], [Exception("boom")], [False, Exception("boom")]],
    )
    def test_recordings_nobody_received_are_kept_and_reported(
        self,
        detector: AudioDetector,
        config: Config,
        outcomes: list[bool | Exception],
    ) -> None:
        detector.recorders = [
            make_recorder({"path": "/a.wav", "temporary": True}),
            make_recorder({"path": "/b.wav", "temporary": True}),
        ]
        detector.notifiers = [make_notifier(o) for o in outcomes]

        detector._save_and_notify(0.3, "ts")

        for recorder in detector.recorders:
            recorder.remove_file.assert_not_called()
        assert logged(config.logger.warning) == [
            "No notification got through; recording kept: /a.wav",
            "No notification got through; recording kept: /b.wav",
        ]

    def test_permanent_recordings_are_skipped_not_the_rest(
        self, detector: AudioDetector, config: Config
    ) -> None:
        keeper = make_recorder({"path": "/keep.wav", "temporary": False})
        temp = make_recorder({"path": "/temp.wav", "temporary": True})
        detector.recorders = [keeper, temp]

        detector._save_and_notify(0.3, "ts")

        keeper.remove_file.assert_called_once_with("/temp.wav", config)
        temp.remove_file.assert_not_called()

    @pytest.mark.parametrize("path", ["", None])
    def test_recordings_without_a_path_are_skipped(
        self, detector: AudioDetector, path: str | None
    ) -> None:
        detector.recorders = [make_recorder({"path": path, "temporary": True})]

        detector._save_and_notify(0.3, "ts")

        mock(detector.recorders[0]).remove_file.assert_not_called()

    def test_each_recording_is_removed_by_the_first_recorder_that_can(
        self, detector: AudioDetector, config: Config
    ) -> None:
        first = make_recorder({"path": "/a.wav", "temporary": True})
        second = make_recorder({"path": "/b.wav", "temporary": True})
        first.remove_file.side_effect = [False, True]
        detector.recorders = [first, second]

        detector._save_and_notify(0.3, "ts")

        assert first.remove_file.call_args_list == [
            call("/a.wav", config),
            call("/b.wav", config),
        ]
        second.remove_file.assert_called_once_with("/a.wav", config)


class TestAudioDetectorBenchmarks:
    def test_benchmark_should_detect(
        self,
        detector: AudioDetector,
        benchmark: BenchmarkFixture,
    ) -> None:
        detector.config.threshold = 0.2
        detector.last_detection_time = int(time.time()) - 10

        def run_should_detect() -> None:
            detector._should_detect(0.3)
            detector._should_detect(0.1)
            old_time = detector.last_detection_time
            detector.last_detection_time = int(time.time())
            detector._should_detect(0.3)
            detector.last_detection_time = old_time

        benchmark(run_should_detect)

    def test_benchmark_handle_detection(
        self,
        detector: AudioDetector,
        recorders: list[BaseRecorder],
        notifiers: list[BaseNotifier],
        benchmark: BenchmarkFixture,
    ) -> None:
        detector.stream = MagicMock()
        read_mock = MagicMock(return_value=b"\x00" * 1024)
        detector.stream.read = read_mock
        detector.pre_buffer = [b"\x01" * 1024, b"\x02" * 1024]

        save_notify_mock = MagicMock()
        with patch.object(detector, "_save_and_notify", save_notify_mock):

            def run_handle_detection() -> None:
                detector.detection_buffer = []
                detector._handle_detection(0.3, b"\x03" * 1024)

            benchmark(run_handle_detection)

    def test_benchmark_save_and_notify(
        self,
        detector: AudioDetector,
        recorders: list[BaseRecorder],
        notifiers: list[BaseNotifier],
        benchmark: BenchmarkFixture,
    ) -> None:
        detector.detection_buffer = [b"\x00" * 1024 for _ in range(10)]

        for recorder in recorders:
            save_mock = MagicMock()
            save_mock.return_value = {
                "path": "/tmp/test.wav",
                "temporary": True,
            }
            with patch.object(recorder, "save", save_mock):
                for notifier in notifiers:
                    notify_mock = MagicMock()
                    notify_mock.return_value = True
                    with patch.object(notifier, "notify", notify_mock):

                        def run_save_and_notify() -> None:
                            detector.detection_buffer = [
                                b"\x00" * 1024 for _ in range(10)
                            ]
                            detector._save_and_notify(0.4, "20230525_123456")

                        benchmark(run_save_and_notify)

    def test_benchmark_rms_calculation(
        self,
        detector: AudioDetector,
        benchmark: BenchmarkFixture,
    ) -> None:
        audio_data = b"\x00\x10" * 512

        def run_rms_calculation() -> None:
            detector.rms_processor.calculate(audio_data)

        benchmark(run_rms_calculation)
