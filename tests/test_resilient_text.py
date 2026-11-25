"""
Tests of the resilient texts of the storyboards, which follow the repository and the runs without hand edits: the
{{config:...}} and {{constant:...}} placeholders reading the configurations and constants of the repository
(tutorial_builder/repository_values.py, storyboard_loading.py), the words format (number_words.py), the key highlights
of the YAML excerpts found by the structure of the file, the check of the keys of the storyboards and scenes, and the
lint of the reference check (text_lint.py) listing the numbers typed by hand and the narration placeholders read with
too many decimals.
"""

from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

from tutorial_builder.layout import load_fonts, wrap_words
from tutorial_builder.number_words import convert_number_to_words
from tutorial_builder.reference_check import check_storyboard_references
from tutorial_builder.settings import BuildSettings, create_build_settings
from tutorial_builder.storyboard_loading import (check_scene_keys, check_storyboard_keys, fill_facts, load_storyboard,
                                                 resolve_excerpt)
from tutorial_builder.text_lint import (count_format_decimals, find_rounding_problems, find_typed_number_problems,
                                        find_typed_numbers, is_identifier_token)

# Fixture project, whose example repository the storyboards of these tests quote
FIXTURE_PROJECT_PATH = Path(__file__).parent / "fixtures" / "project"

# Configuration of the tests: comments, a block list, a flow mapping over several lines, a mapping, a numeric key
TEST_CONFIGURATION = """# Header comment
Data:
  image_settings:
    # Side of the square images
    size: 256
  augmentation:
    probability: 0.25
    types:
      - flip
      - haze
  convolutions:
    {
      "1": [1, 16],
      "2": [2, 32],
    }
  ratios:
    1: 0.5
Optimization:
  learning_rate: 0.00123456
"""

# Module of the tests: constants at the module and class levels, a table, a computed value, a function, a reassignment
TEST_MODULE = '''"""Module of the tests."""

LIMIT = 8
TABLE = {"haze": 0.25, "sizes": [128, 256]}
ANNOTATED: int = 4
COMPUTED = 2 ** 10
VALUE = 1
VALUE = 2


class Block:
    """A block."""

    SIZE = 3

    def count(self) -> int:
        """Counts."""
        return self.SIZE


def helper() -> None:
    """Helps."""
'''

# Labels file of the tests, a JSON excerpt cut by patterns
TEST_LABELS = """{
  "images": [{"file_name": "a.png"}],
  "annotations": [
    {
      "image_id": 0,
      "category_id": 6
    }
  ]
}
"""


def create_test_repository(repository_root: Path) -> None:
    """
    Writes the configuration, module and labels file of the tests into a repository folder, the files the
    placeholders and highlights of the tests read.

    Args:
        repository_root (Path): The folder of the repository.
    """
    (repository_root / "configurations").mkdir(parents=True)
    (repository_root / "configurations" / "configuration.yaml").write_text(data=TEST_CONFIGURATION, encoding="utf-8")
    (repository_root / "package").mkdir()
    (repository_root / "package" / "constants.py").write_text(data=TEST_MODULE, encoding="utf-8")
    (repository_root / "labels.json").write_text(data=TEST_LABELS, encoding="utf-8")


def create_test_settings(temporary_folder: Path) -> BuildSettings:
    """
    Gives build settings of the fixture project whose cache is a temporary folder, so that the tests read no figure
    of a real cache.

    Args:
        temporary_folder (Path): The temporary folder.

    Returns:
        BuildSettings: The settings, the repository being the example repository of the fixtures.
    """
    return create_build_settings(project_path=str(FIXTURE_PROJECT_PATH),
                                 output_folder=str(temporary_folder / "output"),
                                 cache_folder=str(temporary_folder / "cache"),
                                 experiments_folder=str(temporary_folder / "experiments"), repository_python=None,
                                 chrome_executable=None, thread_count=None)


