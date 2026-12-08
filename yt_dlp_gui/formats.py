QUALITY_HEIGHTS = (144, 240, 360, 480, 720, 1080, 1440, 2160)


def video_format(max_height=None):
    """Prefer MP4/M4A while applying the resolution limit to every fallback."""
    limit = f'[height<={max_height}]' if max_height is not None else ''
    return (
        f'bv*{limit}[ext=mp4]+ba[ext=m4a]/b{limit}[ext=mp4]/'
        f'bv*{limit}+ba/b{limit}'
    )
