"""Subtitle preferences and track selection shared by the desktop and worker."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


LANGUAGE_CODE = re.compile(r'[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*', re.ASCII)
LANGUAGE_NAMES = {
    'fa': 'فارسی', 'en': 'انگلیسی', 'ar': 'عربی', 'ps': 'پشتو', 'ur': 'اردو',
    'fr': 'فرانسوی', 'de': 'آلمانی', 'es': 'اسپانیایی', 'hi': 'هندی', 'tr': 'ترکی',
    'ru': 'روسی', 'zh': 'چینی', 'ja': 'جاپانی', 'ko': 'کوریایی', 'pt': 'پورتگالی',
}


def valid_language(code):
    return isinstance(code, str) and len(code) <= 40 and bool(LANGUAGE_CODE.fullmatch(code))


@dataclass(frozen=True)
class SubtitleOptions:
    languages: tuple[str, ...] = ()
    automatic: bool = False

    def __post_init__(self):
        if not all(valid_language(code) for code in self.languages):
            raise ValueError('Invalid subtitle language code')
        object.__setattr__(self, 'languages', tuple(sorted({code.lower() for code in self.languages})))
        if not self.languages:
            object.__setattr__(self, 'automatic', False)

    def serialize(self):
        return json.dumps({'languages': self.languages, 'automatic': self.automatic}, separators=(',', ':'))

    @classmethod
    def from_job(cls, job):
        return cls(**json.loads(job.get('subtitle_options') or '{}'))

    def path_for(self, video_path, language):
        video_path = Path(video_path)
        return video_path.with_name(f'{video_path.stem}.{language}.srt')


def text_tracks(info, field):
    """Drop chat, empty entries, and non-language metadata from a subtitle map."""
    return {
        code: [item for item in tracks if item.get('ext') not in ('json', 'live_chat')]
        for code, tracks in (info.get(field) or {}).items()
        if valid_language(code) and tracks and not code.lower().endswith('-orig')
    }


def automatic_tracks(info):
    """Group translated YouTube captions by the language the user will read."""
    grouped = {}
    priorities = {}
    for code, tracks in text_tracks(info, 'automatic_captions').items():
        if not tracks:
            continue
        language, priority = code, 0
        if '-' in code:
            params = parse_qs(urlsplit(tracks[0].get('url') or '').query)
            source = params.get('lang', [''])[0]
            target = params.get('tlang', [''])[0]
            if source and target.lower() == code.lower() and code.lower().endswith('-' + source.lower()):
                language = code[:-len(source) - 1]
                if not valid_language(language):
                    continue
                priority = 1 if source.lower() == 'en' else 2
        key = language.lower()
        if key not in priorities or priority < priorities[key]:
            grouped[key], priorities[key] = tracks, priority
    return grouped


def subtitle_catalog(info):
    """Return language codes and user-facing names without retaining track URLs."""
    available = {}
    for catalogue, automatic in ((automatic_tracks(info), True), (text_tracks(info, 'subtitles'), False)):
        for code, tracks in catalogue.items():
            if tracks:
                available[code.lower()] = (tracks[0].get('name', ''), automatic)
    return available


def selected_tracks(info, options):
    ready = text_tracks(info, 'subtitles')
    automatic = automatic_tracks(info) if options.automatic else {}
    selected = {}
    for language in options.languages:
        for catalogue in (ready, automatic):
            # An exact locale wins within one source. A ready track wins over
            # an automatic one even if the ready track is a regional variant.
            codes = sorted(catalogue, key=lambda code: (code.lower() != language, code))
            candidates = [code for code in codes if catalogue[code] and (
                code.lower() == language or ('-' not in language and code.lower().startswith(language + '-')))]
            if candidates:
                selected[language] = catalogue[candidates[0]]
                break
    return selected
