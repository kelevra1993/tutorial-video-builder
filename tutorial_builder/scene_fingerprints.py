"""
Fingerprints of the scenes of the tutorial videos, the keys of the scene cache: the SHA-256 of everything the frames of
a scene depend on, so that video_encoding.py reuses the segment of a scene (scene_segments.py) while its fingerprint
does not change and renders it again as soon as anything drawn on it changes. The frames of a scene, drawn by
generate_scene_frames of frame_generation.py from the start of the scene, depend on:
- the scene as loaded by storyboard_loading.py: every text after the facts are filled, the excerpt lines shown, the
  highlights, views, reveals and elements, its paths written relative to their root so that a moved cache keeps it;
- the bytes of every file it names (figures, images, overlays, the HTML page and its data file, the files the data file
  names), and for an HTML scene the engine of the builder, the version of Chrome and of Playwright, then, checked after
  the rendering, every file the page loaded (animation_rendering.py records them), by its path in its root folder so
  that a moved builder or project keeps the segment;
- its timing from its own start (frame count, start and end of every sentence, whose text, shown as a caption, is the
  narration of the scene), the pace (the typing of a terminal), the series label of the title bar;
- its place in the chapter: its index and the scene count (the progress bar fills scene by scene), and the frames of
  the video after it when fewer than the fade to black;
- the drawing code (RENDERING_MODULES), the code and arguments encoding a segment, the fonts, the versions of Pillow,
  FreeType and numpy, and the ffmpeg encoding the segments;
- the last frame of the previous scene, which the scene crossfades from (its digest, without the progress bar).
The components of every scene are kept in the record of its chapter, so that the drift check (--check-drift) and the
verification report say why a scene is rendered again: the changed texts, figures, animations or timing.
"""

import difflib
import functools
import hashlib
import importlib.metadata
import inspect
import json
import subprocess

import imageio_ffmpeg
import numpy
import PIL

from pathlib import Path
from PIL import features
from typing import Any, Dict, List, Optional, Tuple

from tutorial_builder.frame_generation import CROSSFADE_FRAMES, compute_frame_digest, create_black_frame
from tutorial_builder.layout import FONTS_FOLDER
from tutorial_builder.model_files import compute_file_checksum
from tutorial_builder.narration import make_scene_local_timing
from tutorial_builder.scene_segments import SEGMENT_VIDEO_ARGUMENTS, encode_segment_video
from tutorial_builder.settings import BUILDER_ANIMATIONS_FOLDER, PACKAGE_FOLDER, BuildSettings
from tutorial_builder.storyboard_loading import PATH_PREFIXES, resolve_path

# Modules of the builder whose code decides the pixels of a frame; a module drawing on the frames must be listed here,
# so that a change of its code renders every scene again (the encoding of the segments is added on its own, from
# encode_segment_video and SEGMENT_VIDEO_ARGUMENTS, so that a change of the join or of the pruning keeps the cache)
RENDERING_MODULES = ["layout.py", "scene_rendering.py", "frame_generation.py", "animation_rendering.py"]

# Components of a scene in the order the drift check explains them, with the reason given when one changed
COMPONENT_REASONS = {"scene": "text changed", "files": "figure changed", "engine": "animation engine or Chrome changed",
                     "timing": "timing changed", "position": "position in the chapter changed",
                     "chapter": "series label or pace changed", "renderer": "drawing code, fonts or libraries changed"}

# Longest quotation of a changed text in a drift line
QUOTATION_LENGTH = 70


def compute_text_digest(value: Any) -> str:
    """
    Gives the SHA-256 of a value written as canonical JSON (sorted keys, floats in their shortest exact form), the
    digest of every component of a fingerprint.

    Args:
        value (Any): A JSON value: dictionaries, lists, texts, numbers, booleans or None.

    Returns:
        str: The hexadecimal digest.
    """
    canonical_text = json.dumps(obj=value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical_text.encode(encoding="utf-8")).hexdigest()


@functools.lru_cache(maxsize=4096)
def compute_stamped_file_digest(path_text: str, size: int, modification_time: int) -> str:
    """
    Gives the SHA-256 of the bytes of a file (compute_file_checksum of model_files.py), kept for the build by its path,
    size and modification time, so that a figure shown by several scenes is read once.

    Args:
        path_text (str): The absolute path of the file.
        size (int): Its size in bytes, part of the key.
        modification_time (int): Its modification time in nanoseconds, part of the key.

    Returns:
        str: The hexadecimal digest.
    """
    return compute_file_checksum(file_path=Path(path_text))


