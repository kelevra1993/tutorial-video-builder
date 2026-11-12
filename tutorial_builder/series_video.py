"""
Joining of the chapters of a series into the one video of the series, so that a viewer watches a whole series without
going from chapter to chapter. After the chapter videos of a build (video_encoding.py, in the chapter videos folder of
the cache) and their narration check (transcription_check.py), every chapter of every series touched by the build is
joined in chapter order into <output folder>/<number>_<series>/<series>.mp4 by the ffmpeg of imageio-ffmpeg (the concat
demuxer copying the video stream when the chapters share their encoding, the audio of every chapter cut to its duration
and encoded once so that it stays on its chapter marker, else a re-encoding of both), with one MP4 chapter marker per
chapter, the SubRip and WebVTT subtitles of the chapters shifted to their start, and a JSON record of the series
(chapters, start times, durations, scenes, recaps and narration checks) read by the index page (index_page.py) and the
verification report (build_tutorials.py). A chapter of the series without a cached video stops the join, so that no
series video silently lacks a chapter. A series whose chapters and record did not change since its last join (its join
signature, made from the composition of every chapter in the scene cache) is kept without being joined again.
"""

import json
import operator
import re
import subprocess

import imageio_ffmpeg
import yaml

from pathlib import Path
from typing import Any, Dict, List, Optional

from tutorial_builder.layout import FRAMES_PER_SECOND, VIDEO_HEIGHT, VIDEO_WIDTH
from tutorial_builder.narration import format_subtitle_time
from tutorial_builder.scene_fingerprints import compute_file_digest, compute_text_digest
from tutorial_builder.settings import BuildSettings
from tutorial_builder.storyboard_loading import find_series_folder, list_storyboards

# Pattern of a stream line of the messages of ffmpeg -i, giving the kind of the stream and its encoding
STREAM_LINE_PATTERN = re.compile(pattern=r"Stream #\d+:\d+.*?: (Video|Audio): (.*)")

# Parts of a stream line that change from one chapter to the next without changing the encoding: the bit rate and the
# default flag
STREAM_VARIABLE_PARTS_PATTERN = re.compile(pattern=r",? *\d+ kb/s|\s*\(default\)")

# Characters escaped by a backslash in a value of an ffmetadata file
METADATA_SPECIAL_CHARACTERS = "=;#\\\n"


def list_series_chapters(series_name: str, settings: BuildSettings) -> List[Dict[str, Any]]:
    """
    Lists every chapter of a series from its storyboards, in chapter order, with the files its video has in the chapter
    videos folder of the cache, so that the join and the check before the videos know which chapters a series needs.

    Args:
        series_name (str): The name of the series in series.yaml.
        settings (BuildSettings): The settings of the build.

    Returns:
        List[Dict[str, Any]]: Per chapter its number, title, output name, storyboard, and cached video and record.
    """
    series_folder = settings.chapter_videos_folder / find_series_folder(series_name=series_name,
                                                                         storyboards_folder=settings.storyboards_folder)
    chapters = []
    for storyboard_path in list_storyboards(series_names=[series_name], chapters=None,
                                            storyboards_folder=settings.storyboards_folder):
        storyboard = yaml.safe_load(storyboard_path.read_text(encoding="utf-8"))
        chapters.append({"chapter": storyboard["chapter"], "title": storyboard["title"],
                         "output_name": storyboard["output_name"], "storyboard_path": storyboard_path,
                         "video_path": series_folder / f"{storyboard['output_name']}.mp4",
                         "record_path": series_folder / f"{storyboard['output_name']}.json"})
    return sorted(chapters, key=operator.itemgetter("chapter"))


