"""Non-blocking deterministic OLED animation frame rendering."""
from PySide6.QtCore import QObject, QRunnable, Signal
from fontstudio.core.screen_layout import render_animation_frame


class FrameSignals(QObject):
    rendered = Signal(int, int, object, str)


class AnimationFrameJob(QRunnable):
    def __init__(self, request_id, time_ms, project, result):
        super().__init__()
        self.request_id = request_id
        self.time_ms = time_ms
        self.project = project
        self.result = result
        self.signals = FrameSignals()

    def run(self):
        try:
            frame = render_animation_frame(self.project, self.result, self.time_ms)
            self.signals.rendered.emit(self.request_id, self.time_ms, frame, '')
        except Exception as error:
            self.signals.rendered.emit(self.request_id, self.time_ms, None,
                                       f'{type(error).__name__}: {error}')
