"""
Making of the video of one chapter from its storyboard through the scene cache: the narration read from the cache or
synthesized (narration.py), the timeline of its sentences (every scene on whole frames), the fingerprint of every scene
(scene_fingerprints.py), then every scene either reused from its segment of the cache or drawn by frame_generation.py
(the HTML scenes captured by animation_rendering.py) and encoded into a new segment (scene_segments.py), the segments
joined by stream copy with the narration muxed as AAC into an MP4 file, checked for its frame count and durations, and
the SubRip subtitles and a JSON record of the chapter (its scenes, sentences, times and scene cache) next to it in the
chapter videos folder of the cache. A chapter whose scenes and narration all match its record is kept as it is. The
record feeds the narration check of the build (transcription_check.py), then series_video.py joins the chapters of a
series into the one video of the output folder. The drift check (--check-drift) runs the same planning without
rendering and says which chapters and scenes a build would render again, and why.
"""

import contextlib
import hashlib
import json
import time

import numpy

from pathlib import Path
from typing import Any, Dict, List, Optional

from tutorial_builder.animation_rendering import HtmlSceneCapture
from tutorial_builder.frame_generation import compute_frame_digest, create_black_frame, generate_scene_frames
from tutorial_builder.layout import FRAMES_PER_SECOND, load_fonts
from tutorial_builder.model_files import ensure_model_files
from tutorial_builder.narration import (build_scene_timing, build_timeline, compute_minimum_scene_frame_count,
                                        make_scene_local_timing, synthesize_narration, write_subtitles, write_wav)
from tutorial_builder.scene_fingerprints import (compute_black_frame_digest, compute_file_digest,
                                                 compute_frames_after_scenes, compute_scene_components,
                                                 compute_scene_fingerprint, compute_text_digest,
                                                 describe_component_changes, list_changed_files, list_path_roots,
                                                 make_paths_portable, match_previous_scenes)
from tutorial_builder.scene_segments import (assemble_chapter_video, check_chapter_video, encode_segment_video,
                                             find_segment_paths, load_last_frame, read_segment_record,
                                             store_segment_files)
from tutorial_builder.settings import BuildSettings
from tutorial_builder.storyboard_loading import load_storyboard


def read_chapter_record(series_folder: str, output_name: str, settings: BuildSettings) -> Optional[Dict[str, Any]]:
    """
    Reads the record of the last build of a chapter from the chapter videos folder of the cache, the reference the
    scene cache compares the chapter with.

    Args:
        series_folder (str): The numbered folder of the series (01_foundations).
        output_name (str): The output name of the chapter.
        settings (BuildSettings): The settings of the build.

    Returns:
        Optional[Dict[str, Any]]: The record, None when the chapter was never built in this cache.
    """
    record_path = settings.chapter_videos_folder / series_folder / f"{output_name}.json"
    return json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else None


def compute_narration_digest(narration: numpy.ndarray, timeline: List[Dict[str, Any]]) -> str:
    """
    Gives the digest of the narration of a chapter, part of its composition: the samples of its track and the written
    sentences its narration check compares the track with.

    Args:
        narration (numpy.ndarray): The int16 narration track of build_timeline.
        timeline (List[Dict[str, Any]]): The scenes of build_timeline, with the text of their sentences.

    Returns:
        str: The hexadecimal digest.
    """
    return compute_text_digest(value={"samples": hashlib.sha256(narration.tobytes()).hexdigest(),
                                      "script": [sentence["text"] for scene_timing in timeline
                                                 for sentence in scene_timing["sentences"]]})


def compute_composition(fingerprints: List[str], narration_digest: str) -> str:
    """
    Gives the composition of a chapter video: its scene fingerprints in order and its narration, so that a chapter
    whose composition matches its record is kept without rendering, encoding or checking its narration again.

    Args:
        fingerprints (List[str]): The fingerprints of the scenes, in order.
        narration_digest (str): The digest of compute_narration_digest.

    Returns:
        str: The hexadecimal digest.
    """
    return compute_text_digest(value={"scenes": fingerprints, "narration": narration_digest})


