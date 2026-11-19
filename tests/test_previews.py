"""
Tests of the previews of the tutorial build (tutorial_builder/previews.py) on the smoke storyboard: every
sentence of every scene kind is drawn, the HTML diagram captured from Chrome, at the size of the video, and the layout
check finds nothing wrong with it; and the first frame captured from a diagram page, the one a preview shows, measures
its texts in the web fonts of the page (the underlines of the segments of a run name). Skipped without a Chrome on the
machine.
"""

from pathlib import Path

import pytest

from PIL import Image

from tutorial_builder.animation_rendering import HtmlSceneCapture
from tutorial_builder.layout import VIDEO_HEIGHT, VIDEO_WIDTH
from tutorial_builder.previews import PREVIEW_SETTLE_SECONDS, build_preview_timing, render_storyboard_previews
from tutorial_builder.settings import BUILDER_ANIMATIONS_FOLDER, create_build_settings, find_chrome_executable

# Fixture project and its smoke storyboard, one scene of every kind quoting the files of the example repository
FIXTURE_PROJECT_PATH = Path(__file__).parent / "fixtures" / "project"
SMOKE_STORYBOARD_PATH = FIXTURE_PROJECT_PATH / "storyboards" / "00_smoke" / "01_every_kind_of_scene.yaml"

# Segments of a run name in the monospace code font, two tokens highlighted during the first sentence
RUN_NAME_SEGMENTS = [{"text": "M2O_IN-KAR-256_SE-RES-BN-B1x16.2x32", "colour": "dim"}, {"text": "_", "colour": "dim"},
                     {"text": "T50", "highlight": [0]}, {"text": "_", "colour": "dim"},
                     {"text": "GRU1x128-BI", "highlight": [0]}]

# Start and length of every segment of the diagram text as Chrome lays it out now, next to its underline as drawn
SEGMENT_MEASURE_SCRIPT = """() => {
    const spans = [...document.querySelectorAll("#scene text tspan")];
    const underlines = [...document.querySelectorAll("#scene line")];
    return spans.map((span, index) => ({ start: span.getStartPositionOfChar(0).x, length: span.getComputedTextLength(),
                                         x1: Number(underlines[index].getAttribute("x1")),
                                         x2: Number(underlines[index].getAttribute("x2")) }));
}"""


@pytest.mark.skipif(condition=find_chrome_executable(requested_path=None) is None, reason="no Chrome on this machine")
def test_previews_of_every_scene_kind(tmp_path: Path) -> None:
    """
    Verifies that the previews of the smoke storyboard give one frame of the video size per sentence, gathered in
    contact sheets, without layout problem.
    """
    settings = create_build_settings(project_path=str(FIXTURE_PROJECT_PATH), output_folder=str(tmp_path / "output"),
                                     cache_folder=str(tmp_path / "cache"),
                                     experiments_folder=str(tmp_path / "experiments"), repository_python=None,
                                     chrome_executable=None, thread_count=None)
    result = render_storyboard_previews(storyboard_path=SMOKE_STORYBOARD_PATH, settings=settings,
                                        preview_folder=tmp_path / "previews")
    assert len(result["previews"]) == 14
    assert len(result["contact_sheets"]) == 1
    assert result["problems"] == []
    with Image.open(fp=result["previews"][0]) as first_preview:
        assert first_preview.size == (VIDEO_WIDTH, VIDEO_HEIGHT)


@pytest.mark.skipif(condition=find_chrome_executable(requested_path=None) is None, reason="no Chrome on this machine")
def test_segment_underlines_follow_the_font_of_the_page(tmp_path: Path) -> None:
    """
    Verifies that on the first frame captured after a diagram page is loaded, as a preview captures it, the underline
    of every highlighted segment of a run name spans that segment as Chrome draws it in the Hack font of the page;
    measured before the web font had loaded, with the lengths of the fallback font, the underlines sat several
    characters left of their tokens.
    """
    settings = create_build_settings(project_path=str(FIXTURE_PROJECT_PATH), output_folder=str(tmp_path / "output"),
                                     cache_folder=str(tmp_path / "cache"),
                                     experiments_folder=str(tmp_path / "experiments"), repository_python=None,
                                     chrome_executable=None, thread_count=None)
    scene = {"kind": "html", "page": "diagram", "page_path": str(BUILDER_ANIMATIONS_FOLDER / "diagram.html"),
             "narration": ["The run name."],
             "elements": [{"type": "text", "position": [150, 110], "font": "code_text", "segments": RUN_NAME_SEGMENTS}]}
    scene_timing = build_preview_timing(scene=scene)

    # First frame of the scene, settled in its first sentence, then the segments measured once the capture has waited
    # for the fonts of the page
    with HtmlSceneCapture(settings=settings) as html_capture:
        html_capture.load_scene(scene=scene, scene_timing=scene_timing, context="run name segments")
        html_capture.capture(scene_time=scene_timing["sentences"][0]["start"] + PREVIEW_SETTLE_SECONDS,
                             context="run name segments")
        measures = html_capture.page.evaluate(expression=SEGMENT_MEASURE_SCRIPT)

    # Every character as wide as the others, the monospace font of the page laid out, and every underline spanning its
    # segment as laid out
    character_width = measures[0]["length"] / len(RUN_NAME_SEGMENTS[0]["text"])
    for measure, segment in zip(measures, RUN_NAME_SEGMENTS):
        assert measure["length"] == pytest.approx(character_width * len(segment["text"]), abs=0.5)
        assert measure["x1"] == pytest.approx(measure["start"], abs=0.5), segment["text"]
        assert measure["x2"] == pytest.approx(measure["start"] + measure["length"], abs=0.5), segment["text"]