def compute_file_digest(file_path: Path) -> str:
    """
    Gives the SHA-256 of a file a scene shows or loads, read once per build while the file does not change.

    Args:
        file_path (Path): The file.

    Returns:
        str: The hexadecimal digest.
    """
    file_status = file_path.stat()
    return compute_stamped_file_digest(path_text=str(file_path.resolve()), size=file_status.st_size,
                                       modification_time=file_status.st_mtime_ns)


def compute_folder_digests(folder: Path) -> Dict[str, str]:
    """
    Gives the digest of every file of a folder and its subfolders, keyed by its path in the folder: the fonts and the
    HTML engine of the builder, which every scene, or every HTML scene, depends on.

    Args:
        folder (Path): The folder.

    Returns:
        Dict[str, str]: The digests keyed by relative path.

    Raises:
        FileNotFoundError: If the folder does not exist.
    """
    if not folder.is_dir():
        raise FileNotFoundError(f"No folder {folder}, part of the fingerprint of the scenes.")
    return {file_path.relative_to(folder).as_posix(): compute_file_digest(file_path=file_path)
            for file_path in sorted(folder.rglob("*")) if file_path.is_file() and "__pycache__" not in file_path.parts}


@functools.lru_cache(maxsize=1)
def compute_renderer_digest() -> str:
    """
    Gives the digest of what draws and encodes every frame whatever the scene: the code of RENDERING_MODULES (palette,
    layout, renderers, frame loop, capture), the code and arguments of the encoding of a segment, the fonts, the
    versions of Pillow, FreeType and numpy, and the version of the ffmpeg of imageio-ffmpeg. Computed once per build.

    Returns:
        str: The hexadecimal digest.
    """
    return compute_text_digest(value={
        "modules": {module_name: compute_file_digest(file_path=PACKAGE_FOLDER / module_name)
                    for module_name in RENDERING_MODULES},
        "segment_encoding": {"code": inspect.getsource(encode_segment_video),
                             "arguments": SEGMENT_VIDEO_ARGUMENTS},
        "fonts": compute_folder_digests(folder=FONTS_FOLDER), "pillow": PIL.__version__,
        "freetype": features.version("freetype2"), "numpy": numpy.__version__,
        "ffmpeg": imageio_ffmpeg.get_ffmpeg_version()})


@functools.lru_cache(maxsize=8)
def read_chrome_version(chrome_executable: Optional[str]) -> str:
    """
    Gives the version of the Chrome capturing the HTML scenes, whose drawing of a page can change from one version to
    the next: the version it prints, or the version of Playwright for its own Chromium.

    Args:
        chrome_executable (Optional[str]): The Chrome of the settings, None for the Chromium of Playwright.

    Returns:
        str: The version.

    Raises:
        RuntimeError: If the Chrome executable does not print its version.
    """
    if chrome_executable is None:
        return f"Chromium of Playwright {importlib.metadata.version('playwright')}"
    result = subprocess.run(args=[chrome_executable, "--version"], capture_output=True, text=True, check=False,
                            timeout=120)
    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError(f"{chrome_executable} --version failed with code {result.returncode}: "
                           f"{result.stderr[-1000:]}")
    return result.stdout.strip()


def compute_html_engine_digest(settings: BuildSettings) -> str:
    """
    Gives the digest of what draws every HTML scene besides its own page: the engine of the builder (diagram.html and
    common/), the version of Chrome and the version of Playwright driving it.

    Args:
        settings (BuildSettings): The settings of the build, with the Chrome executable.

    Returns:
        str: The hexadecimal digest.
    """
    chrome_executable = str(settings.chrome_executable) if settings.chrome_executable else None
    return compute_text_digest(value={"engine": compute_folder_digests(folder=BUILDER_ANIMATIONS_FOLDER),
                                      "chrome": read_chrome_version(chrome_executable=chrome_executable),
                                      "playwright": importlib.metadata.version("playwright")})


def list_path_roots(settings: BuildSettings) -> List[Tuple[str, Path]]:
    """
    Lists the folders whose paths a scene names, with the prefix a path in them is written with in a fingerprint, the
    innermost folders first (the animations and runs of a project are inside its repository).

    Args:
        settings (BuildSettings): The settings of the build.

    Returns:
        List[Tuple[str, Path]]: The prefixes and their folders.
    """
    return [("animations:", settings.animations_folder), ("builder:", PACKAGE_FOLDER),
            ("figures:", settings.figures_folder), ("runs:", settings.experiments_folder),
            ("repository:", settings.repository_root)]


