import sys


def main() -> int:
    if "--self-check" in sys.argv[1:]:
        # Headless sanity check: no Tk import, no window.
        from .controller import TransferController, describe

        controller = TransferController()
        try:
            identity = controller.check_native()
        except (OSError, RuntimeError) as error:
            print(f"native self-check failed: {error}", file=sys.stderr)
            return 1
        print("controller ready:", describe(controller.snapshot))
        print("native engine:", identity)
        return 0
    from .app import main as run

    return run()


if __name__ == "__main__":
    sys.exit(main())
