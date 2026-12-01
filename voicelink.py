"""Launch the VoiceLink desktop app or generate an endpoint key."""
import argparse

from endpoint import create_key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--new-key", metavar="PATH", help="Create a new 32-byte endpoint key")
    args = parser.parse_args()
    if args.new_key:
        try:
            create_key(args.new_key)
        except OSError as error:
            parser.exit(1, f"VoiceLink could not create the key: {error}\n")
        return 0

    try:
        from desktop import main as run_desktop
    except ModuleNotFoundError as error:
        if error.name != "PySide6":
            raise
        parser.exit(1, "VoiceLink needs PySide6. Run: python -m pip install -r requirements.txt\n")
    return run_desktop()


if __name__ == "__main__":
    raise SystemExit(main())
