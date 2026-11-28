#!/usr/bin/env python
"""Standalone CLI entry for the toolbox security report.

Thin shim: extends ``sys.path`` so ``galaxy.*`` resolves when the script is
invoked directly (no venv-installed galaxy package required), then delegates
to :func:`galaxy.tools.security_report.main`.

Installations using the ``galaxy-app`` package should prefer the
``galaxy-tool-security-report`` console script it installs.
"""

import sys
from pathlib import Path

galaxy_root = Path(__file__).parent.parent
sys.path.insert(0, str(galaxy_root / "lib"))

from galaxy.tools.security_report import main

if __name__ == "__main__":
    sys.exit(main())
