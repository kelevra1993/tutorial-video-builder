"""
Lint of the texts typed in the storyboards of a project, run by the reference check of every build
(reference_check.py) on the storyboards as written, before their placeholders are filled. A number typed by hand in a
sentence or on a card goes stale silently when the code or a run changes, while a placeholder follows it: the number
lint lists every digit and number word left in the narration and the texts of the scenes once their placeholders are
removed, unless the scene is a worked example (example: true) or the number is listed in literal_numbers of the scene
or of the storyboard. The rounding lint lists the placeholders of the narration whose format gives more than two
decimals, too many to be heard, unless the scene lists them in exact_facts. A placeholder that is neither a fact nor a
value of the repository, such as a misspelt {{confg:...}}, is listed too, since it would be spoken as it is written.
"""

import re

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tutorial_builder.number_words import LINT_NUMBER_WORDS
from tutorial_builder.storyboard_loading import (FACT_PATTERN, PERCENT_DECIMALS, PERCENT_FORMAT, PERCENT_LABEL_FORMAT,
                                                 POINTS_FORMAT, REPOSITORY_VALUE_PATTERN, TEXT_KEYS, WORDS_FORMAT,
                                                 find_fact_value, find_repository_value)

# Any placeholder of a text, removed before looking for numbers
PLACEHOLDER_PATTERN = re.compile(pattern=r"\{\{.*?\}\}")

# Keys of the scenes and elements holding texts shown on screen besides TEXT_KEYS: the axis titles and the row, column
# and group labels of the diagram elements
LINT_TEXT_KEYS = TEXT_KEYS | {"x_label", "y_label", "row_labels", "column_labels", "groups"}

# Keys never entered by the lint: the excerpts and their highlights come from files, data is read by the pages,
# views, reveals and image highlights are boxes, the chip names a file and a function
LINT_SKIPPED_KEYS = {"source", "highlights", "data", "views", "reveals", "code_reference", "example", "literal_numbers",
                     "exact_facts"}

# Punctuation stripped from both ends of a token before it is judged, so that "(3x3)," is the number 3x3
TOKEN_PUNCTUATION = "\"'`“”‘’()[]{}<>,.;:!?…"

# Characters of code: a token holding one of them and a letter is an identifier (x_min2, runs/run_1, boxes[0], k=5)
CODE_CHARACTERS = set("_/\\=<>[]{}|`")

# Separators of the parts of a compound word, for the number words of "two-stage" or "twenty-four"
COMPOUND_SEPARATOR_PATTERN = re.compile(pattern=r"[-–—]")

# Format of a placeholder: fill and alignment, sign, z, #, 0, width, grouping, precision and type
FORMAT_SPECIFICATION_PATTERN = re.compile(pattern=r"(?:.?[<>=^])?[-+ ]?z?#?0?\d*[,_]?(?:\.(?P<precision>\d+))?"
                                                  r"(?P<type>[bcdeEfFgGnosxX%])?")

# Decimals of a number the narration may read: more is too long to be heard and goes in exact_facts
MAXIMUM_NARRATION_DECIMALS = 2

# Default precision of the formats of Python without one (f, e, g, %)
DEFAULT_FORMAT_PRECISION = 6

# Characters of a text excerpt in the messages, around the number found
EXCERPT_WIDTH = 100


def is_identifier_token(token: str) -> bool:
    """
    Tells whether a token of a text holding a digit is the name of something rather than a number, so that the number
    lint leaves model, file and run names alone. A token is an identifier when it holds:
    - a character of code and a letter (x_min2, runs/run_1, boxes[0], k=5);
    - a dot followed by a letter (model2.onnx, torch.float16);
    - a letter right before its first digit, starting with a letter (B1x16, ResNet50, fp16, v2, P3, MC9);
    - before its first digit, a name of two capitals or more in a row or with a capital after its first letter
      (IN-KAR-512, HFLAT.128-HLN-CWB, SHA-256, ImageNet-22k, mAP@0.5).
    Numbers of the prose stay numbers: 3x3, 2D, 10GB, 1e-3, top-2, Top-2, H.264, 50%, 1,000, Linear(64.

    Args:
        token (str): The token, its surrounding punctuation stripped.

    Returns:
        bool: Whether the token is an identifier.
    """
    has_letter = any(character.isalpha() for character in token)
    if has_letter and any(character in CODE_CHARACTERS for character in token):
        return True
    if re.search(pattern=r"\.[A-Za-z]", string=token):
        return True

    # A letter right before the first digit of a token starting with a letter
    first_digit_index = next((index for index, character in enumerate(token) if character.isdigit()), len(token))
    if token[:1].isalpha() and 0 < first_digit_index < len(token) and token[first_digit_index - 1].isalpha():
        return True

    # A name in capitals, or with a capital inside, before the first digit
    return any(len(word) >= 2 and (word.isupper() or any(letter.isupper() for letter in word[1:]))
               for word in re.findall(pattern=r"[A-Za-z]+", string=token[:first_digit_index]))


