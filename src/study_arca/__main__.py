"""``python -m study_arca`` 入口（与 console script ``sa`` 同源，P5.1 入口收敛）。"""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
