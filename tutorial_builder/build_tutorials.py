"""
Entry point of the tutorial build (build-tutorials, run by the launcher of a project with the right environment),
rebuilding the tutorial videos of a project from its storyboards, its repository and its real runs, in six steps, each
stopping the build on a problem: the figures and facts of the runs made by the figure scripts of the project in the
repository environment, the reference check
of the storyboards against the repository and those facts (reference_check.py), the previews with their layout check
(previews.py), the chapter videos (video_encoding.py, in the cache, every scene reused from the scene cache while its
fingerprint does not change), the check of their narration by speech recognition (transcription_check.py), the join of
every chapter of every series built into the one video of the series (series_video.py), then the verification report
and the index page (index_page.py) of the output folder. Options select the series and chapters and stop after a step,
so that a storyboard can be edited and previewed in seconds; --check-drift says which scenes a build would render
again, and --prune-scene-cache deletes the scene segments no chapter uses any more.
"""

import argparse
import json
import os
import subprocess
import sys

from pathlib import Path
from typing import Any, Dict, List

import yaml

from tutorial_builder.index_page import format_duration, write_index_page
from tutorial_builder.model_files import ensure_model_files
from tutorial_builder.previews import render_storyboard_previews
from tutorial_builder.reference_check import check_storyboard_references
from tutorial_builder.scene_segments import prune_scene_segments
from tutorial_builder.series_video import find_missing_chapter_videos, join_series_video
from tutorial_builder.figure_context import REPOSITORY_ROOT_VARIABLE, SOURCES_FILE_VARIABLE, THREADS_VARIABLE
from tutorial_builder.settings import PACKAGE_FOLDER, PROCESS_NICENESS, BuildSettings, create_build_settings
from tutorial_builder.storyboard_loading import list_storyboards
from tutorial_builder.transcription_check import check_video_narration
from tutorial_builder.video_encoding import check_chapter_drift, format_chapter_drift, make_video

# Word error rate of the narration above which a chapter is flagged in the verification report
WORD_ERROR_RATE_WARNING = 0.05


def parse_arguments() -> argparse.Namespace:
    """
    Reads the options of the build from the command line.

    Returns:
        argparse.Namespace: The options.
    """
    parser = argparse.ArgumentParser(description="Rebuilds the narrated tutorial videos of a project.")
    parser.add_argument("--project", default=None,
                        help="tutorial_project.yaml of the project, or its folder (default TUTORIAL_BUILDER_PROJECT, "
                             "else tutorials/tutorial_project.yaml or tutorial_project.yaml of the current folder).")
    parser.add_argument("--series", nargs="+", default=None,
                        help="Series to build (names of the series.yaml of the storyboards), every series by default.")
    parser.add_argument("--chapters", nargs="+", type=int, default=None,
                        help="Chapters to build within the series, every chapter by default; the other chapters of "
                             "the series video are taken from the chapter videos of the cache.")
    parser.add_argument("--output-folder", default=None,
                        help="Folder receiving the series videos and the index page (default "
                             "TUTORIAL_BUILDER_OUTPUT, else output_folder of the project).")
    parser.add_argument("--cache-folder", default=None,
                        help="Folder of the models, narration, figures, previews and chapter videos (default "
                             "TUTORIAL_BUILDER_CACHE, else cache_folder of the project).")
    parser.add_argument("--experiments-folder", default=None,
                        help="Folder of the real runs read by the figures (default TUTORIAL_BUILDER_EXPERIMENTS, else "
                             "experiments_folder of the project, in the repository).")
    parser.add_argument("--repository-python", default=None,
                        help="Python of the repository environment running the figure scripts (default "
                             "TUTORIAL_BUILDER_REPOSITORY_PYTHON, else repository_python of the project).")
    parser.add_argument("--chrome-executable", default=None,
                        help="Chrome capturing the HTML scenes (default TUTORIAL_BUILDER_CHROME, else the first Chrome "
                             "on the PATH, else the Chromium of Playwright).")
    parser.add_argument("--threads", type=int, default=None,
                        help="Threads of the voice, the transcription, the encoding and the figure scripts (default "
                             "TUTORIAL_BUILDER_THREADS, else 4), raised when no training needs the processors.")
    parser.add_argument("--check-references", action="store_true",
                        help="Only check the references of the storyboards to the repository.")
    parser.add_argument("--figures-only", action="store_true", help="Stop after making the figures.")
    parser.add_argument("--previews-only", action="store_true", help="Stop after the previews and their layout check.")
    parser.add_argument("--skip-figures", action="store_true", help="Reuse the figures already in the cache.")
    parser.add_argument("--force-figures", action="store_true",
                        help="Make again the figures that the figure scripts would otherwise reuse.")
    parser.add_argument("--skip-transcription", action="store_true", help="Do not transcribe the narration back.")
    parser.add_argument("--allow-layout-problems", action="store_true",
                        help="Render the videos even when the previews list layout problems.")
    parser.add_argument("--check-drift", action="store_true",
                        help="Only say, after the figures (unless --skip-figures) and the reference check, which "
                             "chapters and scenes a build would render again and why, without rendering; exits with "
                             "0 whatever drifted.")
    parser.add_argument("--prune-scene-cache", action="store_true",
                        help="Only delete the scene segments of the cache that no chapter record uses any more, then "
                             "stop; run it between builds.")
    return parser.parse_args()


