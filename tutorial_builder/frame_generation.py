"""
Generation of the frames of a tutorial video, one scene at a time, from its loaded storyboard and the timing of the
scene counted from its own start: at every frame, the scene is drawn in its state (the camera of a figure between two
views, a curve being uncovered, a command being typed, an HTML scene captured at that time), faded from the previous
sentence of the scene, crossfaded from the last frame of the previous scene, with the caption of the sentence spoken and
the progress bar. A frame where nothing moves is drawn once per sentence and reused. The frames of a scene depend only
on what its fingerprint holds (scene_fingerprints.py), so that video_encoding.py encodes every scene into its own
segment of the scene cache and reuses it while its fingerprint does not change; previews.py draws one settled frame per
sentence with the same functions.
"""

import hashlib
import math

import numpy

from PIL import Image, ImageFont
from typing import Any, Dict, Iterator, Optional

from tutorial_builder.animation_rendering import HtmlSceneCapture
from tutorial_builder.layout import (ACCENT_COLOUR, CAPTION_BAND_HEIGHT, CAPTION_TOP, CONTENT_MARGIN, CONTENT_TOP,
                                     FRAMES_PER_SECOND, PROGRESS_BAR_HEIGHT, PROGRESS_TRACK_COLOUR, VIDEO_HEIGHT,
                                     VIDEO_WIDTH, create_scene_background)
from tutorial_builder.scene_rendering import (compute_typing_schedule, find_sentence_view, interpolate_view,
                                              render_caption_band, render_code_scene, render_image_scene,
                                              render_summary, render_terminal_frame, render_terminal_window,
                                              render_text_panel, render_title_card, smooth_step)

# Fades between two scenes and at both ends of the video, and over the start of a new sentence of a scene, eased at
# both ends by smooth_step; the frames of the fade to black, past which a later frame no longer changes a scene
CROSSFADE_SECONDS = 0.5
SENTENCE_FADE_SECONDS = 0.35
CROSSFADE_FRAMES = math.ceil(CROSSFADE_SECONDS * FRAMES_PER_SECOND)

# Duration of a camera move between two views of a figure
CAMERA_MOVE_SECONDS = 0.9


def compute_settled_content_state(scene: Dict[str, Any], active_sentence_index: int) -> Dict[str, Any]:
    """
    Gives the state of the content of a scene once the animations of a sentence are finished: the view of that
    sentence, its reveal and the earlier ones complete and the later ones not started. It is the state of the previews
    and of every frame where nothing moves.

    Args:
        scene (Dict[str, Any]): The scene.
        active_sentence_index (int): The sentence of the scene, -1 before the first one.

    Returns:
        Dict[str, Any]: The view_box (None without views), reveal_progresses (None without reveals), and the
            animating and camera_moving flags, both False.
    """
    view_box = None
    reveal_progresses = None
    if scene["kind"] == "image" and scene.get("views"):
        view_box = find_sentence_view(scene=scene, sentence_index=active_sentence_index)
    if scene["kind"] == "image" and scene.get("reveals"):
        reveal_progresses = [1.0 if reveal["sentence"] <= active_sentence_index else 0.0 for reveal in scene["reveals"]]
    return {"view_box": view_box, "reveal_progresses": reveal_progresses, "animating": False, "camera_moving": False}


def compute_content_state(scene: Dict[str, Any], scene_timing: Dict[str, Any], frame_time: float,
                          active_sentence_index: int) -> Dict[str, Any]:
    """
    Gives the state of the content of an image scene at a frame of the video: the camera between the views of the
    previous and of the current sentence while it moves after the start of the sentence, and the progress of the
    reveal of the current sentence over its duration, with whether something moves at this frame.

    Args:
        scene (Dict[str, Any]): The scene.
        scene_timing (Dict[str, Any]): The start and end of the scene and of its sentences from the start of the
            scene, from make_scene_local_timing.
        frame_time (float): The time of the frame from the start of the scene.
        active_sentence_index (int): The sentence being spoken, or last spoken, -1 before the first one.

    Returns:
        Dict[str, Any]: The state of compute_settled_content_state, moved to the frame time.
    """
    state = compute_settled_content_state(scene=scene, active_sentence_index=active_sentence_index)
    if active_sentence_index < 0:
        return state
    sentence = scene_timing["sentences"][active_sentence_index]
    elapsed_seconds = frame_time - sentence["start"]

    # Camera moving from the view of the previous sentence to the view of this one
    if state["view_box"] is not None and elapsed_seconds < CAMERA_MOVE_SECONDS:
        previous_view_box = find_sentence_view(scene=scene, sentence_index=active_sentence_index - 1)
        if previous_view_box != state["view_box"]:
            state["view_box"] = interpolate_view(start_box=previous_view_box, end_box=state["view_box"],
                                                 progress=max(0.0, elapsed_seconds) / CAMERA_MOVE_SECONDS)
            state["animating"] = True
            state["camera_moving"] = True

    # Reveal of this sentence uncovered over the time the sentence is spoken
    if state["reveal_progresses"] is not None:
        for reveal_index, reveal in enumerate(scene["reveals"]):
            if reveal["sentence"] == active_sentence_index:
                progress = min(1.0, max(0.0, elapsed_seconds / max(sentence["end"] - sentence["start"], 1e-6)))
                state["reveal_progresses"][reveal_index] = progress
                state["animating"] = state["animating"] or progress < 1.0
    return state


