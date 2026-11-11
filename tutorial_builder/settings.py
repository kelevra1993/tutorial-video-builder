"""
Paths and defaults of a tutorial build, shared by every step of tutorial_builder: the project being built (the
tutorials folder of a repository, described by its tutorial_project.yaml), where the videos are written, where the
downloaded models, the narration of every sentence and the figures are cached between builds, where the real runs read
by the figure scripts live, which Python runs those scripts (the environment of the repository) and which Chrome
captures the HTML scenes. Every default comes from the project file and can be changed by an environment variable or by
an argument of build_tutorials.py, so that a later build on another machine only changes the settings, not the code.
"""

import os
import shutil

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from tutorial_builder.figure_context import DEFAULT_THREAD_COUNT, THREADS_VARIABLE

# Folders of the builder itself, found from this file: the HTML engine of the diagrams (diagram.html and common/)
PACKAGE_FOLDER = Path(__file__).resolve().parent
BUILDER_ANIMATIONS_FOLDER = PACKAGE_FOLDER / "animations"

# Project file of a repository, in its tutorials folder, and its keys
PROJECT_FILE_NAME = "tutorial_project.yaml"
PROJECT_REQUIRED_KEYS = ["name", "repository_root", "terminal_title", "figures_module", "output_folder", "cache_folder",
                         "experiments_folder", "repository_python"]

# Environment variables overriding the project file for the build folders and programs
PROJECT_VARIABLE = "TUTORIAL_BUILDER_PROJECT"
OUTPUT_FOLDER_VARIABLE = "TUTORIAL_BUILDER_OUTPUT"
CACHE_FOLDER_VARIABLE = "TUTORIAL_BUILDER_CACHE"
EXPERIMENTS_FOLDER_VARIABLE = "TUTORIAL_BUILDER_EXPERIMENTS"
REPOSITORY_PYTHON_VARIABLE = "TUTORIAL_BUILDER_REPOSITORY_PYTHON"
CHROME_VARIABLE = "TUTORIAL_BUILDER_CHROME"

# Chrome executables tried in this order when none is given, the bundled Chromium of Playwright being the last resort
CHROME_CANDIDATES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]

# Lowest CPU priority of the build, so that the trainings keep the machine; --threads raises the threads of the
# synthesis, the transcription, the encoding and the figure scripts when the machine is free
PROCESS_NICENESS = 19


@dataclass(frozen=True)
class BuildSettings:
    """
    Project, folders and programs of one tutorial build, given to every step of the builder.

    Attributes:
        project_folder (Path): The tutorials folder of the repository, holding tutorial_project.yaml, storyboards/,
            animations/, figures/ and tutorial_sources.yaml.
        project_name (str): The name of the project, shown on the index page.
        repository_root (Path): The repository whose code and configurations the storyboards quote.
        terminal_title (str): The title bar of the terminal windows drawn by the terminal scenes.
        figures_module (str): The module of the repository making the figures of one series, run with python -m.
        output_folder (Path): The folder receiving the video of every series, its subtitles, the verification report and
            the index.
        cache_folder (Path): The folder keeping the downloaded models, the narration of every sentence, the figures and
            the videos of the chapters joined into the series videos.
        experiments_folder (Path): The folder of the real runs read by the figure scripts.
        repository_python (Path): The Python of the repository environment, running the figure scripts.
        chrome_executable (Optional[Path]): The Chrome capturing the HTML scenes, None for the Chromium of Playwright.
        thread_count (int): The threads of the synthesis, the transcription, the encoding and the figure scripts.
    """
    project_folder: Path
    project_name: str
    repository_root: Path
    terminal_title: str
    figures_module: str
    output_folder: Path
    cache_folder: Path
    experiments_folder: Path
    repository_python: Path
    chrome_executable: Optional[Path]
    thread_count: int

    @property
    def storyboards_folder(self) -> Path:
        """
        Gives the folder of the storyboards of the project: series.yaml and one numbered folder per series.

        Returns:
            Path: The storyboards folder.
        """
        return self.project_folder / "storyboards"

    @property
    def animations_folder(self) -> Path:
        """
        Gives the folder of the HTML pages of the project, served next to the diagram engine of the builder.

        Returns:
            Path: The animations folder of the project.
        """
        return self.project_folder / "animations"

    @property
    def sources_file(self) -> Path:
        """
        Gives the file naming the real runs and the repository files read by the figure scripts.

        Returns:
            Path: The tutorial_sources.yaml of the project.
        """
        return self.project_folder / "tutorial_sources.yaml"

    @property
    def model_folder(self) -> Path:
        """
        Gives the folder of the downloaded voice and speech recognition models.

        Returns:
            Path: The models folder of the cache.
        """
        return self.cache_folder / "models"

    @property
    def narration_folder(self) -> Path:
        """
        Gives the folder of the synthesized sentences, one WAV file per sentence, voice and pace.

        Returns:
            Path: The narration folder of the cache.
        """
        return self.cache_folder / "narration"

    @property
    def figures_folder(self) -> Path:
        """
        Gives the folder of the figures made by the figure scripts, one subfolder per series with its facts.json.

        Returns:
            Path: The figures folder of the cache.
        """
        return self.cache_folder / "figures"

    @property
    def chapter_videos_folder(self) -> Path:
        """
        Gives the folder of the chapter videos, one subfolder per series (01_foundations) with the MP4 file, SubRip
        subtitles and record of every chapter built, kept between builds so that the video of a series can be joined
        again after a build of some of its chapters only.

        Returns:
            Path: The chapter videos folder of the cache.
        """
        return self.cache_folder / "chapter_videos"

    @property
    def scene_segments_folder(self) -> Path:
        """
        Gives the folder of the scene cache: the video segment of every scene rendered, with its last frame and its
        record, named after the fingerprint of the scene, so that a chapter whose scene did not change reuses its
        segment instead of drawing its frames again.

        Returns:
            Path: The scene segments folder of the cache.
        """
        return self.cache_folder / "scene_segments"