def write_storyboard(folder: Path, scenes: List[Dict[str, Any]], extra_keys: Dict[str, Any]) -> Path:
    """
    Writes a storyboard of the given scenes into a series folder, for the tests of the loading and of the reference
    check.

    Args:
        folder (Path): The folder receiving the series folder.
        scenes (List[Dict[str, Any]]): The scenes.
        extra_keys (Dict[str, Any]): Keys added to the top of the storyboard.

    Returns:
        Path: The storyboard file.
    """
    storyboard = {"series": "test", "series_title": "Test", "chapter": 1, "title": "Test", "output_name": "test",
                  "pace": 1.0, "voice": {"name": "af_heart", "language": "en-us"}, "scenes": scenes, **extra_keys}
    storyboard_path = folder / "00_test" / "01_test.yaml"
    storyboard_path.parent.mkdir(parents=True, exist_ok=True)
    storyboard_path.write_text(data=yaml.safe_dump(data=storyboard, sort_keys=False), encoding="utf-8")
    return storyboard_path


def test_numbers_are_written_in_words() -> None:
    """
    Verifies that the words of a whole number are the American ones of the voice, without "and" and with a hyphen
    between the tens and units, up to the billions, and that a value that is not an int is refused.
    """
    assert convert_number_to_words(number=0) == "zero"
    assert convert_number_to_words(number=8) == "eight"
    assert convert_number_to_words(number=13) == "thirteen"
    assert convert_number_to_words(number=21) == "twenty-one"
    assert convert_number_to_words(number=100) == "one hundred"
    assert convert_number_to_words(number=2304) == "two thousand three hundred four"
    assert convert_number_to_words(number=999_999) == "nine hundred ninety-nine thousand nine hundred ninety-nine"
    assert convert_number_to_words(number=1_000_005) == "one million five"
    assert convert_number_to_words(number=-42) == "minus forty-two"
    for refused_value in (2.5, True, "8", 10 ** 12):
        with pytest.raises(expected_exception=ValueError):
            convert_number_to_words(number=refused_value)


def test_words_format_of_the_facts() -> None:
    """
    Verifies that the words format writes a whole fact in words, an int or a float without decimals, and stops the
    loading on a value that is not a whole number.
    """
    facts = {"series": {"count": 8, "total": 2304.0, "ratio": 2.5, "name": "eight", "flag": True}}
    assert fill_facts(value="{{series.count:words}} shapes", facts=facts, context="test") == "eight shapes"
    assert fill_facts(value="{{series.total:words}}", facts=facts, context="test") == "two thousand three hundred four"
    for fact_name in ("ratio", "name", "flag"):
        with pytest.raises(expected_exception=ValueError, match="whole number"):
            fill_facts(value=f"{{{{series.{fact_name}:words}}}}", facts=facts, context="test")


def test_percent_formats_of_the_facts() -> None:
    """
    Verifies that the percent, percent_label and points formats write the rates of a run the way the research reports
    write them ("94.03 %", "99 %", "+0.52 points"), rounded to two decimals of the percentage without a negative zero,
    and stop the loading on a value that is not a rate, such as a fact already in percent.
    """
    facts = {"series": {"accuracy": 0.940349, "target": 0.99, "half": 0.985, "whole": 1, "gain": 0.0052,
                        "loss": -0.012, "tiny": -0.00001, "in_percent": 94.03, "flag": True, "name": "high"}}
    texts = {"{{series.accuracy:percent}}": "94.03 %", "{{series.whole:percent}}": "100.00 %",
             "{{series.target:percent_label}}": "99 %", "{{series.half:percent_label}}": "98.5 %",
             "{{series.accuracy:percent_label}}": "94.03 %", "{{series.gain:points}}": "+0.52 points",
             "{{series.loss:points}}": "-1.20 points", "{{series.tiny:points}}": "+0.00 points"}
    for text, expected_text in texts.items():
        assert fill_facts(value=text, facts=facts, context="test") == expected_text, text

    # Values that are not rates, or not differences of rates, named in the message
    for placeholder in ["{{series.in_percent:percent}}", "{{series.loss:percent}}", "{{series.flag:percent_label}}",
                        "{{series.name:points}}", "{{series.in_percent:points}}"]:
        with pytest.raises(expected_exception=ValueError, match="between"):
            fill_facts(value=placeholder, facts=facts, context="test")


def test_caption_lines_keep_numbers_with_their_units() -> None:
    """
    Verifies that the caption lines never end on the number of a percentage or of a difference in points with its unit
    opening the next line, at every width cutting the sentence, the words of the sentence staying the same.
    """
    sentence = "The accuracy reaches 94.03 %, a gain of +0.52 points, and the recall 87.44 % of the pentagons."
    font = load_fonts()["caption"]
    for maximum_width in range(150, 1200, 10):
        lines = wrap_words(text=sentence, font=font, maximum_width=maximum_width)
        assert " ".join(lines) == sentence
        assert not any(line.startswith(("%", "points")) for line in lines[1:]), (maximum_width, lines)