def collect_figure_series(storyboard_paths: List[Path]) -> List[str]:
    """
    Lists the figure series the selected storyboards use, in the order they are first named.

    Args:
        storyboard_paths (List[Path]): The storyboards of the build.

    Returns:
        List[str]: The names of the figure series.
    """
    figure_series = []
    for storyboard_path in storyboard_paths:
        for series_name in yaml.safe_load(storyboard_path.read_text(encoding="utf-8")).get("figures", []):
            if series_name not in figure_series:
                figure_series.append(series_name)
    return figure_series


def prepare_figure_import_folder(cache_folder: Path) -> Path:
    """
    Gives the folder put first on the import path of the figure scripts: it holds a link to this package only, so that
    the scripts, run in the environment of the repository, import tutorial_builder.layout (the palette and fonts of the
    frames) and tutorial_builder.figure_context without the rest of the environment of the builder.

    Args:
        cache_folder (Path): The cache folder of the build.

    Returns:
        Path: The folder holding the link tutorial_builder.

    Raises:
        FileExistsError: If the place of the link holds something else than a link.
    """
    import_folder = cache_folder / "figure_imports"
    import_folder.mkdir(parents=True, exist_ok=True)
    link_path = import_folder / "tutorial_builder"

    # A link left by a build with another installation of the builder is replaced
    if link_path.is_symlink() and link_path.resolve() != PACKAGE_FOLDER:
        link_path.unlink()
    if link_path.exists() and not link_path.is_symlink():
        raise FileExistsError(f"{link_path} is not a link to the builder: remove it, the build makes it again.")
    if not link_path.exists():
        link_path.symlink_to(target=PACKAGE_FOLDER, target_is_directory=True)
    return import_folder


