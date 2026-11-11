"""
Scene cache of the tutorial build, on disk: every scene of a chapter rendered by frame_generation.py is encoded into its
own video segment, <cache>/scene_segments/<fingerprint>.mp4, next to its last frame (<fingerprint>.png, the frame the
next scene crossfades from, kept losslessly) and its record (<fingerprint>.json: frame count, digest of the last frame,
render time, files served to an HTML scene), the fingerprint coming from scene_fingerprints.py. video_encoding.py reuses
the segment of a scene whose fingerprint did not change, joins the segments of a chapter by stream copy with the ffmpeg
of imageio-ffmpeg, muxes the narration track of the chapter as AAC (the audio is never cut per scene), and checks the
frame count and the audio and video durations of the chapter video. Pruning (--prune-scene-cache) deletes the segments
that no chapter record of the chapter videos folder names any more, and nothing else.
"""

import json
import re
import subprocess
import time

import imageio_ffmpeg
import numpy

from pathlib import Path
from PIL import Image
from typing import Any, Dict, Iterator, List, Optional, Tuple

from tutorial_builder.layout import FRAMES_PER_SECOND, VIDEO_HEIGHT, VIDEO_WIDTH
from tutorial_builder.settings import BuildSettings

# Encoding of the video of every segment, the same for all of them so that the segments of a chapter join by stream
# copy: H.264 in yuv420p for every player, every segment starting on a keyframe since it is encoded on its own
SEGMENT_VIDEO_ARGUMENTS = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]

# Encoding of the narration of a chapter, muxed once over the joined segments: normalized to -16 LUFS, AAC at 48 kHz
NARRATION_AUDIO_ARGUMENTS = ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", "48000", "-c:a", "aac", "-b:a", "160k"]

# Files of the scene cache: a fingerprint (64 hexadecimal characters), an optional .partial of an interrupted
# rendering, and the segment, its last frame or its record
SEGMENT_FILE_PATTERN = re.compile(pattern=r"^([0-9a-f]{64})(\.partial)?\.(mp4|png|json)$")

# Line of a packet in the framecrc listing of ffmpeg: stream, dts, pts, duration, size, checksum
PACKET_LINE_PATTERN = re.compile(pattern=r"^\s*(\d+),\s*(-?\d+),\s*(-?\d+),\s*(\d+),")

# Time base of a stream in the framecrc listing of ffmpeg
TIME_BASE_PATTERN = re.compile(pattern=r"^#tb \d+: (\d+)/(\d+)")

# Sample rate the audio of a chapter video is decoded at to measure it, and the blocks it is read in
AUDIO_CHECK_SAMPLE_RATE = 48000
DECODED_BLOCK_BYTES = 1 << 20


def find_segment_paths(fingerprint: str, settings: BuildSettings) -> Dict[str, Path]:
    """
    Gives the three files of the scene cache kept for a fingerprint: the video segment, the last frame and the record.

    Args:
        fingerprint (str): The fingerprint of the scene, from compute_scene_fingerprint.
        settings (BuildSettings): The settings of the build, with the scene segments folder.

    Returns:
        Dict[str, Path]: The "video", "last_frame" and "record" files.
    """
    return {"video": settings.scene_segments_folder / f"{fingerprint}.mp4",
            "last_frame": settings.scene_segments_folder / f"{fingerprint}.png",
            "record": settings.scene_segments_folder / f"{fingerprint}.json"}


def read_segment_record(fingerprint: str, settings: BuildSettings) -> Optional[Dict[str, Any]]:
    """
    Reads the record of the segment of a fingerprint when the scene cache holds the whole segment (video, last frame
    and record, the record written last), so that a segment left incomplete by an interrupted build is rendered again.

    Args:
        fingerprint (str): The fingerprint of the scene.
        settings (BuildSettings): The settings of the build.

    Returns:
        Optional[Dict[str, Any]]: The record of the segment, None when one of its files is missing.
    """
    segment_paths = find_segment_paths(fingerprint=fingerprint, settings=settings)
    if not all(segment_path.exists() for segment_path in segment_paths.values()):
        return None
    return json.loads(segment_paths["record"].read_text(encoding="utf-8"))