def classify_number_token(token: str) -> str:
    """
    Tells what kind of number a token of a text is, for find_typed_numbers: "words" for number words alone (eight,
    twenty-four, thousand), joined with their neighbours into one number; "number" for a token holding a digit that is
    not an identifier, or a compound holding a number word (two-stage); "" for any other token.

    Args:
        token (str): The token, its surrounding punctuation stripped.

    Returns:
        str: "words", "number" or "".
    """
    if any(character.isdigit() for character in token):
        return "" if is_identifier_token(token=token) else "number"
    if any(character in CODE_CHARACTERS for character in token):
        return ""
    parts = [part.lower() for part in COMPOUND_SEPARATOR_PATTERN.split(string=token) if part]
    number_word_parts = [part for part in parts if part in LINT_NUMBER_WORDS]
    if not number_word_parts:
        return ""
    return "words" if len(number_word_parts) == len(parts) else "number"


def remove_literal_numbers(text: str, literal_numbers: List[str]) -> str:
    """
    Removes from a text the numbers its scene or storyboard keeps as typed (literal_numbers), each where it stands as
    a whole token or part of a compound (not inside a longer number or word), ignoring the case: "3x3" leaves
    "3x3x3" alone, "two" removes the two of "Two views" and of "two-stage", "0" leaves the "0" of "0.5" and "1,000"
    alone. The longest literal numbers are removed first, so that the order of the list does not matter.

    Args:
        text (str): The text.
        literal_numbers (List[str]): The literal numbers.

    Returns:
        str: The text without them.
    """
    # Longest first, every literal bounded by neither a letter or digit nor the decimal or thousands part of a number
    for literal_number in sorted(literal_numbers, key=len, reverse=True):
        literal_pattern = (rf"(?<![A-Za-z0-9])(?<!\d[.,]){re.escape(pattern=literal_number)}"
                           rf"(?![A-Za-z0-9])(?![.,]\d)")
        text = re.sub(pattern=literal_pattern, repl=" ", string=text, flags=re.IGNORECASE)
    return text


def find_typed_numbers(text: str, literal_numbers: List[str]) -> List[str]:
    """
    Finds the numbers typed by hand in a text of a storyboard: once its placeholders and literal numbers are removed,
    every token holding a digit that is not an identifier (is_identifier_token), and every number word of
    LINT_NUMBER_WORDS (zero, two to twenty, the tens, hundred, thousand, million; not "one"), alone or in a compound
    ("two-stage"). Number words following each other make one number ("five hundred and twelve"), and every number
    is listed once.

    Args:
        text (str): The text, with its placeholders.
        literal_numbers (List[str]): The numbers kept as typed in its scene and storyboard.

    Returns:
        List[str]: The numbers, in the order of the text.
    """
    remaining_text = remove_literal_numbers(text=PLACEHOLDER_PATTERN.sub(repl=" ", string=text),
                                            literal_numbers=literal_numbers)
    raw_tokens = remaining_text.split()
    tokens = [raw_token.strip(TOKEN_PUNCTUATION) for raw_token in raw_tokens]
    kinds = [classify_number_token(token=token) for token in tokens]
    numbers = []
    word_group = []
    for position, (raw_token, token, kind) in enumerate(zip(raw_tokens, tokens, kinds)):
        # Number words, and an "and" between two of them, grow the current group of words
        joins_words = kind == "words" or (token.lower() == "and" and word_group and position + 1 < len(tokens) and
                                          kinds[position + 1] == "words")
        if joins_words:
            word_group.append(token)

        # A group ends at another token, or at punctuation closing its last word
        if word_group and (not joins_words or raw_token[-1:] in ",;:.!?…" or position == len(tokens) - 1):
            numbers.append(" ".join(word_group))
            word_group = []
        if kind == "number":
            numbers.append(token)
    return list(dict.fromkeys(numbers))


