"""Release helpers for `release.yml`. Standard library only.

python scripts/release_check.py dist <dist folder> <version>
    The wheel and the sdist are there, have this version and carry the built UI.
python scripts/release_check.py notes <version>
    Prints the CHANGELOG.md section for the version, for the GitHub release.
"""

import re
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_INDEX = "stelle/server/static/index.html"


def check_dist(folder: Path, version: str) -> None:
    wheels = list(folder.glob(f"stelle-{version}-*.whl"))
    sdists = list(folder.glob(f"stelle-{version}.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        found = sorted(p.name for p in folder.iterdir())
        raise SystemExit(f"Expected one wheel and one sdist for {version} in {folder}: {found}")
    with zipfile.ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())
    assets = any(n.startswith("stelle/server/static/assets/") for n in names)
    if UI_INDEX not in names or not assets:
        raise SystemExit(f"{wheels[0].name} doesn't carry the built UI")
    with tarfile.open(sdists[0]) as sdist:
        members = sdist.getnames()
    if not any(m.endswith("src/" + UI_INDEX) for m in members):
        raise SystemExit(f"{sdists[0].name} doesn't carry the built UI")
    print(f"{wheels[0].name} and {sdists[0].name} carry the built UI")


def notes(version: str) -> str:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    pattern = rf"^## \[?{re.escape(version)}\]?[^\n]*\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, text, flags=re.MULTILINE | re.DOTALL)
    if match is None or not match.group(1).strip():
        raise SystemExit(f"CHANGELOG.md has no entry for {version}")
    return match.group(1).strip() + "\n"


def main() -> None:
    match sys.argv[1:]:
        case ["dist", folder, version]:
            check_dist(Path(folder), version)
        case ["notes", version]:
            sys.stdout.write(notes(version))
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
