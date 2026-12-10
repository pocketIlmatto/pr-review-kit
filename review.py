"""Entry point the action runs with `python3 -I`, which leaves this folder off sys.path: put it back first."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from prkit.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
