"""Assert that sensitive filenames are absent from the mounted Docker context."""

import os
import sys
from pathlib import Path

from sensitive_rules import risky_path


def fail(error: OSError) -> None:
    raise error


def main(root: Path) -> int:
    try:
        for directory, directories, files in os.walk(root, onerror=fail):
            relative = Path(directory).relative_to(root)
            if any(risky_path((relative / name).as_posix()) for name in directories + files):
                print("Docker context blocked: high-risk path", file=sys.stderr)
                return 1
    except OSError:
        print("Docker context sensitive data check could not complete.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
