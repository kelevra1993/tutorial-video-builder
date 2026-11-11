"""
Tests of the join of the chapter videos of a series into the one video of the series (tutorial_builder/series_video.py),
on tiny clips made by ffmpeg (a test pattern and a sine tone, one or two seconds each) standing for the chapters encoded
by video_encoding.py, in a throwaway project of one series of three chapters: the series video lasts the sum of its
chapters, holds one chapter marker per chapter at its start, and its subtitles are shifted to the start of their
chapter; chapters of another encoding are re-encoded; a chapter without a cached video stops the join; and a series
whose chapters keep their composition in the scene cache is kept without being joined again.
"""

import json
import re
import subprocess

from pathlib import Path
from typing import Any, Dict, List

import imageio_ffmpeg
import pytest

from tutorial_builder.layout import FRAMES_PER_SECOND
from tutorial_builder.series_video import find_missing_chapter_videos, join_series_video
from tutorial_builder.settings import BuildSettings

# Series of the throwaway project and its folder, the first of its series.yaml
SERIES_NAME = "demo"
SERIES_FOLDER_NAME = "00_demo"

# Chapters of the series: number, title and duration in seconds of their clip
CHAPTERS = [(1, "First steps", 1.0), (2, "The data; and its = signs", 1.5), (3, "Training", 2.0)]


def create_project_settings(tmp_path: Path) -> BuildSettings:
    """
    Writes a throwaway project of one series of three chapter storyboards (only the keys the join reads) and gives the
    settings of a build of it, with its output and cache folders in the temporary folder.

    Args:
        tmp_path (Path): The temporary folder of the test.

    Returns:
        BuildSettings: The settings of the build.
    """
    project_folder = tmp_path / "project"
    series_storyboards_folder = project_folder / "storyboards" / SERIES_FOLDER_NAME
    series_storyboards_folder.mkdir(parents=True)
    (project_folder / "storyboards" / "series.yaml").write_text(
        data=f"series:\n  - name: {SERIES_NAME}\n    title: \"Demo Series\"\n    description: \"Three chapters.\"\n",
        encoding="utf-8")
    for chapter, title, _ in CHAPTERS:
        (series_storyboards_folder / f"0{chapter}_chapter.yaml").write_text(
            data=f"series: {SERIES_NAME}\nchapter: {chapter}\ntitle: \"{title}\"\noutput_name: demo_0{chapter}\n",
            encoding="utf-8")
    return BuildSettings(project_folder=project_folder, project_name="Demo", repository_root=tmp_path,
                         terminal_title="bash", figures_module="figures", output_folder=tmp_path / "output",
                         cache_folder=tmp_path / "cache", experiments_folder=tmp_path / "experiments",
                         repository_python=tmp_path / "python", chrome_executable=None, thread_count=2)


def make_chapter_clip(chapter: int, title: str, duration: float, size: str, settings: BuildSettings) -> Dict[str, Any]:
    """
    Makes the cached video and record of one chapter as make_video leaves them: a clip of a test pattern and a sine tone
    encoded in H.264 and AAC at 48 kHz, and a record with two scenes of one sentence each.

    Args:
        chapter (int): The number of the chapter.
        title (str): The title of the chapter.
        duration (float): The duration of the clip in seconds.
        size (str): The size of the clip, such as 320x180.
        settings (BuildSettings): The settings of the build of the throwaway project.

    Returns:
        Dict[str, Any]: The record of the chapter.
    """
    chapter_folder = settings.chapter_videos_folder / SERIES_FOLDER_NAME
    chapter_folder.mkdir(parents=True, exist_ok=True)
    output_name = f"demo_0{chapter}"
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
               f"testsrc=size={size}:rate={FRAMES_PER_SECOND}:duration={duration}", "-f", "lavfi", "-i",
               f"sine=frequency={220 * chapter}:sample_rate=48000:duration={duration}", "-c:v", "libx264",
               "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "1",
               "-t", str(duration), str(chapter_folder / f"{output_name}.mp4")]
    subprocess.run(args=command, check=True)

    # Record of the chapter, its two sentences placed in its first and second half
    record = {"series": SERIES_NAME, "series_folder": SERIES_FOLDER_NAME, "chapter": chapter, "title": title,
              "output_name": output_name, "storyboard": f"{output_name}.yaml", "video": f"{output_name}.mp4",
              "subtitles": f"{output_name}.srt", "duration": duration,
              "sentence_counts": {"cached": 1, "synthesized": 1}, "summary": [{"text": f"Recap of {title}"}],
              "narration_check": {"word_error_rate": 0.0, "word_error_rate_without_spellings": 0.0, "differences": []},
              "scenes": [{"title": f"{title} opening", "kind": "title_card", "start": 0.0, "end": duration / 2,
                          "code_reference": None,
                          "sentences": [{"text": f"Chapter {chapter} begins.", "start": 0.1, "end": 0.4}]},
                         {"title": f"{title} body", "kind": "code", "start": duration / 2, "end": duration,
                          "code_reference": "main.py · main",
                          "sentences": [{"text": f"Chapter {chapter} ends.", "start": duration / 2 + 0.1,
                                         "end": duration / 2 + 0.3}]}]}
    (chapter_folder / f"{output_name}.json").write_text(data=json.dumps(obj=record), encoding="utf-8")
    return record