def make_paths_portable(value: Any, path_roots: List[Tuple[str, Path]]) -> Any:
    """
    Writes every absolute path of a loaded scene relative to its root, with the prefix of that root (figures:, runs:,
    repository:, animations:, builder:), so that the fingerprint of a scene does not change when the cache or the
    repository moves, the bytes of the files being part of the fingerprint on their own.

    Args:
        value (Any): A value of the scene.
        path_roots (List[Tuple[str, Path]]): The prefixes and folders of list_path_roots.

    Returns:
        Any: The value with its paths relative to their roots.
    """
    if isinstance(value, str) and value.startswith("/"):
        for prefix, root_folder in path_roots:
            if Path(value).is_relative_to(root_folder):
                return prefix + Path(value).relative_to(root_folder).as_posix()
        return value
    if isinstance(value, list):
        return [make_paths_portable(value=item, path_roots=path_roots) for item in value]
    if isinstance(value, dict):
        return {key: make_paths_portable(value=item, path_roots=path_roots) for key, item in value.items()}
    return value


def list_leaf_values(value: Any, prefix: str) -> Dict[str, Any]:
    """
    Flattens a scene into its leaf values keyed by their place in it (narration[1], lines[3].text, elements[2].box[0]),
    the texts and numbers the drift check compares between two builds.

    Args:
        value (Any): A value of the scene.
        prefix (str): The place of the value, empty for the scene itself.

    Returns:
        Dict[str, Any]: The leaf values keyed by place.
    """
    if isinstance(value, dict):
        leaves = {}
        for key, item in value.items():
            leaves.update(list_leaf_values(value=item, prefix=f"{prefix}.{key}" if prefix else str(key)))
        return leaves
    if isinstance(value, list):
        leaves = {}
        for index, item in enumerate(value):
            leaves.update(list_leaf_values(value=item, prefix=f"{prefix}[{index}]"))
        return leaves
    return {prefix: value}


def collect_scene_files(scene: Dict[str, Any], settings: BuildSettings) -> Dict[str, str]:
    """
    Gives the digest of every file a loaded scene names: every absolute path of an existing file among its values
    (figure, overlay, images of the elements, HTML page, data file), and for an HTML scene with a data file, every file
    that data names (prefixed or absolute paths), the page fetching them. The files a page loads without naming them in
    its scene are checked after the rendering (served_files of the segment).

    Args:
        scene (Dict[str, Any]): The loaded scene, its paths absolute.
        settings (BuildSettings): The settings of the build.

    Returns:
        Dict[str, str]: The digests keyed by portable path.
    """
    path_roots = list_path_roots(settings=settings)
    named_paths = [Path(leaf) for leaf in list_leaf_values(value=scene, prefix="").values()
                   if isinstance(leaf, str) and leaf.startswith("/")]

    # Files named by the data file of an HTML scene, which the page reads through the local server
    if scene["kind"] == "html" and isinstance(scene.get("data"), str):
        data = json.loads(Path(scene["data"]).read_text(encoding="utf-8"))
        for leaf in list_leaf_values(value=data, prefix="").values():
            if isinstance(leaf, str) and leaf.startswith(PATH_PREFIXES):
                named_paths.append(resolve_path(path_text=leaf, settings=settings))
            elif isinstance(leaf, str) and leaf.startswith("/"):
                named_paths.append(Path(leaf))
    return {make_paths_portable(value=str(named_path), path_roots=path_roots): compute_file_digest(file_path=named_path)
            for named_path in named_paths if named_path.is_file()}


