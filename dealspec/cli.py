"""Command-line interface for the DealSpec skeleton."""

import argparse
import sys

from dealspec import __version__

DESCRIPTION = (
    "DealSpec is a proposed local-first platform for checking approved venture "
    "financing terms against definitive agreements. This initial skeleton "
    "provides no legal or financial verification functionality."
)


def build_parser() -> argparse.ArgumentParser:
    """Build the parser for the currently supported CLI options."""
    parser = argparse.ArgumentParser(
        prog="python -m dealspec",
        description=DESCRIPTION,
        add_help=False,
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="show the version and exit",
    )
    parser.add_argument(
        "-h", "--help", action="store_true", help="show this help message and exit"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and show help when no options were provided."""
    parser = build_parser()
    arguments = sys.argv[1:] if argv is None else argv
    parsed_arguments = parser.parse_args(arguments)
    if parsed_arguments.help:
        parser.print_help()
    elif parsed_arguments.version:
        print(__version__)
    elif not arguments:
        parser.print_help()
    return 0