def find_missing_chapter_videos(series_name: str, settings: BuildSettings,
                                built_storyboard_paths: List[Path]) -> List[str]:
    """
    Lists the chapters of a series that have no video in the chapter videos folder of the cache and are not built by
    the current build, checked before the videos are made (a build of some chapters of a series whose other chapters
    were never built would otherwise encode for hours before failing at the join) and again by the join.

    Args:
        series_name (str): The name of the series in series.yaml.
        settings (BuildSettings): The settings of the build.
        built_storyboard_paths (List[Path]): The storyboards the current build makes the videos of, empty for the join.

    Returns:
        List[str]: The missing chapters, such as "chapter 2 (foundations_02_the_data)", empty when none is missing.
    """
    built_storyboards = {storyboard_path.resolve() for storyboard_path in built_storyboard_paths}
    missing_chapters = []
    for chapter in list_series_chapters(series_name=series_name, settings=settings):
        # A chapter built now is complete once its video is made; any other chapter needs its video and its record
        if chapter["storyboard_path"].resolve() in built_storyboards:
            continue
        if not chapter["video_path"].exists() or not chapter["record_path"].exists():
            missing_chapters.append(f"chapter {chapter['chapter']} ({chapter['output_name']})")
    return missing_chapters


def read_stream_signature(video_path: Path) -> List[str]:
    """
    Gives the encoding of the streams of a video as ffmpeg describes them (codec, profile, pixel format, size, frame
    rate, sample rate, channels), without the bit rate, so that the join copies the streams only when every chapter
    has the same signature.

    Args:
        video_path (Path): The MP4 file.

    Returns:
        List[str]: One description per stream, in stream order.

    Raises:
        RuntimeError: If ffmpeg cannot read the file.
    """
    # ffmpeg -i without output ends with an error code, its messages describing the input all the same
    result = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(video_path)],
                            capture_output=True, text=True, check=False)
    if "Duration:" not in result.stderr:
        raise RuntimeError(f"ffmpeg could not read {video_path}: {result.stderr[-2000:]}")
    return [f"{match.group(1)}: {STREAM_VARIABLE_PARTS_PATTERN.sub(repl='', string=match.group(2)).strip()}"
            for match in STREAM_LINE_PATTERN.finditer(string=result.stderr)]


def escape_metadata_value(value: str) -> str:
    """
    Escapes a value written into an ffmetadata file, whose =, ;, #, backslash and line break characters need a
    backslash before them.

    Args:
        value (str): The value, such as the title of a chapter.

    Returns:
        str: The escaped value.
    """
    return "".join(f"\\{character}" if character in METADATA_SPECIAL_CHARACTERS else character for character in value)


def write_chapter_metadata(series_title: str, chapter_records: List[Dict[str, Any]], chapter_starts: List[float],
                           metadata_path: Path) -> None:
    """
    Writes the ffmetadata file giving the series video its title and one chapter marker per chapter, titled with the
    chapter title, from its start to the start of the next one, so that players list the chapters and jump to them.

    Args:
        series_title (str): The title of the series.
        chapter_records (List[Dict[str, Any]]): The records of the chapters, in chapter order.
        chapter_starts (List[float]): The start of every chapter in the series video, in seconds.
        metadata_path (Path): The ffmetadata file.
    """
    lines = [";FFMETADATA1", f"title={escape_metadata_value(value=series_title)}"]
    for record, chapter_start in zip(chapter_records, chapter_starts):
        # Times in milliseconds, the end of a chapter being the start of the next one
        lines += ["", "[CHAPTER]", "TIMEBASE=1/1000", f"START={round(chapter_start * 1000)}",
                  f"END={round((chapter_start + record['duration']) * 1000)}",
                  f"title={escape_metadata_value(value=record['title'])}"]
    metadata_path.write_text(data="\n".join(lines) + "\n", encoding="utf-8")


