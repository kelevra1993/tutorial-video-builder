"""
Settings of a build as the figure scripts of a project see them. The figure scripts run in the environment of the
repository (with its PyTorch and its code), not in the one of the builder: make_series_figures of build_tutorials.py
puts this package on their import path and gives them, in environment variables, the repository root, the sources file
of the project and the thread count of the build, which this module reads. It only uses the standard library, so that
it imports in any environment; the palette and fonts of the frames are read from tutorial_builder.layout.
"""

import os

from pathlib import Path

# Environment variables set by make_series_figures for the figure scripts
REPOSITORY_ROOT_VARIABLE = "TUTORIAL_BUILDER_REPOSITORY_ROOT"
SOURCES_FILE_VARIABLE = "TUTORIAL_BUILDER_SOURCES_FILE"
THREADS_VARIABLE = "TUTORIAL_BUILDER_THREADS"

# Threads of the synthesis, the transcription, the encoding and the figure scripts when the build gives none, low so
# that the trainings keep the processors
DEFAULT_THREAD_COUNT = 4


def read_build_variable(variable_name: str) -> str:
    """
    Reads a variable the build gives to the figure scripts, stopping a figure script launched outside a build with a
    message saying how to launch it.

    Args:
        variable_name (str): The environment variable.

    Returns:
        str: Its value.

    Raises:
        KeyError: If the variable is not set.
    """
    if not os.environ.get(variable_name):
        raise KeyError(f"No {variable_name} in the environment: the figure scripts run through the tutorial builder "
                       f"(build-tutorials --figures-only --series <series>), which sets it.")
    return os.environ[variable_name]


def find_repository_root() -> Path:
    """
    Gives the repository of the project, whose files the figure scripts read.

    Returns:
        Path: The repository root.
    """
    return Path(read_build_variable(variable_name=REPOSITORY_ROOT_VARIABLE))


def find_sources_file() -> Path:
    """
    Gives the tutorial_sources.yaml of the project, naming the real runs and repository files of the figures.

    Returns:
        Path: The sources file.
    """
    return Path(read_build_variable(variable_name=SOURCES_FILE_VARIABLE))


def read_thread_count() -> int:
    """
    Gives the threads the figure scripts may use, those of the build (--threads), else DEFAULT_THREAD_COUNT.

    Returns:
        int: The thread count.
    """
    return int(os.environ.get(THREADS_VARIABLE) or DEFAULT_THREAD_COUNT)
