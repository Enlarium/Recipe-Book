# PyInstaller spec: builds two folders, dist/recipes/ and dist/recipes-server/, each
# holding its executable and its libraries (_internal/).
#
#     uv run --group build pyinstaller --noconfirm packaging/recipes.spec
#
# Both are folders rather than one-file executables, because a one-file executable
# unpacks itself (about 105 MB for `recipes`) into a temporary directory on every
# start: slow on a small machine's CPU and disk, and RAM if /tmp is a tmpfs. That
# matters for `recipes` too, since a timer runs `recipes backup rotate` twice a day.
# The server also leaves out what only the importer uses (openpyxl, python-docx,
# Pillow, the Claude SDK).
#
# Build the web interface first (cd frontend && npm run build): its output in
# src/recipes/api/static/build/ is bundled. packaging/build.sh does both, in Docker,
# for Alpine Linux (musl) on amd64.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
PKG = ROOT / "src" / "recipes"

if not (PKG / "api" / "static" / "build" / "index.html").exists():
    raise SystemExit("The web interface isn't built: run `npm ci && npm run build` in frontend/ first")

datas = [
    # The web interface (index.html + the esbuild output).
    (str(PKG / "api" / "static"), "recipes/api/static"),
    # Alembic loads env.py and the revisions from disk, so they ship as files.
    (str(PKG / "migrations"), "recipes/migrations"),
    *collect_data_files("docx"),  # python-docx's default templates
    *collect_data_files("anthropic"),
]
hiddenimports = [
    *collect_submodules("uvicorn"),
    *collect_submodules("recipes"),  # imported lazily by the CLI
    "sqlalchemy.dialects.postgresql.psycopg",
    "psycopg_binary",
    "psycopg_binary.pq",
    "psycopg_binary._psycopg",
    # Imported by the migration scripts, which PyInstaller doesn't analyse.
    "alembic.op",
    "sqlalchemy.dialects.postgresql",
]
excludes = ["tkinter", "pytest", "IPython"]
#: Only the importer (in `recipes`) uses these; the server never imports them.
server_excludes = ["recipes.importer", "openpyxl", "docx", "PIL", "anthropic", "lxml"]


def analysis(script, extra_excludes=()):
    return Analysis(
        [str(ROOT / "packaging" / script)],
        pathex=[str(ROOT / "src")],
        datas=[d for d in datas if not any(x in d[1] for x in extra_excludes)],
        hiddenimports=[h for h in hiddenimports if not h.startswith(tuple(extra_excludes))],
        excludes=[*excludes, *extra_excludes],
        noarchive=False,
        # Strip asserts (keeps docstrings, which FastAPI uses for the API description).
        optimize=1,
    )


def onedir(a, name):
    pyz = PYZ(a.pure)
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=True, strip=False, upx=False)
    return COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=name)


onedir(analysis("entry_recipes.py"), "recipes")
onedir(analysis("entry_server.py", server_excludes), "recipes-server")