def test_config_placeholders_read_the_configuration(tmp_path: Path) -> None:
    """
    Verifies that a {{config:...}} placeholder reads a value of a configuration by its key path, list items and numeric
    keys included, formatted or alone (the value itself), and that a missing file, key or item, or a malformed path,
    stops the loading with a message naming the context and the placeholder rather than a bare KeyError.
    """
    create_test_repository(repository_root=tmp_path)
    file_text = "configurations/configuration.yaml"

    # Values formatted in a text, or taken whole
    texts = {f"{{{{config:{file_text}#Data.image_settings.size}}}} pixels": "256 pixels",
             f"{{{{config:{file_text}#Data.augmentation.types[1]}}}}": "haze",
             f"{{{{config:{file_text}#Data.augmentation.probability:.0%}}}}": "25%",
             f"{{{{config:{file_text}#Data.convolutions.2[1]:words}}}}": "thirty-two",
             f"{{{{config:{file_text}#Data.ratios.1}}}} of": "0.5 of"}
    for text, expected_text in texts.items():
        assert fill_facts(value=text, facts={}, context="test", repository_root=tmp_path) == expected_text
    assert fill_facts(value=f"{{{{config:{file_text}#Data.augmentation.types}}}}", facts={}, context="test",
                      repository_root=tmp_path) == ["flip", "haze"]

    # Every missing value named with its context and placeholder
    broken_placeholders = {f"{{{{config:{file_text}#Data.image_settings.width}}}}": "no key Data.image_settings.width",
                           f"{{{{config:{file_text}#Data.augmentation.types[2]}}}}": "a list of 2 items",
                           "{{config:configurations/missing.yaml#Data}}": "no file configurations/missing.yaml",
                           f"{{{{config:{file_text}#Data..size}}}}": "is not names separated by dots"}
    for placeholder, message in broken_placeholders.items():
        with pytest.raises(expected_exception=ValueError) as error_information:
            fill_facts(value=f"Size {placeholder}.", facts={}, context="storyboard.yaml, scene 2 (Size)",
                       repository_root=tmp_path)
        assert str(error_information.value).startswith(f"storyboard.yaml, scene 2 (Size): {placeholder}: ")
        assert message in str(error_information.value)


def test_constant_placeholders_read_the_module_source(tmp_path: Path) -> None:
    """
    Verifies that a {{constant:...}} placeholder reads a module-level or class-level constant from the source of the
    module, an annotated one, an item of a table, and the last of two assignments, and that a computed value, a
    function, a missing name or a file that is not a module stops the loading.
    """
    create_test_repository(repository_root=tmp_path)
    module_text = "package/constants.py"
    texts = {f"{{{{constant:{module_text}#LIMIT:words}}}}": "eight",
             f"{{{{constant:{module_text}#Block.SIZE}}}}x": "3x",
             f"{{{{constant:{module_text}#ANNOTATED:,}}}}": "4",
             f"{{{{constant:{module_text}#TABLE.haze:.0%}}}}": "25%",
             f"{{{{constant:{module_text}#TABLE.sizes[1]}}}} pixels": "256 pixels",
             f"{{{{constant:{module_text}#VALUE}}}}.": "2."}
    for text, expected_text in texts.items():
        assert fill_facts(value=text, facts={}, context="test", repository_root=tmp_path) == expected_text

    # Values that are not literal constants
    broken_placeholders = {f"{{{{constant:{module_text}#COMPUTED}}}}": "is not a literal value but '2 ** 10'",
                           f"{{{{constant:{module_text}#helper}}}}": "is a function",
                           f"{{{{constant:{module_text}#Block}}}} ": "is a class",
                           f"{{{{constant:{module_text}#Block.MISSING}}}}": "no constant Block.MISSING",
                           "{{constant:configurations/configuration.yaml#Data}}": "is not a Python module"}
    for placeholder, message in broken_placeholders.items():
        with pytest.raises(expected_exception=ValueError, match="test: ") as error_information:
            fill_facts(value=placeholder, facts={}, context="test", repository_root=tmp_path)
        assert message in str(error_information.value)


