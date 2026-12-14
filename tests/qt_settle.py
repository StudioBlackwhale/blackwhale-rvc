"""Shared helper for timing-sensitive UI tests (not a test module)."""
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication


def settle_deferred_deletes():
    """Finish deletions queued by earlier tests before anything is timed.

    UI fixtures release their windows with deleteLater(). In a full run
    hundreds of main windows are still queued when a later test starts, and
    the first QTest.qWait() deletes them all at once. That can block the event
    loop for seconds, so a 100-1000 ms timer under test is delivered after the
    wait has already returned (measured: a 150 ms wait returned after 7.6 s
    with 40 queued windows). Running the deletions first keeps timed checks
    exact instead of loosening them.
    """
    for _ in range(2):  # Deleting a window can queue deletions of its own.
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QApplication.processEvents()