def make_series_figures(figure_series: List[str], settings: BuildSettings, force: bool) -> None:
    """
    Makes the figures and facts of every figure series with the figures module of the project (figures_module of its
    project file), run as a module of the repository by the Python of its environment (PyTorch and the repository code
    being needed to read the runs and run their checkpoints), on the CPU and at the lowest priority.

    Args:
        figure_series (List[str]): The figure series to make.
        settings (BuildSettings): The settings of the build.
        force (bool): Whether the figure scripts make again the figures they would otherwise reuse.

    Raises:
        FileNotFoundError: If the Python of the repository environment does not exist.
        subprocess.CalledProcessError: If a figure script fails.
    """
    if not settings.repository_python.exists():
        raise FileNotFoundError(f"No Python of the repository environment at {settings.repository_python}: run "
                                f"`uv sync` in {settings.repository_root} or give --repository-python.")
    # The hints of transparent huge pages of numpy and PyTorch turned off: with the memory fragmented by the trainings,
    # every large allocation stalled in the kernel (a 16-image CPU inference took 124 s instead of 1.6 s); the
    # repository, the sources file and the thread count reach the figure scripts through figure_context
    import_path = os.pathsep.join([str(prepare_figure_import_folder(cache_folder=settings.cache_folder))] +
                                  ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))
    environment = {**os.environ, "CUDA_VISIBLE_DEVICES": "", "NUMPY_MADVISE_HUGEPAGE": "0",
                   "THP_MEM_ALLOC_ENABLE": "0", "PYTHONPATH": import_path,
                   REPOSITORY_ROOT_VARIABLE: str(settings.repository_root),
                   SOURCES_FILE_VARIABLE: str(settings.sources_file), THREADS_VARIABLE: str(settings.thread_count)}
    for series_name in figure_series:
        print(f"Making the figures of {series_name}")
        command = [str(settings.repository_python), "-m", settings.figures_module, "--series", series_name,
                   "--output-folder", str(settings.figures_folder / series_name), "--experiments-folder",
                   str(settings.experiments_folder)] + (["--force"] if force else [])
        subprocess.run(args=command, cwd=settings.repository_root, env=environment, check=True)


def write_verification_report(records: List[Dict[str, Any]], series_records: List[Dict[str, Any]],
                              layout_problems: List[str], output_folder: Path) -> Path:
    """
    Writes the verification report of the build next to the videos: the video of every series joined, then every
    chapter built with its duration, the counts of its cached and synthesized sentences, its scenes reused from the
    scene cache with the rendering time saved, and the check of its narration (made per chapter), flagged above
    WORD_ERROR_RATE_WARNING; the scenes rendered again with the reasons of the drift check, and the layout problems
    accepted by --allow-layout-problems.

    Args:
        records (List[Dict[str, Any]]): The records of the chapters built.
        series_records (List[Dict[str, Any]]): The records of the series videos joined, from join_series_video.
        layout_problems (List[str]): The layout problems of the previews.
        output_folder (Path): The output folder.

    Returns:
        Path: The Markdown report, written with its JSON version.
    """
    lines = ["# Tutorial build verification", "", "## Series videos", "",
             "| Series | Video | Duration | Chapters |", "|---|---|---|---|"]
    for series_record in series_records:
        chapter_titles = ", ".join(f"{chapter['chapter']}. {chapter['title']} "
                                   f"({format_duration(seconds=chapter['start'])})"
                                   for chapter in series_record["chapters"])
        lines.append(f"| {series_record['title']} | {series_record['series_folder']}/{series_record['video']} | "
                     f"{format_duration(seconds=series_record['duration'])} | {chapter_titles} |")

    # Chapters built by this build, each with the narration check of its own video and its start in the series video
    chapter_starts = {(series_record["series_folder"], chapter["output_name"]): chapter["start"]
                      for series_record in series_records for chapter in series_record["chapters"]}
    lines += ["", "## Chapters built", "", "The narration is checked on the video of every chapter, before the join "
              "into the video of its series, where the chapter starts at the time of the second column.", "",
              "| Chapter | Start in the series video | Duration | Sentences synthesized | Scenes reused | "
              "Rendering saved | Word error rate (spelling differences excluded) | Flag |",
              "|---|---|---|---|---|---|---|---|"]
    for record in records:
        chapter_start = chapter_starts.get((record["series_folder"], record["output_name"]))
        check = record.get("narration_check")
        rate = check["word_error_rate_without_spellings"] if check else None
        flag = "check the narration" if rate is not None and rate > WORD_ERROR_RATE_WARNING else ""
        build_summary = record["scene_cache"]["build"]
        lines.append(f"| {record['series']} {record['chapter']}: {record['title']} | "
                     f"{'not joined' if chapter_start is None else format_duration(seconds=chapter_start)} | "
                     f"{format_duration(seconds=record['duration'])} | "
                     f"{record['sentence_counts']['synthesized']} of "
                     f"{sum(record['sentence_counts'].values())} | "
                     f"{build_summary['scenes_reused']} of {len(record['scene_cache']['scenes'])}"
                     f"{', chapter kept' if build_summary['chapter_kept'] else ''} | "
                     f"{format_duration(seconds=build_summary['saved_seconds'])} | "
                     f"{'not checked' if rate is None else f'{rate:.1%}'} | {flag} |")

    # Scenes rendered again by this build, with the reasons of the drift check
    lines += ["", "## Scenes rendered", "", "A scene is reused from the scene cache while its fingerprint does not "
              "change; every scene rendered by this build is listed with what changed."]
    for record in records:
        build_summary = record["scene_cache"]["build"]
        lines += ["", f"- {record['series']} {record['chapter']} ({record['output_name']}): "
                      f"{build_summary['scenes_rendered']} rendered in "
                      f"{format_duration(seconds=build_summary['render_seconds'])}, "
                      f"{build_summary['scenes_reused']} reused"
                      f"{', chapter kept' if build_summary['chapter_kept'] else ''}"]
        lines += [f'  - scene {scene["index"]} "{scene["title"]}": {"; ".join(scene["reasons"])}'
                  for scene in build_summary["rendered_scenes"]]
    if layout_problems:
        lines += ["", "## Layout problems accepted", ""] + [f"- {problem}" for problem in layout_problems]
    for record in records:
        if record.get("narration_check") and record["narration_check"]["differences"]:
            lines += ["", f"## Narration differences of {record['output_name']}", ""]
            lines += [f"- {difference}" for difference in record["narration_check"]["differences"]]
    report_path = output_folder / "verification_report.md"
    report_path.write_text(data="\n".join(lines) + "\n", encoding="utf-8")

    # JSON version of the report, one entry per chapter
    chapter_entries = []
    for record in records:
        chapter_entry = {key: record[key] for key in ("series", "chapter", "title", "duration", "sentence_counts",
                                                      "build_seconds")}
        chapter_entry["narration_check"] = record.get("narration_check")
        chapter_entry["scene_cache"] = record["scene_cache"]["build"]
        chapter_entries.append(chapter_entry)
    (output_folder / "verification_report.json").write_text(
        data=json.dumps(obj={"series": [{key: series_record[key] for key in ("series", "title", "series_folder", "video",
                                                                             "duration", "stream_copy")}
                                        for series_record in series_records],
                             "chapters": chapter_entries, "layout_problems": layout_problems}, indent=2),
        encoding="utf-8")
    return report_path