def test_reference_check_resolves_repository_values_without_figures(tmp_path: Path) -> None:
    """
    Verifies that the reference check, which builds no figure, fills the values of the repository of a storyboard while
    its facts stay placeholders, and lists a missing key as a problem naming the storyboard, the scene and the
    placeholder.
    """
    settings = create_test_settings(temporary_folder=tmp_path)
    configuration_placeholder = "{{config:configurations/configuration.yaml#Experiment.batch_size:words}}"
    scenes = [{"kind": "summary", "title": "Recap",
               "items": [{"text": f"Batches of {configuration_placeholder}", "sentences": [0]}],
               "narration": [f"Batches of {configuration_placeholder} at {{{{runs.accuracy:.1%}}}}."]}]
    storyboard_path = write_storyboard(folder=tmp_path, scenes=scenes, extra_keys={"figures": ["runs"]})
    storyboard = load_storyboard(storyboard_path=storyboard_path, settings=settings, figures_required=False)
    assert storyboard["scenes"][0]["narration"] == ["Batches of sixty-four at {{runs.accuracy:.1%}}."]
    assert storyboard["scenes"][0]["items"] == [{"text": "Batches of sixty-four", "sentences": [0]}]
    assert check_storyboard_references(storyboard_paths=[storyboard_path], settings=settings) == []

    # A key that no longer exists in the configuration
    scenes[0]["narration"] = ["Batches of {{config:configurations/configuration.yaml#Experiment.batch}}."]
    storyboard_path = write_storyboard(folder=tmp_path, scenes=scenes, extra_keys={})
    problems = check_storyboard_references(storyboard_paths=[storyboard_path], settings=settings)
    assert len(problems) == 1
    assert problems[0].startswith("01_test.yaml: 01_test.yaml, scene 1 (Recap): "
                                  "{{config:configurations/configuration.yaml#Experiment.batch}}: no key "
                                  "Experiment.batch in configurations/configuration.yaml")


def test_key_highlights_follow_the_structure_of_the_file(tmp_path: Path) -> None:
    """
    Verifies that a key highlight marks the line of its key whatever its value, with the lines of its value for a list
    or a flow mapping and alone for a block mapping, a list item by its index, in an excerpt of keys or of patterns of
    a JSON file, and that a missing key, a key not shown in the excerpt or an excerpt of Python code stops the loading.
    """
    create_test_repository(repository_root=tmp_path)
    settings = create_test_settings(temporary_folder=tmp_path)
    source = {"file": str(tmp_path / "configurations" / "configuration.yaml"),
              "keys": ["Data.image_settings", "Data.augmentation", "Data.convolutions"], "comments": False}
    highlighted_texts = {"Data.image_settings.size": ["size: 256"],
                         "Data.augmentation.types": ["types:", "- flip", "- haze"],
                         "Data.augmentation.types[1]": ["- haze"],
                         "Data.augmentation": ["augmentation:"],
                         "Data.convolutions": ["convolutions:", "{", "\"1\": [1, 16],", "\"2\": [2, 32],", "}"]}
    for key_path, expected_texts in highlighted_texts.items():
        lines = resolve_excerpt(source=source, highlights=[{"key": key_path, "sentences": [2]}], settings=settings,
                                context="test", figures_required=True)
        assert [line["text"].strip() for line in lines if line["highlight_sentences"] == [2]] == expected_texts

    # A JSON excerpt cut by patterns, its key found under its list item
    json_source = {"file": str(tmp_path / "labels.json"), "start": "annotations", "end": "^  \\]"}
    lines = resolve_excerpt(source=json_source, highlights=[{"key": "annotations[0].category_id", "always": True}],
                            settings=settings, context="test", figures_required=True)
    assert [line["text"].strip() for line in lines if line["highlight"]] == ["\"category_id\": 6"]

    # Keys missing from the file or from the excerpt, and code excerpts, refused
    refused_highlights = [(source, "Data.augmentation.strength", "no key Data.augmentation.strength"),
                          (source, "Optimization.learning_rate", "is not shown in the excerpt"),
                          ({"file": str(tmp_path / "package" / "constants.py"), "function": "LIMIT"}, "LIMIT",
                           "use a match highlight")]
    for refused_source, key_path, message in refused_highlights:
        with pytest.raises(expected_exception=ValueError, match=message):
            resolve_excerpt(source=refused_source, highlights=[{"key": key_path, "sentences": [0]}],
                            settings=settings, context="test", figures_required=True)