def compute_frames_after_scenes(frame_counts: List[Optional[int]], minimum_frame_count: int) -> List[Optional[int]]:
    """
    Gives, for every scene of a chapter, the frames of the video after it, clipped to CROSSFADE_FRAMES since only the
    last frames of the video fade to black; a scene whose frame count is unknown (its narration not synthesized, for the
    drift check) counts for its smallest possible length, and an unknown sum stays None.

    Args:
        frame_counts (List[Optional[int]]): The frame count of every scene, None when unknown.
        minimum_frame_count (int): The fewest frames a scene can last (its lead and tail).

    Returns:
        List[Optional[int]]: The clipped frames after every scene, 0 for the last one.
    """
    frames_after = []
    for scene_index in range(len(frame_counts)):
        # Frames of the following scenes, an unknown one at its smallest length, until the fade to black can no longer
        # reach this scene
        following_frames = 0
        has_unknown_count = False
        for following_count in frame_counts[scene_index + 1:]:
            if following_frames >= CROSSFADE_FRAMES:
                break
            following_frames += minimum_frame_count if following_count is None else following_count
            has_unknown_count = has_unknown_count or following_count is None

        # Clipped when even the smallest lengths reach the fade, exact without unknown scene, else unknown
        if following_frames >= CROSSFADE_FRAMES:
            frames_after.append(CROSSFADE_FRAMES)
        else:
            frames_after.append(None if has_unknown_count else following_frames)
    return frames_after


def compute_scene_components(scene: Dict[str, Any], scene_timing: Optional[Dict[str, Any]], scene_index: int,
                             scene_count: int, frames_after_scene: Optional[int], chapter_values: Dict[str, Any],
                             settings: BuildSettings) -> Dict[str, Any]:
    """
    Gives the components of the fingerprint of a scene, everything its frames depend on but the frame it crossfades
    from: the digest of each, the content digest joining them (None while the timing is unknown), and the portable
    scene and file digests kept in the chapter record for the drift check.

    Args:
        scene (Dict[str, Any]): The loaded scene.
        scene_timing (Optional[Dict[str, Any]]): The scene of build_timeline or build_scene_timing, None when its
            narration is not synthesized yet (drift check).
        scene_index (int): The position of the scene in the chapter, from 0.
        scene_count (int): The number of scenes of the chapter.
        frames_after_scene (Optional[int]): The clipped frames of the video after the scene, None when unknown.
        chapter_values (Dict[str, Any]): The values of the chapter drawn on the scene: series_label and pace.
        settings (BuildSettings): The settings of the build.

    Returns:
        Dict[str, Any]: The "resolved" scene with portable paths, its "files" digests, the "digests" of its
            components, and its "content" digest.
    """
    resolved_scene = make_paths_portable(value=scene, path_roots=list_path_roots(settings=settings))
    scene_files = collect_scene_files(scene=scene, settings=settings)

    # Timing of the scene from its start, its frame count and the times of its sentences, their texts (the captions)
    # being the narration of the scene, already part of the scene component
    local_timing = None
    if scene_timing is not None:
        scene_local_timing = make_scene_local_timing(scene_timing=scene_timing)
        local_timing = {"frame_count": scene_local_timing["frame_count"],
                        "sentences": [[sentence["start"], sentence["end"]]
                                      for sentence in scene_local_timing["sentences"]]}
    digests = {"scene": compute_text_digest(value=resolved_scene), "files": compute_text_digest(value=scene_files),
               "engine": compute_html_engine_digest(settings=settings) if scene["kind"] == "html" else None,
               "timing": None if local_timing is None else compute_text_digest(value=local_timing),
               "position": None if frames_after_scene is None else compute_text_digest(value={
                   "scene_index": scene_index, "scene_count": scene_count, "frames_after_scene": frames_after_scene}),
               "chapter": compute_text_digest(value=chapter_values), "renderer": compute_renderer_digest()}

    # Content of the scene, known once every component is known
    content = None if any(digests[name] is None for name in ("timing", "position")) else \
        compute_text_digest(value=digests)
    return {"resolved": resolved_scene, "files": scene_files, "digests": digests, "content": content}


def compute_scene_fingerprint(content: str, incoming_frame_digest: str) -> str:
    """
    Gives the fingerprint of a scene, naming its segment in the scene cache: its content digest joined to the digest of
    the frame it crossfades from (compute_frame_digest of the last frame of the previous scene, or of the black frame).

    Args:
        content (str): The content digest of compute_scene_components.
        incoming_frame_digest (str): The digest of the frame the scene crossfades from.

    Returns:
        str: The hexadecimal fingerprint.
    """
    return compute_text_digest(value={"content": content, "incoming_frame": incoming_frame_digest})


@functools.lru_cache(maxsize=1)
def compute_black_frame_digest() -> str:
    """
    Gives the digest of the black frame the first scene of a chapter fades in from, its incoming frame.

    Returns:
        str: The hexadecimal digest.
    """
    return compute_frame_digest(frame=create_black_frame())