def render_scene_content(series_label: str, scene: Dict[str, Any], fonts: Dict[str, ImageFont.FreeTypeFont],
                         active_sentence_index: int, content_state: Dict[str, Any]) -> Image.Image:
    """
    Draws a scene drawn in Python (not a terminal nor an HTML scene) by its kind, in the state of its content: the
    figures with their camera and reveals, and the excerpts, panels, cards and recaps with the highlights of the
    sentence being spoken.

    Args:
        series_label (str): The series and chapter of the video.
        scene (Dict[str, Any]): The scene.
        fonts (Dict[str, ImageFont.FreeTypeFont]): The fonts of load_fonts.
        active_sentence_index (int): The sentence of the scene being spoken, or last spoken, -1 before the first one.
        content_state (Dict[str, Any]): The state of compute_content_state or compute_settled_content_state.

    Returns:
        Image.Image: The frame of the scene, without caption.

    Raises:
        ValueError: If the kind of the scene is not drawn in Python.
    """
    if scene["kind"] == "image":
        return render_image_scene(series_label=series_label, scene=scene, fonts=fonts,
                                  active_sentence_index=active_sentence_index, view_box=content_state["view_box"],
                                  reveal_progresses=content_state["reveal_progresses"])
    if scene["kind"] in ("yaml", "code"):
        return render_code_scene(series_label=series_label, scene=scene, fonts=fonts,
                                 active_sentence_index=active_sentence_index)
    if scene["kind"] == "summary":
        return render_summary(series_label=series_label, scene=scene, fonts=fonts,
                              active_sentence_index=active_sentence_index)
    renderers = {"title_card": render_title_card, "text_panel": render_text_panel}
    if scene["kind"] not in renderers:
        raise ValueError(f"The scene kind {scene['kind']!r} is not drawn by render_scene_content.")
    return renderers[scene["kind"]](series_label=series_label, scene=scene, fonts=fonts)


def compose_html_frame(series_label: str, scene: Dict[str, Any], fonts: Dict[str, ImageFont.FreeTypeFont],
                       content_image: Image.Image, background_cache: Dict[str, Image.Image]) -> Image.Image:
    """
    Places the content captured from an HTML scene on the background of its scene, under its title bar.

    Args:
        series_label (str): The series and chapter of the video.
        scene (Dict[str, Any]): The html scene.
        fonts (Dict[str, ImageFont.FreeTypeFont]): The fonts of load_fonts.
        content_image (Image.Image): The content area captured from Chrome.
        background_cache (Dict[str, Image.Image]): The background of the scene, drawn once and kept under "background".

    Returns:
        Image.Image: The frame of the scene, without caption.
    """
    if "background" not in background_cache:
        background_cache["background"] = create_scene_background(series_label=series_label,
                                                                 scene_title=scene["title"],
                                                                 code_reference=scene.get("code_reference"),
                                                                 fonts=fonts)
    frame = background_cache["background"].copy()
    frame.paste(im=content_image, box=(CONTENT_MARGIN, CONTENT_TOP))
    return frame


def find_active_sentence(scene_timing: Dict[str, Any], frame_time: float) -> int:
    """
    Gives the sentence of a scene being spoken, or last spoken, at a time of the scene.

    Args:
        scene_timing (Dict[str, Any]): The timing of the scene from its start, from make_scene_local_timing.
        frame_time (float): The time of the frame from the start of the scene.

    Returns:
        int: The index of the sentence, -1 before the first one.
    """
    started_sentences = [index for index, sentence in enumerate(scene_timing["sentences"])
                         if frame_time >= sentence["start"]]
    return started_sentences[-1] if started_sentences else -1