def test_key_highlight_follows_a_changed_value(tmp_path: Path) -> None:
    """
    Verifies that a key highlight still marks its line after the value of the key changed, where a match on the value
    would break, which is why the highlights of values use keys.
    """
    create_test_repository(repository_root=tmp_path)
    settings = create_test_settings(temporary_folder=tmp_path)
    configuration_path = tmp_path / "configurations" / "configuration.yaml"
    source = {"file": str(configuration_path), "keys": ["Data.augmentation.probability"]}
    configuration_path.write_text(data=TEST_CONFIGURATION.replace("probability: 0.25", "probability: 0.5"),
                                  encoding="utf-8")
    lines = resolve_excerpt(source=source, highlights=[{"key": "Data.augmentation.probability", "sentences": [0]}],
                            settings=settings, context="test", figures_required=True)
    assert [line["text"].strip() for line in lines if line["highlight_sentences"]] == ["probability: 0.5"]
    with pytest.raises(expected_exception=KeyError):
        resolve_excerpt(source=source, highlights=[{"match": "probability: 0.25", "sentences": [0]}],
                        settings=settings, context="test", figures_required=True)


def test_key_highlight_of_a_listing_element(tmp_path: Path) -> None:
    """
    Verifies that a listing element of an HTML diagram takes key highlights like the yaml scenes, its lines marked when
    the storyboard is loaded.
    """
    settings = create_test_settings(temporary_folder=tmp_path)
    listing = {"type": "listing", "box": [40, 40, 900, 400],
               "source": {"file": "configurations/configuration.yaml", "keys": ["Optimization"]},
               "highlights": [{"key": "Optimization.warmup_iterations", "sentences": [0]}]}
    scenes = [{"kind": "html", "page": "diagram", "title": "Listing", "elements": [listing],
               "narration": ["The warmup."]}]
    storyboard = load_storyboard(storyboard_path=write_storyboard(folder=tmp_path, scenes=scenes, extra_keys={}),
                                 settings=settings, figures_required=False)
    lines = storyboard["scenes"][0]["elements"][0]["lines"]
    assert [line["text"].strip() for line in lines if line["highlight_sentences"] == [0]] == ["warmup_iterations: 0"]


def test_unknown_keys_are_refused() -> None:
    """
    Verifies that a misspelt key of a storyboard, scene or highlight stops the loading with the key it resembles, that
    the lint keys must have their types, and that an html scene of a project page keeps the keys of its page but
    those looking like misspelt keys of the builder.
    """
    with pytest.raises(expected_exception=ValueError, match=r"exmaple \(example\?\)"):
        check_scene_keys(scene={"kind": "summary", "title": "Recap", "items": [], "narration": [], "exmaple": True},
                         context="test")
    with pytest.raises(expected_exception=ValueError, match=r"literal_number \(literal_numbers\?\)"):
        check_storyboard_keys(storyboard={"series": "s", "series_title": "S", "chapter": 1, "title": "T",
                                          "output_name": "o", "pace": 1.0, "voice": {}, "scenes": [],
                                          "literal_number": ["3x3"]}, storyboard_path=Path("storyboard.yaml"))
    with pytest.raises(expected_exception=ValueError, match="example is true or false"):
        check_scene_keys(scene={"kind": "summary", "example": "yes"}, context="test")
    with pytest.raises(expected_exception=ValueError, match="literal_numbers is a list"):
        check_scene_keys(scene={"kind": "summary", "literal_numbers": "3x3"}, context="test")

    # Keys of a project page kept, a misspelt key of the builder refused, and every key of a diagram checked
    check_scene_keys(scene={"kind": "html", "page": "series/page", "steps": {"ring": 1}, "example": True,
                            "literal_numbers": ["3x3", 2], "exact_facts": ["series.loss"]}, context="test")
    with pytest.raises(expected_exception=ValueError, match="exampel"):
        check_scene_keys(scene={"kind": "html", "page": "series/page", "exampel": True}, context="test")
    with pytest.raises(expected_exception=ValueError, match="steps"):
        check_scene_keys(scene={"kind": "html", "page": "diagram", "steps": {"ring": 1}}, context="test")

    # Highlights of an excerpt with one of match and key
    for highlight, message in (({"keys": "Data", "sentences": [0]}, r"keys \(key\?\)"),
                               ({"match": "a", "key": "Data", "sentences": [0]}, "one of match"),
                               ({"sentences": [0]}, "one of match")):
        with pytest.raises(expected_exception=ValueError, match=message):
            resolve_excerpt(source={"file": "missing.yaml"}, highlights=[highlight], settings=None, context="test",
                            figures_required=True)


