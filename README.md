# Tutorial Video Builder

## Table Of Content
- [Description](#description)
- [Prerequisites](#prerequisites)
- [Adding The Builder To A Repository](#adding-the-builder-to-a-repository)
- [The Project File](#the-project-file)
- [Rebuilding The Videos](#rebuilding-the-videos)
- [Updating The Tutorials](#updating-the-tutorials)
- [Writing A Chapter](#writing-a-chapter)
- [Numbers In The Texts](#numbers-in-the-texts)
- [Scene Reference](#scene-reference)
- [Diagram Elements](#diagram-elements)
- [Figure Scripts](#figure-scripts)
- [Narration](#narration)
- [Scene Cache](#scene-cache)
- [Troubleshooting](#troubleshooting)
- [Updating The Builder](#updating-the-builder)
- [Tests](#tests)
- [Release Notes](#release-notes)

## Description
Builder of the narrated tutorial videos of a repository, for engineers new to it. A repository keeps in its `tutorials/`
folder what is particular to it (the storyboards, the figure scripts, its own animated pages, the real runs they read)
and depends on this builder for everything else: storyboard loading, frame drawing, HTML capture, offline narration,
encoding, checks and the index page.

The videos are not stored in any repository: everything needed to rebuild them is. A build reads the storyboards of the
project (one YAML file per chapter), the configurations and code of the repository they quote, and the figures made by
its figure scripts from the real runs, then synthesizes the narration offline, draws or captures the frames of every
scene that changed since the last build (the other scenes are reused from the scene cache), joins the scenes of every
chapter with its narration, checks the narration by speech recognition, joins the chapters of every series into one
video with a chapter marker per chapter, and writes an index page. Everything runs on the CPU at the lowest priority,
so that the trainings keep the GPU.

| Folder or file | Content |
|---|---|
| `tutorial_builder/` | The builder: settings, storyboard loading, scene rendering, HTML capture, narration, scene cache (fingerprints and segments), encoding, checks, join of the series videos, index page |
| `tutorial_builder/animations/` | `diagram.html` and the engine of the HTML scenes, `common/tutorial.js` and `common/tutorial.css` |
| `tutorial_builder/fonts/` | Inter and Hack, used by every frame and by the charts of the figure scripts |
| `tutorial_builder/figure_context.py` | Repository, sources file and threads of the build, as the figure scripts of a project read them |
| `templates/tutorials/` | The `tutorials/` folder of a new repository: project file, launcher, environment, first storyboard, figures runner |
| `tests/` | Tests of the builder, on the fixture project of `tests/fixtures/` |

## Prerequisites
- uv, to create the environment of the `tutorials/` folder of a project (`uv sync`), which installs this builder, and the one of the repository: the figure scripts run with the repository environment.
- Read access to this private repository by SSH (`git@github.com:kelevra1993/tutorial-video-builder.git`), for `uv sync` to fetch it.
- Chrome or Chromium, to capture the HTML scenes. The first `google-chrome`, `google-chrome-stable`, `chromium` or `chromium-browser` of the PATH is used, or the one given by `--chrome-executable` or `TUTORIAL_BUILDER_CHROME`; without any, run `uv run --project tutorials playwright install chromium`.
- About 1 GB for the caches: the voice and speech recognition models (downloaded on the first build and checked against their SHA-256), the narration of every sentence, the figures and the previews; then the chapter videos and the scene segments, each about as large as the videos of the project (`--prune-scene-cache` deletes the segments no chapter uses any more).

## Adding The Builder To A Repository
Suppose a repository has no tutorial yet: its `tutorials/` folder starts as a copy of the templates.

```bash
# From the root of the repository
cp -r ~/Projects/tutorial-video-builder/templates/tutorials tutorials
uv sync --project tutorials
```

Then edit `tutorials/tutorial_project.yaml` (next section) and `tutorials/pyproject.toml` (its name), and write the
storyboards. The folder of a project:

```text
tutorials/
├── tutorial_project.yaml       # The project file: repository, terminal title, figures module, default folders
├── pyproject.toml              # The environment of the build: this builder, pinned to a tag
├── build_tutorials.sh          # Launcher: nice 19, transparent huge pages off, --project of this folder
├── storyboards/
│   ├── series.yaml             # The series in order
│   └── <number>_<series>/      # One YAML file per chapter
├── animations/<number>_<series>/   # Pages of the project, next to diagram.html and common/ of the builder
├── figures/
│   ├── make_figures.py         # Runner of the figure scripts (figures_module of the project file)
│   └── <series>/figures.py     # make_figures(output_folder, experiments_folder, force) -> facts
└── tutorial_sources.yaml       # Real runs read by the figure scripts, and how to train them again
```

## The Project File
In order to build a project, the builder reads its `tutorial_project.yaml`, given with `--project` (the file or its
folder), else `TUTORIAL_BUILDER_PROJECT`, else `tutorials/tutorial_project.yaml` or `tutorial_project.yaml` of the
current folder. Every key is required.

| Key | Content |
|---|---|
| `name` | Name of the project, in the title of the index page |
| `repository_root` | Repository the storyboards quote, relative to the project file (`..` for `tutorials/`) |
| `terminal_title` | Title bar of the terminal windows of the terminal scenes |
| `figures_module` | Module making the figures of one series, run with the repository Python from the repository root |
| `output_folder` | Folder of the series videos and of the index page, one per project so that no build overwrites another |
| `cache_folder` | Folder of the models, narration, figures, previews and chapter videos |
| `experiments_folder` | Folder of the real runs, relative to the repository |
| `repository_python` | Python of the repository environment, relative to the repository |

## Rebuilding The Videos
Each time a series changed, the launcher of the project rebuilds it from the root of the repository. Every series
gives one video joining all its chapters: a build of some chapters encodes those chapters, then joins them with the
videos of the other chapters kept in the cache, so the first build of a series builds all its chapters. Within a
chapter, only the scenes that changed since the last build are drawn again ([Scene Cache](#scene-cache)), and a
chapter where nothing changed is kept as it is.

```bash
# Every series: figures, reference check, previews, chapter videos, narration check, series videos, report and index page
tutorials/build_tutorials.sh

# One series, or some chapters of it (the other chapters of the series taken from the cache)
tutorials/build_tutorials.sh --series foundations
tutorials/build_tutorials.sh --series foundations --chapters 1 2

# Only check that every storyboard still matches the repository and the facts of the cache (seconds, no figure made)
tutorials/build_tutorials.sh --check-references

# Edit a storyboard and look at it: previews of every sentence and their contact sheets, reusing the figures
tutorials/build_tutorials.sh --series foundations --chapters 3 --previews-only --skip-figures

# Before rebuilding: which chapters and scenes would be drawn again, and why (nothing rendered, exits with 0)
tutorials/build_tutorials.sh --series foundations --check-drift --skip-figures

# Between builds: delete the scene segments no chapter uses any more
tutorials/build_tutorials.sh --prune-scene-cache
```

| Option | Effect |
|---|---|
| `--project` | `tutorial_project.yaml` of the project or its folder (the launcher gives its own folder) |
| `--series`, `--chapters` | Series (names of `storyboards/series.yaml`) and chapters to build, all by default; a chapter not built is taken from the chapter videos of the cache, and the build stops before the videos when one of them was never built |
| `--output-folder` | Folder of the series videos and of the index page (default `TUTORIAL_BUILDER_OUTPUT`, else `output_folder` of the project) |
| `--cache-folder` | Folder of the caches, chapter videos included (default `TUTORIAL_BUILDER_CACHE`, else `cache_folder` of the project) |
| `--experiments-folder` | Folder of the real runs (default `TUTORIAL_BUILDER_EXPERIMENTS`, else `experiments_folder` of the project) |
| `--repository-python` | Python of the repository environment (default `TUTORIAL_BUILDER_REPOSITORY_PYTHON`, else `repository_python` of the project) |
| `--chrome-executable` | Chrome capturing the HTML scenes |
| `--threads` | Threads of the voice, the speech recognition, the encoding and the figure scripts (default `TUTORIAL_BUILDER_THREADS`, else 4); 4 leaves the processors to the trainings, raise it when the machine is free |
| `--check-references` | Stop after the reference check |
| `--figures-only`, `--previews-only` | Stop after the figures, or after the previews and their layout check |
| `--skip-figures`, `--force-figures` | Reuse the figures of the cache, or make again the figures the scripts would reuse |
| `--skip-transcription` | Do not check the narration by speech recognition |
| `--allow-layout-problems` | Render even when the previews list layout problems |
| `--check-drift` | After the figures (unless `--skip-figures`) and the reference check, print which chapters a build would keep or rebuild and, for every scene to draw again, why (the words changed, a figure, an animation or the timing changed, a new scene), without synthesizing or rendering anything; exits with 0 whatever drifted |
| `--prune-scene-cache` | Delete the files of `<cache>/scene_segments/` that no chapter record of `<cache>/chapter_videos/` names, then stop; nothing else is deleted, run it when no build uses the cache |

The steps of a build, each stopping it on a problem:
1. **Figures**: the figure scripts of the series named by the storyboards (`figures:` key) run with the repository Python on the CPU, writing their PNG files and `facts.json` (the numbers the narration quotes) into the cache. They come first so that the next step reads the facts of this build: a fact added to a figure script exists only once its figures are made again. `--check-references` and `--skip-figures` make none.
2. **Reference check**: every storyboard is loaded, which checks its keys, reads every configuration and code excerpt it quotes, checks every highlight pattern and key, reads every `{{config:...}}` and `{{constant:...}}` value and fills every fact, then the file and function of every scene chip, the modules and configurations of the terminal commands and the `references` of the storyboard are looked up, and the texts typed in the storyboard are linted: numbers typed by hand and narration placeholders read with more than two decimals ([Numbers In The Texts](#numbers-in-the-texts)). All the problems of all the storyboards are listed at once.
3. **Previews**: one settled frame per sentence and contact sheets, in `<cache>/previews/<number>_<series>/<storyboard>/`, with a layout check: captions longer than three lines, texts of HTML scenes out of their card or overlapping.
4. **Chapter videos**: first, every chapter of the series built must have a video, made now or kept in `<cache>/chapter_videos/<number>_<series>/`, else the build stops naming the missing chapters; then for every chapter built, the narration of every sentence (read from the cache when its spoken text, voice and pace did not change) and the fingerprint of every scene. A chapter whose scene fingerprints and narration match its record is kept as it is; otherwise every scene is reused from its segment in `<cache>/scene_segments/` or drawn and encoded into a new segment, the segments are joined by stream copy with the narration track encoded once as AAC, the result is checked (exactly the frames of the timeline, audio and video within one frame), and the MP4 file, the SubRip subtitles and the record of the chapter (`<output_name>.json`, with its scenes reused and rendered) are written in `<cache>/chapter_videos/<number>_<series>/`. The console gives, per chapter, the scenes reused and rendered and the rendering time saved.
5. **Narration check**: the audio of every chapter video rebuilt transcribed by faster-whisper and compared with the script, word by word; a kept chapter keeps the check of its record (made now when it has none).
6. **Series videos**: all the chapters of every series built, in chapter order, joined into `<series>.mp4` of the output folder (`series_video.py`): the video stream copied by the ffmpeg concat demuxer when the chapters share their encoding, else re-encoded, and the audio of every chapter decoded, cut or padded to the duration of its chapter and encoded once, so that it starts on its chapter marker; one MP4 chapter marker per chapter titled with its title; the SubRip and WebVTT subtitles of the chapters shifted to their start; and the record of the series (`<series>.json`: chapters, start times, durations, scenes, recaps, narration checks and the join signature). A series whose chapters did not change since its last join (same join signature) is kept as it is.
7. **Report and index**: `verification_report.md` (the series videos with the start of every chapter, then for every chapter built its scenes reused with the rendering time saved and the word error rate of its narration, flagged above 5 %, every scene drawn again with the reasons of the drift check, and every narration difference; the numbers written one way and heard the other, the British spellings heard in American and the words heard split or joined are spelling differences, left out of the rate) and `index.html` (every series with its player, its WebVTT subtitles, and its chapters as timestamps seeking the player, with their scenes and recap) in the output folder.

The output folder, movable as it is:

```text
<output folder>/
├── index.html                  # Every series with its player, chapter and scene timestamps
├── verification_report.md      # Series videos, narration check of every chapter built (and its JSON version)
└── <number>_<series>/          # 01_foundations, numbered in the order of storyboards/series.yaml
    ├── <series>.mp4            # The video of the series, 1920 x 1080, H.264 and AAC, one chapter marker per chapter
    ├── <series>.srt / .vtt     # Its subtitles
    └── <series>.json           # Its record: chapters with their start, duration, scenes, recap and narration check
```

Should a single chapter be needed on its own, its video stays in the cache, with its subtitles and its record (scenes,
sentences and their times, and the scene cache: fingerprints and what every scene depends on). The cache folder:

```text
<cache folder>/
├── models/                     # Voice and speech recognition models, checked against their SHA-256
├── narration/                  # One WAV file per sentence, named after the SHA-256 of its spoken text, voice and pace
├── figures/<series>/           # Figures and facts.json of the figure scripts
├── previews/                   # Previews and contact sheets of every storyboard
├── tracks/                     # Narration track of every chapter, ffmpeg messages, list of the segments of a chapter
├── scene_segments/             # The scene cache: per scene fingerprint, its video segment (.mp4), last frame (.png) and record (.json)
└── chapter_videos/<number>_<series>/
    ├── <output_name>.mp4 / .srt / .json   # One set per chapter, joined into the series video
    └── <series>_chapters.txt, <series>_concat.txt, <series>_ffmpeg.log   # Chapter markers, list and messages of the join
```

## Updating The Tutorials
Every two to four weeks, or after a change of the code they show:
1. `tutorials/build_tutorials.sh --check-references`: every key, function, file, command and placeholder value the storyboards quote that no longer exists is listed, with every number typed by hand. Update the storyboards (their excerpts, key highlights and `{{config:...}}` and `{{constant:...}}` values follow the files by themselves, only renamed keys and functions need an edit).
2. Search the storyboards and the documentation for the values a commit changed (defaults, probabilities, counts, removed settings, new sections): a value quoted by a placeholder follows its file, but the reference check does not find a sentence whose meaning is no longer true, nor a number kept in `literal_numbers` or in an `example` scene.
3. When a run of `tutorial_sources.yaml` was trained again (or must be, after a change of its task), update its folder there; a fact outdated only because its run used older code is reworded rather than retrained, and the run listed for the next rebuild.
4. Read the narration of the chapters whose code changed: an excerpt follows the file, but the sentence explaining it does not.
5. Run `--check-drift` to see which scenes the changes reach, rebuild the changed series, then read `verification_report.md` (its scenes rendered say why each one was drawn again) and look at the contact sheets of the chapters you edited.

## Writing A Chapter
To add a chapter to a series, start from a storyboard of that series:
1. Copy a storyboard of the series and number it after the last chapter (`storyboards/<number>_<series>/<number>_<name>.yaml`).
2. List in `figures:` the figure series it uses, and in `references:` the files and functions it explains without quoting them.
3. Write the scenes (next section), every scene with its `narration`, a list of sentences.
4. Check it with `--previews-only --skip-figures`, look at the contact sheets, then build it.

The keys of a storyboard:

| Key | Content |
|---|---|
| `series`, `series_title` | Folder of the series and its title in the title bar |
| `chapter`, `title` | Number and title of the chapter |
| `output_name` | Name of the chapter video files in the cache, joined into the video of the series |
| `pace`, `voice` | Pace of the narration (1.0, the natural speed of the voice) and its voice (`{name: af_heart, language: en-us}`) |
| `figures` | Figure series whose figures and facts the chapter uses |
| `references` | Files, or `file · Class.method` and `file · Yaml.key` names, checked to exist |
| `literal_numbers` | Numbers of the prose kept as typed in every scene, such as `["3x3", H.264]` ([Numbers In The Texts](#numbers-in-the-texts)) |
| `scenes` | The scenes, in order |

Any other key stops the build, naming the key it looks like (`literal_number (literal_numbers?)`).

Paths in a storyboard take a prefix: `figures:` (the figures of the cache, `figures:<series>/...`), `repository:` (a file of the repository), `runs:` (the experiments folder), `animations:` (the animations folder of the project, else the one of the builder). Texts quote the facts of the figure scripts as `{{series.name}}` or `{{series.name:format}}` (a Python format such as `.1%`), and the values of the configurations and constants of the repository as `{{config:<file>#<Key.path>}}` and `{{constant:<file.py>#<NAME>}}` ([Numbers In The Texts](#numbers-in-the-texts)); a value made of a placeholder alone takes the fact as it is, a list or a number, such as the box of a panel. Indices after the name take one item of a list fact: `{{series.panel_boxes[2]}}` (the box of the third panel, for a highlight) or `{{series.matrix[1][0]:.2f}}`; an index outside the list stops the build.


## Numbers In The Texts
So that a chapter stays true when a configuration, a constant or a run changes, every number it quotes comes from a
placeholder filled at build time, and the reference check stops the build on a number typed by hand.

### Placeholders
Wherever a text needs a value of a run or of the repository, a placeholder fills it at build time, in the narration,
the texts of the scenes (`TEXT_KEYS` of `storyboard_loading.py`), the diagram elements, the data, views, highlights and
reveals.

| Placeholder | Value |
|---|---|
| `{{series.name}}`, `{{series.matrix[1][0]:.2f}}` | A fact of the figure scripts of a series (`facts.json`), left as it is by the reference check when the figures are not built |
| `{{config:<file>#<Key.path>}}` | A value of a YAML or JSON file of the repository by its key path, list items as `[0]`: `{{config:configurations/classification/configuration_synthetic_shapes.yaml#Data.image_settings.size}}` |
| `{{constant:<file.py>#<NAME>}}` | A constant of a Python module, `NAME` or `Class.NAME`, then optional keys and indices into it (`STRENGTHS.random_haze`, `SIZES[1]`), read from the source by `ast.literal_eval` without importing the module; a name assigned twice takes its last assignment |

- The file is relative to the repository, and `#` separates it from the key path, so that the `:` of the format stays unambiguous: `{{config:<file>#<Key.path>:<format>}}`.
- The format is a Python format (`.1%`, `,d`, `.2f`), or `words` on any fact or value: the English words of a whole number (an int, or a float without decimals), written the American way of the voice, without "and" and with a hyphen between the tens and the units: 8 gives "eight", 2304 "two thousand three hundred four", -42 "minus forty-two", up to 999,999,999,999. A value that is not a whole number stops the build.
- The `percent`, `percent_label` and `points` formats write a rate between 0 and 1 (an accuracy, a recall, an F1) the way research reports write it: `percent` with two decimals and a space before the sign (0.9403 gives "94.03 %"), `percent_label` with the fewest decimals up to two, for a round setting such as a target precision (0.99 gives "99 %", 0.985 "98.5 %"), and `points` the signed difference of two rates (0.0052 gives "+0.52 points"). A rate outside [0, 1], a difference outside [-1, 1] (such as a fact already in percent) or a value that is not a number stops the build. The voice reads them as written ("ninety-four point zero three percent", "plus zero point five two points"); the narration check counts the "plus" or "minus" it hears for a sign as one word of difference. The caption and recap lines keep a number with its unit (`wrap_words`), never ending a line on "94.03" with "%" opening the next one.
- The repository values need no figure, so the reference check reads every one of them: a missing file, key, list item or constant, or a constant that is not a literal (`2 ** 10`, a call), is a problem naming the storyboard, the scene and the placeholder.
- A `{{...}}` that is neither a fact nor a repository value (`{{confg:...}}`) is a problem too, since it would be spoken as it is written.

### Number Lint
Before a storyboard is built, the reference check reads its texts as they are written, removes their placeholders, and
lists every number left, as `<storyboard>, scene N (title), sentence M: "<number>" in "<excerpt>"` (or the place of the
text instead of the sentence, such as `items[2].text` or `elements[4].label`, list items counted from 0). The build stops on any of them.

- The texts linted are the narration sentences (numbered from 1) and the texts shown on screen that the storyboard types: titles, headings, subheadings, footnotes, summary items, terminal lines, text panel columns, and the texts, labels, captions, segments, value labels, axis titles and row, column and group labels of the diagram elements. The excerpts and their highlights (read from files), the data of the pages, the boxes and the chips are not.
- A number is a token holding a digit, or a number word: zero, two to twenty, thirty to ninety, hundred, thousand, million ("one" is too common in English to count). Number words following each other, with an "and" between them, make one number ("five hundred and twelve"); a compound holding one is a number too ("two-stage").
- A token holding a digit is a name, not a number, when it holds a character of code (`_ / \ = < > [ ] { } | `` ` ``) and a letter (`x_min2`, `runs/run_1`, `boxes[0]`), a dot followed by a letter (`model2.onnx`, `torch.float16`), a letter right before its first digit while starting with a letter (`B1x16`, `ResNet50`, `fp16`, `v2`), or, before its first digit, a name of two capitals or more in a row or with a capital after its first letter (`IN-KAR-512`, `HFLAT.128-HLN-CWB`, `SHA-256`, `ImageNet-22k`, `mAP@0.5`). Numbers of the prose stay numbers: `3x3`, `2D`, `10GB`, `1e-3`, `top-2`, `H.264`, `50%`, `Linear(64`.
- A scene with `example: true` (a worked example with made-up values, such as a synthetic batch of boxes) is left out.
- `literal_numbers` of the scene or of the storyboard (every scene) keeps intentional numbers of the prose: `literal_numbers: ["3x3", top-2, H.264, two]`. Every item is matched as a whole token or as a part of a compound, not inside a longer number or word ("3x3" leaves "3x3x3" listed, "two" covers "Two" and "two-stage"), ignoring the case; a YAML number such as `2` is read as the text "2".

### Rounding Lint
Since a listener cannot follow many decimals, the reference check also lists every placeholder of a narration sentence
whose format gives more than two digits after the decimal point, unless the scene lists it in `exact_facts`. The texts
shown on screen are not limited.

- `f`, `F`, `e`, `E` and `%` give their precision (6 without one): `.2f`, `.1%` and `.2%` pass, `.3f`, `.3%` and `e` do not; `g`, `G`, `n` and a precision without type give their precision minus one (the decimals of a number between 1 and 10, 5 without precision): `.3g` passes, `g` does not; `d`, `words` and the other types give none; `percent`, `percent_label` and `points` give two at most and pass.
- A placeholder without precision nor type (`{{series.name}}`, `{{series.name:,}}`) prints its value as it is: it is a problem when its value is known (a repository value, or a fact of figures already in the cache) and is a float written with more than two decimals.
- `exact_facts` names the placeholders read with all their decimals: `series.name` (any of its indices) or `series.name[2]` for a fact, `config:<file>#<Key.path>` and `constant:<file.py>#<NAME>` for a repository value, without the format.

## Scene Reference
Whenever a storyboard needs a new scene, its kind decides the keys it takes and what is drawn.

Every scene has a `kind`, a `title` (but the title card), a `narration`, an optional `code_reference` (shown under its title: `file · name`, checked by the reference check), an optional `hold_after` (`{sentence index: seconds}`, a longer pause after a sentence), and the optional keys of the number lint, `example`, `literal_numbers` and `exact_facts` ([Numbers In The Texts](#numbers-in-the-texts)). A key that is not one of its kind stops the build, naming the key it looks like (`exmaple (example?)`); an html scene of a page of the project may hold keys of its own, read by its page (such as `steps`), unless one is so close to a key of the builder that it looks misspelt.

| Kind | Keys | Drawn |
|---|---|---|
| `title_card` | `heading`, `subheading`, `footnote` | Opening card of a chapter |
| `yaml`, `code` | `source`, `highlights`, optional `syntax`, `file_label`, `font_size` | Excerpt read from the repository at build time |
| `terminal` | `lines` (`role`: command, comment, output; `text`) | Commands typed one after the other |
| `image` | `image`, optional `views`, `highlights`, `crop_box`, `overlay` with `reveals` | A figure, a camera moving between its views |
| `text_panel` | `columns` (`heading`, `lines`, optional `syntax`), optional `footnote`, `font_size` (26 by default) | Columns of monospace text |
| `html` | `page` (`diagram`, or a page of the animations folder of the project), `elements`, optional `data` | SVG diagram or animation captured from Chrome |
| `summary` | `items` (`text`, `sentences`, optional `monospace`), 7 at most | Recap of the chapter, the point being restated highlighted |

So that the viewer of a recap is never left wondering whether to pause and read a card the voice skips, a recap restates every point it shows. Every point names in `sentences` the sentences of the narration restating it (counted from 0, like the highlights), usually one short sentence saying the point again in plain words and why it matters; a sentence restates one point at most, and the points are restated in the order of the card. A sentence named by no point, such as the one announcing the next chapter, is free. While a sentence restating a point is spoken, that point gets the band and accent mark of a highlighted excerpt line and the other points are dimmed; before the first sentence and during a free sentence every point is drawn plainly. A point without `sentences`, a sentence outside the narration or restating two points, points restated out of order, an unknown key of a point and more than 7 points stop the build (`check_summary_items` of `storyboard_loading.py`), so the reference check lists them.

```yaml
- kind: summary
  title: "Recap"
  items:
    - {text: "One configuration file defines a run", sentences: [0]}
    - {text: "configuration.yaml: the task first, then its sections", monospace: true, sentences: [1]}
  narration:
    - "To recap: one configuration file holds every setting of a run, so runs differ only by their files."
    - "Its task comes first, since the task decides which of the sections below it are read."
    - "The next chapter follows the data from the disk to the batch."
```

The `source` of an excerpt is a file with:
- `keys`: dotted YAML keys (`Optimization.learning_rate_schedule`), every block shown under its parent keys, `...` where lines are skipped, `comments: false` to leave the comments and the blank lines between them out;
- `function`: a function, class or constant of a Python file (`ConvolutionBlock.compute_layers`, `SUPERVISED_AUGMENTATION_STRENGTHS`), its docstring left out unless `docstring: true`, narrowed by `start` and `end` patterns (a constant keeping its first line, as a function its signature);
- or `start`, `end` and `count` for any text file.

A highlight is `{match: <regular expression>, sentences: [...]}` (or `always: true`, `first_only: true`) and must match a line, so a renamed key breaks the reference check instead of highlighting nothing. In an excerpt of a YAML or JSON file (its `keys`, or `start`, `end` and `count` of a `.yaml`, `.yml` or `.json` file), `{key: Data.augmentation.probability, sentences: [...]}` highlights the line of that key path instead, found from the structure of the file (the marks of `yaml.compose`) whatever its value: the line of the key, with the lines of its value unless the value is a block mapping (whose keys have their own lines), and every line of a list item named by its index (`Data.augmentation.types[1]`, `annotations[0].category_id`). The key must be in the file and shown in the excerpt. A highlight on a value (`match: "probability: 0.25"`) breaks when the value changes, the same highlight by `key` does not. Both forms work in the yaml and code scenes and in the `listing` elements of the diagrams; a highlight takes one of `match` and `key`, and an unknown key of a highlight stops the build. The font of an excerpt shrinks from 26 to 18 pixels to fit; longer excerpts stop the build. `font_size` (an even size from 16 to 34) forces the size of an excerpt or of the lines of a text panel, larger for a short one that would leave the card empty, smaller for a long one; a size at which the scene does not fit stops the build, naming the largest size that fits.

`views` of an image scene are `{box: [left, top, right, bottom], from_sentence: <index>}` in pixels of the figure; `highlights` are `{box, sentences}`; `reveals` uncover a region of the `overlay` image from its left edge while their `sentence` is spoken.

## Diagram Elements
Should a scene explain a mechanism rather than show a file, a diagram of elements animated with the sentences draws it.

An html scene with `page: diagram` draws its `elements` in the content area, 1760 x 740 pixels from its top left corner. Every element has an optional `appear` (the sentence it fades in with, -1 or absent for the whole scene), `until` (the last sentence it stays), `highlight` and `dim` (lists of sentences). An element rises 14 pixels as it fades in, and the elements appearing with the same sentence enter 0.07 seconds apart in the order of the list (0.35 seconds at most); arrows, bars, curves and grids grow instead of rising. A highlighted element turns to the accent colour with a glow.

| Type | Keys |
|---|---|
| `box` | `box`, `text`, `font`, `fill` (null for an outline), `outline`, `text_colour`, `radius`, `width` |
| `arrow` | `points`, `colour`, `width`, `head` (end, start, both, none), `label`, `label_position`, `label_anchor`, `flow` (dots flowing while highlighted), `dash` (`[dash, gap]` in pixels for a dashed arrow) |
| `text` | `position`, `text`, `font`, `colour`, `anchor` (`la`, `mm`, `ma`, `ls`, `rm`...), or `segments` (`text`, `colour`, `highlight`, `dim`) |
| `image` | `path`, `box`, `crop`, `scaling` (`pixel`), `border`, `caption` |
| `stack` | `box`, `count`, `offset`, `fill` or `fills`, `layer_opacities`, `label` |
| `bars` | `box`, `values`, `orientation`, `labels`, `value_labels`, `colour` or `colours`, `maximum` |
| `grouped_bars` | `box`, `groups` (their names), `series` (`name`, `colour`, `values` per group, optional `value_labels`), `orientation`, `maximum`, `legend` (false to leave the legend above the plot out), `group_gap`, `bar_gap`, `label_width` |
| `cuboid` | `box` (front face), `depth`, `fill`, `text`, `label` (a tensor and its shape) |
| `grid` | `box`, `values` (rows), `show_values`, `decimals`, `row_labels`, `column_labels`, `low_colour`, `high_colour`, `marks` (`row`, `column`, `sentences`) |
| `curve` | `box`, `series` (`name`, `colour`, `points`, `highlight`, `dim`), `x_range`, `y_range`, `x_ticks`, `y_ticks`, `x_label`, `y_label`; the names written at the last points are moved apart when they would overlap, so leave room right of the box |
| `listing` | `box`, `source` (like an excerpt), `highlights` (`match` or `key`, like an excerpt), `font` |

Fonts: `diagram_heading`, `diagram_bold`, `diagram_text`, `diagram_small`, `diagram_tiny`, `diagram_monospace`, `diagram_monospace_small`, `diagram_monospace_tiny`, `code_text`. Colours: `text`, `dim`, `accent`, `key`, `value`, `box`, `border`, `card`, and the series colours `blue`, `aqua`, `yellow`, `magenta`, `violet`, `red`, always labelled by their text; or `#rrggbb`. The palette (a dark ink blue with a cyan accent) is defined in `tutorial_builder/layout.py` and copied in `tutorial_builder/animations/common/tutorial.js` and `tutorial.css`; a test fails when the copies differ, and the figure scripts take their colours from `layout.py`, so a new palette needs `--force-figures`. A page of a project (`tutorials/animations/<number>_<series>/<name>.html`) loads `../common/tutorial.js`, served next to it by the builder, and adds animated parts with `Tutorial.registerCustom(setup)`, the setup returning the function drawing them at a time.

## Figure Scripts
Whenever a chapter quotes a number or shows a chart of a real run, a figure script of the project makes it. The builder
runs `python -m <figures_module> --series <series> --output-folder <cache>/figures/<series> --experiments-folder
<runs> [--force]` with the repository Python, from the repository root, on the CPU (`CUDA_VISIBLE_DEVICES` empty). The
runner of the templates calls `make_figures(output_folder, experiments_folder, force)` of `figures/<series>/figures.py`,
which writes its PNG files into the output folder, reuses its expensive figures unless forced, and returns its facts
(numbers, and the pixel boxes of its panels for the highlights and reveals of the storyboards), written to `facts.json`.
Figures are drawn at the size they are shown (1720 x 700 for a figure filling the card) with the palette and fonts of
the videos.

The figure scripts run in the repository environment, without the one of the builder: the builder puts a folder
holding only a link to `tutorial_builder` first on their import path, so that they import:
- `tutorial_builder.layout` for the palette (`NAMED_COLOURS`, `CARD_COLOUR`...) and the font files (`SANS_FONT_PATH`, `MONOSPACE_FONT_PATH`...);
- `tutorial_builder.figure_context` for `find_repository_root()`, `find_sources_file()` and `read_thread_count()`, read from the variables `TUTORIAL_BUILDER_REPOSITORY_ROOT`, `TUTORIAL_BUILDER_SOURCES_FILE` and `TUTORIAL_BUILDER_THREADS` the build sets; a figure script launched outside a build stops with a message saying to run it through `--figures-only`.

A value a chapter shows from a configuration file is read from that file, not from a run trained earlier with other
values, so that the drawing and the excerpt next to it agree. `tutorial_sources.yaml` lists every run with exactly how
it was trained (configuration and every change), so that another machine can train it again.

## Narration
If you are writing or editing sentences, these rules keep the narration readable, true and well spoken:
- Write for an engineer with years of experience in the field: the repository specifics, the defaults and their measured effects, the pitfalls and where the code is; no textbook explanation.
- One idea per sentence, short enough for three caption lines; the caption follows the sentence being spoken.
- Close a chapter with a recap that restates every point of its card, one short sentence per point in the order of the card, saying the point again in plain words and why it matters, then a sentence announcing the next chapter; every point names its sentence in `sentences` ([Scene Reference](#scene-reference)), and the build stops on a point left without one.
- Frame a few sentences of every chapter as a situation the viewer might meet, so that the narration does not only state facts: "Suppose you want to...", "Say you need to...", "Imagine that...", "Picture a data set where...", "Should you need to...", "Faced with...", "If, for instance, you...". Two to four per chapter, never the same opener twice in a chapter; the facts of the sentence stay those of the code. The situations use the synthetic data shown on screen most of the time, sometimes everyday examples (cats, dogs, parcels on a shelf), never the data of a particular company.
- Show the real thing: excerpts read from the repository, real runs, real outputs. Never invented console output or numbers.
- Name the function or the file, never an identifier that gets dropped (bug-list numbers, audit items, commit hashes): the sentence would become false with it.
- Pronunciation of the voice: write "pre-trained" (not "pretrained"), "data set" (not "dataset"), avoid reading tool names such as pytest aloud; "weighting" and "waiting" sound alike. A doubtful word is checked by synthesizing it alone and transcribing it, and the narration check of every build flags the rest. A word the voice reads wrongly whatever its spelling gets a spoken form in `SPOKEN_FORMS` of `tutorial_builder/narration.py` ("ONNX" read "onyx"), the captions keeping the written word. Decimals are written as usual (0.5, 35.3%): the voice gets their decimal part as words ("0 point five", `DECIMAL_NUMBER_PATTERN`), since espeak-ng reads "0.5" of a sentence ending with a period as "zero. five", with the pause of a sentence end.
- Voice `af_heart`, `en-us`, at pace 1.0 (`voice: {name: af_heart, language: en-us}`, `pace: 1.0`): the Kokoro model `kokoro-v1.0.onnx` and voices `voices-v1.0.bin` of the kokoro-onnx `model-files-v1.0` release, run offline on the CPU, every sentence cached under the SHA-256 of its spoken text, voice, pace and model checksums.

## Scene Cache
So that an edit of one number or one sentence draws one scene again rather than a whole chapter, every scene is encoded
into its own video segment, kept in `<cache>/scene_segments/` under its fingerprint, and reused while that fingerprint
does not change (`scene_fingerprints.py`, `scene_segments.py`, `video_encoding.py`).

The fingerprint of a scene is the SHA-256 of everything its frames depend on:
- the scene as loaded: every text after its facts and placeholders are filled, the excerpt lines shown, its highlights, views, reveals and elements, its paths written relative to their root (`figures:`, `repository:`, `runs:`, `animations:`) so that a moved cache keeps it;
- the bytes of every file it names: figures, images, overlays, the HTML page, its data file and the files that data names;
- for an HTML scene, the engine of the builder (`tutorial_builder/animations/`), the versions of Chrome and Playwright, and, checked before its segment is reused, every file the page loaded while it was captured (the local server records them: its scripts from other folders and the data it fetched included);
- its timing from its own start: its frame count and the start and end of every sentence, the captions being its narration;
- the pace (the typing of a terminal) and the series label of the title bar (`Foundations · 3/6`: adding a chapter to a series draws every chapter of the series again);
- its place in the chapter: its index and the number of scenes (the progress bar), and the frames after it when the fade to black at the end of the video reaches it;
- the drawing code (`RENDERING_MODULES` of `scene_fingerprints.py`: `layout.py`, `scene_rendering.py`, `frame_generation.py`, `animation_rendering.py`) and the encoding of a segment, the fonts, and the versions of Pillow, FreeType, numpy and ffmpeg;
- the last frame of the previous scene, which its first half second crossfades from (black for the first scene), by the digest of its pixels.

Three choices keep a scene from depending on anything else:
- Every scene lasts a whole number of frames, its end rounded up to the next frame (at most 33 ms of silence), so that it starts on a frame and is drawn from its own start: a scene before it growing longer no longer shifts it within the frames.
- The progress bar at the bottom fills scene by scene, every scene taking an equal share of it over its own frames: a bar following the time of the chapter would change every frame of the chapter as soon as one sentence changed length.
- The crossfade between two scenes is drawn in the segment of the scene it leads into, from the last frame of the previous scene, kept losslessly next to its segment (`<fingerprint>.png`): a scene is drawn again when the last frame of the scene before it changed (its last sentence, whose caption is on that frame), not when only the middle of that scene changed.

A chapter whose composition (its scene fingerprints in order and its narration) matches its record is kept as it is,
with its narration check. Otherwise the segments of its scenes, all encoded alike and each starting on a keyframe, are
joined by stream copy, and the narration of the whole chapter is encoded once as AAC over them, so that no scene cuts
the audio; the chapter must then hold exactly the frames of its timeline, its decoded audio within one frame of its
video.

Before a rebuild, `--check-drift` says what the build would do, chapter by chapter, without synthesizing or rendering:
the scenes drawn again with the words that changed, quoted, or the figure, animation, timing or code that changed. A
scene whose own content did not change but which follows a scene drawn again is listed apart: it is drawn again only
if the new last frame of that scene differs. A sentence never synthesized has no timing yet ("narration not
synthesized yet"). The same reasons are written into `verification_report.md` by every build. With one word changed
in the third scene of a seven-scene chapter:

```text
overview 1 "What the repository does" (overview_01_the_ten_tasks): rebuilt, 1 of 7 scenes to render, 1 more if the frame they crossfade from changes, 5 reused
  scene 3 "Sequence tasks: several frames in": narration[1]: "sideways?" -> "down?"; timing changed
  scene 4 "Self-supervised: learning without labels": crossfades from the last frame of scene 3, which is rendered again: rendered again only if that frame changes
```

Whenever an HTML scene is captured again, Chrome may draw a few edge pixels of it differently (27 pixels of an
arrow tip, by at most 11 levels, on one of 7 scenes captured twice from the same inputs). The cache stays correct, as
it compares pixels, but the scene after it is then drawn again too.

Should every scene be drawn again (after a doubt about the cache), delete `<cache>/scene_segments/` and
`<cache>/chapter_videos/` (an unchanged chapter is kept from its record there), then build whole series. The scene
cache grows with every edit, the segments of the scenes replaced staying until `--prune-scene-cache` deletes the ones
no chapter record names.

## Troubleshooting
In case a build stops or crawls, the usual causes:
- **"Error processing file .../espeak-ng-data/phontab"**: the espeak-ng data path was too long for espeak-ng; the builder copies the data into `<cache>/espeak-ng-data-<version>`, so give a shorter `--cache-folder` if the message names the cache.
- **Frames or figures take seconds each and the build uses its CPU in the kernel**: the transparent huge pages of numpy and PyTorch with fragmented memory; the launcher sets `NUMPY_MADVISE_HUGEPAGE=0` and `THP_MEM_ALLOC_ENABLE=0` (the figure scripts get both too), run the build through it.
- **No Chrome**: install one, or run `uv run --project tutorials playwright install chromium`.
- **A figure script stops on a missing run**: the message quotes how the run was trained (`tutorial_sources.yaml`).
- **"Chapters without a video in the cache, needed by the video of their series"**: a build of some chapters of a series whose other chapters were never built, or built with another `--cache-folder`; build the whole series once (`--series <series>`).
- **`No TUTORIAL_BUILDER_REPOSITORY_ROOT in the environment`**: a figure script was run on its own; run `tutorials/build_tutorials.sh --series <series> --figures-only`.
- **Every scene is drawn again after updating the builder, Chrome or a library**: expected when the drawing code, the fonts, Pillow, numpy, ffmpeg or Chrome changed; `--check-drift` names the reason ("drawing code, fonts or libraries changed", "animation engine or Chrome changed").
- **"holds N frames, its timeline M" or "its audio lasts ... more than one frame apart"**: the join of the scene segments of a chapter lost or doubled frames; delete `<cache>/scene_segments/` and build the chapter again.
- **Several checkouts of one project (a git worktree) share its cache**: the launcher of a worktree builds the storyboards of that worktree (`--project` is its own folder), but writes its figures into the same `cache_folder`; give it a scratch `--cache-folder` so that the cache of the main checkout keeps its figures. A scratch cache holds no chapter video yet, so build whole series there (`--series` without `--chapters`).

## Updating The Builder
After a change of this repository, a project takes it by moving its tag:
1. Here: run the tests, commit, then tag and push (`git tag v1.1.0 && git push origin main v1.1.0`).
2. In the project: set `tag = "v1.1.0"` in `tutorials/pyproject.toml`, run `uv sync --project tutorials`, then `tutorials/build_tutorials.sh --check-references` and the previews of a series.

So that a change can be tried before it is tagged, point the project at this folder for a while
(`tutorial-video-builder = { path = "../../tutorial-video-builder", editable = true }` in `[tool.uv.sources]`), and set
the tag back before committing the project.

## Tests
Before tagging a version, run the tests from the root of this repository (the previews test is skipped without Chrome):

```bash
uv run pytest
```

## Release Notes
To know what moving the tag of a project to a version changes, read its entry.

### 1.4.0
- A recap restates every point of its card: every point of a `summary` scene names in `sentences` the sentences of the narration restating it, a sentence restates one point at most, and the points are restated in the order of the card, the other sentences (the next chapter announced) being free; a point without `sentences`, out of order or sharing a sentence, an unknown key of a point and more than 7 points stop the build and are listed by the reference check (`check_summary_items`). Before, a recap could read one sentence over a card of six points, leaving the viewer wondering whether to pause and read them.
- The point being restated is highlighted with the band and accent mark of a highlighted excerpt line and the other points are dimmed (`render_summary`), so that the eye follows the voice down the card.
- On moving to 1.4.0, a project whose recaps name no sentences fails its reference check until every point names its sentences, and every scene is drawn again, the drawing code being part of its fingerprint (`--check-drift` gives "drawing code, fonts or libraries changed"); only the recaps look different.

### 1.3.1
- The diagram engine (`common/tutorial.js`) loads every font face of the page before it builds a scene. Chrome fetches a web font only once a text needs it, so the lengths read when a scene was built and on its first frame were those of the fallback font: in the previews, the underlines of the segments of a `text` element highlighted with the first sentence (the tokens of a run name) sat several characters left of their tokens, and the legend swatches of `grouped_bars` stood at uneven distances from their names in the previews and the videos.
- On moving to 1.3.1, every HTML scene is drawn again, the engine being part of its fingerprint (`--check-drift` gives "animation engine or Chrome changed"); only the legends of `grouped_bars` and, on the first frame, the underlines of segments look different.

### 1.3.0
- The `percent`, `percent_label` and `points` formats write the rates of the runs as research reports do: `{{series.accuracy:percent}}` gives "94.03 %", `{{config:<file>#<Key.path>:percent_label}}` of a target precision 0.99 gives "99 %", `{{series.gain:points}}` gives "+0.52 points". The rounding lint counts two decimals for them. A value outside the range of a rate stops the build.
- The caption and recap lines keep a number with the `%` or `points` after it on one line.
- On moving to 1.3.0, the only scenes drawn again are those whose texts the project moves to the new formats and those with a caption line ending on a number followed by `%` or `points`, now cut at another word; `--check-drift` lists them.

### 1.2.2
- The files an HTML scene loaded are recorded by their path in their root folder (`builder:`, `animations:`, `figures:`, ...) instead of their absolute path, so that moving the builder (a local checkout tried before tagging, then the git tag, or the environment of a git worktree) no longer draws every HTML scene again. A record made before 1.2.2 whose absolute paths no longer exist is found again under the current builder or project folder, its segment reused when the bytes of its files did not change.
- Nothing is drawn again on moving to 1.2.2.

### 1.2.1
- Series videos keep their audio on the chapter markers: the video stream is still copied, but the audio of every chapter is decoded, stamped by its sample count, cut or padded to the duration of the chapter and encoded once. The copied AAC packets of 1.2.0 kept the priming samples of every chapter and the end of its last packet, and the loudness normalization leaves a timestamp jump about three seconds before the end of a chapter whose duration is not a multiple of 0.1 seconds: depending on the player, the narration came 21 milliseconds late everywhere or fell further behind at every join (up to about 0.18 seconds at the sixth chapter of a series).
- The first build after moving to 1.2.1 joins every series again (about half a minute each); no scene is drawn again.

### 1.2.0
- Repository value placeholders: `{{config:<file>#<Key.path>[:format]}}` reads a key of a YAML or JSON file of the repository, `{{constant:<file.py>#<NAME or Class.NAME>[:format]}}` a constant of a Python module from its source; the reference check reads every one of them, figures or not.
- The `words` format writes a whole fact or value in English words (`{{series.count:words}}`).
- Key highlights: `{key: <Key.path>, sentences: [...]}` highlights a key of a YAML or JSON excerpt found from the structure of the file, in the yaml and code scenes and the listing elements.
- Number lint and rounding lint in the reference check, which stop the build: numbers typed by hand in the narration and the screen texts, and narration placeholders read with more than two decimals. New scene keys `example`, `literal_numbers` and `exact_facts`, new storyboard key `literal_numbers`. A project whose storyboards type numbers by hand fails its reference check once it moves to this tag, until they quote placeholders or list their intentional numbers.
- Unknown keys of a storyboard, of a scene (but the keys of the pages of a project) and of an excerpt highlight stop the build, naming the key they look like.
- Scene cache: every scene of a chapter is encoded into its own segment of `<cache>/scene_segments/`, named after its fingerprint, and reused while nothing it depends on changes; a chapter whose scenes and narration did not change is kept with its narration check, and a series whose chapters did not change is not joined again.
- `--check-drift` prints, without rendering, the chapters and scenes a build would draw again and why; the verification report gives the scenes reused and the rendering time saved per chapter, and every scene drawn again with its reasons.
- `--prune-scene-cache` deletes the segments no chapter record names.
- Every scene lasts a whole number of frames (at most 33 ms of silence added at its end), and the progress bar fills scene by scene instead of following the time of the chapter.
- The chapter video is checked after the join of its scenes: exactly the frames of its timeline, its audio within a frame of its video.
- The first build after moving to 1.2.0 draws every scene and joins every series again, the cache holding no segment yet.