def load_last_frame(fingerprint: str, settings: BuildSettings) -> numpy.ndarray:
    """
    Reads the last frame of a cached segment, kept losslessly, for the crossfade of the next scene when that scene is
    rendered and this one reused.

    Args:
        fingerprint (str): The fingerprint of the cached scene.
        settings (BuildSettings): The settings of the build.

    Returns:
        numpy.ndarray: The [VIDEO_HEIGHT, VIDEO_WIDTH, 3] uint8 frame.

    Raises:
        ValueError: If the image is not a frame of the video size.
    """
    last_frame_path = find_segment_paths(fingerprint=fingerprint, settings=settings)["last_frame"]
    with Image.open(fp=last_frame_path) as last_frame_image:
        last_frame = numpy.array(object=last_frame_image.convert(mode="RGB"))
    if last_frame.shape != (VIDEO_HEIGHT, VIDEO_WIDTH, 3):
        raise ValueError(f"{last_frame_path} holds a {last_frame.shape} image, not a frame of the videos.")
    return last_frame


def encode_segment_video(frames: Iterator[numpy.ndarray], fingerprint: str, settings: BuildSettings,
                         log_path: Path) -> Tuple[int, numpy.ndarray, float]:
    """
    Encodes the frames of one scene into its video segment in the scene cache with the ffmpeg of imageio-ffmpeg, on
    the threads of the build, without audio: the segment is written under a temporary name and moved into place once
    complete, the last frame and the record of the segment being written afterwards by store_segment_files.

    Args:
        frames (Iterator[numpy.ndarray]): The frames of generate_scene_frames.
        fingerprint (str): The fingerprint of the scene, naming the segment.
        settings (BuildSettings): The settings of the build, with the threads and the scene segments folder.
        log_path (Path): The file receiving the messages of ffmpeg.

    Returns:
        Tuple[int, numpy.ndarray, float]: The number of frames encoded, the last frame, and the seconds the drawing and
            encoding took.

    Raises:
        RuntimeError: If ffmpeg fails, with the end of its messages, or the scene gave no frame.
    """
    start_time = time.time()
    video_path = find_segment_paths(fingerprint=fingerprint, settings=settings)["video"]
    video_path.parent.mkdir(parents=True, exist_ok=True)
    partial_path = video_path.with_name(f"{fingerprint}.partial.mp4")
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-threads", str(settings.thread_count),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VIDEO_WIDTH}x{VIDEO_HEIGHT}",
               "-r", str(FRAMES_PER_SECOND), "-i", "-", "-an"] + SEGMENT_VIDEO_ARGUMENTS + [
               "-threads", str(settings.thread_count), str(partial_path)]

    # Frames written one by one to ffmpeg, the last one kept for the crossfade of the next scene
    frame_count = 0
    last_frame = None
    with open(file=log_path, mode="w", encoding="utf-8") as log_file:
        process = subprocess.Popen(args=command, stdin=subprocess.PIPE, stderr=log_file)
        try:
            for frame in frames:
                process.stdin.write(frame.tobytes())
                frame_count += 1
                last_frame = frame
        finally:
            process.stdin.close()
            return_code = process.wait()
    if return_code != 0:
        raise RuntimeError(f"ffmpeg failed with code {return_code}: {log_path.read_text(encoding='utf-8')[-2000:]}")
    if last_frame is None:
        raise RuntimeError(f"The scene of the segment {fingerprint} gave no frame.")
    partial_path.replace(target=video_path)
    return frame_count, last_frame, time.time() - start_time


def store_segment_files(fingerprint: str, last_frame: numpy.ndarray, segment_record: Dict[str, Any],
                        settings: BuildSettings) -> None:
    """
    Writes the last frame (PNG, lossless) and then the record of a segment just encoded, each under a temporary name
    moved into place, the record last since its presence marks the segment complete (read_segment_record).

    Args:
        fingerprint (str): The fingerprint of the scene.
        last_frame (numpy.ndarray): The last frame of the scene.
        segment_record (Dict[str, Any]): The record: fingerprint, frame count, last frame digest, render seconds and
            the files served to an HTML scene with their digests.
        settings (BuildSettings): The settings of the build.
    """
    segment_paths = find_segment_paths(fingerprint=fingerprint, settings=settings)
    partial_frame_path = segment_paths["last_frame"].with_name(f"{fingerprint}.partial.png")
    Image.fromarray(obj=last_frame).save(fp=partial_frame_path)
    partial_frame_path.replace(target=segment_paths["last_frame"])
    partial_record_path = segment_paths["record"].with_name(f"{fingerprint}.partial.json")
    partial_record_path.write_text(data=json.dumps(obj=segment_record, indent=2), encoding="utf-8")
    partial_record_path.replace(target=segment_paths["record"])


