"""Generate synthetic, exact-size previews without importing the GPIO driver."""
from pathlib import Path

from caption_page import CaptionPage
from status_display import preview


def main():
    page = CaptionPage()
    page.update('give every thought', True)
    rows = page.update('a little more room')
    samples = {
        'assistant-preview.png': ('Active', '', '', rows),
        'caption-inactive-preview.png': ('Inactive', '', '', rows),
        'caption-overflow-preview.png': (
            'Active', '', '', page.update('a little more room so longer sentences stay readable')),
        'caption-idle-preview.png': ('Active', '', '', ['', '']),
    }
    for name, snapshot in samples.items():
        path = Path(__file__).resolve().parent / name
        preview(snapshot).save(path)
        print(path)


if __name__ == '__main__':
    main()
