import unittest

from yt_dlp import YoutubeDL
from yt_dlp.utils import ExtractorError
from yt_dlp_gui.formats import video_format


class TestDesktopQuality(unittest.TestCase):
    def select(self, height, video_formats):
        info = {
            'id': 'quality-test',
            'title': 'Quality selection test',
            'extractor': 'test',
            'extractor_key': 'Test',
            'formats': [*video_formats, {
                'format_id': 'audio', 'url': 'https://example.com/audio.m4a',
                'ext': 'm4a', 'vcodec': 'none', 'acodec': 'aac',
            }],
        }
        with YoutubeDL({'format': video_format(height), 'quiet': True}) as ydl:
            return ydl.process_ie_result(info, download=False)

    def videos(self, ext='mp4'):
        return [{
            'format_id': str(height), 'url': f'https://example.com/{height}.{ext}',
            'height': height, 'width': height * 16 // 9, 'ext': ext,
            'vcodec': 'h264' if ext == 'mp4' else 'vp9', 'acodec': 'none',
        } for height in (360, 720, 1080)]

    def test_automatic_selects_highest_resolution(self):
        self.assertEqual(self.select(None, self.videos())['height'], 1080)

    def test_resolution_limit_is_respected(self):
        for height in (360, 720, 1080):
            with self.subTest(height=height):
                self.assertEqual(self.select(height, self.videos())['height'], height)

    def test_unavailable_resolution_falls_back_downwards(self):
        self.assertEqual(self.select(480, self.videos())['height'], 360)

    def test_non_mp4_fallback_also_respects_limit(self):
        self.assertEqual(self.select(480, self.videos('webm'))['height'], 360)

    def test_combined_format_also_respects_limit(self):
        videos = self.videos()
        for video in videos:
            video['acodec'] = 'aac'
        self.assertEqual(self.select(480, videos)['height'], 360)

    def test_no_matching_quality_does_not_download_a_larger_video(self):
        with self.assertRaises(ExtractorError):
            self.select(144, self.videos())


if __name__ == '__main__':
    unittest.main()
