"""Allow `python -m qencode_mcp` and the `qencode-mcp` entry point."""

from .server import run


def main() -> None:
    run()


if __name__ == "__main__":
    main()