def find_project_file(requested_path: Optional[str]) -> Path:
    """
    Finds the project file of the build: the requested file or folder, else the one of the environment variable, else
    tutorials/tutorial_project.yaml or tutorial_project.yaml under the current folder, so that a build launched from the
    root of a repository needs no argument.

    Args:
        requested_path (Optional[str]): The project file or its folder given on the command line, or None.

    Returns:
        Path: The project file.

    Raises:
        FileNotFoundError: If no project file is found.
    """
    requested_path = requested_path or os.environ.get(PROJECT_VARIABLE)
    candidate_paths = [Path(requested_path).expanduser()] if requested_path else [Path.cwd() / "tutorials", Path.cwd()]
    for candidate_path in candidate_paths:
        project_file = candidate_path / PROJECT_FILE_NAME if candidate_path.is_dir() else candidate_path
        if project_file.is_file():
            return project_file.resolve()
    raise FileNotFoundError(f"No {PROJECT_FILE_NAME} found in {[str(path) for path in candidate_paths]}: give the "
                            f"project with --project or the environment variable {PROJECT_VARIABLE}.")


def load_project(project_file: Path) -> Dict[str, Any]:
    """
    Reads the project file of a repository, which tells the builder where the repository is, how its figures are made
    and where its videos, caches and runs live by default.

    Args:
        project_file (Path): The tutorial_project.yaml of the project.

    Returns:
        Dict[str, Any]: The keys of the project file.

    Raises:
        ValueError: If a key of PROJECT_REQUIRED_KEYS is missing.
    """
    project = yaml.safe_load(project_file.read_text(encoding="utf-8")) or {}
    missing_keys = [key for key in PROJECT_REQUIRED_KEYS if key not in project]
    if missing_keys:
        raise ValueError(f"{project_file}: missing keys {missing_keys}, expected {PROJECT_REQUIRED_KEYS}.")
    return project


def find_chrome_executable(requested_path: Optional[str]) -> Optional[Path]:
    """
    Finds the Chrome that captures the HTML scenes: the requested one, else the one of the environment variable, else
    the first Chrome or Chromium on the PATH, else None so that Playwright uses its own Chromium (installed with
    `playwright install chromium`).

    Args:
        requested_path (Optional[str]): The executable given on the command line, or None.

    Returns:
        Optional[Path]: The Chrome executable, or None for the Chromium of Playwright.

    Raises:
        FileNotFoundError: If a requested executable does not exist.
    """
    requested_path = requested_path or os.environ.get(CHROME_VARIABLE)
    if requested_path:
        executable_path = Path(requested_path).expanduser()
        if not executable_path.exists():
            raise FileNotFoundError(f"No Chrome executable at {executable_path} (argument --chrome-executable or "
                                    f"environment variable {CHROME_VARIABLE}).")
        return executable_path

    # First Chrome or Chromium found on the PATH
    for candidate_name in CHROME_CANDIDATES:
        candidate_path = shutil.which(candidate_name)
        if candidate_path is not None:
            return Path(candidate_path)
    return None


