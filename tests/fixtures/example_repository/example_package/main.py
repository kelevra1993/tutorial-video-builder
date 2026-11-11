"""
Entry point of the example package, named by the terminal command of the smoke storyboard: the reference check of the
builder tests looks this module up, it is never run.
"""

import argparse


def main() -> None:
    """
    Reads the configuration path given to the example training, the argument the terminal command of the smoke
    storyboard types.
    """
    parser = argparse.ArgumentParser(description="Example training of the fixture repository.")
    parser.add_argument("--configuration_path", required=True, help="Configuration of the example training.")
    print(parser.parse_args().configuration_path)


if __name__ == "__main__":
    main()
