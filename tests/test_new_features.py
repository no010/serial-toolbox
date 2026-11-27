"""会话录制、回放与接收辅助功能回归测试。"""

import csv
import json
import threading

import pytest
from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def test_session_recording_round_trip(tmp_path):
    from src.core.session_replay import SessionRecording

    recording = SessionRecording()
    recording.record(b"ignored", "RX")
    recording.start()
    recording.record(b"\x01\x02", "RX")
    recording.record(b"AT\r\n", "TX")
    recording.stop()
    recording.record(b"ignored", "RX")

    path = tmp_path / "session.json"
    recording.save(path)
    loaded = SessionRecording.load(path)

    assert len(loaded.frames) == 2
    assert loaded.frames[0].raw_data == b"\x01\x02"
    assert loaded.frames[1].raw_data == b"AT\r\n"
    assert loaded.frames[1].elapsed >= loaded.frames[0].elapsed
    assert loaded.duration == recording.duration


def test_session_recording_rejects_invalid_file(tmp_path):
    from src.core.session_replay import SessionRecording

    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"version": 2, "frames": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        SessionRecording.load(path)


def test_session_recording_save_during_capture(tmp_path):
    from src.core.session_replay import SessionRecording

    recording = SessionRecording()
    recording.start()

    def capture():
        for index in range(500):
            recording.record(bytes([index % 256]), "RX")

    writer = threading.Thread(target=capture)
    writer.start()
    path = tmp_path / "concurrent.json"
    for _ in range(20):
        recording.save(path)
    writer.join(timeout=2)

    loaded = SessionRecording.load(path)
    assert len(loaded.frames) == 500
    recording.stop()
    assert len(SessionRecording.load(path).frames) == 500


def test_replay_panel_emits_frames(qapp):
    from src.core.session_replay import RecordedFrame, SessionRecording
    from src.ui.replay_panel import ReplayPanel

    recording = SessionRecording(
        frames=[
            RecordedFrame(0.0, "RX", "01 02"),
            RecordedFrame(0.01, "TX", "41 54"),
        ]
    )
    panel = ReplayPanel(recording)
    replayed = []
    panel.frame_replayed.connect(lambda frame, direction: replayed.append((frame, direction)))

    panel._step_frame()
    panel._step_frame()
    assert [direction for _, direction in replayed] == ["RX", "TX"]
    assert replayed[0][0].raw_data == b"\x01\x02"
    panel.stop()


def test_csv_error_column_is_aligned(tmp_path):
    from src.core.data_exporter import DataExporter

    exporter = DataExporter()
    exporter.add_record("10:00:00", "RX", "Raw", b"\x01", {})
    exporter.add_record("10:00:01", "RX", "Modbus", b"\x02", {}, False, "CRC 错误")
    path = tmp_path / "out.csv"
    assert exporter.export_csv(str(path))

    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    assert len(rows[0]) == len(rows[1]) == len(rows[2])


def test_main_window_replay_export_and_receive_controls(qapp, tmp_path, monkeypatch):
    from src.core.config_manager import ConfigManager
    from src.ui.i18n import Language
    from src.ui.main_window import SerialToolboxMainWindow

    monkeypatch.setattr(ConfigManager, "CONFIG_FILE", str(tmp_path / "config.json"))
    window = SerialToolboxMainWindow()
    window._select_language(Language.ENGLISH)

    assert "Record/Replay" in window.bottom_tabs.tabText(1)
    assert window.search_input.placeholderText() == "Search received data..."
    assert window.replay_panel.i18n is window.i18n

    window.timestamp_check.setChecked(False)
    window.encoding_combo.setCurrentText("GBK")
    window.recorder.start()
    window.on_serial_data_received("中文".encode("gbk"))
    window.recorder.stop()

    assert "中文" in window.receive_text.toPlainText()
    assert window.exporter.get_stats()["count"] >= 1
    assert len(window.recorder.snapshot()) == 1

    window.receive_text.clear()
    window.replay_panel._step_frame()
    assert "[REPLAY RX]" in window.receive_text.toPlainText()

    window.pause_display_check.setChecked(True)
    window.on_serial_data_received(b"PAUSED")
    assert "PAUSED" not in window.receive_text.toPlainText()
    window.pause_display_check.setChecked(False)
    assert "PAUSED" in window.receive_text.toPlainText()

    window.receive_text.setPlainText("alpha ERROR omega")
    window.search_input.setText("ERROR")
    window.find_next()
    assert window.receive_text.textCursor().selectedText() == "ERROR"

    window.line_ending_combo.setCurrentIndex(1)
    window.save_config()
    assert window.app_config.receive_encoding == "GBK"
    assert window.app_config.line_ending == "CRLF"
    window.close()
