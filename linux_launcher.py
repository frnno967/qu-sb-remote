"""Linux app-menu launcher for Qu-SB Remote: remove every old launcher, then create a fresh one.

    python3 linux_launcher.py              # install / repair (same as: python3 server.py --install-menu)
    python3 linux_launcher.py --remove     # remove all Qu-SB Remote launchers
"""
import ast
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_ID = 'qu-sb-remote-app'               # new launcher name, so the desktop can't reuse a cached old one
OLD_IDS = ['qu-sb-remote']                # launcher names used by earlier versions
DATA_HOME = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
APPS_DIR = DATA_HOME / 'applications'
DESKTOP_FILE = APPS_DIR / f'{APP_ID}.desktop'


def _quote(p):
    return '"' + str(p).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$') + '"'


def desktop_entry():
    return '\n'.join([
        '[Desktop Entry]', 'Type=Application', 'Name=Qu-SB Remote',
        'Comment=Remote control for Allen & Heath Qu-SB mixers',
        f'Exec={_quote(sys.executable)} {_quote(HERE / "server.py")}',
        f'Path={HERE}', f'Icon={HERE / "icon.svg"}',
        'Terminal=false', 'Categories=AudioVideo;Audio;', 'StartupNotify=false', ''])


def _desktop_dirs():
    dirs = [APPS_DIR, Path.home() / 'Desktop']
    try:  # the Desktop folder can have a translated name
        out = subprocess.run(['xdg-user-dir', 'DESKTOP'], capture_output=True, text=True, timeout=5).stdout.strip()
        if out: dirs.append(Path(out))
    except Exception:
        pass
    return list(dict.fromkeys(d for d in dirs if d.is_dir()))


def _is_ours(path):
    if path.stem == APP_ID or path.stem in OLD_IDS:
        return True
    try:
        text = path.read_text(errors='replace')
    except Exception:
        return False
    return 'Name=Qu-SB Remote' in text or ('qu-remote' in text and 'start.sh' in text)


def find_launchers():
    """Every Qu-SB Remote launcher this user has, in the app menu or on the desktop."""
    return [f for d in _desktop_dirs() for f in sorted(d.glob('*.desktop')) if _is_ours(f)]


def find_system_launchers():
    """Launchers installed system-wide (need sudo to remove). Only reported."""
    found = []
    for d in (Path('/usr/share/applications'), Path('/usr/local/share/applications')):
        if d.is_dir():
            found += [f for f in d.glob('*.desktop') if _is_ours(f)]
    return found


def _favorites(update=None):
    """Read (or rewrite with update(list) -> list) GNOME dock favourites. Returns the list or None."""
    try:
        cur = subprocess.run(['gsettings', 'get', 'org.gnome.shell', 'favorite-apps'],
                             capture_output=True, text=True, timeout=5)
        if cur.returncode: return None
        raw = cur.stdout.strip()
        favs = [] if raw.startswith('@as') else list(ast.literal_eval(raw))
        if update:
            new = update(favs)
            if new != favs:
                subprocess.run(['gsettings', 'set', 'org.gnome.shell', 'favorite-apps', str(new)],
                               capture_output=True, timeout=5)
            return new
        return favs
    except Exception:
        return None


def remove_all(say=print):
    removed = []
    for f in find_launchers():
        try:
            f.unlink(); removed.append(f); say(f'  removed  {f}')
        except Exception as e:
            say(f'  could not remove {f}: {e}')
    return removed


def _refresh():
    for cmd in (['update-desktop-database', str(APPS_DIR)],):
        try: subprocess.run(cmd, capture_output=True, timeout=10)
        except Exception: pass
    os.utime(APPS_DIR, None)   # nudge the desktop's file watcher


def install(say=print):
    say('Qu-SB Remote launcher')
    removed = remove_all(say)
    if not removed:
        say('  no earlier launchers found')
    APPS_DIR.mkdir(parents=True, exist_ok=True)
    DESKTOP_FILE.write_text(desktop_entry())
    DESKTOP_FILE.chmod(0o755)
    _refresh()
    say(f'  created  {DESKTOP_FILE}')
    say(f'           runs {HERE / "server.py"}')

    old_names = {f'{i}.desktop' for i in OLD_IDS}
    new_name = f'{APP_ID}.desktop'
    def swap(favs):   # keep a dock pin, pointing at the new launcher
        if not any(f in old_names for f in favs): return favs
        out = []
        for f in favs:
            g = new_name if f in old_names else f
            if g not in out: out.append(g)
        return out
    before = _favorites()
    after = _favorites(swap) if before is not None else None
    if before is not None and after != before:
        say('  moved your dock pin to the new launcher')

    for f in find_system_launchers():
        say(f'  NOTE: a system-wide copy exists: {f}\n        remove it with:  sudo rm "{f}"')
    say('Done. Find "Qu-SB Remote" in the app menu.')


def uninstall(say=print):
    removed = remove_all(say)
    old = {f'{i}.desktop' for i in OLD_IDS + [APP_ID]}
    _favorites(lambda favs: [f for f in favs if f not in old])
    _refresh()
    say(f'Removed {len(removed)} launcher(s).' if removed else 'No Qu-SB Remote launchers found.')


def needs_repair():
    """True if this user has a launcher and it isn't exactly the current one (moved folder, old version)."""
    found = find_launchers()
    if not found:
        return False
    try:
        return found != [DESKTOP_FILE] or DESKTOP_FILE.read_text() != desktop_entry()
    except Exception:
        return True


if __name__ == '__main__':
    if not sys.platform.startswith('linux'):
        sys.exit('The app-menu launcher is for Linux. On Windows or Mac, use the Start Qu Remote launcher in this folder.')
    uninstall() if '--remove' in sys.argv else install()
