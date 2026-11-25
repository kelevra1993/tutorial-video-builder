"""
Tests of the scene cache of the tutorial build: the fingerprints of the scenes (tutorial_builder/scene_fingerprints.py),
which change with the text, a figure or the timing of their scene and with nothing else; the video segments of the
scenes (scene_segments.py), joined by stream copy into a chapter of exactly the frames of its timeline with its
narration, and pruned when no chapter names them; and the chapter build of video_encoding.py on a copy of the fixture
project, with a fake voice standing for Kokoro: a second build keeps the chapter with its narration check, the drift
check quotes the word changed in a sentence, and the build after that change renders that scene only, every other scene
keeping its exact frames; and the files an HTML scene loaded, found again after the builder or the project moved.
"""

import json
import re
import shutil
import subprocess

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import imageio_ffmpeg
import numpy
import pytest

from tutorial_builder import video_encoding
from tutorial_builder.frame_generation import CROSSFADE_FRAMES
from tutorial_builder.layout import FRAMES_PER_SECOND, VIDEO_HEIGHT, VIDEO_WIDTH
from tutorial_builder.narration import write_wav
from tutorial_builder.scene_fingerprints import (compute_file_digest, compute_frames_after_scenes,
                                                 describe_text_changes, list_changed_files, list_path_roots,
                                                 locate_recorded_file, make_paths_portable)
from tutorial_builder.scene_segments import (assemble_chapter_video, check_chapter_video, encode_segment_video,
                                             find_segment_paths, prune_scene_segments, store_segment_files)
from tutorial_builder.settings import PACKAGE_FOLDER, BuildSettings, create_build_settings

# Fixtures of the builder: the project and the example repository it quotes
FIXTURES_FOLDER = Path(__file__).parent / "fixtures"

# Sample rate of the fake voice, the one of Kokoro
FAKE_SAMPLE_RATE = 24000

# Short chapter of the build tests: scenes drawn in Python only (no Chrome), the second one with two sentences
SHORT_STORYBOARD = """series: smoke
series_title: "Smoke Test"
chapter: 1
title: "Every kind of scene"
output_name: smoke_every_kind_of_scene
pace: 1.0
voice: {name: af_heart, language: en-us}
scenes:
  - kind: title_card
    heading: "A short chapter"
    subheading: "Four scenes"
    narration:
      - "This chapter has four scenes."
  - kind: yaml
    title: "A configuration excerpt"
    source:
      file: configurations/configuration.yaml
      keys: [Optimization.learning_rate_schedule]
    highlights:
      - {match: "learning_rate_schedule", sentences: [0]}
    narration:
      - "The schedule is highlighted first."
      - "Then nothing else."
  - kind: text_panel
    title: "A panel"
    columns:
      - {heading: "folder", lines: ["experiments/"]}
    narration:
      - "One column."
  - kind: summary
    title: "Recap"
    items:
      - {text: "Four scenes.", sentences: [0]}
    narration:
      - "That is all."
"""


def fake_synthesize_narration(storyboard: Dict[str, Any], kokoro_folder: Optional[Path], narration_folder: Path,
                              cache_folder: Path, thread_count: int,
                              synthesize_missing: bool) -> Tuple[List[List[numpy.ndarray]], int, Dict[str, int]]:
    """
    Stands for synthesize_narration of narration.py in the build tests: every sentence a sine tone (never silent, the
    loudness normalization needs a signal) lasting 0.2 seconds plus 4 milliseconds per character, so that changing a
    word changes the timing of its scene as the voice would.

    Args:
        storyboard (Dict[str, Any]): The loaded storyboard.
        kokoro_folder (Optional[Path]): Unused, the Kokoro folder.
        narration_folder (Path): Unused, the narration folder.
        cache_folder (Path): Unused, the cache folder.
        thread_count (int): Unused, the threads.
        synthesize_missing (bool): Unused, every sentence being made.

    Returns:
        Tuple[List[List[numpy.ndarray]], int, Dict[str, int]]: The samples of every sentence, their sample rate and the
            sentence counts.
    """
    sentence_audio = [[(numpy.sin(numpy.arange(int(FAKE_SAMPLE_RATE * (0.2 + 0.004 * len(sentence)))) * 0.05) *
                        8000).astype(numpy.int16) for sentence in scene["narration"]]
                      for scene in storyboard["scenes"]]
    return sentence_audio, FAKE_SAMPLE_RATE, {"cached": 0, "missing": 0,
                                              "synthesized": sum(len(scene_audio) for scene_audio in sentence_audio)}


