"""Stable two-line LCD captions; complete transcripts stay in the terminal."""
import textwrap
import time

IDLE_SECONDS = 4.0
ROWS = 2
COLUMNS = 21  # DejaVuSansMono-Bold 34px: 430px inside the 436px text area.


class CaptionPage:
    """Two equally readable rows; first stays fixed while the second fills.

    Commit only finalized utterances. Replace provisional hypotheses rather than
    appending them again. On a third wrapped row, retain the newest two whole
    rows, without animated scrolling. rows=1 retains the legacy clipped tape.
    """
    def __init__(self, columns=COLUMNS, rows=ROWS):
        if columns < 1 or rows not in (1, ROWS):
            raise ValueError('Caption width must be positive and rows must be 1 or 2')
        self.columns = columns
        self.rows = rows
        self.visible = [''] * rows
        self._committed = ''  # Only a bounded tail is needed for the LCD.
        self._open = False
        self._hypothesis = ''
        self._last_progress = None
        self._expired = False

    @property
    def deadline(self):
        if self._last_progress is None or not any(self.visible):
            return None
        return self._last_progress + IDLE_SECONDS

    def expire(self, now=None):
        """Clear only presentation/history once after four idle seconds."""
        now = time.monotonic() if now is None else now
        if self.deadline is None or now < self.deadline:
            return False
        self.visible = [''] * self.rows
        self._committed = ''
        self._last_progress = None
        self._expired = True
        # Keep the open hypothesis identity so a late identical final cannot
        # bring the just-cleared caption back. Never reset the ASR recognizer.
        return True

    def _project(self, text):
        if self.rows == 1:
            return [text[-self.columns:]]
        wrapped = textwrap.wrap(text, width=self.columns, break_long_words=True,
                                break_on_hyphens=False)
        visible = wrapped[-self.rows:]
        return visible + [''] * (self.rows - len(visible))

    def update(self, text, final=False, *, now=None):
        now = time.monotonic() if now is None else now
        self.expire(now)
        text = ' '.join(text.split())
        if not text:
            if final:
                # Keep the last visible caption, but do not commit uncertain text.
                self._open = False
                self._hypothesis = ''
            elif self._open and not self._expired:
                # A real retraction restores the finalized tail, not invented words.
                self.visible = self._project(self._committed)
                self._hypothesis = ''
            return self.visible.copy()
        if self._expired and self._open and text == self._hypothesis:
            if final:
                self._open = False
                self._hypothesis = ''
            return self.visible.copy()
        if not self._open or text != self._hypothesis:
            self._last_progress = now
            self._expired = False
        combined = self._committed + (' ' if self._committed else '') + text
        # Word boundaries stay put on ordinary appends. Only the filled last row
        # can advance the viewport; no reflowing a character tail on every word.
        self.visible = self._project(combined)
        self._open = not final
        self._hypothesis = '' if final else text
        if final:
            self._committed = ' '.join(line for line in self.visible if line)
        return self.visible.copy()
