"""Install the scheduler as a user service, without administrator access."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

SERVICE_NAME = 'yt-dlp-night-scheduler.service'


def quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'


def service_text(queue_path):
    node = shutil.which('node')
    paths = [str(Path(sys.executable).parent), '/usr/local/bin', '/usr/bin', '/bin']
    if node:
        paths.insert(0, str(Path(node).parent))
    root = Path(__file__).resolve().parents[1]
    return (
        '[Unit]\nDescription=Nightly video download queue\n\n[Service]\nType=simple\n'
        f'ExecStart={quote(sys.executable)} -m yt_dlp_gui.scheduler --queue {quote(Path(queue_path).resolve())}\n'
        f'WorkingDirectory={str(root).replace("%", "%%")}\nEnvironment={quote("PATH=" + ":".join(paths))}\n'
        'Environment=PYTHONUNBUFFERED=1\nRestart=on-failure\nRestartSec=3\n'
        'TimeoutStopSec=5\nKillMode=control-group\n\n[Install]\nWantedBy=default.target\n'
    )


def install_user_service(queue_path):
    directory = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'systemd/user'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / SERVICE_NAME
    content = service_text(queue_path)
    changed = not path.exists() or path.read_text() != content
    if changed:
        temporary = path.with_suffix('.service.tmp')
        temporary.write_text(content, encoding='utf-8')
        temporary.replace(path)
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True, capture_output=True, timeout=20)
    subprocess.run(['systemctl', '--user', 'enable', '--now', SERVICE_NAME],
                   check=True, capture_output=True, timeout=20)
    if changed:
        subprocess.run(['systemctl', '--user', 'restart', SERVICE_NAME],
                       check=True, capture_output=True, timeout=20)
    return path