def fake_synthesize_slower_parity(storyboard: Dict[str, Any], kokoro_folder: Optional[Path], narration_folder: Path,
                                  cache_folder: Path, thread_count: int,
                                  synthesize_missing: bool) -> Tuple[List[List[numpy.ndarray]], int, Dict[str, int]]:
    """
    Stands for a voice reading the sentence about the parity of the smoke storyboard half a second slower than
    fake_synthesize_narration, every other sentence alike: the timing of its scene changes, not its text.

    Args:
        storyboard (Dict[str, Any]): The loaded storyboard.
        kokoro_folder (Optional[Path]): Unused, the Kokoro folder.
        narration_folder (Path): Unused, the narration folder.
        cache_folder (Path): Unused, the cache folder.
        thread_count (int): Unused, the threads.
        synthesize_missing (bool): Unused, every sentence being made.

    Returns:
        Tuple[List[List[numpy.ndarray]], int, Dict[str, int]]: The samples of every sentence, their sample rate and the
            sentence counts.
    """
    sentence_audio, sample_rate, counts = fake_synthesize_narration(
        storyboard=storyboard, kokoro_folder=kokoro_folder, narration_folder=narration_folder,
        cache_folder=cache_folder, thread_count=thread_count, synthesize_missing=synthesize_missing)
    for scene, scene_audio in zip(storyboard["scenes"], sentence_audio):
        for sentence_index, sentence in enumerate(scene["narration"]):
            if "parity" in sentence:
                scene_audio[sentence_index] = numpy.concatenate([scene_audio[sentence_index],
                                                                 scene_audio[sentence_index][:sample_rate // 2]])
    return sentence_audio, sample_rate, counts


def fake_ensure_model_files(model_folder: Path) -> Dict[str, Optional[Path]]:
    """
    Stands for ensure_model_files of model_files.py in the build tests, so that no model is downloaded.

    Args:
        model_folder (Path): Unused, the models folder.

    Returns:
        Dict[str, Optional[Path]]: No Kokoro folder.
    """
    return {"kokoro": None}


def create_project_copy(tmp_path: Path, short_chapter: bool) -> Tuple[BuildSettings, Path]:
    """
    Copies the fixtures (project and example repository) into the temporary folder, the smoke storyboard replaced by
    the short chapter when asked, and gives the settings of a build of the copy with its cache in the temporary folder.

    Args:
        tmp_path (Path): The temporary folder of the test.
        short_chapter (bool): Whether the smoke storyboard is replaced by SHORT_STORYBOARD.

    Returns:
        Tuple[BuildSettings, Path]: The settings of the build, and the storyboard of the copy.
    """
    shutil.copytree(src=FIXTURES_FOLDER, dst=tmp_path / "fixtures")
    storyboard_path = tmp_path / "fixtures" / "project" / "storyboards" / "00_smoke" / "01_every_kind_of_scene.yaml"
    if short_chapter:
        storyboard_path.write_text(data=SHORT_STORYBOARD, encoding="utf-8")
    settings = create_build_settings(project_path=str(tmp_path / "fixtures" / "project"),
                                     output_folder=str(tmp_path / "output"), cache_folder=str(tmp_path / "cache"),
                                     experiments_folder=str(tmp_path / "experiments"), repository_python=None,
                                     chrome_executable=None, thread_count=2)
    return settings, storyboard_path


def replace_in_file(file_path: Path, old_text: str, new_text: str) -> None:
    """
    Replaces the one occurrence of a text in a file of the project copy, the edit of a storyboard by its author.

    Args:
        file_path (Path): The file.
        old_text (str): The text, found exactly once.
        new_text (str): Its replacement.
    """
    text = file_path.read_text(encoding="utf-8")
    assert text.count(old_text) == 1, old_text
    file_path.write_text(data=text.replace(old_text, new_text), encoding="utf-8")


def plan_components(storyboard_path: Path, settings: BuildSettings) -> List[Dict[str, Any]]:
    """
    Gives the components of every scene of a storyboard as a build plans it, with the fake voice installed.

    Args:
        storyboard_path (Path): The storyboard.
        settings (BuildSettings): The settings of the build.

    Returns:
        List[Dict[str, Any]]: The components of compute_scene_components, in scene order.
    """
    return video_encoding.plan_chapter(storyboard_path=storyboard_path, settings=settings,
                                       synthesize_missing=True)["components"]


def list_changed_scenes(first_components: List[Dict[str, Any]], second_components: List[Dict[str, Any]],
                        digest_name: str) -> List[int]:
    """
    Lists the scenes whose content digest, or one component digest, differs between two plannings.

    Args:
        first_components (List[Dict[str, Any]]): The components of the first planning.
        second_components (List[Dict[str, Any]]): The components of the second planning.
        digest_name (str): "content", or the name of a component ("scene", "files", "timing"...).

    Returns:
        List[int]: The indices of the scenes that differ, from 0.
    """
    return [index for index, (first, second) in enumerate(zip(first_components, second_components))
            if (first["content"] != second["content"] if digest_name == "content" else
                first["digests"][digest_name] != second["digests"][digest_name])]


def make_test_frames(frame_count: int, colour: Tuple[int, int, int]) -> List[numpy.ndarray]:
    """
    Makes the frames of a tiny segment: a plain colour with a white square moving one step per frame, so that every
    frame differs.

    Args:
        frame_count (int): The number of frames.
        colour (Tuple[int, int, int]): The background colour.

    Returns:
        List[numpy.ndarray]: The [VIDEO_HEIGHT, VIDEO_WIDTH, 3] uint8 frames.
    """
    frames = []
    for frame_index in range(frame_count):
        frame = numpy.empty(shape=(VIDEO_HEIGHT, VIDEO_WIDTH, 3), dtype=numpy.uint8)
        frame[:] = colour
        frame[200:400, 100 + 40 * frame_index:300 + 40 * frame_index] = 255
        frames.append(frame)
    return frames


def decode_frames(video_path: Path) -> numpy.ndarray:
    """
    Decodes every frame of a small video to RGB, for the comparisons of the segment tests.

    Args:
        video_path (Path): The video.

    Returns:
        numpy.ndarray: The [frames, VIDEO_HEIGHT, VIDEO_WIDTH, 3] uint8 frames.
    """
    raw_frames = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(video_path), "-map",
                                      "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                capture_output=True, check=True).stdout
    return numpy.frombuffer(buffer=raw_frames, dtype=numpy.uint8).reshape(-1, VIDEO_HEIGHT, VIDEO_WIDTH, 3)


def read_packet_checksums(video_path: Path) -> List[Tuple[int, str]]:
    """
    Lists the size and checksum of every video packet of a file, in order, read by ffmpeg without decoding: two scenes
    whose packets are identical show exactly the same frames.

    Args:
        video_path (Path): The video.

    Returns:
        List[Tuple[int, str]]: The size and checksum of every frame.
    """
    listing = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(video_path), "-map",
                                   "0:v:0", "-c", "copy", "-f", "framecrc", "-"], capture_output=True, text=True,
                             check=True).stdout
    return [(int(match.group(1)), match.group(2)) for match in
            re.finditer(pattern=r"^\d+,\s*-?\d+,\s*-?\d+,\s*\d+,\s*(\d+),\s*(0x[0-9a-f]+)", string=listing,
                        flags=re.MULTILINE)]


def test_fingerprint_follows_text_figures_and_timing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verifies that the content digest of every scene of the smoke storyboard is the same from one planning to the next
    and in another cache folder, and changes for the scene whose sentence changed (its text and its timing), for the
    scene whose sentence is read slower (its timing only), for the scene showing a figure whose bytes changed, and for
    no other scene.

    Args:
        tmp_path (Path): The temporary folder of the test, receiving the copy of the fixtures and the cache.
        monkeypatch (pytest.MonkeyPatch): Installs the fake voice in place of Kokoro.
    """
    monkeypatch.setattr(target=video_encoding, name="synthesize_narration", value=fake_synthesize_narration)
    monkeypatch.setattr(target=video_encoding, name="ensure_model_files", value=fake_ensure_model_files)
    settings, storyboard_path = create_project_copy(tmp_path=tmp_path, short_chapter=False)
    first_components = plan_components(storyboard_path=storyboard_path, settings=settings)
    first_contents = [components["content"] for components in first_components]
    assert None not in first_contents and len(set(first_contents)) == len(first_contents)
    assert list_changed_scenes(first_components=first_components, digest_name="content",
                               second_components=plan_components(storyboard_path=storyboard_path,
                                                                 settings=settings)) == []
    moved_settings = create_build_settings(project_path=str(settings.project_folder),
                                           output_folder=str(tmp_path / "other_output"),
                                           cache_folder=str(tmp_path / "other_cache"),
                                           experiments_folder=str(tmp_path / "experiments"), repository_python=None,
                                           chrome_executable=None, thread_count=2)
    assert list_changed_scenes(first_components=first_components, digest_name="content",
                               second_components=plan_components(storyboard_path=storyboard_path,
                                                                 settings=moved_settings)) == []

    # The sentence of scene 3 read slower: its timing only
    monkeypatch.setattr(target=video_encoding, name="synthesize_narration", value=fake_synthesize_slower_parity)
    slower_components = plan_components(storyboard_path=storyboard_path, settings=settings)
    assert list_changed_scenes(first_components=first_components, second_components=slower_components,
                               digest_name="content") == [2]
    assert list_changed_scenes(first_components=first_components, second_components=slower_components,
                               digest_name="timing") == [2]
    assert list_changed_scenes(first_components=first_components, second_components=slower_components,
                               digest_name="scene") == []
    monkeypatch.setattr(target=video_encoding, name="synthesize_narration", value=fake_synthesize_narration)

    # One word of the sentence of scene 3 changed: its text and timing, nothing else
    replace_in_file(file_path=storyboard_path, old_text="The parity decides where the pairs of",
                    new_text="The parity decides where the residual pairs of")
    second_components = plan_components(storyboard_path=storyboard_path, settings=settings)
    assert list_changed_scenes(first_components=first_components, second_components=second_components,
                               digest_name="content") == [2]
    assert list_changed_scenes(first_components=first_components, second_components=second_components,
                               digest_name="scene") == [2]

    # The figure of scene 7 changed on disk with its name kept: that scene only, by its files
    figure_path = tmp_path / "fixtures" / "example_repository" / "README" / "tasks_overview.png"
    figure_path.write_bytes(data=figure_path.read_bytes() + b"\0")
    third_components = plan_components(storyboard_path=storyboard_path, settings=settings)
    assert list_changed_scenes(first_components=second_components, second_components=third_components,
                               digest_name="content") == [6]
    assert list_changed_scenes(first_components=second_components, second_components=third_components,
                               digest_name="files") == [6]


def test_frames_after_scenes_reach_only_the_fade_to_black() -> None:
    """
    Verifies that the frames after a scene are clipped to the fade to black, so that the length of a later scene
    changes only the scenes the fade reaches, and that an unknown length counts at its smallest.
    """
    assert compute_frames_after_scenes(frame_counts=[60, 70, 80], minimum_frame_count=45) == [
        CROSSFADE_FRAMES, CROSSFADE_FRAMES, 0]
    assert compute_frames_after_scenes(frame_counts=[60, 10, 3], minimum_frame_count=1) == [13, 3, 0]
    assert compute_frames_after_scenes(frame_counts=[60, None, 70], minimum_frame_count=45) == [
        CROSSFADE_FRAMES, CROSSFADE_FRAMES, 0]
    assert compute_frames_after_scenes(frame_counts=[60, None, 70], minimum_frame_count=5) == [
        CROSSFADE_FRAMES, CROSSFADE_FRAMES, 0]
    assert compute_frames_after_scenes(frame_counts=[60, 70, None], minimum_frame_count=5) == [
        CROSSFADE_FRAMES, None, 0]


def test_text_changes_quote_the_changed_words() -> None:
    """
    Verifies that the drift check quotes only the words that changed in a text, with a word of context when words
    were only added or removed, and names the places added.
    """
    previous_scene = {"title": "Learning rate", "narration": ["The rate is 0.25 here.", "Then the warmup."]}
    current_scene = {"title": "Learning rate", "narration": ["The rate is 0.3 here.", "Then the long warmup.", "New."]}
    assert describe_text_changes(previous_scene=previous_scene, current_scene=current_scene) == [
        'narration[0]: "0.25" -> "0.3"', 'narration[1]: "the" -> "the long"', 'narration[2] added: "New."']


def test_served_files_found_after_the_builder_or_project_moves(tmp_path: Path) -> None:
    """
    Verifies that the files an HTML scene loaded are recorded by portable path and found again where they live now: the
    engine of the builder and a page of the project count as unchanged under their portable path, under their absolute
    path, and under the absolute path of a builder or a project that moved since (a local checkout of the builder, the
    environment of a git worktree), so that their segments are reused; a page whose bytes changed and a file found
    nowhere count as changed.

    Args:
        tmp_path (Path): The temporary folder of the test, receiving the project and its animations folder.
    """
    settings = BuildSettings(project_folder=tmp_path / "project", project_name="Moves", repository_root=tmp_path,
                             terminal_title="bash", figures_module="figures", output_folder=tmp_path / "output",
                             cache_folder=tmp_path / "cache", experiments_folder=tmp_path / "experiments",
                             repository_python=tmp_path / "python", chrome_executable=None, thread_count=2)
    page_path = settings.animations_folder / "demo" / "page.html"
    page_path.parent.mkdir(parents=True)
    page_path.write_text(data="<html>first</html>", encoding="utf-8")
    engine_path = PACKAGE_FOLDER / "animations" / "common" / "tutorial.js"
    engine_digest = compute_file_digest(file_path=engine_path)
    page_digest = compute_file_digest(file_path=page_path)

    # Portable paths as the rendering records them, found back in their root folder
    path_roots = list_path_roots(settings=settings)
    assert make_paths_portable(value=str(engine_path), path_roots=path_roots) == "builder:animations/common/tutorial.js"
    assert make_paths_portable(value=str(page_path), path_roots=path_roots) == "animations:demo/page.html"
    assert locate_recorded_file(path_text="builder:animations/common/tutorial.js", settings=settings) == engine_path

    # Recorded paths of every kind, the moved builder and project ones re-rooted in the current folders
    moved_engine_text = "/old/checkout/.worktrees/release/tutorial_builder/animations/common/tutorial.js"
    moved_page_text = "/old/repository/.claude/worktrees/feature/tutorials/animations/demo/page.html"
    recorded_digests = {"builder:animations/common/tutorial.js": engine_digest,
                        "animations:demo/page.html": page_digest, str(page_path): page_digest,
                        moved_engine_text: engine_digest, moved_page_text: page_digest}
    assert locate_recorded_file(path_text=moved_engine_text, settings=settings) == engine_path
    assert locate_recorded_file(path_text=moved_page_text, settings=settings) == page_path
    assert list_changed_files(file_digests=recorded_digests, settings=settings) == []

    # The page edited and a file found nowhere: every path naming the page, and the missing file, are changed
    page_path.write_text(data="<html>second</html>", encoding="utf-8")
    missing_text = "/old/checkout/tutorial_builder/animations/common/missing.js"
    changed_files = list_changed_files(file_digests={**recorded_digests, missing_text: engine_digest},
                                       settings=settings)
    assert changed_files == sorted([missing_text, moved_page_text, str(page_path), "animations:demo/page.html"])


def test_segments_join_into_a_chapter_and_prune(tmp_path: Path) -> None:
    """
    Verifies that three segments encoded on their own join by stream copy, with a narration track, into a chapter of
    exactly their frames, decoded identical to the frames of the segments, with audio and video lasting within one
    frame; that a wrong expected frame count stops the check; and that pruning deletes the files of the segment no
    chapter record names, and nothing else.

    Args:
        tmp_path (Path): The temporary folder of the test, receiving the segments, the chapter and the cache.
    """
    settings = BuildSettings(project_folder=tmp_path, project_name="Segments", repository_root=tmp_path,
                             terminal_title="bash", figures_module="figures", output_folder=tmp_path / "output",
                             cache_folder=tmp_path / "cache", experiments_folder=tmp_path / "experiments",
                             repository_python=tmp_path / "python", chrome_executable=None, thread_count=2)
    frame_counts = [4, 7, 5]
    fingerprints = [f"{segment_index}" * 64 for segment_index in range(len(frame_counts))]
    log_path = tmp_path / "segment.log"
    for fingerprint, frame_count, colour in zip(fingerprints, frame_counts, [(40, 0, 0), (0, 60, 0), (0, 0, 80)]):
        encoded_count, last_frame, _ = encode_segment_video(
            frames=iter(make_test_frames(frame_count=frame_count, colour=colour)), fingerprint=fingerprint,
            settings=settings, log_path=log_path)
        assert encoded_count == frame_count
        store_segment_files(fingerprint=fingerprint, last_frame=last_frame,
                            segment_record={"fingerprint": fingerprint, "frame_count": frame_count}, settings=settings)

    # Narration as long as the frames, a tone so that the loudness normalization has a signal
    total_frames = sum(frame_counts)
    narration = (numpy.sin(numpy.arange(round(total_frames / FRAMES_PER_SECOND * FAKE_SAMPLE_RATE)) * 0.05) *
                 8000).astype(numpy.int16)
    narration_path = tmp_path / "narration.wav"
    write_wav(samples=narration, sample_rate=FAKE_SAMPLE_RATE, wav_path=narration_path)
    segment_paths = [find_segment_paths(fingerprint=fingerprint, settings=settings)["video"]
                     for fingerprint in fingerprints]
    chapter_path = tmp_path / "chapter.mp4"
    assemble_chapter_video(segment_paths=segment_paths, narration_path=narration_path, video_path=chapter_path,
                           log_path=tmp_path / "join.log", thread_count=2)

    # Exact frames, decoded like the segments, and the durations of the two tracks
    video_check = check_chapter_video(video_path=chapter_path, expected_frame_count=total_frames)
    assert video_check["frame_count"] == total_frames
    assert abs(video_check["video_seconds"] - total_frames / FRAMES_PER_SECOND) < 1e-3
    assert abs(video_check["audio_seconds"] - video_check["video_seconds"]) <= 1 / FRAMES_PER_SECOND
    segment_frames = numpy.concatenate([decode_frames(video_path=segment_path) for segment_path in segment_paths])
    assert numpy.array_equal(decode_frames(video_path=chapter_path), segment_frames)
    with pytest.raises(expected_exception=RuntimeError, match="holds 16 frames, its timeline 17"):
        check_chapter_video(video_path=chapter_path, expected_frame_count=total_frames + 1)

    # A chapter record naming the first two segments: the third one is pruned, another file of the folder kept
    record_folder = settings.chapter_videos_folder / "00_demo"
    record_folder.mkdir(parents=True)
    (record_folder / "demo_01.json").write_text(data=json.dumps(obj={"scene_cache": {"scenes": [
        {"fingerprint": fingerprints[0]}, {"fingerprint": fingerprints[1]}]}}), encoding="utf-8")
    (settings.scene_segments_folder / "notes.txt").write_text(data="kept", encoding="utf-8")
    pruning = prune_scene_segments(settings=settings)
    assert pruning["kept"] == 2 and pruning["deleted"] == 1 and pruning["freed_bytes"] > 0
    assert sorted(path.name for path in settings.scene_segments_folder.iterdir()) == sorted(
        [f"{fingerprint}.{extension}" for fingerprint in fingerprints[:2] for extension in ("mp4", "png", "json")] +
        ["notes.txt"])


def test_chapter_kept_then_one_scene_rendered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verifies on a short chapter with a fake voice that a second build keeps the chapter with the narration check of
    its record, that the drift check after a word changed in the first sentence of the second scene names that scene
    only and quotes the word, and that the build after the change renders that scene alone, the packets of every other
    scene identical to the first build and the chapter holding the frames of its timeline.

    Args:
        tmp_path (Path): The temporary folder of the test, receiving the copy of the fixtures and the cache.
        monkeypatch (pytest.MonkeyPatch): Installs the fake voice in place of Kokoro.
    """
    monkeypatch.setattr(target=video_encoding, name="synthesize_narration", value=fake_synthesize_narration)
    monkeypatch.setattr(target=video_encoding, name="ensure_model_files", value=fake_ensure_model_files)
    settings, storyboard_path = create_project_copy(tmp_path=tmp_path, short_chapter=True)
    first_record = video_encoding.make_video(storyboard_path=storyboard_path, settings=settings)
    assert first_record["scene_cache"]["build"]["scenes_rendered"] == 4
    video_path = settings.chapter_videos_folder / first_record["series_folder"] / first_record["video"]
    first_packets = read_packet_checksums(video_path=video_path)
    assert len(first_packets) == first_record["scene_cache"]["video_check"]["frame_count"] == round(
        first_record["duration"] * FRAMES_PER_SECOND)

    # Narration check written into the record as the build does, then a second build keeping the chapter
    record_path = settings.chapter_videos_folder / first_record["series_folder"] / f"{first_record['output_name']}.json"
    first_record["narration_check"] = {"word_error_rate": 0.0, "word_error_rate_without_spellings": 0.0,
                                       "differences": []}
    record_path.write_text(data=json.dumps(obj=first_record, indent=2), encoding="utf-8")
    video_modification_time = video_path.stat().st_mtime_ns
    second_record = video_encoding.make_video(storyboard_path=storyboard_path, settings=settings)
    assert second_record["scene_cache"]["build"]["chapter_kept"] is True
    assert second_record["scene_cache"]["build"]["scenes_reused"] == 4
    assert second_record["narration_check"] == first_record["narration_check"]
    assert video_path.stat().st_mtime_ns == video_modification_time
    kept_drift = video_encoding.check_chapter_drift(storyboard_path=storyboard_path, settings=settings)
    assert video_encoding.format_chapter_drift(chapter_drift=kept_drift) == [
        'smoke 1 "Every kind of scene" (smoke_every_kind_of_scene): unchanged, chapter video kept (4 scenes)']

    # One word changed in the first of the two sentences of scene 2: the drift check names it, quoting the word
    replace_in_file(file_path=storyboard_path, old_text="The schedule is highlighted first.",
                    new_text="The schedule is highlighted at first.")
    drift_lines = video_encoding.format_chapter_drift(chapter_drift=video_encoding.check_chapter_drift(
        storyboard_path=storyboard_path, settings=settings))
    assert drift_lines == [
        'smoke 1 "Every kind of scene" (smoke_every_kind_of_scene): rebuilt, 1 of 4 scenes to render, 1 more if the '
        'frame they crossfade from changes, 2 reused',
        '  scene 2 "A configuration excerpt": narration[0]: "highlighted" -> "highlighted at"; timing changed',
        '  scene 3 "A panel": crossfades from the last frame of scene 2, which is rendered again: rendered again only '
        'if that frame changes']

    # The build renders scene 2 only, its last frame (the second sentence) unchanged; the other scenes keep their
    # packets, and the chapter its exact frame count
    third_record = video_encoding.make_video(storyboard_path=storyboard_path, settings=settings)
    build_summary = third_record["scene_cache"]["build"]
    assert (build_summary["chapter_kept"], build_summary["scenes_rendered"], build_summary["scenes_reused"]) == (
        False, 1, 3)
    assert [scene["index"] for scene in build_summary["rendered_scenes"]] == [2]
    assert "narration_check" not in third_record
    third_packets = read_packet_checksums(video_path=video_path)
    assert len(third_packets) == round(third_record["duration"] * FRAMES_PER_SECOND)
    first_starts = numpy.cumsum([0] + [entry["frame_count"] for entry in first_record["scene_cache"]["scenes"]])
    third_starts = numpy.cumsum([0] + [entry["frame_count"] for entry in third_record["scene_cache"]["scenes"]])
    for scene_index in [0, 2, 3]:
        assert first_packets[first_starts[scene_index]:first_starts[scene_index + 1]] == \
            third_packets[third_starts[scene_index]:third_starts[scene_index + 1]], scene_index
    assert first_packets[first_starts[1]:first_starts[2]] != third_packets[third_starts[1]:third_starts[2]]

    # A word changed in the last sentence of scene 2, shown on its last frame: scene 3, crossfading from that frame,
    # is rendered again too
    replace_in_file(file_path=storyboard_path, old_text="Then nothing else.", new_text="Then nothing more.")
    fourth_summary = video_encoding.make_video(storyboard_path=storyboard_path, settings=settings)["scene_cache"][
        "build"]
    assert [(scene["index"], scene["reasons"]) for scene in fourth_summary["rendered_scenes"]] == [
        (2, ['narration[1]: "else." -> "more."']),
        (3, ["the last frame of scene 2, which it crossfades from, changed"])]
