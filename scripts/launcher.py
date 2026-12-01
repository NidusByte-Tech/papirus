"""Entry point used by PyInstaller for the packaged desktop app."""

import multiprocessing

from pavrelio.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