def create_black_frame() -> numpy.ndarray:
    """
    Gives the black frame the first scene of a video fades in from, as every other scene crossfades from the last
    frame of the scene before it.

    Returns:
        numpy.ndarray: The [VIDEO_HEIGHT, VIDEO_WIDTH, 3] uint8 black frame.
    """
    return numpy.zeros(shape=(VIDEO_HEIGHT, VIDEO_WIDTH, 3), dtype=numpy.uint8)


def compute_frame_digest(frame: numpy.ndarray) -> str:
    """
    Gives the SHA-256 of a frame as the next scene crossfades from it, the incoming frame of the fingerprint of that
    scene (scene_fingerprints.py): the rows of the progress bar are left out, generate_scene_frames drawing its own bar
    over them after the crossfade, so that a scene is reused when only the bar of the frame before it changed.

    Args:
        frame (numpy.ndarray): The [VIDEO_HEIGHT, VIDEO_WIDTH, 3] uint8 frame.

    Returns:
        str: The hexadecimal digest.
    """
    visible_rows = numpy.ascontiguousarray(a=frame[:VIDEO_HEIGHT - PROGRESS_BAR_HEIGHT])
    return hashlib.sha256(f"{visible_rows.shape} {visible_rows.dtype} ".encode(encoding="utf-8") +
                          visible_rows.tobytes()).hexdigest()