def assemble_chapter_video(segment_paths: List[Path], narration_path: Path, video_path: Path, log_path: Path,
                           thread_count: int) -> None:
    """
    Joins the video segments of the scenes of a chapter, in order, by stream copy with the concat demuxer (every segment
    has the encoding of SEGMENT_VIDEO_ARGUMENTS and starts on a keyframe), and muxes the whole narration track of the
    chapter as AAC, so that the audio is encoded once over the chapter and never cut at a scene. The video is written
    under a temporary name and moved into place once complete.

    Args:
        segment_paths (List[Path]): The video segments of the scenes, in scene order.
        narration_path (Path): The WAV narration track of the chapter, as long as its frames.
        video_path (Path): The MP4 file of the chapter.
        log_path (Path): The file receiving the messages of ffmpeg, next to the list of the concat demuxer.
        thread_count (int): The threads of the build (--threads), given to ffmpeg.

    Raises:
        RuntimeError: If ffmpeg fails, with the end of its messages.
    """
    list_path = log_path.with_name(f"{video_path.stem}_segments.txt")
    list_entries = []
    for segment_path in segment_paths:
        escaped_path = str(segment_path.resolve()).replace("'", "'\\''")
        list_entries.append(f"file '{escaped_path}'")
    list_path.write_text(data="\n".join(list_entries) + "\n", encoding="utf-8")
    partial_path = video_path.with_name(f"{video_path.stem}.partial.mp4")
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-threads", str(thread_count),
               "-f", "concat", "-safe", "0", "-i", str(list_path), "-i", str(narration_path), "-map", "0:v",
               "-map", "1:a", "-c:v", "copy"] + NARRATION_AUDIO_ARGUMENTS + ["-movflags", "+faststart",
                                                                              str(partial_path)]

    # Join run with its messages kept in the log, the chapter video moved into place only once complete
    with open(file=log_path, mode="w", encoding="utf-8") as log_file:
        return_code = subprocess.run(args=command, stderr=log_file, check=False).returncode
    if return_code != 0:
        raise RuntimeError(f"ffmpeg failed with code {return_code}: {log_path.read_text(encoding='utf-8')[-2000:]}")
    partial_path.replace(target=video_path)


def read_video_packets(video_path: Path) -> Tuple[int, float]:
    """
    Counts the frames of the video stream of a file and gives the time its last frame ends, read without decoding
    from the framecrc listing of ffmpeg with the stream copied (there is no ffprobe with imageio-ffmpeg), one packet
    being one frame.

    Args:
        video_path (Path): The MP4 file.

    Returns:
        Tuple[int, float]: The number of frames and the end of the last one, in seconds.

    Raises:
        RuntimeError: If ffmpeg cannot read the video stream or lists no packet.
    """
    result = subprocess.run(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(video_path), "-map",
                                  "0:v:0", "-c", "copy", "-f", "framecrc", "-"], capture_output=True, text=True,
                            check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg could not list the video stream of {video_path}: {result.stderr[-2000:]}")

    # Time base of the stream, then the end of every packet in that time base
    time_base = None
    packet_count = 0
    stream_end = None
    for line in result.stdout.splitlines():
        time_base_match = TIME_BASE_PATTERN.match(string=line)
        if time_base_match is not None:
            time_base = int(time_base_match.group(1)) / int(time_base_match.group(2))
            continue
        packet_match = PACKET_LINE_PATTERN.match(string=line)
        if packet_match is None:
            continue
        packet_count += 1
        packet_end = int(packet_match.group(3)) + int(packet_match.group(4))
        stream_end = packet_end if stream_end is None else max(stream_end, packet_end)
    if time_base is None or stream_end is None:
        raise RuntimeError(f"ffmpeg listed no packet of the video stream of {video_path}.")
    return packet_count, stream_end * time_base


