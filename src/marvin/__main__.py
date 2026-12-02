import sys

from .runtime import main

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 - final user-visible startup diagnostic
        print(f"Marvin: {exc}", file=sys.stderr)
        sys.exit(1)