def generate_scene_frames(series_label: str, scene: Dict[str, Any], scene_timing: Dict[str, Any], pace: float,
                          scene_index: int, scene_count: int, frames_after_scene: int, incoming_frame: numpy.ndarray,
                          fonts: Dict[str, ImageFont.FreeTypeFont], html_capture: Optional[HtmlSceneCapture],
                          context: str) -> Iterator[numpy.ndarray]:
    """
    Yields every frame of one scene in order, drawn from the timing of the scene counted from its own start, so that
    the frames depend only on what the fingerprint of the scene holds (scene_fingerprints.py): the scene, its timing,
    the pace, the series label, its place in the chapter (the progress bar, the fade to black) and the frame it
    crossfades from. The scene cache keeps these frames as one video segment and video_encoding.py joins the segments
    of a chapter. The frame of the scene is drawn once per spoken sentence while nothing moves, at every frame for a
    terminal and while a camera, a reveal or an HTML element moves, faded from the content of the previous sentence
    when a sentence starts (unless the camera moves, or the scene is an HTML scene, which eases its own changes), under
    the caption band of the sentence spoken or last spoken, crossfaded from the incoming frame over its first half
    second, faded to black when the video ends within half a second, and above a progress bar filling scene by scene.

    Args:
        series_label (str): The series and chapter of the video, shown in the title bar.
        scene (Dict[str, Any]): The scene of the loaded storyboard.
        scene_timing (Dict[str, Any]): The timing of the scene from its start, from make_scene_local_timing.
        pace (float): The pace of the storyboard, timing the typing of a terminal.
        scene_index (int): The position of the scene in the chapter, from 0.
        scene_count (int): The number of scenes of the chapter.
        frames_after_scene (int): The frames of the video after this scene, clipped to CROSSFADE_FRAMES (no later frame
            changes the fade to black); 0 for the last scene.
        incoming_frame (numpy.ndarray): The last frame of the previous scene, or the black frame for the first one.
        fonts (Dict[str, ImageFont.FreeTypeFont]): The fonts of load_fonts.
        html_capture (Optional[HtmlSceneCapture]): The started capture of the HTML scenes, None when the scene is not an
            HTML scene.
        context (str): The chapter and scene, for the error messages.

    Yields:
        numpy.ndarray: The [VIDEO_HEIGHT, VIDEO_WIDTH, 3] uint8 frames.
    """
    scene_frame_count = scene_timing["frame_count"]
    empty_band = numpy.asarray(a=render_caption_band(text=None, fonts=fonts))

    # What is prepared on entering the scene: its terminal window and typing times, its HTML page, its caption bands,
    # its still frames
    if scene["kind"] == "terminal":
        terminal_window = render_terminal_window(series_label=series_label, scene=scene, fonts=fonts)
        typing_schedule = compute_typing_schedule(lines=scene["lines"], pace=pace)
    if scene["kind"] == "html":
        html_capture.load_scene(scene=scene, scene_timing=scene_timing, context=context)
    static_frames = {}
    background_cache = {}
    faded_sentence_index = -1
    fade_source_frame = None
    last_content_frame = None
    caption_bands = [numpy.asarray(a=render_caption_band(text=sentence["text"], fonts=fonts))
                     for sentence in scene_timing["sentences"]]
    for frame_index in range(scene_frame_count):
        # Time of the frame from the start of the scene
        elapsed_seconds = frame_index / FRAMES_PER_SECOND
        active_sentence_index = find_active_sentence(scene_timing=scene_timing, frame_time=elapsed_seconds)
        camera_moving = False

        # Content of the scene: a terminal typed at every frame, an HTML scene captured (once per sentence when still),
        # the other scenes drawn once per sentence while nothing moves and at every frame while something moves
        if scene["kind"] == "terminal":
            frame = numpy.array(object=render_terminal_frame(background=terminal_window, scene=scene, fonts=fonts,
                                                             elapsed_seconds=elapsed_seconds,
                                                             schedule=typing_schedule))
        elif scene["kind"] == "html":
            content_image, _ = html_capture.capture(scene_time=elapsed_seconds, context=context)
            frame = numpy.array(object=compose_html_frame(series_label=series_label, scene=scene, fonts=fonts,
                                                          content_image=content_image,
                                                          background_cache=background_cache))
        else:
            content_state = compute_content_state(scene=scene, scene_timing=scene_timing, frame_time=elapsed_seconds,
                                                  active_sentence_index=active_sentence_index)
            camera_moving = content_state["camera_moving"]
            if content_state["animating"]:
                frame = numpy.array(object=render_scene_content(series_label=series_label, scene=scene, fonts=fonts,
                                                                active_sentence_index=active_sentence_index,
                                                                content_state=content_state))
            else:
                if active_sentence_index not in static_frames:
                    static_frames[active_sentence_index] = numpy.asarray(a=render_scene_content(
                        series_label=series_label, scene=scene, fonts=fonts,
                        active_sentence_index=active_sentence_index, content_state=content_state))
                frame = static_frames[active_sentence_index].copy()

        # Fade from the content of the previous sentence over the start of a new one, for the scenes drawn in Python
        # whose camera does not move
        if scene["kind"] not in ("terminal", "html"):
            if active_sentence_index != faded_sentence_index:
                fade_source_frame = None if camera_moving else last_content_frame
                faded_sentence_index = active_sentence_index
            if fade_source_frame is not None and active_sentence_index >= 0:
                fade_seconds = elapsed_seconds - scene_timing["sentences"][active_sentence_index]["start"]
                if fade_seconds < SENTENCE_FADE_SECONDS:
                    blend = smooth_step(progress=fade_seconds / SENTENCE_FADE_SECONDS)
                    frame = (fade_source_frame * (1.0 - blend) + frame * blend).astype(numpy.uint8)
            last_content_frame = frame

        # Caption of the sentence spoken, or last spoken, in the scene
        frame[CAPTION_TOP:CAPTION_TOP + CAPTION_BAND_HEIGHT] = \
            caption_bands[active_sentence_index] if active_sentence_index >= 0 else empty_band

        # Crossfade from the last frame of the previous scene, and fade to black over the last frames of the video
        if elapsed_seconds < CROSSFADE_SECONDS:
            blend = smooth_step(progress=elapsed_seconds / CROSSFADE_SECONDS)
            frame = (incoming_frame * (1.0 - blend) + frame * blend).astype(numpy.uint8)
        seconds_to_video_end = (scene_frame_count + frames_after_scene - frame_index) / FRAMES_PER_SECOND
        if seconds_to_video_end < CROSSFADE_SECONDS:
            frame = (frame * smooth_step(progress=seconds_to_video_end / CROSSFADE_SECONDS)).astype(numpy.uint8)

        # Progress bar along the bottom edge, every scene filling an equal share of it over its own frames, so that
        # the bar of a scene does not depend on the length of the other scenes
        progress_width = round(VIDEO_WIDTH * (scene_index * scene_frame_count + frame_index + 1) /
                               (scene_count * scene_frame_count))
        frame[VIDEO_HEIGHT - PROGRESS_BAR_HEIGHT:, :] = PROGRESS_TRACK_COLOUR
        frame[VIDEO_HEIGHT - PROGRESS_BAR_HEIGHT:, :progress_width] = ACCENT_COLOUR
        yield frame