def test_identifiers_are_not_numbers() -> None:
    """
    Verifies the rule telling names holding digits from numbers: code characters, file names, a letter before the
    first digit and a name in capitals or camel case before it make identifiers, the numbers of the prose stay
    numbers.
    """
    for identifier in ("x_min2", "runs/run_1", "boxes[0]", "k=5", "model2.onnx", "torch.float16", "B1x16",
                       "ResNet50", "fp16", "v2", "MC9", "IN-KAR-512", "HFLAT.128-HLN-CWB", "SHA-256", "ImageNet-22k",
                       "mAP@0.5"):
        assert is_identifier_token(token=identifier), identifier
    for number in ("3", "3x3", "2D", "10GB", "1e-3", "top-2", "Top-2", "H.264", "50%", "1,000", "0.5", "1/4",
                   "Linear(64"):
        assert not is_identifier_token(token=number), number


def test_typed_numbers_are_found() -> None:
    """
    Verifies that the number lint finds the digits and number words of a text once its placeholders are removed, joins
    number words following each other, leaves "one" and identifiers alone, and keeps the literal numbers, as whole
    tokens and ignoring the case.
    """
    assert find_typed_numbers(text="Train for 5000 iterations.", literal_numbers=[]) == ["5000"]
    assert find_typed_numbers(text="The {{series.count:,}} images of {{config:a.yaml#Data.size}}.",
                              literal_numbers=[]) == []
    assert find_typed_numbers(text="At five hundred and twelve pixels, and two views.", literal_numbers=[]) == \
        ["five hundred and twelve", "two"]
    assert find_typed_numbers(text="One of the heads, a two-stage detector, twenty-four.", literal_numbers=[]) == \
        ["two-stage", "twenty-four"]
    assert find_typed_numbers(text="The B1x16 backbone on ImageNet-22k with x_min.", literal_numbers=[]) == []
    assert find_typed_numbers(text="A 3x3 kernel (top-2 accuracy), H.264.", literal_numbers=[]) == \
        ["3x3", "top-2", "H.264"]
    assert find_typed_numbers(text="A 3x3 kernel (top-2 accuracy), H.264.",
                              literal_numbers=["3x3", "top-2", "h.264"]) == []
    # A literal "0" listed before "0.5" leaves the decimal number whole, whatever the order of the list
    assert find_typed_numbers(text="Cut at 0.5, a mAP@0.5 above 0.", literal_numbers=["0", "0.5"]) == []
    assert find_typed_numbers(text="Cut at 0.5, 1,000 images, then 0.", literal_numbers=["0"]) == ["0.5", "1,000"]
    assert find_typed_numbers(text="A 3x3x3 kernel. Two views, two crops.", literal_numbers=["3x3", "two"]) == \
        ["3x3x3"]


def test_number_lint_of_a_storyboard() -> None:
    """
    Verifies that the number lint lists the numbers of the narration by sentence and of the texts shown by location,
    in the format of the reference check, leaves out the examples, the excerpts and their highlights, keeps the
    literal numbers of the storyboard and the scene, and lists a text that looks like a placeholder but is none.
    """
    storyboard = {"literal_numbers": ["3x3"], "scenes": [
        {"kind": "summary", "title": "Recap", "narration": ["A 3x3 kernel.", "Train for 5000 iterations."],
         "items": [{"text": "Sixty-four channels"}, {"text": "{{confg:a.yaml#Data}}"}]},
        {"kind": "yaml", "title": "Excerpt", "source": {"file": "a.yaml", "keys": ["Loss"], "start": "1.0"},
         "highlights": [{"match": "_loss: 1.0", "sentences": [0]}], "narration": ["The loss weight."]},
        {"kind": "html", "page": "diagram", "title": "Example", "example": True, "narration": ["Say 7 boxes."],
         "elements": [{"type": "box", "text": "7 boxes"}]},
        {"kind": "html", "page": "diagram", "title": "Diagram", "literal_numbers": ["2"], "narration": ["Two."],
         "elements": [{"type": "box", "text": "2 heads"}, {"type": "curve", "x_label": "epoch 10"}]}]}
    problems = find_typed_number_problems(storyboard=storyboard, storyboard_name="01_test.yaml")
    assert problems == ['01_test.yaml, scene 1 (Recap), sentence 2: "5000" in "Train for 5000 iterations."',
                        '01_test.yaml, scene 1 (Recap), items[0].text: "Sixty-four" in "Sixty-four channels"',
                        "01_test.yaml, scene 1 (Recap), items[1].text: {{confg:a.yaml#Data}} is not a placeholder of "
                        "a fact ({{series.name:format}}) or of the repository ({{config:file#Key.path}}, "
                        "{{constant:file.py#NAME}}).",
                        '01_test.yaml, scene 4 (Diagram), sentence 1: "Two" in "Two."',
                        '01_test.yaml, scene 4 (Diagram), elements[1].x_label: "10" in "epoch 10"']


