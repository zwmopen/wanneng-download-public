"""Compatibility alias forwarding ``workbench_store`` to ``toolbox_store``."""

import sys

from universal_downloader.web import toolbox_store as _impl

sys.modules[__name__] = _impl
