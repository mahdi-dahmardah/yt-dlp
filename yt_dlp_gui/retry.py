"""Interpret download failures for the nightly worker."""

import re
import socket


def failure_kind(error):
    message = error.casefold()
    if any(term in message for term in ('no space left on device', 'disk quota exceeded', 'disk full')):
        return 'disk'
    if any(term in message for term in ('permission denied', 'read-only file system')):
        return 'permission'
    if any(term in message for term in ('private video', 'sign in', 'login required', 'members-only', 'members only')) \
            or re.search(r'\bhttp(?: error)? 401\b', message):
        return 'account'
    if any(term in message for term in ('video has been removed', 'video unavailable', 'not available in your country')) \
            or re.search(r'\bhttp(?: error)? (?:404|410)\b', message):
        return 'unavailable'
    if 'unsupported url' in message or 'requested format is not available' in message:
        return 'settings'
    if any(term in message for term in (
        'timed out', 'timeout', 'connection reset', 'connection refused', 'connection aborted',
        'remote end closed', 'network is unreachable', 'no route to host', 'network is down',
        'name resolution', 'name or service not known', 'connection closed', 'unable to connect',
        'transport error', 'connection was closed', 'server disconnected', 'temporary failure in name',
    )):
        return 'network'
    return 'retry'


def internet_reachable():
    # Independent endpoints distinguish a general outage from one download server failing.
    for address in ('1.1.1.1', '8.8.8.8', '2606:4700:4700::1111'):
        try:
            with socket.create_connection((address, 443), timeout=1):
                return True
        except OSError:
            continue
    return False
