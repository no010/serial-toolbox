"""会话录制与回放面板。"""

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from src.core.session_replay import SessionRecording
from src.ui.i18n import I18nManager


class ReplayPanel(QWidget):
    frame_replayed = pyqtSignal(object, str)

    def __init__(self, recorder: SessionRecording, i18n: I18nManager | None = None):
        super().__init__()
        self.recorder = recorder
        self.i18n = i18n or I18nManager()
        self.playback_index = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._emit_current)
        self._init_ui()
        self.retranslate_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        record_row = QHBoxLayout()
        self.record_btn = QPushButton()
        self.record_btn.clicked.connect(self.toggle_recording)
        record_row.addWidget(self.record_btn)
        self.save_btn = QPushButton()
        self.save_btn.clicked.connect(self.save_recording)
        record_row.addWidget(self.save_btn)
        self.load_btn = QPushButton()
        self.load_btn.clicked.connect(self.load_recording)
        record_row.addWidget(self.load_btn)
        record_row.addStretch()
        layout.addLayout(record_row)

        playback_row = QHBoxLayout()
        self.play_btn = QPushButton()
        self.play_btn.clicked.connect(self.toggle_playback)
        playback_row.addWidget(self.play_btn)
        self.stop_btn = QPushButton()
        self.stop_btn.clicked.connect(self.stop_playback)
        playback_row.addWidget(self.stop_btn)
        self.step_btn = QPushButton()
        self.step_btn.clicked.connect(self._step_frame)
        playback_row.addWidget(self.step_btn)
        self.speed_label = QLabel()
        playback_row.addWidget(self.speed_label)
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.25x", "0.5x", "1x", "2x", "5x", "10x"])
        self.speed_combo.setCurrentText("1x")
        playback_row.addWidget(self.speed_combo)
        layout.addLayout(playback_row)

        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.valueChanged.connect(self._seek)
        layout.addWidget(self.position_slider)
        self.status_label = QLabel("0 / 0  |  0.000 s")
        layout.addWidget(self.status_label)

    def retranslate_ui(self):
        tr = self.i18n.tr
        self.record_btn.setText(
            tr("replay_stop_record" if self.recorder.enabled else "replay_start_record")
        )
        self.save_btn.setText(tr("replay_save"))
        self.load_btn.setText(tr("replay_load"))
        self.play_btn.setText(tr("replay_pause" if self.timer.isActive() else "replay_play"))
        self.stop_btn.setText(tr("replay_stop"))
        self.step_btn.setText(tr("replay_step"))
        self.speed_label.setText(tr("replay_speed"))

    def refresh_recording_state(self):
        recording = self.recorder.enabled
        self.record_btn.setText(
            self.i18n.tr("replay_stop_record" if recording else "replay_start_record")
        )
        self._refresh_position()

    def toggle_recording(self):
        if self.recorder.enabled:
            self.recorder.stop()
        else:
            self.recorder.start()
        self.refresh_recording_state()

    def save_recording(self):
        if not self.recorder.snapshot():
            return
        filepath, _ = QFileDialog.getSaveFileName(
            self,
            self.i18n.tr("replay_save_title"),
            "serial_session.json",
            self.i18n.tr("replay_session_filter"),
        )
        if filepath:
            try:
                self.recorder.save(filepath)
            except OSError as exc:
                QMessageBox.critical(self, self.i18n.tr("replay_save_failed"), str(exc))

    def load_recording(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, self.i18n.tr("replay_load_title"), "", self.i18n.tr("replay_session_filter")
        )
        if not filepath:
            return
        try:
            recording = SessionRecording.load(filepath)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.critical(self, self.i18n.tr("replay_load_failed"), str(exc))
            return
        self.stop_playback()
        self.recorder.replace_frames(recording.frames)
        self.playback_index = 0
        self.refresh_recording_state()

    def toggle_playback(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play_btn.setText(self.i18n.tr("replay_play"))
            return
        frames = self.recorder.snapshot()
        if not frames:
            return
        if self.playback_index >= len(frames):
            self.playback_index = 0
        self.play_btn.setText(self.i18n.tr("replay_pause"))
        self._schedule_current()

    def stop_playback(self):
        self.timer.stop()
        self.playback_index = 0
        self.play_btn.setText(self.i18n.tr("replay_play"))
        self._refresh_position()

    def _schedule_current(self):
        frames = self.recorder.snapshot()
        if self.playback_index >= len(frames):
            self.timer.stop()
            self.play_btn.setText(self.i18n.tr("replay_play"))
            self._refresh_position()
            return
        delay = 0
        if self.playback_index > 0:
            previous = frames[self.playback_index - 1].elapsed
            current = frames[self.playback_index].elapsed
            speed = float(self.speed_combo.currentText().rstrip("x"))
            delay = max(1, round((current - previous) * 1000 / speed))
        self.timer.start(delay)

    def _emit_current(self):
        frames = self.recorder.snapshot()
        if self.playback_index >= len(frames):
            self.stop_playback()
            return
        frame = frames[self.playback_index]
        self.frame_replayed.emit(frame, frame.direction)
        self.playback_index += 1
        if self.playback_index >= len(frames):
            self.timer.stop()
            self.play_btn.setText(self.i18n.tr("replay_play"))
            self._refresh_position()
        else:
            self._schedule_current()

    def _step_frame(self):
        self.timer.stop()
        self.play_btn.setText(self.i18n.tr("replay_play"))
        frames = self.recorder.snapshot()
        if self.playback_index >= len(frames):
            self.playback_index = 0
        if frames:
            frame = frames[self.playback_index]
            self.frame_replayed.emit(frame, frame.direction)
            self.playback_index += 1
            self._refresh_position()

    def _seek(self, value: int):
        if 0 <= value < len(self.recorder.snapshot()):
            self.playback_index = value
            self._refresh_position()
            if self.timer.isActive():
                self._schedule_current()

    def _refresh_position(self):
        frames = self.recorder.snapshot()
        count = len(frames)
        self.position_slider.blockSignals(True)
        self.position_slider.setRange(0, max(0, count - 1))
        self.position_slider.setValue(min(self.playback_index, max(0, count - 1)))
        self.position_slider.blockSignals(False)
        elapsed = frames[min(self.playback_index, count - 1)].elapsed if count else 0.0
        self.status_label.setText(f"{self.playback_index} / {count}  |  {elapsed:.3f} s")

    def stop(self):
        self.timer.stop()