def locate_recorded_file(path_text: str, settings: BuildSettings) -> Path:
    """
    Finds where a file an HTML scene loaded when it was rendered lives now, so that its segment is reused while the
    bytes of the file did not change, wherever the builder or the project sits: a portable path (builder:, animations:,
    figures:, runs:, repository:, written by make_paths_portable) in its root folder; an absolute path recorded before
    version 1.2.2 as it is when the file still exists, else, the builder or the project having moved (a local checkout
    of the builder, the environment of a git worktree), the same file under the current root folder of the same name.

    Args:
        path_text (str): The recorded path, portable or absolute.
        settings (BuildSettings): The settings of the build.

    Returns:
        Path: The file to compare with its recorded digest, possibly missing.
    """
    path_roots = list_path_roots(settings=settings)
    for prefix, root_folder in path_roots:
        if path_text.startswith(prefix):
            return root_folder / path_text[len(prefix):]
    recorded_path = Path(path_text)
    if recorded_path.is_file():
        return recorded_path

    # Absolute path of a moved builder or project: the part after the last folder named like a root, the builder
    # first since its own animations folder would otherwise be taken for the one of the project
    folder_names = recorded_path.parts[:-1]
    for _, root_folder in sorted(path_roots, key=lambda path_root: path_root[0] != "builder:"):
        if root_folder.name in folder_names:
            last_index = len(folder_names) - 1 - folder_names[::-1].index(root_folder.name)
            moved_path = root_folder.joinpath(*recorded_path.parts[last_index + 1:])
            if moved_path.is_file():
                return moved_path
    return recorded_path


def list_changed_files(file_digests: Dict[str, str], settings: BuildSettings) -> List[str]:
    """
    Lists the files whose bytes changed or that disappeared since their digests were recorded: the files an HTML
    scene loaded when it was rendered, checked before its segment is reused, each found by locate_recorded_file.

    Args:
        file_digests (Dict[str, str]): The recorded digests keyed by portable path (absolute before version 1.2.2).
        settings (BuildSettings): The settings of the build, giving the root folders of the portable paths.

    Returns:
        List[str]: The recorded paths of the changed or missing files.
    """
    changed_files = []
    for path_text, digest in sorted(file_digests.items()):
        # Every recorded file found where it lives now, then compared by its bytes
        current_path = locate_recorded_file(path_text=path_text, settings=settings)
        if not current_path.is_file() or compute_file_digest(file_path=current_path) != digest:
            changed_files.append(path_text)
    return changed_files


def shorten_quotation(text: str) -> str:
    """
    Shortens a quoted text of a drift line to QUOTATION_LENGTH characters, an ellipsis in its middle.

    Args:
        text (str): The text.

    Returns:
        str: The text, or its two ends around an ellipsis.
    """
    if len(text) <= QUOTATION_LENGTH:
        return text
    half_length = QUOTATION_LENGTH // 2 - 1
    return f"{text[:half_length]}…{text[-half_length:]}"


def describe_text_changes(previous_scene: Dict[str, Any], current_scene: Dict[str, Any]) -> List[str]:
    """
    Describes the changes of the texts and values of a scene between two builds, place by place, only the words that
    changed being quoted: `narration[1]: "0.25" -> "0.3"`, `title: "Old" -> "New"`, `narration[4] added: "..."`.

    Args:
        previous_scene (Dict[str, Any]): The portable scene recorded by the last build.
        current_scene (Dict[str, Any]): The portable scene of this build.

    Returns:
        List[str]: One description per changed place.
    """
    previous_leaves = list_leaf_values(value=previous_scene, prefix="")
    current_leaves = list_leaf_values(value=current_scene, prefix="")
    changes = []
    for place in list(dict.fromkeys(list(previous_leaves) + list(current_leaves))):
        previous_value, current_value = previous_leaves.get(place), current_leaves.get(place)
        if place not in previous_leaves:
            changes.append(f'{place} added: "{shorten_quotation(text=str(current_value))}"')
        elif place not in current_leaves:
            changes.append(f'{place} removed: "{shorten_quotation(text=str(previous_value))}"')
        elif previous_value != current_value:
            # Words of the two texts compared, only the replaced, deleted or inserted runs quoted, a deleted or
            # inserted run with the word before it (or after it at the start) so that neither side is empty
            previous_words, current_words = str(previous_value).split(), str(current_value).split()
            matcher = difflib.SequenceMatcher(a=previous_words, b=current_words, autojunk=False)
            fragments = []
            for operation, first_start, first_end, second_start, second_end in matcher.get_opcodes():
                if operation == "equal":
                    continue
                if operation in ("insert", "delete") and first_start > 0 and second_start > 0:
                    first_start, second_start = first_start - 1, second_start - 1
                elif operation in ("insert", "delete"):
                    first_end, second_end = first_end + 1, second_end + 1
                fragments.append(f'"{shorten_quotation(text=" ".join(previous_words[first_start:first_end]))}" -> '
                                 f'"{shorten_quotation(text=" ".join(current_words[second_start:second_end]))}"')
            changes.append(f"{place}: {', '.join(fragments) or 'spacing changed'}")
    return changes


