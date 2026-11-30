# Use the newest downloaded yt-dlp (if any) before anything imports the bundled one.
from . import updater as _updater

_updater.activate()