def plan_chapter(storyboard_path: Path, settings: BuildSettings, synthesize_missing: bool) -> Dict[str, Any]:
    """
    Prepares a chapter for the scene cache without rendering anything: the storyboard loaded, the narration read from
    the cache or synthesized, the timeline, and the components of every scene, with the record of the last build of
    the chapter. The drift check reads the narration cache only, a scene whose sentences are not all synthesized
    having no timing yet.

    Args:
        storyboard_path (Path): The YAML storyboard.
        settings (BuildSettings): The settings of the build.
        synthesize_missing (bool): Whether the missing sentences are synthesized (a build) or left unknown (the drift
            check).

    Returns:
        Dict[str, Any]: The storyboard, sentence counts, sample rate, timeline, narration track and frame count (None
            while a sentence is missing), the timing of every scene (None when unknown), the clipped frames after
            every scene, the components of every scene, the narration digest and the previous record.
    """
    storyboard = load_storyboard(storyboard_path=storyboard_path, settings=settings)
    kokoro_folder = ensure_model_files(model_folder=settings.model_folder)["kokoro"] if synthesize_missing else None
    sentence_audio, sample_rate, sentence_counts = synthesize_narration(storyboard=storyboard,
                                                                        kokoro_folder=kokoro_folder,
                                                                        narration_folder=settings.narration_folder,
                                                                        cache_folder=settings.cache_folder,
                                                                        thread_count=settings.thread_count,
                                                                        synthesize_missing=synthesize_missing)
    scenes = storyboard["scenes"]

    # Timeline of the chapter when every sentence is known, else the timing of every scene whose sentences are
    timeline, narration, number_frames = None, None, None
    if sentence_counts["missing"] == 0:
        timeline, narration, number_frames = build_timeline(scenes=scenes, sentence_audio=sentence_audio,
                                                            sample_rate=sample_rate, pace=storyboard["pace"])
        scene_timings = timeline
    else:
        scene_timings = [build_scene_timing(scene=scene, scene_audio=scene_audio, sample_rate=sample_rate,
                                            pace=storyboard["pace"])
                         if all(samples is not None for samples in scene_audio) else None
                         for scene, scene_audio in zip(scenes, sentence_audio)]

    # Components of every scene, its place in the chapter included
    frames_after = compute_frames_after_scenes(
        frame_counts=[None if scene_timing is None else scene_timing["frame_count"] for scene_timing in scene_timings],
        minimum_frame_count=compute_minimum_scene_frame_count(pace=storyboard["pace"]))
    chapter_values = {"series_label": storyboard["series_label"], "pace": storyboard["pace"]}
    components = [compute_scene_components(scene=scene, scene_timing=scene_timing, scene_index=scene_index,
                                           scene_count=len(scenes), frames_after_scene=frames_after[scene_index],
                                           chapter_values=chapter_values, settings=settings)
                  for scene_index, (scene, scene_timing) in enumerate(zip(scenes, scene_timings))]
    return {"storyboard": storyboard, "sentence_counts": sentence_counts, "sample_rate": sample_rate,
            "timeline": timeline, "narration": narration, "number_frames": number_frames,
            "scene_timings": scene_timings, "frames_after": frames_after, "components": components,
            "narration_digest": None if timeline is None else compute_narration_digest(narration=narration,
                                                                                       timeline=timeline),
            "previous_record": read_chapter_record(series_folder=storyboard["series_folder"],
                                                   output_name=storyboard["output_name"], settings=settings)}


