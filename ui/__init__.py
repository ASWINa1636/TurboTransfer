__all__ = ["TurboTransferApp", "main"]


def __getattr__(name):
    # Import Tk lazily so headless checks (controller, self-check) work on
    # systems without a display or without tkinter installed.
    if name in __all__:
        from . import app

        return getattr(app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