def read_video_duration(video_path: Path) -> float:
    """
    Reads the duration of a video from the messages of ffmpeg, to a hundredth of a second.

    Args:
        video_path (Path): The MP4 file.

    Returns:
        float: The duration in seconds.
    """
    messages = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(video_path)],
                              capture_output=True, text=True, check=False).stderr
    hours, minutes, seconds = re.search(pattern=r"Duration: (\d+):(\d+):([\d.]+)", string=messages).groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def read_chapter_markers(video_path: Path) -> List[Dict[str, Any]]:
    """
    Reads the chapter markers of a video as ffmpeg exports them into an ffmetadata file.

    Args:
        video_path (Path): The MP4 file.

    Returns:
        List[Dict[str, Any]]: Per marker its start and end in seconds and its title.
    """
    metadata = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-i", str(video_path),
                                    "-f", "ffmetadata", "-"], capture_output=True, text=True, check=True).stdout
    markers = []
    for block in metadata.split("[CHAPTER]")[1:]:
        # Times in units of the time base of the marker
        values = dict(line.split("=", 1) for line in block.strip().splitlines() if "=" in line and
                      not line.startswith("title"))
        numerator, denominator = (int(part) for part in values["TIMEBASE"].split("/"))
        title = re.search(pattern=r"^title=(.*)$", string=block, flags=re.MULTILINE).group(1)
        markers.append({"start": int(values["START"]) * numerator / denominator,
                        "end": int(values["END"]) * numerator / denominator, "title": title})
    return markers


def test_series_video_joins_the_chapters_with_markers_and_subtitles(tmp_path: Path) -> None:
    """
    Verifies that the three chapters of a series are joined by stream copy into a video lasting their summed duration,
    with one chapter marker per chapter at its start titled with the chapter title, the sentences of the subtitles
    shifted to the start of their chapter, and a record placing the chapters and their scenes in the series video.
    """
    settings = create_project_settings(tmp_path=tmp_path)
    for chapter, title, duration in CHAPTERS:
        make_chapter_clip(chapter=chapter, title=title, duration=duration, size="320x180", settings=settings)

    series_record = join_series_video(series_name=SERIES_NAME, settings=settings)
    series_folder = settings.output_folder / SERIES_FOLDER_NAME
    video_path = series_folder / "demo.mp4"
    assert series_record["stream_copy"] is True
    assert abs(read_video_duration(video_path=video_path) - 4.5) < 0.05
    assert read_chapter_markers(video_path=video_path) == [
        {"start": 0.0, "end": 1.0, "title": "First steps"},
        {"start": 1.0, "end": 2.5, "title": "The data\\; and its \\= signs"},
        {"start": 2.5, "end": 4.5, "title": "Training"}]

    # Subtitles of the series, the second sentence of chapter 3 at 2.5 + 1.0 + 0.1 seconds
    subtitle_lines = (series_folder / "demo.srt").read_text(encoding="utf-8").splitlines()
    assert subtitle_lines[subtitle_lines.index("Chapter 3 ends.") - 1] == "00:00:03,600 --> 00:00:03,800"
    assert subtitle_lines[subtitle_lines.index("Chapter 3 ends.") - 2] == "6"
    web_lines = (series_folder / "demo.vtt").read_text(encoding="utf-8").splitlines()
    assert web_lines[0] == "WEBVTT" and web_lines[web_lines.index("Chapter 2 begins.") - 1] == (
        "00:00:01.100 --> 00:00:01.400")

    # Record of the series, read again from the output folder
    written_record = json.loads((series_folder / "demo.json").read_text(encoding="utf-8"))
    assert written_record == series_record and written_record["duration"] == 4.5
    assert [chapter["start"] for chapter in written_record["chapters"]] == [0.0, 1.0, 2.5]
    assert written_record["chapters"][2]["scenes"][1]["start"] == 3.5
    assert written_record["chapters"][0]["narration_check"]["word_error_rate"] == 0.0


