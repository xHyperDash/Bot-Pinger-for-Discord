"""Entry point for platforms that run ``python main.py`` from the repo root.

The real application lives in ``src/main.py``; this wrapper keeps the default
entry file expected by hosts such as Bot-Hosting.net while preserving the
``python -m src.main`` workflow locally.
"""

from src.main import main

if __name__ == "__main__":
    main()
