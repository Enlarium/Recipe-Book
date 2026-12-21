import sys

from recipes.cli import main

raise SystemExit(main(["import", *sys.argv[1:]]))
