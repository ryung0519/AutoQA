"""Runtime data belongs to the workspace, never site-packages."""
import os
from pathlib import Path

WORKSPACE = Path(os.environ.get("AUTOQA_WORKSPACE", Path.cwd())).expanduser().resolve()