def list_previous_scene_entries(previous_record: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Gives the scenes recorded by the last build of a chapter with the scene cache, none for a chapter never built or
    built before the scene cache.

    Args:
        previous_record (Optional[Dict[str, Any]]): The record of the last build, or None.

    Returns:
        List[Dict[str, Any]]: The recorded scenes, in order.
    """
    if previous_record is None or "scene_cache" not in previous_record:
        return []
    return previous_record["scene_cache"]["scenes"]


def find_reusable_segment(fingerprint: str, settings: BuildSettings) -> Optional[Dict[str, Any]]:
    """
    Gives the record of the cached segment of a fingerprint when it can be reused: complete on disk, and every file
    its HTML page loaded when it was rendered unchanged since.

    Args:
        fingerprint (str): The fingerprint of the scene.
        settings (BuildSettings): The settings of the build.

    Returns:
        Optional[Dict[str, Any]]: The record of the segment, None when the scene must be rendered.
    """
    segment_record = read_segment_record(fingerprint=fingerprint, settings=settings)
    if segment_record is None or list_changed_files(file_digests=segment_record["served_files"], settings=settings):
        return None
    return segment_record


def resolve_chapter_scenes(plan: Dict[str, Any], settings: BuildSettings,
                           assume_unchanged_crossfades: bool) -> List[Dict[str, Any]]:
    """
    Follows the fingerprints of the scenes of a planned chapter in order without rendering: every fingerprint needs
    the digest of the last frame of the previous scene, known from its segment in the cache or from the record of the
    last build, and unknown after a scene that must be rendered again (its new last frame decides). The drift check
    assumes that such a frame did not change when the scene after it did not change either, so that only that scene
    is listed as depending on the crossfade and the following ones are followed as usual; a build never assumes.

    Args:
        plan (Dict[str, Any]): The chapter of plan_chapter.
        settings (BuildSettings): The settings of the build.
        assume_unchanged_crossfades (bool): Whether an unknown incoming frame is taken as the recorded one when the
            content of the scene matches a recorded scene (the drift check).

    Returns:
        List[Dict[str, Any]]: Per scene its fingerprint (None when unknown), its incoming frame digest (None when
            unknown), whether that frame was assumed, its reusable segment record (or None), the recorded files of its
            HTML page that changed, and the digest of its last frame (None when unknown).
    """
    previous_entries = list_previous_scene_entries(previous_record=plan["previous_record"])
    recorded_scenes = {entry["fingerprint"]: entry for entry in previous_entries}
    recorded_contents = {entry["content"]: entry for entry in previous_entries}
    incoming_frame_digest = compute_black_frame_digest()
    resolutions = []
    for components in plan["components"]:
        # An unknown incoming frame taken as the recorded one by the drift check when the scene did not change
        assumed_incoming_frame = assume_unchanged_crossfades and incoming_frame_digest is None and \
            components["content"] in recorded_contents
        if assumed_incoming_frame:
            incoming_frame_digest = recorded_contents[components["content"]]["incoming_frame"]

        # A scene whose timing or incoming frame is unknown has no fingerprint yet, nor the scenes after it
        if components["content"] is None or incoming_frame_digest is None:
            resolutions.append({"fingerprint": None, "incoming_frame": incoming_frame_digest,
                                "assumed_incoming_frame": False, "segment": None, "changed_files": [],
                                "last_frame_digest": None})
            incoming_frame_digest = None
            continue
        fingerprint = compute_scene_fingerprint(content=components["content"],
                                                incoming_frame_digest=incoming_frame_digest)

        # Last frame from the segment of the cache, else from the record when the files of its page did not change
        segment_record = read_segment_record(fingerprint=fingerprint, settings=settings)
        recorded_scene = recorded_scenes.get(fingerprint)
        known_scene = segment_record if segment_record is not None else recorded_scene
        changed_files = [] if known_scene is None else list_changed_files(file_digests=known_scene["served_files"],
                                                                          settings=settings)
        last_frame_digest = None if known_scene is None or changed_files else known_scene["last_frame_digest"]
        resolutions.append({"fingerprint": fingerprint, "incoming_frame": incoming_frame_digest,
                            "assumed_incoming_frame": assumed_incoming_frame,
                            "segment": None if segment_record is None or changed_files else segment_record,
                            "changed_files": changed_files, "last_frame_digest": last_frame_digest})
        incoming_frame_digest = last_frame_digest
    return resolutions


def find_kept_chapter(plan: Dict[str, Any], resolutions: List[Dict[str, Any]],
                      settings: BuildSettings) -> Optional[Dict[str, Any]]:
    """
    Gives the record of the last build of a chapter when its video can be kept as it is: every scene fingerprint known
    and unchanged, the files its HTML pages loaded unchanged, the same narration, and its video and subtitles in the
    chapter videos folder.

    Args:
        plan (Dict[str, Any]): The chapter of plan_chapter.
        resolutions (List[Dict[str, Any]]): The scenes of resolve_chapter_scenes.
        settings (BuildSettings): The settings of the build.

    Returns:
        Optional[Dict[str, Any]]: The record of the kept chapter, None when the chapter must be built.
    """
    previous_record = plan["previous_record"]
    if previous_record is None or "scene_cache" not in previous_record or plan["narration_digest"] is None:
        return None
    if any(resolution["fingerprint"] is None or resolution["changed_files"] or resolution["assumed_incoming_frame"]
           for resolution in resolutions):
        return None
    composition = compute_composition(fingerprints=[resolution["fingerprint"] for resolution in resolutions],
                                      narration_digest=plan["narration_digest"])
    series_folder = settings.chapter_videos_folder / previous_record["series_folder"]
    files_present = (series_folder / previous_record["video"]).exists() and \
        (series_folder / previous_record["subtitles"]).exists()
    return previous_record if previous_record["scene_cache"]["composition"] == composition and files_present else None


def describe_scene_reasons(scene_index: int, components: Dict[str, Any], previous_entry: Optional[Dict[str, Any]],
                           has_scene_cache_record: bool, incoming_frame_digest: Optional[str],
                           changed_files: List[str]) -> List[str]:
    """
    Says why a scene is, or would be, rendered again: a new scene, the components that changed, the frame it crossfades
    from (the last frame of the previous scene) changed or unknown yet, files its HTML page loaded that changed, or a
    segment missing from the cache.

    Args:
        scene_index (int): The position of the scene, from 0, the previous scene being numbered scene_index.
        components (Dict[str, Any]): The components of the scene, from compute_scene_components.
        previous_entry (Optional[Dict[str, Any]]): The matching scene of the last build, None for a new scene.
        has_scene_cache_record (bool): Whether the last build of the chapter recorded its scenes.
        incoming_frame_digest (Optional[str]): The digest of the frame the scene crossfades from, None when unknown.
        changed_files (List[str]): The files loaded by its HTML page that changed since its rendering.

    Returns:
        List[str]: The reasons, a segment missing from the cache when nothing else changed.
    """
    if previous_entry is None:
        return ["new scene" if has_scene_cache_record else "first build with the scene cache"]
    if components["content"] != previous_entry["content"]:
        return describe_component_changes(previous_entry=previous_entry, components=components)
    if incoming_frame_digest is None:
        return [f"crossfades from the last frame of scene {scene_index}, which is rendered again: rendered again only "
                f"if that frame changes"]
    if incoming_frame_digest != previous_entry["incoming_frame"]:
        return [f"the last frame of scene {scene_index}, which it crossfades from, changed"]
    if changed_files:
        return [f"animation changed: {', '.join(changed_files)}"]
    return ["segment missing from the scene cache"]


def render_chapter_scenes(plan: Dict[str, Any], settings: BuildSettings) -> List[Dict[str, Any]]:
    """
    Reuses or renders every scene of a planned chapter, in order: a scene whose fingerprint has a reusable segment in
    the cache is reused, any other is drawn by generate_scene_frames from the last frame of the previous scene (read
    from its segment when that scene was reused) and encoded into a new segment, Chrome being started only when an
    HTML scene is rendered.

    Args:
        plan (Dict[str, Any]): The chapter of plan_chapter, with its timeline.
        settings (BuildSettings): The settings of the build.

    Returns:
        List[Dict[str, Any]]: The entry of every scene for the chapter record: title, kind, fingerprint, content and
            component digests, incoming frame and last frame digests, portable scene and file digests, files served to
            its HTML page, frame count, render seconds, whether it was reused and why it was rendered.

    Raises:
        RuntimeError: If a scene gives another frame count than its timing.
    """
    storyboard = plan["storyboard"]
    scenes = storyboard["scenes"]
    previous_entries = list_previous_scene_entries(previous_record=plan["previous_record"])
    matches = match_previous_scenes(previous_entries=previous_entries, scene_components=plan["components"],
                                    scenes=scenes)
    fonts = load_fonts()
    log_path = settings.cache_folder / "tracks" / f"{storyboard['output_name']}_segment_ffmpeg.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    incoming_frame: Optional[numpy.ndarray] = create_black_frame()
    incoming_frame_digest = compute_black_frame_digest()
    previous_fingerprint = None
    entries = []
    with contextlib.ExitStack() as exit_stack:
        html_capture = None
        for scene_index, (scene, scene_timing, components) in enumerate(zip(scenes, plan["timeline"],
                                                                             plan["components"])):
            fingerprint = compute_scene_fingerprint(content=components["content"],
                                                    incoming_frame_digest=incoming_frame_digest)
            segment_record = find_reusable_segment(fingerprint=fingerprint, settings=settings)
            previous_entry = None if matches[scene_index] is None else previous_entries[matches[scene_index]]
            reasons = []

            # A scene without reusable segment is drawn from the incoming frame, read from the cache when the
            # previous scene was reused, in a Chrome started for the first HTML scene rendered
            if segment_record is None:
                stale_record = read_segment_record(fingerprint=fingerprint, settings=settings)
                reasons = describe_scene_reasons(
                    scene_index=scene_index, components=components, previous_entry=previous_entry,
                    has_scene_cache_record=bool(previous_entries), incoming_frame_digest=incoming_frame_digest,
                    changed_files=[] if stale_record is None else list_changed_files(
                        file_digests=stale_record["served_files"], settings=settings))
                if incoming_frame is None:
                    incoming_frame = load_last_frame(fingerprint=previous_fingerprint, settings=settings)
                if scene["kind"] == "html" and html_capture is None:
                    html_capture = exit_stack.enter_context(HtmlSceneCapture(settings=settings))
                context = f"{storyboard['output_name']}, scene {scene_index + 1} ({scene.get('title', scene['kind'])})"
                frames = generate_scene_frames(series_label=storyboard["series_label"], scene=scene,
                                               scene_timing=make_scene_local_timing(scene_timing=scene_timing),
                                               pace=storyboard["pace"], scene_index=scene_index,
                                               scene_count=len(scenes),
                                               frames_after_scene=plan["frames_after"][scene_index],
                                               incoming_frame=incoming_frame, fonts=fonts,
                                               html_capture=html_capture if scene["kind"] == "html" else None,
                                               context=context)
                frame_count, last_frame, render_seconds = encode_segment_video(frames=frames, fingerprint=fingerprint,
                                                                               settings=settings, log_path=log_path)
                if frame_count != scene_timing["frame_count"]:
                    raise RuntimeError(f"{context}: {frame_count} frames drawn, {scene_timing['frame_count']} timed.")

                # Files the HTML page loaded, by portable path so that a moved builder or project keeps the segment,
                # checked before the segment is reused; last frame and record of the segment
                path_roots = list_path_roots(settings=settings)
                served_files = {make_paths_portable(value=str(served_path), path_roots=path_roots):
                                compute_file_digest(file_path=served_path)
                                for served_path in html_capture.list_served_files()} if scene["kind"] == "html" else {}
                segment_record = {"fingerprint": fingerprint, "scene": context, "frame_count": frame_count,
                                  "last_frame_digest": compute_frame_digest(frame=last_frame),
                                  "render_seconds": round(render_seconds, 2), "served_files": served_files}
                store_segment_files(fingerprint=fingerprint, last_frame=last_frame, segment_record=segment_record,
                                    settings=settings)
                incoming_frame = last_frame
            else:
                incoming_frame = None

            # Entry of the scene, and the frame the next scene crossfades from
            entries.append({"index": scene_index + 1, "title": scene.get("title", scene.get("heading")),
                            "kind": scene["kind"], "fingerprint": fingerprint, "content": components["content"],
                            "incoming_frame": incoming_frame_digest, "digests": components["digests"],
                            "resolved": components["resolved"], "files": components["files"],
                            "served_files": segment_record["served_files"],
                            "frame_count": segment_record["frame_count"],
                            "last_frame_digest": segment_record["last_frame_digest"],
                            "render_seconds": segment_record["render_seconds"], "reused": not reasons,
                            "reasons": reasons})
            incoming_frame_digest = segment_record["last_frame_digest"]
            previous_fingerprint = fingerprint
    return entries


def keep_chapter(kept_record: Dict[str, Any], start_time: float, settings: BuildSettings) -> Dict[str, Any]:
    """
    Keeps the video of a chapter whose composition did not change: its record, narration check included, gets the
    summary of this build (every scene reused, the rendering time saved) and is written back.

    Args:
        kept_record (Dict[str, Any]): The record of the last build of the chapter.
        start_time (float): The time the build of the chapter started.
        settings (BuildSettings): The settings of the build.

    Returns:
        Dict[str, Any]: The record of the kept chapter.
    """
    scene_entries = kept_record["scene_cache"]["scenes"]
    kept_record["scene_cache"]["build"] = {
        "chapter_kept": True, "scenes_reused": len(scene_entries), "scenes_rendered": 0, "render_seconds": 0.0,
        "saved_seconds": round(sum(entry["render_seconds"] for entry in scene_entries), 1),
        "build_seconds": round(time.time() - start_time, 1), "rendered_scenes": []}
    series_folder = settings.chapter_videos_folder / kept_record["series_folder"]
    (series_folder / f"{kept_record['output_name']}.json").write_text(data=json.dumps(obj=kept_record, indent=2),
                                                                      encoding="utf-8")
    print(f"{series_folder / kept_record['video']}: unchanged, {len(scene_entries)} scenes reused, chapter kept "
          f"(about {kept_record['scene_cache']['build']['saved_seconds']:.0f} s of rendering saved)")
    return kept_record


def make_video(storyboard_path: Path, settings: BuildSettings) -> Dict[str, Any]:
    """
    Makes the video of a storyboard into the chapter videos folder of the cache, where join_series_video of
    series_video.py finds it: the narration (cached sentences reused), its WAV track, the subtitles, every scene reused
    from the scene cache or rendered into it, the segments joined with the narration and checked, and the record of the
    chapter. A chapter whose composition matches its record is kept as it is.

    Args:
        storyboard_path (Path): The YAML storyboard.
        settings (BuildSettings): The settings of the build.

    Returns:
        Dict[str, Any]: The record of the chapter: series, chapter, title, files, duration, scenes with their titles
            and times, sentences with their times, the counts of cached and synthesized sentences, and the scene cache
            (composition, scene entries, and the summary of this build: scenes reused and rendered, time saved).

    Raises:
        RuntimeError: If a scene gives another frame count than its timing, or the joined video fails its check.
    """
    start_time = time.time()
    plan = plan_chapter(storyboard_path=storyboard_path, settings=settings, synthesize_missing=True)
    kept_record = find_kept_chapter(plan=plan, resolutions=resolve_chapter_scenes(
        plan=plan, settings=settings, assume_unchanged_crossfades=False), settings=settings)
    if kept_record is not None:
        return keep_chapter(kept_record=kept_record, start_time=start_time, settings=settings)
    storyboard, timeline = plan["storyboard"], plan["timeline"]

    # Narration track and subtitles next to the video
    series_folder = settings.chapter_videos_folder / storyboard["series_folder"]
    series_folder.mkdir(parents=True, exist_ok=True)
    output_name = storyboard["output_name"]
    narration_path = settings.cache_folder / "tracks" / f"{output_name}_narration.wav"
    write_wav(samples=plan["narration"], sample_rate=plan["sample_rate"], wav_path=narration_path)
    subtitles_path = series_folder / f"{output_name}.srt"
    write_subtitles(timeline=timeline, subtitles_path=subtitles_path)

    # Every scene reused or rendered, then the segments joined with the narration and the result checked
    scene_entries = render_chapter_scenes(plan=plan, settings=settings)
    video_path = series_folder / f"{output_name}.mp4"
    segment_paths = [find_segment_paths(fingerprint=entry["fingerprint"], settings=settings)["video"]
                     for entry in scene_entries]
    assemble_chapter_video(segment_paths=segment_paths, narration_path=narration_path, video_path=video_path,
                           log_path=settings.cache_folder / "tracks" / f"{output_name}_ffmpeg.log",
                           thread_count=settings.thread_count)
    video_check = check_chapter_video(video_path=video_path, expected_frame_count=plan["number_frames"])

    # Summary of the scene cache for this build: scenes reused and rendered, the rendering time saved estimated from
    # the time every reused scene took when it was rendered
    rendered_entries = [entry for entry in scene_entries if not entry["reused"]]
    build_summary = {"chapter_kept": False, "scenes_reused": len(scene_entries) - len(rendered_entries),
                     "scenes_rendered": len(rendered_entries),
                     "render_seconds": round(sum(entry["render_seconds"] for entry in rendered_entries), 1),
                     "saved_seconds": round(sum(entry["render_seconds"] for entry in scene_entries
                                                if entry["reused"]), 1),
                     "build_seconds": round(time.time() - start_time, 1),
                     "rendered_scenes": [{"index": entry["index"], "title": entry["title"],
                                          "reasons": entry["reasons"]} for entry in rendered_entries]}

    # Record of the chapter, read by the transcription check and by the join of the series video
    record = {"series": storyboard["series"], "series_folder": storyboard["series_folder"],
              "series_title": storyboard["series_title"],
              "chapter": storyboard["chapter"], "title": storyboard["title"], "output_name": output_name,
              "storyboard": str(storyboard_path), "video": video_path.name, "subtitles": subtitles_path.name,
              "duration": plan["number_frames"] / FRAMES_PER_SECOND, "sentence_counts": plan["sentence_counts"],
              "build_seconds": build_summary["build_seconds"],
              "summary": next((scene["items"] for scene in storyboard["scenes"] if scene["kind"] == "summary"), []),
              "scenes": [{"title": scene.get("title", scene.get("heading")), "kind": scene["kind"],
                          "start": scene_timing["start"], "end": scene_timing["end"],
                          "code_reference": scene.get("code_reference"),
                          "sentences": scene_timing["sentences"]}
                         for scene, scene_timing in zip(storyboard["scenes"], timeline)],
              "scene_cache": {"composition": compute_composition(fingerprints=[entry["fingerprint"]
                                                                               for entry in scene_entries],
                                                                 narration_digest=plan["narration_digest"]),
                              "narration_digest": plan["narration_digest"], "video_check": video_check,
                              "build": build_summary, "scenes": scene_entries}}
    (series_folder / f"{output_name}.json").write_text(data=json.dumps(obj=record, indent=2), encoding="utf-8")
    print(f"{video_path}: {record['duration']:.1f} s, {len(timeline)} scenes ({build_summary['scenes_reused']} "
          f"reused, {build_summary['scenes_rendered']} rendered, about {build_summary['saved_seconds']:.0f} s of "
          f"rendering saved), {sum(len(scene_timing['sentences']) for scene_timing in timeline)} sentences "
          f"({plan['sentence_counts']['synthesized']} synthesized), built in {record['build_seconds']:.0f} s")
    return record


def check_chapter_drift(storyboard_path: Path, settings: BuildSettings) -> Dict[str, Any]:
    """
    Says, without synthesizing nor rendering anything, what a build would do with a chapter: keep it, or render some
    of its scenes again, each with its reasons (the texts changed, quoted word by word, a figure, an animation or the
    timing changed, a new scene, a crossfade from a scene rendered again). A scene whose narration is not synthesized
    yet has no timing, and the scenes after a scene rendered again depend on its new last frame: such a scene whose
    own content did not change is listed as rendered again only if that frame changes.

    Args:
        storyboard_path (Path): The YAML storyboard.
        settings (BuildSettings): The settings of the build.

    Returns:
        Dict[str, Any]: The chapter (series, number, title, output name), its state ("kept", "rebuilt" or "new"), the
            scene count, the scenes reused, and the scenes to render or depending on a crossfade, with their reasons.
    """
    plan = plan_chapter(storyboard_path=storyboard_path, settings=settings, synthesize_missing=False)
    resolutions = resolve_chapter_scenes(plan=plan, settings=settings, assume_unchanged_crossfades=True)
    storyboard = plan["storyboard"]
    scenes = storyboard["scenes"]
    chapter = {"series": storyboard["series"], "chapter": storyboard["chapter"], "title": storyboard["title"],
               "output_name": storyboard["output_name"], "scene_count": len(scenes), "scenes_reused": 0,
               "scenes": []}
    if find_kept_chapter(plan=plan, resolutions=resolutions, settings=settings) is not None:
        return {**chapter, "state": "kept", "scenes_reused": len(scenes)}

    # Every scene either reused from its segment, or listed with its reasons
    previous_entries = list_previous_scene_entries(previous_record=plan["previous_record"])
    matches = match_previous_scenes(previous_entries=previous_entries, scene_components=plan["components"],
                                    scenes=scenes)
    for scene_index, (scene, components, resolution) in enumerate(zip(scenes, plan["components"], resolutions)):
        if resolution["segment"] is not None and not resolution["assumed_incoming_frame"]:
            chapter["scenes_reused"] += 1
            continue

        # A scene after a scene rendered again, itself unchanged, depends on the new last frame of that scene
        previous_entry = None if matches[scene_index] is None else previous_entries[matches[scene_index]]
        depends_on_crossfade = resolution["assumed_incoming_frame"] and resolution["segment"] is not None
        reasons = describe_scene_reasons(scene_index=scene_index, components=components, previous_entry=previous_entry,
                                         has_scene_cache_record=bool(previous_entries),
                                         incoming_frame_digest=None if depends_on_crossfade else
                                         resolution["incoming_frame"], changed_files=resolution["changed_files"])
        chapter["scenes"].append({"index": scene_index + 1, "title": scene.get("title", scene.get("heading")),
                                  "reasons": reasons, "depends_on_crossfade": depends_on_crossfade})
    return {**chapter, "state": "new" if plan["previous_record"] is None else "rebuilt"}


def format_chapter_drift(chapter_drift: Dict[str, Any]) -> List[str]:
    """
    Writes the drift of a chapter as the lines the drift check prints: the chapter and what happens to it, then one
    line per scene to render with its reasons.

    Args:
        chapter_drift (Dict[str, Any]): The drift of check_chapter_drift.

    Returns:
        List[str]: The lines, the scene lines indented.
    """
    heading = f'{chapter_drift["series"]} {chapter_drift["chapter"]} "{chapter_drift["title"]}" ' \
              f'({chapter_drift["output_name"]})'
    if chapter_drift["state"] == "kept":
        return [f"{heading}: unchanged, chapter video kept ({chapter_drift['scene_count']} scenes)"]

    # Scenes rendered for sure, and those depending on the frame they crossfade from
    certain_count = sum(1 for scene in chapter_drift["scenes"] if not scene["depends_on_crossfade"])
    possible_count = len(chapter_drift["scenes"]) - certain_count
    state = "never built" if chapter_drift["state"] == "new" else "rebuilt"
    lines = [f"{heading}: {state}, {certain_count} of {chapter_drift['scene_count']} scenes to render"
             + (f", {possible_count} more if the frame they crossfade from changes" if possible_count else "")
             + f", {chapter_drift['scenes_reused']} reused"]
    lines += [f'  scene {scene["index"]} "{scene["title"]}": {"; ".join(scene["reasons"])}'
              for scene in chapter_drift["scenes"]]
    return lines