def read_audio_seconds(video_path: Path) -> float:
    """
    Gives the duration of the audio a player plays from a file, its first stream decoded to 48 kHz mono samples and
    counted in blocks: the packets of an AAC track end up to a frame of AAC past the narration (its padding), which
    the decoder leaves out, so that only the decoded length says what is heard.

    Args:
        video_path (Path): The MP4 file.

    Returns:
        float: The duration of the decoded audio, in seconds.

    Raises:
        RuntimeError: If ffmpeg cannot decode the audio stream.
    """
    process = subprocess.Popen(args=[imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(video_path), "-map",
                                     "0:a:0", "-f", "s16le", "-ac", "1", "-ar", str(AUDIO_CHECK_SAMPLE_RATE), "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    decoded_bytes = 0
    while block := process.stdout.read(DECODED_BLOCK_BYTES):
        decoded_bytes += len(block)
    error_messages = process.stderr.read().decode(encoding="utf-8", errors="replace")
    if process.wait() != 0:
        raise RuntimeError(f"ffmpeg could not decode the audio of {video_path}: {error_messages[-2000:]}")
    return decoded_bytes / 2 / AUDIO_CHECK_SAMPLE_RATE


def check_chapter_video(video_path: Path, expected_frame_count: int) -> Dict[str, float]:
    """
    Checks a chapter video joined from its segments: exactly the frames of its timeline, and decoded audio lasting
    within one frame of the video, so that a segment dropped, doubled or cut by the join stops the build.

    Args:
        video_path (Path): The MP4 file of the chapter.
        expected_frame_count (int): The number of frames of the timeline of the chapter.

    Returns:
        Dict[str, float]: The frame count, and the video and audio durations in seconds.

    Raises:
        RuntimeError: If the frame count differs from the timeline, or the audio and video durations by more than a
            frame.
    """
    frame_count, video_seconds = read_video_packets(video_path=video_path)
    audio_seconds = read_audio_seconds(video_path=video_path)
    if frame_count != expected_frame_count:
        raise RuntimeError(f"{video_path} holds {frame_count} frames, its timeline {expected_frame_count}: the join of "
                           f"its scene segments lost or doubled frames.")
    if abs(audio_seconds - video_seconds) > 1 / FRAMES_PER_SECOND:
        raise RuntimeError(f"{video_path}: its audio lasts {audio_seconds:.3f} s and its video {video_seconds:.3f} s, "
                           f"more than one frame apart.")
    return {"frame_count": frame_count, "video_seconds": round(video_seconds, 4),
            "audio_seconds": round(audio_seconds, 4)}


def list_referenced_fingerprints(settings: BuildSettings) -> List[str]:
    """
    Lists the fingerprints of the scenes named by the chapter records of the chapter videos folder (every series), the
    segments a later build may reuse; a record written before the scene cache names none.

    Args:
        settings (BuildSettings): The settings of the build.

    Returns:
        List[str]: The fingerprints, sorted and without duplicates.
    """
    fingerprints = set()
    for record_path in sorted(settings.chapter_videos_folder.glob("*/*.json")):
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if "scene_cache" in record:
            fingerprints.update(scene["fingerprint"] for scene in record["scene_cache"]["scenes"])
    return sorted(fingerprints)


def prune_scene_segments(settings: BuildSettings) -> Dict[str, int]:
    """
    Deletes the files of the scene cache that no chapter record names: the segments, last frames and records of
    scenes changed since, and the partial files of interrupted renderings. Only the files named like a segment are
    touched, so that nothing else in the folder is ever deleted; a build running at the same time could lose the
    segments of the chapter it is making, so prune between builds.

    Args:
        settings (BuildSettings): The settings of the build, with the chapter videos and scene segments folders.

    Returns:
        Dict[str, int]: The segments kept and deleted, and the bytes freed.
    """
    referenced_fingerprints = set(list_referenced_fingerprints(settings=settings))
    kept_fingerprints = set()
    deleted_fingerprints = set()
    freed_bytes = 0
    segment_files = sorted(settings.scene_segments_folder.iterdir()) if settings.scene_segments_folder.exists() else []
    for segment_file in segment_files:
        # Only the files named like a segment, a partial file being deleted whatever its fingerprint
        file_match = SEGMENT_FILE_PATTERN.match(string=segment_file.name)
        if file_match is None or not segment_file.is_file():
            continue
        if file_match.group(1) in referenced_fingerprints and file_match.group(2) is None:
            kept_fingerprints.add(file_match.group(1))
            continue
        freed_bytes += segment_file.stat().st_size
        segment_file.unlink()
        deleted_fingerprints.add(file_match.group(1))
    return {"kept": len(kept_fingerprints), "deleted": len(deleted_fingerprints - kept_fingerprints),
            "freed_bytes": freed_bytes}
