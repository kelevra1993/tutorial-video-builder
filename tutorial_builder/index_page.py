"""
Index page of the tutorial videos, written to the output folder after every build from the records of the series
videos (written by series_video.py next to every series video): one self-contained HTML file listing the series in
their order, every series with its player, its subtitles (the WebVTT file of the series), and its chapters as links
seeking the player to their start, each with its scenes as timestamps and its recap as a cheat sheet, with relative
links only so that the folder of the videos can be moved or shared as it is.
"""

import datetime
import html
import json
import subprocess

from pathlib import Path
from typing import Any, Dict

import yaml

from tutorial_builder.settings import BuildSettings
from tutorial_builder.storyboard_loading import find_series_folder

# Look of the index page, the palette of the videos
PAGE_STYLE = """
:root { --background: #060a12; --card: #0c1320; --border: #1c283e; --text: #e8e8e8; --dim: #8c96a6;
        --accent: #4cc9f0; --value: #f0c878; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--background); color: var(--text); font: 16px/1.55 Inter, system-ui, sans-serif; }
main { max-width: 1180px; margin: 0 auto; padding: 32px 16px 64px; }
h1 { font-size: 30px; margin: 0 0 4px; }
.build { color: var(--dim); margin: 0 0 32px; font-size: 14px; }
section.series { margin: 0 0 40px; }
section.series > h2 { font-size: 22px; margin: 0 0 6px; border-left: 6px solid var(--accent); padding-left: 12px; }
section.series > p { color: var(--dim); margin: 0 0 16px; }
article.series-video { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 18px;
                       display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 18px; }
video { width: 100%; border-radius: 8px; background: #000; }
.meta { color: var(--dim); font-size: 13px; margin: 6px 0 0; }
.meta a { color: var(--value); }
ol.chapters { margin: 0; padding-left: 0; list-style: none; max-height: 520px; overflow-y: auto; }
ol.chapters > li { padding: 8px 0; border-bottom: 1px solid var(--border); }
ol.chapters .number { color: var(--accent); margin-right: 8px; font-weight: 600; }
ol.chapters .duration { color: var(--dim); font-size: 13px; margin-left: 6px; }
ol.scenes { margin: 6px 0 0; padding-left: 0; list-style: none; font-size: 14px; }
ol.scenes li { padding: 3px 0; border-bottom: 1px solid var(--border); }
button[data-seek] { background: none; border: none; color: var(--value); cursor: pointer; font: inherit;
                    padding: 0 8px 0 0; min-width: 56px; text-align: left; }
ol.scenes code { color: var(--dim); font-size: 12px; display: block; }
details { margin-top: 4px; font-size: 14px; }
summary { cursor: pointer; color: var(--accent); }
@media (max-width: 820px) { article.series-video { grid-template-columns: 1fr; } }
"""

# Seeking of the player of a series when a chapter or a scene timestamp is clicked
PAGE_SCRIPT = """
document.querySelectorAll("button[data-seek]").forEach((button) => {
    button.addEventListener("click", () => {
        const video = document.getElementById(button.dataset.video);
        video.currentTime = Number(button.dataset.seek);
        video.play();
    });
});
"""


def format_duration(seconds: float) -> str:
    """
    Formats a duration or a time of a video as minutes:seconds.

    Args:
        seconds (float): The time in seconds.

    Returns:
        str: The time, such as 7:37.
    """
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def read_repository_commit(repository_root: Path) -> str:
    """
    Gives the commit of the repository the videos were built from, shown on the index page.

    Args:
        repository_root (Path): The repository of the project.

    Returns:
        str: The short hash and subject of the commit, or "unknown" outside a git checkout.
    """
    result = subprocess.run(args=["git", "-C", str(repository_root), "log", "-1", "--format=%h %s"],
                            capture_output=True, text=True, check=False)
    return result.stdout.strip()[:120] if result.returncode == 0 else "unknown"