def main() -> None:
    """
    Runs the steps of the build selected by the options, each stopping the build on a problem.
    """
    arguments = parse_arguments()
    os.nice(max(0, PROCESS_NICENESS - os.nice(0)))
    if os.environ.get("NUMPY_MADVISE_HUGEPAGE") != "0":
        print("NUMPY_MADVISE_HUGEPAGE is not 0: frames may stall when the memory is fragmented, run the build with "
              "the launcher of the project (build_tutorials.sh).")
    settings = create_build_settings(project_path=arguments.project, output_folder=arguments.output_folder,
                                     cache_folder=arguments.cache_folder,
                                     experiments_folder=arguments.experiments_folder,
                                     repository_python=arguments.repository_python,
                                     chrome_executable=arguments.chrome_executable, thread_count=arguments.threads)

    # Pruning of the scene cache alone, from the chapter records of every series
    if arguments.prune_scene_cache:
        pruning = prune_scene_segments(settings=settings)
        print(f"Scene cache {settings.scene_segments_folder}: {pruning['kept']} segments kept, {pruning['deleted']} "
              f"deleted, {pruning['freed_bytes'] / 1e6:.1f} MB freed")
        return
    storyboard_paths = list_storyboards(series_names=arguments.series, chapters=arguments.chapters,
                                        storyboards_folder=settings.storyboards_folder)
    print(f"{len(storyboard_paths)} storyboards, videos in {settings.output_folder}, cache in {settings.cache_folder}")

    # Figures and facts of the runs, made before the reference check so that it reads the facts of this build (a fact
    # added to a figure script exists only once its figures are made again); a reference check alone makes none
    if not arguments.skip_figures and not arguments.check_references:
        make_series_figures(figure_series=collect_figure_series(storyboard_paths=storyboard_paths), settings=settings,
                            force=arguments.force_figures)

    # Reference check of the storyboards against the repository and the facts, with the number and rounding lints
    reference_problems = check_storyboard_references(storyboard_paths=storyboard_paths, settings=settings)
    if reference_problems:
        print("\n".join(["Problems of the storyboards (references no longer found in the repository, numbers typed by "
                          "hand, narration numbers with too many decimals, unknown keys):"] + reference_problems))
        sys.exit(1)
    print("References of the storyboards found in the repository")
    if arguments.check_references or arguments.figures_only:
        return

    # Drift of the scene cache: what a build would render again, nothing rendered
    if arguments.check_drift:
        print("Drift of the chapters against the scene cache (nothing rendered):")
        for storyboard_path in storyboard_paths:
            print("\n".join(format_chapter_drift(chapter_drift=check_chapter_drift(storyboard_path=storyboard_path,
                                                                                   settings=settings))))
        return

    # Previews and their layout check
    layout_problems = []
    for storyboard_path in storyboard_paths:
        preview_result = render_storyboard_previews(storyboard_path=storyboard_path, settings=settings,
                                                    preview_folder=settings.cache_folder / "previews" /
                                                    storyboard_path.parent.name / storyboard_path.stem)
        layout_problems += preview_result["problems"]
        print(f"Previews of {storyboard_path.name}: {len(preview_result['previews'])} frames, contact sheets "
              f"{[str(sheet_path) for sheet_path in preview_result['contact_sheets']]}")
    if layout_problems:
        print("\n".join(["Layout problems of the previews:"] + layout_problems))
        if not arguments.allow_layout_problems:
            sys.exit(1)
    if arguments.previews_only:
        return

    # Every chapter of the series built needs a video for the join of its series: one never built and not built now
    # stops the build before hours of encoding rather than at the join; the series of a storyboard is the name of its
    # numbered folder (01_foundations) after the number, as list_storyboards found it
    built_series = list(dict.fromkeys(storyboard_path.parent.name.split("_", 1)[1]
                                      for storyboard_path in storyboard_paths))
    missing_chapters = [f"{series_name}: {', '.join(missing)}" for series_name in built_series
                        if (missing := find_missing_chapter_videos(series_name=series_name, settings=settings,
                                                                   built_storyboard_paths=storyboard_paths))]
    if missing_chapters:
        print("\n".join(["Chapters without a video in the cache, needed by the video of their series: build them "
                         "too (--chapters), or the whole series:"] + missing_chapters))
        sys.exit(1)

    # Chapter videos in the cache, the narration of every chapter rebuilt (or kept without a check) checked by speech
    # recognition, a kept chapter keeping its earlier check
    model_folders = ensure_model_files(model_folder=settings.model_folder)
    records = []
    for storyboard_path in storyboard_paths:
        record = make_video(storyboard_path=storyboard_path, settings=settings)
        if not arguments.skip_transcription and record.get("narration_check") is None:
            record["narration_check"] = check_video_narration(
                video_path=settings.chapter_videos_folder / record["series_folder"] / record["video"], record=record,
                whisper_folder=model_folders["faster-whisper-base.en"], thread_count=settings.thread_count)
            (settings.chapter_videos_folder / record["series_folder"] / f"{record['output_name']}.json").write_text(
                data=json.dumps(obj=record, indent=2), encoding="utf-8")
            print(f"Narration of {record['output_name']}: word error rate "
                  f"{record['narration_check']['word_error_rate_without_spellings']:.1%} without the spelling "
                  f"differences")
        records.append(record)

    # One video per series built, joining all its chapters, the ones of this build and the cached ones
    series_records = [join_series_video(series_name=series_name, settings=settings) for series_name in built_series]

    # Verification report and index page of the output folder
    report_path = write_verification_report(records=records, series_records=series_records,
                                            layout_problems=layout_problems, output_folder=settings.output_folder)
    index_path = write_index_page(settings=settings)
    print(f"Verification report {report_path}, index page {index_path}")


if __name__ == "__main__":
    main()