def test_series_video_reencodes_chapters_of_other_encodings(tmp_path: Path) -> None:
    """
    Verifies that chapters of different sizes, which the concat demuxer cannot copy, are re-encoded at the size of the
    videos into a series video lasting their summed duration, with its chapter markers.
    """
    settings = create_project_settings(tmp_path=tmp_path)
    for (chapter, title, duration), size in zip(CHAPTERS, ["320x180", "160x90", "320x180"]):
        make_chapter_clip(chapter=chapter, title=title, duration=duration, size=size, settings=settings)

    series_record = join_series_video(series_name=SERIES_NAME, settings=settings)
    video_path = settings.output_folder / SERIES_FOLDER_NAME / "demo.mp4"
    assert series_record["stream_copy"] is False
    assert abs(read_video_duration(video_path=video_path) - 4.5) < 0.05
    assert [marker["start"] for marker in read_chapter_markers(video_path=video_path)] == [0.0, 1.0, 2.5]
    messages = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(video_path)],
                              capture_output=True, text=True, check=False).stderr
    assert "1920x1080" in messages


def test_series_video_stops_on_a_missing_chapter(tmp_path: Path) -> None:
    """
    Verifies that a series whose second chapter has no cached video is not joined, the error naming the chapter, and
    that the check before the videos accepts the chapter when the build makes it.
    """
    settings = create_project_settings(tmp_path=tmp_path)
    for chapter, title, duration in [CHAPTERS[0], CHAPTERS[2]]:
        make_chapter_clip(chapter=chapter, title=title, duration=duration, size="320x180", settings=settings)

    with pytest.raises(expected_exception=FileNotFoundError, match=r"chapter 2 \(demo_02\)"):
        join_series_video(series_name=SERIES_NAME, settings=settings)
    assert not (settings.output_folder / SERIES_FOLDER_NAME / "demo.mp4").exists()
    second_storyboard_path = settings.storyboards_folder / SERIES_FOLDER_NAME / "02_chapter.yaml"
    assert find_missing_chapter_videos(series_name=SERIES_NAME, settings=settings,
                                       built_storyboard_paths=[second_storyboard_path]) == []
    assert find_missing_chapter_videos(series_name=SERIES_NAME, settings=settings,
                                       built_storyboard_paths=[]) == ["chapter 2 (demo_02)"]


def test_series_video_kept_while_its_chapters_do_not_change(tmp_path: Path) -> None:
    """
    Verifies that a series whose chapter records carry their composition in the scene cache is kept without being
    joined again while no chapter changed, and joined again once the composition of one chapter changes.

    Args:
        tmp_path (Path): The temporary folder of the test, receiving the throwaway project, its cache and output.
    """
    settings = create_project_settings(tmp_path=tmp_path)
    record_paths = []
    for chapter, title, duration in CHAPTERS:
        record = make_chapter_clip(chapter=chapter, title=title, duration=duration, size="320x180", settings=settings)
        record["scene_cache"] = {"composition": f"composition of chapter {chapter}"}
        record_path = settings.chapter_videos_folder / SERIES_FOLDER_NAME / f"{record['output_name']}.json"
        record_path.write_text(data=json.dumps(obj=record), encoding="utf-8")
        record_paths.append(record_path)

    # First join, then a second one keeping the series video as it is
    first_series_record = join_series_video(series_name=SERIES_NAME, settings=settings)
    video_path = settings.output_folder / SERIES_FOLDER_NAME / "demo.mp4"
    first_modification_time = video_path.stat().st_mtime_ns
    assert first_series_record["join_signature"] is not None
    assert join_series_video(series_name=SERIES_NAME, settings=settings) == first_series_record
    assert video_path.stat().st_mtime_ns == first_modification_time

    # The second chapter rebuilt with another composition: the series is joined again
    second_record = json.loads(record_paths[1].read_text(encoding="utf-8"))
    second_record["scene_cache"]["composition"] = "composition of chapter 2, rebuilt"
    record_paths[1].write_text(data=json.dumps(obj=second_record), encoding="utf-8")
    third_series_record = join_series_video(series_name=SERIES_NAME, settings=settings)
    assert third_series_record["join_signature"] != first_series_record["join_signature"]
    assert video_path.stat().st_mtime_ns != first_modification_time