def create_build_settings(project_path: Optional[str], output_folder: Optional[str], cache_folder: Optional[str],
                          experiments_folder: Optional[str], repository_python: Optional[str],
                          chrome_executable: Optional[str], thread_count: Optional[int]) -> BuildSettings:
    """
    Gathers the settings of a build from the command line, the environment variables and the project file, in this
    order of priority; repository_root of the project file is relative to the file, experiments_folder and
    repository_python to the repository, output_folder and cache_folder start with ~ or are absolute.

    Args:
        project_path (Optional[str]): The project file or its folder given on the command line, or None.
        output_folder (Optional[str]): The output folder given on the command line, or None.
        cache_folder (Optional[str]): The cache folder given on the command line, or None.
        experiments_folder (Optional[str]): The experiments folder given on the command line, or None.
        repository_python (Optional[str]): The Python of the repository given on the command line, or None.
        chrome_executable (Optional[str]): The Chrome executable given on the command line, or None.
        thread_count (Optional[int]): The threads given on the command line, or None for TUTORIAL_BUILDER_THREADS or
            DEFAULT_THREAD_COUNT.

    Returns:
        BuildSettings: The settings of the build.

    Raises:
        ValueError: If the thread count is not a positive integer.
    """
    project_file = find_project_file(requested_path=project_path)
    project = load_project(project_file=project_file)
    repository_root = (project_file.parent / project["repository_root"]).resolve()

    # Threads from the argument, else the environment variable, else the default leaving the machine to the trainings
    resolved_thread_count = (thread_count if thread_count is not None else
                             int(os.environ.get(THREADS_VARIABLE) or DEFAULT_THREAD_COUNT))
    if resolved_thread_count < 1:
        raise ValueError(f"The thread count must be a positive integer (argument --threads or environment variable "
                         f"{THREADS_VARIABLE}), got {resolved_thread_count}.")

    # Every folder from its argument, else its environment variable, else the project file; a relative experiments
    # folder or repository Python is taken in the repository, an absolute one is kept as it is
    resolved_output_folder = Path(output_folder or os.environ.get(OUTPUT_FOLDER_VARIABLE) or
                                  project["output_folder"]).expanduser()
    resolved_cache_folder = Path(cache_folder or os.environ.get(CACHE_FOLDER_VARIABLE) or
                                 project["cache_folder"]).expanduser()
    resolved_experiments_folder = repository_root / Path(experiments_folder or
                                                         os.environ.get(EXPERIMENTS_FOLDER_VARIABLE) or
                                                         project["experiments_folder"]).expanduser()
    resolved_repository_python = repository_root / Path(repository_python or
                                                         os.environ.get(REPOSITORY_PYTHON_VARIABLE) or
                                                         project["repository_python"]).expanduser()
    return BuildSettings(project_folder=project_file.parent, project_name=project["name"],
                         repository_root=repository_root, terminal_title=project["terminal_title"],
                         figures_module=project["figures_module"], output_folder=resolved_output_folder,
                         cache_folder=resolved_cache_folder, experiments_folder=resolved_experiments_folder,
                         repository_python=resolved_repository_python,
                         chrome_executable=find_chrome_executable(requested_path=chrome_executable),
                         thread_count=resolved_thread_count)


def find_animation_file(relative_path: str, settings: BuildSettings) -> Path:
    """
    Finds a file of the animations: in the animations folder of the project first (its own pages), else in the one of
    the builder (diagram.html and the engine of common/), the two being served as one folder to Chrome.

    Args:
        relative_path (str): The path of the file inside the animations folders (diagram.html, 03_task/page.html).
        settings (BuildSettings): The settings of the build.

    Returns:
        Path: The file in the project, else in the builder, existing or not.
    """
    project_path = settings.animations_folder / relative_path
    return project_path if project_path.exists() else BUILDER_ANIMATIONS_FOLDER / relative_path