def render_series(series_record: Dict[str, Any]) -> str:
    """
    Gives the HTML card of the video of one series: its player with its subtitles and its files, and its chapters as
    timestamps seeking the player to their start, each with its scenes as timestamps and its recap.

    Args:
        series_record (Dict[str, Any]): The record of the series, written by join_series_video.

    Returns:
        str: The HTML of the card.
    """
    video_identifier = f"video-{series_record['series']}"
    series_folder = series_record["series_folder"]

    # Chapters seeking the player to their start, their scenes and recap folded under them
    chapter_items = []
    for chapter in series_record["chapters"]:
        scene_items = []
        for scene in chapter["scenes"]:
            reference = f"<code>{html.escape(scene['code_reference'])}</code>" if scene.get("code_reference") else ""
            scene_items.append(f'<li><button data-video="{video_identifier}" data-seek="{scene["start"]:.2f}">'
                               f'{format_duration(seconds=scene["start"])}</button>{html.escape(str(scene["title"]))}'
                               f'{reference}</li>')
        recap_items = "".join(f"<li>{html.escape(item['text'])}</li>" for item in chapter.get("summary", []))
        recap = f"<details><summary>Recap</summary><ol>{recap_items}</ol></details>" if recap_items else ""
        chapter_items.append(f'<li><button data-video="{video_identifier}" data-seek="{chapter["start"]:.2f}">'
                             f'{format_duration(seconds=chapter["start"])}</button>'
                             f'<span class="number">{chapter["chapter"]}</span>{html.escape(chapter["title"])}'
                             f'<span class="duration">{format_duration(seconds=chapter["duration"])}</span>'
                             f'<details><summary>Scenes</summary><ol class="scenes">{"".join(scene_items)}</ol>'
                             f'</details>{recap}</li>')
    video_link = f'{series_folder}/{html.escape(series_record["video"])}'
    return (f'<article class="series-video"><div>'
            f'<video id="{video_identifier}" controls preload="metadata" src="{video_link}">'
            f'<track kind="subtitles" srclang="en" label="English" '
            f'src="{series_folder}/{html.escape(series_record["web_subtitles"])}"></video>'
            f'<p class="meta">{format_duration(seconds=series_record["duration"])} · <a href="{video_link}">MP4</a> · '
            f'<a href="{series_folder}/{html.escape(series_record["subtitles"])}">subtitles</a></p></div>'
            f'<ol class="chapters">{"".join(chapter_items)}</ol></article>')


def write_index_page(settings: BuildSettings) -> Path:
    """
    Writes the index page of the output folder from the records of every series video, in the order of the series of
    the series.yaml of the project, a series never joined being left out.

    Args:
        settings (BuildSettings): The settings of the build: the project, its storyboards and the output folder.

    Returns:
        Path: The index page.
    """
    output_folder = settings.output_folder
    series_list = yaml.safe_load((settings.storyboards_folder / "series.yaml").read_text(encoding="utf-8"))["series"]
    sections = []
    for series in series_list:
        series_folder = find_series_folder(series_name=series["name"], storyboards_folder=settings.storyboards_folder)
        record_path = output_folder / series_folder / f"{series['name']}.json"
        if not record_path.exists():
            continue

        # Section of the series: its description, its chapter count and duration, then its video card
        series_record = json.loads(record_path.read_text(encoding="utf-8"))
        sections.append(f'<section class="series"><h2>{html.escape(series["title"])}</h2>'
                        f'<p>{html.escape(series.get("description", ""))} {len(series_record["chapters"])} chapters, '
                        f'{format_duration(seconds=series_record["duration"])}.</p>'
                        f'{render_series(series_record=series_record)}</section>')
    built_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    page = (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(settings.project_name)} tutorials</title><style>{PAGE_STYLE}</style></head>'
            f'<body><main><h1>{html.escape(settings.project_name)} — tutorials</h1>'
            f'<p class="build">Built {built_at} from '
            f'{html.escape(read_repository_commit(repository_root=settings.repository_root))}</p>'
            f'{"".join(sections)}</main><script>{PAGE_SCRIPT}</script></body></html>')
    index_path = output_folder / "index.html"
    index_path.write_text(data=page, encoding="utf-8")
    return index_path
