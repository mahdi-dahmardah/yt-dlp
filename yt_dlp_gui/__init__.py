"""Desktop interface for the local yt-dlp installation."""


def main():
    from .app import main as run
    return run()
