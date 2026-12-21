"""PyInstaller entry point for the `recipes` admin tool."""

import sys

from recipes.cli import main

sys.exit(main())