def describe_component_changes(previous_entry: Dict[str, Any], components: Dict[str, Any]) -> List[str]:
    """
    Says why a scene whose content changed since the last build is rendered again, component by component: the texts
    that changed, the figures whose bytes changed, a new timing, another place in the chapter, the series label or
    pace, the animation engine or Chrome, the drawing code.

    Args:
        previous_entry (Dict[str, Any]): The scene in the record of the last build of the chapter.
        components (Dict[str, Any]): The components of the scene now, from compute_scene_components.

    Returns:
        List[str]: The reasons.
    """
    reasons = []
    for name, reason in COMPONENT_REASONS.items():
        previous_digest, current_digest = previous_entry["digests"][name], components["digests"][name]
        if previous_digest == current_digest:
            continue
        if name == "scene":
            reasons += describe_text_changes(previous_scene=previous_entry["resolved"],
                                             current_scene=components["resolved"]) or [reason]
        elif name == "files":
            changed_files = sorted(path_text for path_text in set(previous_entry["files"]) | set(components["files"])
                                   if previous_entry["files"].get(path_text) != components["files"].get(path_text))
            reasons.append(f"{reason}: {', '.join(changed_files)}")
        elif name == "timing" and current_digest is None:
            reasons.append("narration not synthesized yet, timing unknown")
        else:
            reasons.append(reason)
    return reasons


def match_previous_scenes(previous_entries: List[Dict[str, Any]],
                          scene_components: List[Dict[str, Any]], scenes: List[Dict[str, Any]]) -> List[Optional[int]]:
    """
    Pairs every scene of this build with the scene of the last build it comes from, for the explanations of the drift
    check only (the reuse of a segment depends on its fingerprint alone): the same content first, then the same kind
    and title when unique, then the same kind at the same position.

    Args:
        previous_entries (List[Dict[str, Any]]): The scenes recorded by the last build of the chapter.
        scene_components (List[Dict[str, Any]]): The components of the scenes of this build.
        scenes (List[Dict[str, Any]]): The loaded scenes of this build.

    Returns:
        List[Optional[int]]: For every scene, the index of its previous scene, None for a new scene.
    """
    matches: List[Optional[int]] = [None] * len(scenes)
    used_indices = set()

    # Same content: the scene did not change, wherever it moved
    for scene_index, components in enumerate(scene_components):
        previous_index = next((index for index, entry in enumerate(previous_entries) if index not in used_indices and
                               components["content"] is not None and entry["content"] == components["content"]), None)
        if previous_index is not None:
            matches[scene_index] = previous_index
            used_indices.add(previous_index)

    # Same kind and title, when no other scene of either build has them
    for scene_index, scene in enumerate(scenes):
        identity = (scene["kind"], scene.get("title", scene.get("heading")))
        current_count = sum(1 for other in scenes if (other["kind"], other.get("title", other.get("heading"))) ==
                            identity)
        previous_indices = [index for index, entry in enumerate(previous_entries)
                            if (entry["kind"], entry["title"]) == identity]
        if matches[scene_index] is None and current_count == 1 and len(previous_indices) == 1 and \
                previous_indices[0] not in used_indices:
            matches[scene_index] = previous_indices[0]
            used_indices.add(previous_indices[0])

    # Same kind at the same position
    for scene_index, scene in enumerate(scenes):
        if matches[scene_index] is None and scene_index < len(previous_entries) and scene_index not in used_indices \
                and previous_entries[scene_index]["kind"] == scene["kind"]:
            matches[scene_index] = scene_index
            used_indices.add(scene_index)
    return matches
