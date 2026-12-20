"""Qt adapters for cancellable media work outside the interface thread."""

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QThread, Signal

from media_engine import RenderCancelled


class Job(QThread):
    progress = Signal(int)
    note = Signal(str)  # Progress in words: an extension's work may report text (Signal(int) dropped it).
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, work: Callable, parent=None) -> None:
        super().__init__(parent)
        self.work = work
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def report(self, *values) -> None:
        """The ``progress`` a work function gets: a percentage, words, or both (``report(40, "Uploading...")``)."""
        for value in values:
            if isinstance(value, str):
                self.note.emit(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                self.progress.emit(int(value))

    def run(self) -> None:
        try:
            if self.cancel_event.is_set():
                raise RenderCancelled("Operation cancelled.")
            result = self.work(self.cancel_event, self.report)
        except (RenderCancelled, InterruptedError):
            self.cancelled.emit()
        except ValueError as error:
            # A refusal in plain words ("Reverse clips at 100% speed"): no traceback, as the command layer logs them
            # (architecture audit, 17 Nov 2026: 30 refusals filled the log as ERRORs with tracebacks).
            logging.getLogger("cutroom").info("Background job refused: %s", error)
            self.failed.emit(str(error) or type(error).__name__)
        except Exception as error:
            logging.getLogger("cutroom").exception("Background media job failed")
            self.failed.emit(str(error) or type(error).__name__)
        else:
            self.succeeded.emit(result)