def test_decimals_of_the_formats() -> None:
    """
    Verifies the digits after the decimal point that every format writes whatever the value: the precision of f, e and
    %, the precision minus one of g, the defaults of 6, none for the integer and words formats, two for the percentages
    of the reports, and None when only the value decides.
    """
    expected_decimals = {".3f": 3, ".2f": 2, "f": 6, ",.4f": 4, ".1%": 1, ".2%": 2, ".3%": 3, "%": 6, ".2e": 2,
                         "e": 6, "g": 5, ".3g": 2, ".4g": 3, ".3": 2, ",d": 0, "d": 0, "words": 0, ">8.1f": 1,
                         "percent": 2, "percent_label": 2, "points": 2, "": None, ",": None, "not a format": None}
    for format_specification, decimals in expected_decimals.items():
        assert count_format_decimals(format_specification=format_specification) == decimals, format_specification


def test_rounding_lint_of_the_narration(tmp_path: Path) -> None:
    """
    Verifies that the rounding lint lists the narration placeholders read with more than two decimals, by their
    format or, without one, by their known value, leaves the screen texts and the exact_facts of the scene alone, and
    judges the values of the repository as the facts.
    """
    create_test_repository(repository_root=tmp_path)
    learning_rate = "{{config:configurations/configuration.yaml#Optimization.learning_rate}}"
    narration = ["Loss {{runs.loss:.3f}}, accuracy {{runs.accuracy:.1%}}, {{runs.accuracy:.2%}} or "
                 "{{runs.accuracy:.3%}}.", "Rate {{runs.rate:e}}, {{runs.rate:.2e}}, {{runs.rate:g}} or "
                 "{{runs.rate:.3g}}.", "Raw {{runs.loss}}, count {{runs.count:,}} or {{runs.count:words}}.",
                 f"Learning rate {learning_rate}.", "Unbuilt {{other.loss}}."]
    storyboard = {"scenes": [{"kind": "summary", "title": "Recap", "narration": narration,
                              "items": [{"text": "Loss {{runs.loss:.4f}}"}]}]}
    facts = {"runs": {"loss": 0.12345, "accuracy": 0.98765, "rate": 0.000123, "count": 2304}, "other": None}
    problems = find_rounding_problems(storyboard=storyboard, storyboard_name="01_test.yaml", facts=facts,
                                      repository_root=tmp_path)
    flagged_placeholders = [problem.split(": ", 1)[1].split(" is read")[0] for problem in problems]
    assert flagged_placeholders == ["{{runs.loss:.3f}}", "{{runs.accuracy:.3%}}", "{{runs.rate:e}}", "{{runs.rate:g}}",
                                    "{{runs.loss}}", learning_rate]
    assert problems[0] == ("01_test.yaml, scene 1 (Recap), sentence 1: {{runs.loss:.3f}} is read with 3 decimals, "
                           "more than 2: round it, or list runs.loss in exact_facts of the scene.")

    # The placeholders listed in exact_facts read as they are
    storyboard["scenes"][0]["exact_facts"] = ["runs.loss", "runs.accuracy", "runs.rate",
                                              "config:configurations/configuration.yaml#Optimization.learning_rate"]
    assert find_rounding_problems(storyboard=storyboard, storyboard_name="01_test.yaml", facts=facts,
                                  repository_root=tmp_path) == []
