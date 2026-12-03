"""Opening a sign-in link without putting it on a command line.

`webbrowser.open(url)` starts the browser with the URL as an argument, and on
Linux and macOS other users on the machine can read every process's
arguments. So the link goes into a file only you can read,
`.stelle/ui/open.html`, which sends the browser on to it, and the browser is
given that file's address instead. Jupyter does the same.
"""

import html
import webbrowser
from pathlib import Path

from stelle.core.private_files import write_private
from stelle.core.workspace import Workspace


def redirect_file(workspace: Workspace) -> Path:
    return workspace.state / "ui" / "open.html"


def open_link(workspace: Workspace, url: str) -> bool:
    """Open `url` in the browser through a private redirect file. False if no browser opened."""
    path = redirect_file(workspace)
    target = html.escape(url, quote=True)
    page = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="referrer" content="no-referrer">'
        f'<meta http-equiv="refresh" content="0;url={target}">'
        "<title>Opening Stelle</title></head>"
        f'<body><p><a href="{target}">Open Stelle</a></p></body></html>\n'
    )
    write_private(path, page.encode("utf-8"))
    return webbrowser.open(path.as_uri())