def make_text_excerpt(text: str, token: str) -> str:
    """
    Gives the part of a text shown by a lint message: the whole text on one line when short, else EXCERPT_WIDTH
    characters around the token found.

    Args:
        text (str): The text.
        token (str): The token found in it.

    Returns:
        str: The excerpt, with "…" where the text is cut.
    """
    single_line = " ".join(text.split())
    if len(single_line) <= EXCERPT_WIDTH:
        return single_line
    start = max(0, single_line.find(token) - EXCERPT_WIDTH // 2)
    end = min(len(single_line), start + EXCERPT_WIDTH)
    start = max(0, end - EXCERPT_WIDTH)
    return ("…" if start > 0 else "") + single_line[start:end] + ("…" if end < len(single_line) else "")


def collect_scene_texts(value: Any, location: str, inside_text: bool) -> List[Tuple[str, str]]:
    """
    Lists the texts typed in a scene besides its narration, with where they are (heading, items[2].text,
    elements[4].label): every string under a key of LINT_TEXT_KEYS, the excerpts, data, boxes and lint keys left out.

    Args:
        value (Any): A value of the scene.
        location (str): Where the value is in the scene.
        inside_text (bool): Whether the value is under a key of texts.

    Returns:
        List[Tuple[str, str]]: The location and text of every text.
    """
    if isinstance(value, str):
        return [(location, value)] if inside_text else []
    texts = []
    if isinstance(value, list):
        for index, item in enumerate(value):
            texts += collect_scene_texts(value=item, location=f"{location}[{index}]", inside_text=inside_text)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in LINT_SKIPPED_KEYS or key == "narration":
                continue
            texts += collect_scene_texts(value=item, location=f"{location}.{key}" if location else str(key),
                                         inside_text=inside_text or key in LINT_TEXT_KEYS)
    return texts


def list_scene_texts(scene: Dict[str, Any]) -> List[Tuple[str, str, bool]]:
    """
    Lists every text typed in a scene: its narration sentences (sentence 1, 2...) then its texts shown on screen.

    Args:
        scene (Dict[str, Any]): The scene as written in the storyboard.

    Returns:
        List[Tuple[str, str, bool]]: The location, text and whether it is a narration sentence, for every text.
    """
    narration = scene.get("narration") if isinstance(scene.get("narration"), list) else []
    texts = [(f"sentence {index + 1}", sentence, True) for index, sentence in enumerate(narration)
             if isinstance(sentence, str)]
    return texts + [(location, text, False) for location, text in collect_scene_texts(value=scene, location="",
                                                                                    inside_text=False)]


def read_lint_list(owner: Any, key: str) -> List[str]:
    """
    Reads literal_numbers or exact_facts of a scene or storyboard as texts, a malformed value (reported by the loading
    of the storyboard) giving an empty list, since the lint also runs on storyboards that failed to load.

    Args:
        owner (Any): The scene or the storyboard as written.
        key (str): literal_numbers or exact_facts.

    Returns:
        List[str]: The items as texts.
    """
    items = owner.get(key, []) if isinstance(owner, dict) else []
    return [str(item) for item in items] if isinstance(items, list) else []


def list_scenes(storyboard: Any) -> List[Tuple[int, Dict[str, Any], str]]:
    """
    Lists the scenes of a storyboard as written, with their number and title for the messages, skipping what is not a
    scene (the loading reports a malformed storyboard).

    Args:
        storyboard (Any): The storyboard as written.

    Returns:
        List[Tuple[int, Dict[str, Any], str]]: The number from 1, the scene and its title (its kind without title).
    """
    scenes = storyboard.get("scenes") if isinstance(storyboard, dict) else None
    if not isinstance(scenes, list):
        return []
    return [(index + 1, scene, str(scene.get("title", scene.get("kind")))) for index, scene in enumerate(scenes)
            if isinstance(scene, dict)]


def find_typed_number_problems(storyboard: Any, storyboard_name: str) -> List[str]:
    """
    Lists the numbers typed by hand in the narration and the texts of the scenes of a storyboard, so that every number
    quoted from the code or a run comes from a placeholder: a scene with example: true (a worked example with
    made-up values) is left out, and the literal_numbers of the scene and of the storyboard are kept. Every
    placeholder that is neither a fact nor a value of the repository is listed too.

    Args:
        storyboard (Any): The storyboard as written, its placeholders not filled.
        storyboard_name (str): Its file name, for the messages.

    Returns:
        List[str]: The problems, as '<storyboard>, scene N (title), sentence M: "<number>" in "<excerpt>"'.
    """
    storyboard_literals = read_lint_list(owner=storyboard, key="literal_numbers")
    problems = []
    for scene_number, scene, scene_title in list_scenes(storyboard=storyboard):
        context = f"{storyboard_name}, scene {scene_number} ({scene_title})"
        literal_numbers = storyboard_literals + read_lint_list(owner=scene, key="literal_numbers")
        for location, text, _ in list_scene_texts(scene=scene):
            # Placeholders spoken or shown as written, since neither pattern reads them
            for placeholder in PLACEHOLDER_PATTERN.findall(string=text):
                if not FACT_PATTERN.fullmatch(string=placeholder) and \
                        not REPOSITORY_VALUE_PATTERN.fullmatch(string=placeholder):
                    problems.append(f"{context}, {location}: {placeholder} is not a placeholder of a fact "
                                    f"({{{{series.name:format}}}}) or of the repository "
                                    f"({{{{config:file#Key.path}}}}, {{{{constant:file.py#NAME}}}}).")

            # Numbers typed by hand, but in a worked example
            if scene.get("example", False):
                continue
            for number in find_typed_numbers(text=text, literal_numbers=literal_numbers):
                problems.append(f"{context}, {location}: \"{number}\" in "
                                f"\"{make_text_excerpt(text=text, token=number)}\"")
    return problems


def count_format_decimals(format_specification: Optional[str]) -> Optional[int]:
    """
    Gives the digits after the decimal point that a format of a placeholder writes, whatever the value: the precision
    of f, e and % (6 without one), the precision minus one of g and n and of a precision without type (the decimals of
    a number between 1 and 10, 5 without precision), none for words and the integer and text types, the two of the
    percentages of the reports (percent, points, and percent_label at most).

    Args:
        format_specification (Optional[str]): The format of the placeholder.

    Returns:
        Optional[int]: The decimals, None when they depend on the value (no precision nor type, or a format Python
            rejects, reported by the loading).
    """
    specification = (format_specification or "").strip()
    if specification == WORDS_FORMAT:
        return 0
    if specification in (PERCENT_FORMAT, PERCENT_LABEL_FORMAT, POINTS_FORMAT):
        return PERCENT_DECIMALS
    match = FORMAT_SPECIFICATION_PATTERN.fullmatch(string=specification)
    if match is None:
        return None
    precision = int(match.group("precision")) if match.group("precision") is not None else None
    format_type = match.group("type")

    # Decimals of the fixed and exponent formats, then of the significant digit formats
    if format_type in ("f", "F", "%", "e", "E"):
        return DEFAULT_FORMAT_PRECISION if precision is None else precision
    if format_type in ("g", "G", "n") or (format_type is None and precision is not None):
        return max((DEFAULT_FORMAT_PRECISION if precision is None else precision) - 1, 0)
    if format_type is not None:
        return 0
    return None


def count_value_decimals(value: Any, format_specification: Optional[str]) -> Optional[int]:
    """
    Gives the digits after the decimal point of a value written with a format that sets none (no precision nor type,
    {{series.name}} or {{series.name:,}}): a float printed as it is may have many.

    Args:
        value (Any): The value of the placeholder.
        format_specification (Optional[str]): The format of the placeholder.

    Returns:
        Optional[int]: The decimals of the written value, None for a value that is not a float or does not take the
            format (reported by the loading).
    """
    if not isinstance(value, float):
        return None
    try:
        text = format(value, (format_specification or "").strip())
    except (ValueError, TypeError):
        return None
    decimals = re.search(pattern=r"\.(\d+)", string=text)
    return len(decimals.group(1)) if decimals is not None else 0


def find_placeholder_value(match: re.Match, facts: Dict[str, Optional[Dict[str, Any]]],
                           repository_root: Path) -> Tuple[bool, Any]:
    """
    Gives the value of a placeholder of the narration when it is known: a value of the repository, or a fact of a
    series whose figures are in the cache.

    Args:
        match (re.Match): The placeholder, matched by FACT_PATTERN or REPOSITORY_VALUE_PATTERN.
        facts (Dict[str, Optional[Dict[str, Any]]]): The facts of the figure series of the storyboard, None for a
            series not built.
        repository_root (Path): The repository of the project.

    Returns:
        Tuple[bool, Any]: Whether the value is known, and the value.
    """
    # A missing fact or value is a problem of the loading of the storyboard, listed by the reference check
    try:
        if match.re is REPOSITORY_VALUE_PATTERN:
            return True, find_repository_value(match=match, repository_root=repository_root, context="lint")
        if facts.get(match.group(1)) is None:
            return False, None
        return True, find_fact_value(match=match, facts=facts, context="lint")
    except (KeyError, IndexError, ValueError):
        return False, None


def name_placeholder(match: re.Match) -> List[str]:
    """
    Gives the names under which exact_facts lists a placeholder: series.name of a fact, with and without its indices,
    or config:<file>#<Key.path> and constant:<file.py>#<NAME> of a value of the repository, without the format.

    Args:
        match (re.Match): The placeholder, matched by FACT_PATTERN or REPOSITORY_VALUE_PATTERN.

    Returns:
        List[str]: The names of the placeholder.
    """
    if match.re is REPOSITORY_VALUE_PATTERN:
        return [f"{match.group(1)}:{match.group(2).strip()}#{match.group(3).strip()}"]
    name = f"{match.group(1)}.{match.group(2)}"
    return [name, name + match.group(3)]


def find_rounding_problems(storyboard: Any, storyboard_name: str, facts: Dict[str, Optional[Dict[str, Any]]],
                           repository_root: Path) -> List[str]:
    """
    Lists the placeholders of the narration whose value is read with more than MAXIMUM_NARRATION_DECIMALS decimals
    (.3f, .3%, e or g without precision...), too many digits for a listener, unless the scene lists the placeholder in
    exact_facts; the texts shown on screen are not limited. A placeholder whose format sets no decimals is judged on its
    value when it is known (a value of the repository, a fact of the cache).

    Args:
        storyboard (Any): The storyboard as written, its placeholders not filled.
        storyboard_name (str): Its file name, for the messages.
        facts (Dict[str, Optional[Dict[str, Any]]]): The facts of its figure series, None for a series not built.
        repository_root (Path): The repository of the project.

    Returns:
        List[str]: The problems, naming the storyboard, scene, sentence and placeholder.
    """
    problems = []
    for scene_number, scene, scene_title in list_scenes(storyboard=storyboard):
        exact_facts = set(read_lint_list(owner=scene, key="exact_facts"))
        for location, text, is_narration in list_scene_texts(scene=scene):
            if not is_narration:
                continue
            matches = list(FACT_PATTERN.finditer(string=text)) + list(REPOSITORY_VALUE_PATTERN.finditer(string=text))
            for match in matches:
                if exact_facts.intersection(name_placeholder(match=match)):
                    continue

                # Decimals set by the format, else those of the value when it is known
                decimals = count_format_decimals(format_specification=match.group(4))
                if decimals is None:
                    is_known, value = find_placeholder_value(match=match, facts=facts, repository_root=repository_root)
                    decimals = count_value_decimals(value=value, format_specification=match.group(4)) if is_known \
                        else None
                if decimals is not None and decimals > MAXIMUM_NARRATION_DECIMALS:
                    placeholder_name = name_placeholder(match=match)[0]
                    problems.append(f"{storyboard_name}, scene {scene_number} ({scene_title}), {location}: "
                                    f"{match.group(0)} is read with {decimals} decimals, more than "
                                    f"{MAXIMUM_NARRATION_DECIMALS}: round it, or list {placeholder_name} in "
                                    f"exact_facts of the scene.")
    return problems
