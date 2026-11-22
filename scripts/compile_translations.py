"""Compile all Buzz interface catalogs, failing the build on invalid input."""

from pathlib import Path

import polib


def main():
    locale_dir = Path(__file__).resolve().parents[1] / "buzz" / "locale"
    for catalog in sorted(locale_dir.glob("*/LC_MESSAGES/buzz.po")):
        output = catalog.with_suffix(".mo")
        compiled = polib.pofile(str(catalog)).to_binary()
        if not output.exists() or output.read_bytes() != compiled:
            output.write_bytes(compiled)


if __name__ == "__main__":
    main()
