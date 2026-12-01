"""Entry point used by PyInstaller for the packaged desktop app."""

import multiprocessing

if __name__ == "__main__":
    # Must run first: worker processes (spawn) re-execute this exe and must not open the GUI.
    multiprocessing.freeze_support()

from pavrelio.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
