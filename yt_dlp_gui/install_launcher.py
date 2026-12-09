"""Install a per-user application launcher for the current Python environment."""

import os
import sys
from pathlib import Path


def desktop_quote(value):
    # Exec uses desktop-entry quoting, not shell quoting.
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%') + '"'


def install():
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    applications = data / 'applications'
    applications.mkdir(parents=True, exist_ok=True)
    icon = Path(__file__).with_name('icon.svg').resolve()
    launcher = applications / 'yt-dlp-desktop.desktop'
    launcher.write_text(
        '[Desktop Entry]\nType=Application\nName=Video Downloader\nName[fa]=دانلودر\n'
        'Comment=Download videos with yt-dlp\n'
        f'Exec={desktop_quote(sys.executable)} -m yt_dlp_gui\n'
        f'Icon={icon}\nTerminal=false\nCategories=Network;AudioVideo;\n', encoding='utf-8')
    return launcher


if __name__ == '__main__':
    print(install())
