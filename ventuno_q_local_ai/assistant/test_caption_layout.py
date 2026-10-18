import random
import textwrap
import unittest

from PIL import Image, ImageChops

from caption_page import CaptionPage, COLUMNS, ROWS
import status_display as ui
from test_caption_page import patches


def snapshot(rows):
    return ('Active', '', '', rows)


class TwoLineTests(unittest.TestCase):
    def test_default_is_two_readable_rows(self):
        page = CaptionPage()
        self.assertEqual(page.visible, ['', ''])
        self.assertEqual(page.update('give every thought a little more room'),
                         ['give every thought a', 'little more room'])

    def test_upper_row_stays_fixed_until_lower_row_overflows(self):
        page = CaptionPage(columns=10)
        self.assertEqual(page.update('one two go'), ['one two go', ''])
        self.assertEqual(page.update('one two go three'), ['one two go', 'three'])
        self.assertEqual(page.update('one two go three four'), ['one two go', 'three four'])
        self.assertEqual(page.update('one two go three four five'), ['three four', 'five'])

    def test_finalization_and_next_utterance_preserve_row_boundaries(self):
        page = CaptionPage(columns=10)
        before = page.update('one two go three')
        self.assertEqual(page.update('one two go three', True), before)
        self.assertEqual(page.update('four'), ['one two go', 'three four'])
        self.assertEqual(page.update('four', True), ['one two go', 'three four'])
        self.assertEqual(page.update('five'), ['three four', 'five'])

    def test_long_word_and_exact_boundary(self):
        page = CaptionPage()
        self.assertEqual(page.update('w' * COLUMNS), ['w' * COLUMNS, ''])
        self.assertEqual(page.update('w' * (COLUMNS + 1)), ['w' * COLUMNS, 'w'])
        self.assertEqual(page.update('w' * (2 * COLUMNS + 3)), ['w' * COLUMNS, 'www'])

    def test_correction_and_retraction_restore_committed_rows(self):
        page = CaptionPage(columns=10)
        committed = page.update('one two go three four', True, now=0)
        page.update('five', now=1)
        self.assertEqual(page.update('', now=1.1), committed)
        self.assertEqual(page.update('six', now=1.2), ['three four', 'six'])

    def test_four_second_expiry_and_late_final_clear_both_rows(self):
        page = CaptionPage()
        text = 'give every thought a little more room'
        self.assertTrue(all(page.update(text, now=0)))
        self.assertTrue(page.expire(4))
        self.assertEqual(page.visible, ['', ''])
        self.assertEqual(page.update(text, True, now=4.1), ['', ''])
        self.assertEqual(page.update('fresh words', now=5), ['fresh words', ''])

    def test_bounded_committed_projection_matches_full_history_including_long_words(self):
        # Retained whole wrapped rows must not reflow at utterance boundaries.
        # A raw 42-character suffix would fail this check by starting mid-row.
        rng = random.Random(27)
        for columns in (5, 10, 21):
            page = CaptionPage(columns=columns)
            history = ''
            for _ in range(100):
                text = ' '.join(chr(97 + rng.randrange(26)) * rng.randrange(1, 60)
                                for _ in range(rng.randrange(1, 5)))
                history = (history + ' ' + text).strip()
                expected = textwrap.wrap(history, width=columns, break_on_hyphens=False)[-ROWS:]
                expected += [''] * (ROWS - len(expected))
                partial = page.update(text, now=0)
                self.assertEqual(partial, expected)
                self.assertEqual(page.update(text, True, now=0), expected)
                self.assertLessEqual(len(page._committed), ROWS * columns + ROWS - 1)

    def test_invalid_row_count(self):
        for rows in (0, -1, 3):
            with self.assertRaises(ValueError):
                CaptionPage(rows=rows)


class DecoratedLayoutTests(unittest.TestCase):
    def test_second_row_append_does_not_repaint_first_or_ornaments(self):
        changes = patches(snapshot(['the upper line', 'one']),
                          snapshot(['the upper line', 'one two']))
        self.assertTrue(changes)
        self.assertTrue(all(y == ui.CAPTION_YS[1] for y, _ in changes))
        self.assertTrue(all(box[2] - box[0] <= 21 for _, box in changes))
        self.assertLess(sum((b[2] - b[0]) * (b[3] - b[1]) for _, b in changes), 1600)

    def test_wrap_does_not_animate_or_clear_whole_screen(self):
        page = CaptionPage(columns=10)
        before = snapshot(page.update('one two go three four'))
        after = snapshot(page.update('one two go three four five'))
        changes = patches(before, after)
        self.assertEqual(set(y for y, _ in changes), set(ui.CAPTION_YS))
        self.assertTrue(all(b[2] - b[0] <= 21 for _, b in changes))
        canvas = ui.preview(before)
        tiles = dict(ui.render_rows(after, True))
        for y, box in changes:
            canvas.paste(tiles[y].crop(box), (20 + box[0], y + box[1]))
        self.assertIsNone(ImageChops.difference(canvas, ui.preview(after)).getbbox())

    def test_idle_clear_preserves_every_pixel_outside_caption_tiles(self):
        before = ui.preview(snapshot(['give every thought a', 'little more room']))
        blank = ui.preview(snapshot(['', '']))
        difference = ImageChops.difference(before, blank)
        self.assertIsNotNone(difference.getbbox())
        for y in ui.CAPTION_YS:
            difference.paste((0, 0, 0), (20, y, 460, y + 52))
        self.assertIsNone(difference.getbbox())

    def test_ornaments_are_static_and_never_under_caption_tiles(self):
        base = ui.background(True)
        flat = Image.new('RGB', base.size, ui.BG)
        difference = ImageChops.difference(base, flat)
        self.assertIsNotNone(difference.getbbox())
        for y in ui.CAPTION_YS:
            self.assertIsNone(difference.crop((20, y, 460, y + 52)).getbbox())
        self.assertNotEqual(base.getpixel((10, 82)), flat.getpixel((10, 82)))
        self.assertNotEqual(base.getpixel((22, 273)), flat.getpixel((22, 273)))
        self.assertEqual(base.getpixel((33, 35)), (244, 241, 232))

    def test_preview_composite_keeps_header_emblem_on_state_change(self):
        active = ui.preview(snapshot(['caption', 'second row']))
        inactive = ui.preview(('Inactive', '', '', ['caption', 'second row']))
        self.assertIsNone(ImageChops.difference(active.crop((20, 20, 132, 52)),
                                              inactive.crop((20, 20, 132, 52))).getbbox())
        box = ImageChops.difference(active, inactive).getbbox()
        self.assertGreater(box[0], 350)
        self.assertLess(box[3], 52)


if __name__ == '__main__':
    unittest.main()