def build_chapter_audio_filter(input_index: int, chapter_index: int, duration: float) -> str:
    """
    Gives the ffmpeg filter bringing the audio of one chapter video to the narration format of the series video (mono,
    48 kHz) and to exactly the duration of the chapter, for both joins of concatenate_chapter_videos. Every sample is
    stamped by its count from the start of the chapter, since the narration of a chapter may jump in its timestamps
    near its end (where the loudness normalization of scene_segments.py flushes its look-ahead), the samples staying
    contiguous: cutting on those timestamps would drop narration and pull every later chapter early.

    Args:
        input_index (int): The index of the chapter video among the inputs of the ffmpeg command.
        chapter_index (int): The index of the chapter in the series, naming the output label audio<chapter_index>.
        duration (float): The duration of the chapter in seconds, from its record.

    Returns:
        str: The filter chain, from the audio of the input to the label audio<chapter_index>.
    """
    return (f"[{input_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=mono,asetpts=N/SR/TB,apad,"
            f"atrim=duration={duration:.6f}[audio{chapter_index}]")


def concatenate_chapter_videos(video_paths: List[Path], durations: List[float], metadata_path: Path,
                               series_video_path: Path, log_path: Path, thread_count: int) -> bool:
    """
    Joins the chapter videos into the series video with the chapter markers of the metadata file: the concat demuxer
    copies the video stream when every chapter has the same encoding (the case of chapters joined from the segments of
    the scene cache), each chapter placed at the end of the previous one by its recorded duration, while the audio of
    every chapter is decoded, padded or cut to its duration and encoded once, so that it stays on its chapter marker;
    otherwise every chapter is brought to the size, frame rate and sample rate of the videos, cut to its duration and
    the whole re-encoded with the settings of the segments and of the narration (scene_segments.py).
    The video is written under a temporary name and moved into place once complete.

    Args:
        video_paths (List[Path]): The chapter videos, in chapter order.
        durations (List[float]): The duration of every chapter in seconds, from its record.
        metadata_path (Path): The ffmetadata file of write_chapter_metadata.
        series_video_path (Path): The MP4 file of the series.
        log_path (Path): The file receiving the messages of ffmpeg, next to the list of the concat demuxer.
        thread_count (int): The threads of the build (--threads), given to ffmpeg and to the H.264 encoder.

    Returns:
        bool: True when the video stream was copied (the audio encoded once), False when both were re-encoded.

    Raises:
        RuntimeError: If ffmpeg fails, with the end of its messages.
    """
    partial_path = series_video_path.with_name(f"{series_video_path.stem}.partial.mp4")
    signatures = [read_stream_signature(video_path=video_path) for video_path in video_paths]
    stream_copy = all(signature == signatures[0] for signature in signatures)
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
    if stream_copy:
        # List of the concat demuxer, the duration of every chapter placing the next one exactly at its end
        list_path = log_path.with_name(f"{series_video_path.stem}_concat.txt")
        list_entries = []
        for video_path, duration in zip(video_paths, durations):
            escaped_path = str(video_path.resolve()).replace("'", "'\\''")
            list_entries += [f"file '{escaped_path}'", f"duration {duration:.6f}"]
        list_path.write_text(data="\n".join(list_entries) + "\n", encoding="utf-8")

        # Audio of every chapter decoded (its priming samples dropped), padded or cut to its duration and encoded once,
        # since copied AAC packets keep the priming and the end of the last packet of every chapter, which players
        # either place on their timestamps or play one after the other, the audio then drifting behind the video
        input_arguments = ["-f", "concat", "-safe", "0", "-i", str(list_path)]
        filter_parts = []
        for chapter_index, (video_path, duration) in enumerate(zip(video_paths, durations)):
            input_arguments += ["-i", str(video_path)]
            filter_parts.append(build_chapter_audio_filter(input_index=chapter_index + 1, chapter_index=chapter_index,
                                                           duration=duration))
        concatenated_inputs = "".join(f"[audio{chapter_index}]" for chapter_index in range(len(video_paths)))
        filter_parts.append(f"{concatenated_inputs}concat=n={len(video_paths)}:v=0:a=1[audio]")
        metadata_index = str(len(video_paths) + 1)
        command = [ffmpeg_path, "-y", "-loglevel", "error", "-threads", str(thread_count)] + input_arguments + [
            "-i", str(metadata_path), "-filter_complex", ";".join(filter_parts), "-map", "0:v", "-map", "[audio]",
            "-map_metadata", metadata_index, "-map_chapters", metadata_index, "-c:v", "copy", "-c:a", "aac",
            "-b:a", "160k", "-movflags", "+faststart", str(partial_path)]
    else:
        # Every chapter brought to the format of the videos and cut to its duration, the audio padded to it, then the
        # chapters concatenated and encoded with the settings of the segments and of the narration
        input_arguments = []
        filter_parts = []
        for chapter_index, (video_path, duration) in enumerate(zip(video_paths, durations)):
            input_arguments += ["-i", str(video_path)]
            filter_parts.append(f"[{chapter_index}:v]scale={VIDEO_WIDTH}:{VIDEO_HEIGHT},fps={FRAMES_PER_SECOND},"
                                f"format=yuv420p,setsar=1,trim=duration={duration:.6f},setpts=PTS-STARTPTS"
                                f"[video{chapter_index}];" + build_chapter_audio_filter(
                                    input_index=chapter_index, chapter_index=chapter_index, duration=duration))
        concatenated_inputs = "".join(f"[video{chapter_index}][audio{chapter_index}]"
                                      for chapter_index in range(len(video_paths)))
        filter_parts.append(f"{concatenated_inputs}concat=n={len(video_paths)}:v=1:a=1[video][audio]")
        command = [ffmpeg_path, "-y", "-loglevel", "error", "-threads", str(thread_count)] + input_arguments + [
            "-i", str(metadata_path), "-filter_complex", ";".join(filter_parts), "-map", "[video]", "-map", "[audio]",
            "-map_metadata", str(len(video_paths)), "-map_chapters", str(len(video_paths)), "-c:v", "libx264",
            "-threads", str(thread_count), "-preset", "medium", "-crf", "18", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", str(partial_path)]

    # Join run with its messages kept in the log, the series video moved into place only once complete
    with open(file=log_path, mode="w", encoding="utf-8") as log_file:
        return_code = subprocess.run(args=command, stderr=log_file, check=False).returncode
    if return_code != 0:
        raise RuntimeError(f"ffmpeg failed with code {return_code}: {log_path.read_text(encoding='utf-8')[-2000:]}")
    partial_path.replace(target=series_video_path)
    return stream_copy


def write_series_subtitles(chapter_records: List[Dict[str, Any]], chapter_starts: List[float], subtitles_path: Path,
                           web_subtitles_path: Path) -> None:
    """
    Writes the subtitles of the series video, the sentences of every chapter shifted by the start of their chapter: a
    SubRip file for players and editors, and a WebVTT file for the player of the index page.

    Args:
        chapter_records (List[Dict[str, Any]]): The records of the chapters, in chapter order.
        chapter_starts (List[float]): The start of every chapter in the series video, in seconds.
        subtitles_path (Path): The .srt file.
        web_subtitles_path (Path): The .vtt file.
    """
    subtitle_entries = []
    web_cues = ["WEBVTT", ""]
    sentence_number = 0
    for record, chapter_start in zip(chapter_records, chapter_starts):
        for scene in record["scenes"]:
            for sentence in scene["sentences"]:
                # Times of the sentence in the series video, numbered from 1 across the chapters in the SubRip file
                sentence_number += 1
                start = chapter_start + sentence["start"]
                end = chapter_start + sentence["end"]
                subtitle_entries.append(f"{sentence_number}\n{format_subtitle_time(seconds=start)} --> "
                                        f"{format_subtitle_time(seconds=end)}\n{sentence['text']}\n")
                web_cues += [f"{format_subtitle_time(seconds=start, decimal_separator='.')} --> "
                             f"{format_subtitle_time(seconds=end, decimal_separator='.')}", sentence["text"], ""]
    subtitles_path.write_text(data="\n".join(subtitle_entries), encoding="utf-8")
    web_subtitles_path.write_text(data="\n".join(web_cues), encoding="utf-8")


def compute_join_signature(series_entry: Dict[str, Any], chapter_records: List[Dict[str, Any]]) -> Optional[str]:
    """
    Gives the signature of the join of a series: the code of this module, its entry of series.yaml and, for every
    chapter in order, the composition of its video in the scene cache and every value of its record the series record
    copies, so that a series whose signature matches its last join is kept as it is. A chapter recorded before the
    scene cache has no composition, and its series is always joined again.

    Args:
        series_entry (Dict[str, Any]): The entry of the series in series.yaml (name, title, description).
        chapter_records (List[Dict[str, Any]]): The records of the chapters, in chapter order.

    Returns:
        Optional[str]: The hexadecimal signature, None when a chapter has no composition.
    """
    if any("scene_cache" not in record for record in chapter_records):
        return None

    # Every chapter by the composition of its video and the values of its record copied into the series record
    chapter_values = [{"composition": record["scene_cache"]["composition"],
                       "narration_check": record.get("narration_check"),
                       **{key: record[key] for key in ("chapter", "title", "output_name", "storyboard", "duration",
                                                       "sentence_counts", "summary", "scenes")}}
                      for record in chapter_records]
    return compute_text_digest(value={"join_code": compute_file_digest(file_path=Path(__file__)),
                                      "series": series_entry, "chapters": chapter_values})


def find_kept_series_record(join_signature: Optional[str], output_series_folder: Path,
                            series_name: str) -> Optional[Dict[str, Any]]:
    """
    Gives the record of the last join of a series when it can be kept: the same join signature, and its video, its
    subtitles and its record still in the output folder.

    Args:
        join_signature (Optional[str]): The signature of compute_join_signature, None to join in any case.
        output_series_folder (Path): The folder of the series in the output folder.
        series_name (str): The name of the series.

    Returns:
        Optional[Dict[str, Any]]: The series record, None when the series must be joined.
    """
    record_path = output_series_folder / f"{series_name}.json"
    if join_signature is None or not record_path.exists():
        return None
    series_record = json.loads(record_path.read_text(encoding="utf-8"))
    if "join_signature" not in series_record or series_record["join_signature"] != join_signature:
        return None
    files_present = all((output_series_folder / series_record[key]).exists()
                        for key in ("video", "subtitles", "web_subtitles"))
    return series_record if files_present else None


def join_series_video(series_name: str, settings: BuildSettings) -> Dict[str, Any]:
    """
    Joins every chapter of a series, in chapter order, into the video of the series in the output folder, with its
    chapter markers, its SubRip and WebVTT subtitles and its record, after the chapter videos of a build.

    Args:
        series_name (str): The name of the series in series.yaml.
        settings (BuildSettings): The settings of the build.

    Returns:
        Dict[str, Any]: The record of the series: its name, folder, title, description, files and duration, its join
            signature, and per chapter its number, title, start and duration in the series video, its scenes at their
            times in the series video, its recap, its sentence counts and its narration check (the record of the last
            join when the series did not change since and was kept as it is).

    Raises:
        FileNotFoundError: If a chapter of the series has no video in the chapter videos folder of the cache.
    """
    series_folder_name = find_series_folder(series_name=series_name, storyboards_folder=settings.storyboards_folder)
    missing_chapters = find_missing_chapter_videos(series_name=series_name, settings=settings,
                                                   built_storyboard_paths=[])
    if missing_chapters:
        raise FileNotFoundError(f"The series {series_name} lacks the videos of {', '.join(missing_chapters)} in "
                                f"{settings.chapter_videos_folder / series_folder_name}: build them (--series "
                                f"{series_name} --chapters ...) so that the series video holds every chapter.")
    chapters = list_series_chapters(series_name=series_name, settings=settings)
    chapter_records = [json.loads(chapter["record_path"].read_text(encoding="utf-8")) for chapter in chapters]

    # Start of every chapter in the series video, the end of the previous one
    chapter_starts = []
    current_start = 0.0
    for record in chapter_records:
        chapter_starts.append(current_start)
        current_start += record["duration"]

    # Title and description of the series from series.yaml
    series_entry = next(series for series in yaml.safe_load((settings.storyboards_folder / "series.yaml").read_text(
        encoding="utf-8"))["series"] if series["name"] == series_name)

    # A series whose chapters did not change since its last join is kept as it is
    output_series_folder = settings.output_folder / series_folder_name
    join_signature = compute_join_signature(series_entry=series_entry, chapter_records=chapter_records)
    kept_series_record = find_kept_series_record(join_signature=join_signature,
                                                 output_series_folder=output_series_folder, series_name=series_name)
    if kept_series_record is not None:
        print(f"{output_series_folder / kept_series_record['video']}: unchanged, kept")
        return kept_series_record

    # Chapter markers, joined video and subtitles in the folder of the series in the output folder
    output_series_folder.mkdir(parents=True, exist_ok=True)
    work_folder = settings.chapter_videos_folder / series_folder_name
    metadata_path = work_folder / f"{series_name}_chapters.txt"
    write_chapter_metadata(series_title=series_entry["title"], chapter_records=chapter_records,
                           chapter_starts=chapter_starts, metadata_path=metadata_path)
    series_video_path = output_series_folder / f"{series_name}.mp4"
    stream_copy = concatenate_chapter_videos(video_paths=[chapter["video_path"] for chapter in chapters],
                                             durations=[record["duration"] for record in chapter_records],
                                             metadata_path=metadata_path, series_video_path=series_video_path,
                                             log_path=work_folder / f"{series_name}_ffmpeg.log",
                                             thread_count=settings.thread_count)
    subtitles_path = output_series_folder / f"{series_name}.srt"
    web_subtitles_path = output_series_folder / f"{series_name}.vtt"
    write_series_subtitles(chapter_records=chapter_records, chapter_starts=chapter_starts,
                           subtitles_path=subtitles_path, web_subtitles_path=web_subtitles_path)

    # Record of the series, the scenes of every chapter placed at their time in the series video
    chapter_entries = []
    for record, chapter_start in zip(chapter_records, chapter_starts):
        chapter_entries.append({
            "chapter": record["chapter"], "title": record["title"], "output_name": record["output_name"],
            "storyboard": record["storyboard"], "start": round(chapter_start, 3), "duration": record["duration"],
            "sentence_counts": record["sentence_counts"], "summary": record.get("summary", []),
            "narration_check": record.get("narration_check"),
            "scenes": [{"title": scene["title"], "kind": scene["kind"], "start": round(chapter_start + scene["start"], 3),
                        "end": round(chapter_start + scene["end"], 3), "code_reference": scene.get("code_reference")}
                       for scene in record["scenes"]]})
    series_record = {"series": series_name, "series_folder": series_folder_name, "title": series_entry["title"],
                     "description": series_entry.get("description", ""), "video": series_video_path.name,
                     "subtitles": subtitles_path.name, "web_subtitles": web_subtitles_path.name,
                     "duration": round(current_start, 3), "stream_copy": stream_copy,
                     "join_signature": join_signature, "chapters": chapter_entries}
    (output_series_folder / f"{series_name}.json").write_text(data=json.dumps(obj=series_record, indent=2),
                                                              encoding="utf-8")
    print(f"{series_video_path}: {len(chapter_entries)} chapters, {series_record['duration']:.1f} s, "
          f"{'video copied, audio encoded' if stream_copy else 're-encoded'}")
    return series_record
