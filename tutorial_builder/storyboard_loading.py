"""
Loading of the storyboards of a project (its storyboards folder), the YAML files describing every scene of a chapter
and its narration, into the plain dictionaries the renderers draw. Everything a storyboard quotes from the repository is
read at build time, so that a video rebuilt after the code changed shows the code as it is: the excerpts of
configurations (the blocks of their keys, under their parent keys) and of the code (a function or class found by its name), the lines
being explained highlighted by a pattern or by their key path rather than by their number; the numbers of the real
runs, written by the figure scripts into facts.json and named in the texts as {{series.name}}; the values of the
configurations and constants of the repository, named as {{config:file.yaml#Key.path}} and
{{constant:file.py#NAME}}; the figures and files, named with a prefix (figures:, repository:, runs:, animations:).
Every key of a storyboard and of its scenes is checked, so that a misspelt key stops the build instead of being
ignored. Anything missing stops the build with a message naming it, which is also how reference_check.py finds the
storyboards a change of the repository broke.
"""

import ast
import difflib
import functools
import json
import re
import textwrap

import yaml

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tutorial_builder.number_words import convert_number_to_words
from tutorial_builder.repository_values import (YAML_SUFFIXES, RepositoryValueError, find_yaml_key_line_range,
                                                get_definition_name, read_configuration_value, read_python_constant)
from tutorial_builder.settings import BuildSettings, find_animation_file

# Kinds of scenes and the keys every one of them needs, besides its narration
SCENE_REQUIRED_KEYS = {"title_card": ["heading", "subheading"], "image": ["title", "image"],
                       "text_panel": ["title", "columns"], "yaml": ["title", "source"], "code": ["title", "source"],
                       "terminal": ["title", "lines"], "summary": ["title", "items"], "html": ["title", "page"]}

# Keys every scene may take besides those of its kind: the lint keys example (a worked example with made-up values,
# left out of the number lint), literal_numbers (numbers of the prose kept as typed) and exact_facts (placeholders the
# narration reads with all their decimals), read by text_lint.py
SCENE_COMMON_KEYS = ["kind", "title", "narration", "code_reference", "hold_after", "example", "literal_numbers",
                     "exact_facts"]

# Optional keys of every kind of scene, besides its required and common keys
SCENE_OPTIONAL_KEYS = {"title_card": ["footnote"], "image": ["views", "highlights", "crop_box", "overlay", "reveals"],
                       "text_panel": ["footnote", "font_size"], "yaml": ["highlights", "syntax", "file_label",
                                                                         "font_size"],
                       "code": ["highlights", "syntax", "file_label", "font_size"], "terminal": [], "summary": [],
                       "html": ["elements", "data", "card"]}

# Page of the builder drawing the diagram elements: an html scene of any other page (a page of the project) may hold
# keys of its own, read by its page, unless they are so close to a key of the builder that they look misspelt
DIAGRAM_PAGE = "diagram"
MISSPELT_KEY_SIMILARITY = 0.8

# Keys of a storyboard, required then optional (literal_numbers applying to every scene)
STORYBOARD_REQUIRED_KEYS = ["series", "series_title", "chapter", "title", "output_name", "pace", "voice", "scenes"]
STORYBOARD_OPTIONAL_KEYS = ["figures", "references", "literal_numbers"]

# Keys of a highlight of an excerpt (a yaml or code scene, a listing element): match (a pattern) or key (a key path of
# a YAML or JSON excerpt), and when it shows
EXCERPT_HIGHLIGHT_KEYS = ["match", "key", "sentences", "always", "first_only"]

# Keys of a point of a recap (a summary scene): its text, the sentences of the narration restating it (counted from 0),
# and whether it is a command or a file drawn in the monospace font
SUMMARY_ITEM_KEYS = ["text", "sentences", "monospace"]

# Most points of a recap, so that every point keeps its own row of the card
MAXIMUM_SUMMARY_ITEMS = 7

# Placeholders of the facts of the runs in the texts: {{series.name}} or {{series.name:format}}, the name followed by
# indices to take one item of a list fact ({{series.panel_boxes[2]}}, {{series.matrix[1][0]:.2f}})
FACT_PATTERN = re.compile(pattern=r"\{\{\s*([A-Za-z_]\w*)\.([A-Za-z_][\w.]*)((?:\[\d+\])*)\s*(?::([^}]*))?\}\}")

# Placeholders of the values of the repository: {{config:<file>#<Key.path>[:format]}} for a key of a configuration,
# {{constant:<file.py>#<NAME or Class.NAME>[:format]}} for a constant of a module, the # keeping the : of the format
# unambiguous; the groups are the kind, the file, the key path and the format
REPOSITORY_VALUE_PATTERN = re.compile(pattern=r"\{\{\s*(config|constant):([^#{}\s][^#{}]*?)\s*#\s*([^:{}]+?)\s*"
                                              r"(?::([^}]*))?\}\}")

# Format of a placeholder writing a whole number in English words
WORDS_FORMAT = "words"

# Formats of a placeholder writing a rate between 0 and 1 the way research reports write it: "percent" with two
# decimals and a space before the sign (0.9403 giving "94.03 %"), "percent_label" with the fewest decimals up to two for
# a round setting such as a target precision (0.99 giving "99 %", 0.985 "98.5 %"), and "points" for the signed
# difference of two rates (0.0052 giving "+0.52 points")
PERCENT_FORMAT = "percent"
PERCENT_LABEL_FORMAT = "percent_label"
POINTS_FORMAT = "points"
PERCENT_DECIMALS = 2

# Roots of the prefixes of the paths named in the storyboards, the others being found in the settings of the build
PATH_PREFIXES = ("figures:", "repository:", "runs:", "animations:")

# Key of a YAML line: optional list dash, then the key (quoted or not) before its colon
YAML_KEY_PATTERN = re.compile(pattern=r"^(\s*)(?:-\s+)?[\"']?([^\"':#\s{}\[\]][^\"':#{}\[\]]*?)[\"']?\s*:(?:\s|$)")

# Keys of the scenes holding texts shown or spoken, in which the facts are filled
TEXT_KEYS = {"narration", "heading", "subheading", "footnote", "title", "text", "label", "caption", "items", "lines",
             "segments", "value_labels", "labels", "columns", "heading_text"}


def resolve_path(path_text: str, settings: BuildSettings) -> Path:
    """
    Turns a path of a storyboard into an absolute path: figures: in the figures folder of the cache, repository: in the
    repository, runs: in the experiments folder, animations: in the animations folder of the project, else in the one
    of the builder.

    Args:
        path_text (str): The path, with its prefix.
        settings (BuildSettings): The settings of the build.

    Returns:
        Path: The absolute path.

    Raises:
        ValueError: If the path has none of the prefixes.
    """
    prefix, _, relative_path = path_text.partition(":")
    if prefix == "animations":
        return find_animation_file(relative_path=relative_path, settings=settings)
    roots = {"figures": settings.figures_folder, "repository": settings.repository_root,
             "runs": settings.experiments_folder}
    if prefix not in roots:
        raise ValueError(f"The path {path_text!r} has none of the prefixes {PATH_PREFIXES}.")
    return roots[prefix] / relative_path


def find_fact_value(match: re.Match, facts: Dict[str, Dict[str, Any]], context: str) -> Any:
    """
    Gives the value named by one placeholder: the fact written by the figure scripts of the series, then the item of
    every index of the placeholder, so that a highlight or a label can name one panel of a list of panel boxes.

    Args:
        match (re.Match): The placeholder matched by FACT_PATTERN.
        facts (Dict[str, Dict[str, Any]]): The facts of every figure series, keyed by series then name.
        context (str): Where the text is, for the error message.

    Returns:
        Any: The fact, or its item.

    Raises:
        KeyError: If the placeholder names a fact the figure scripts did not write.
        IndexError: If an index is outside its list, or follows a value that is not a list.
    """
    series_name, fact_name, indices = match.group(1), match.group(2), match.group(3)
    if series_name not in facts or fact_name not in facts[series_name]:
        raise KeyError(f"{context}: no fact {series_name}.{fact_name}, the facts of {series_name} being "
                       f"{sorted(facts.get(series_name, {}))}.")
    value = facts[series_name][fact_name]

    # Every index of the placeholder taken in turn, from the outer list inwards
    for index in [int(index) for index in re.findall(pattern=r"\d+", string=indices)]:
        if not isinstance(value, list) or index >= len(value):
            length = f"a list of {len(value)} items" if isinstance(value, list) else f"not a list but {value!r}"
            raise IndexError(f"{context}: {match.group(0)} takes item {index} of {series_name}.{fact_name}, which is "
                             f"{length}.")
        value = value[index]
    return value


def find_repository_value(match: re.Match, repository_root: Optional[Path], context: str) -> Any:
    """
    Gives the value named by one placeholder of the repository: {{config:<file>#<Key.path>}} reads a key of a
    configuration file, {{constant:<file.py>#<NAME>}} a constant of a module from its source, so that a sentence quotes
    the value of the repository rather than a number typed by hand. They need no figure, so the reference check
    resolves every one of them.

    Args:
        match (re.Match): The placeholder matched by REPOSITORY_VALUE_PATTERN.
        repository_root (Optional[Path]): The repository of the project, None where no repository is known.
        context (str): Where the text is, for the error message.

    Returns:
        Any: The value.

    Raises:
        ValueError: If the file, the key or the constant is missing, or the constant is not a literal, the message
            naming the storyboard, the scene and the placeholder.
    """
    kind, path_text, key_path = match.group(1), match.group(2).strip(), match.group(3).strip()
    if repository_root is None:
        raise ValueError(f"{context}: {match.group(0)} reads the repository, whose root was not given.")
    file_path = repository_root / path_text
    try:
        if not file_path.is_file():
            raise RepositoryValueError(f"no file {path_text} in the repository {repository_root}")
        if kind == "config":
            return read_configuration_value(file_path=file_path, key_path=key_path, file_label=path_text)
        if file_path.suffix != ".py":
            raise RepositoryValueError(f"{path_text} is not a Python module, the only files constant: reads")
        return read_python_constant(file_path=file_path, name_path=key_path, file_label=path_text)
    except RepositoryValueError as error:
        raise ValueError(f"{context}: {match.group(0)}: {error}.") from error


def format_placeholder_value(value: Any, format_specification: Optional[str], placeholder: str, context: str) -> str:
    """
    Writes the value of a placeholder (a fact of a run or a value of the repository) into its text with the format of
    the placeholder: a Python format such as .1% or ,d, words for the English words of a whole number
    ({{series.count:words}} giving "eight"), so that the narration can say a number in words that the voice reads
    as written, or percent, percent_label and points for the rates of the research reports ("94.03 %", "99 %",
    "+0.52 points").

    Args:
        value (Any): The value of the placeholder.
        format_specification (Optional[str]): The format of the placeholder, None or empty for the value as it is.
        placeholder (str): The placeholder, for the error messages.
        context (str): Where the text is, for the error messages.

    Returns:
        str: The formatted value.

    Raises:
        ValueError: If the value does not take the format, such as words for a value that is not a whole number.
    """
    specification = (format_specification or "").strip()

    # Words of a whole number, an int or a float without decimals
    if specification == WORDS_FORMAT:
        is_whole_number = isinstance(value, int) or (isinstance(value, float) and value.is_integer())
        if isinstance(value, bool) or not is_whole_number:
            raise ValueError(f"{context}: {placeholder} writes a whole number in words, but its value is {value!r}.")
        try:
            return convert_number_to_words(number=int(value))
        except ValueError as error:
            raise ValueError(f"{context}: {placeholder}: {error}") from error

    # Rates and differences of rates written as the percentages of the research reports
    if specification in (PERCENT_FORMAT, PERCENT_LABEL_FORMAT, POINTS_FORMAT):
        return format_rate_value(value=value, specification=specification, placeholder=placeholder, context=context)

    # Any other format given to the format() of Python
    try:
        return format(value, specification)
    except (ValueError, TypeError) as error:
        raise ValueError(f"{context}: {placeholder} cannot format {value!r} ({type(value).__name__}) with "
                         f"{specification!r}: {error}.") from error


def format_rate_value(value: Any, specification: str, placeholder: str, context: str) -> str:
    """
    Writes a rate of a run (an accuracy, a recall, an F1 between 0 and 1) or the difference of two rates the way the
    research reports and the evaluation reports of the projects write them, for format_placeholder_value: percent gives
    two decimals and a space before the sign ("94.03 %"), percent_label the fewest decimals up to two ("99 %",
    "98.5 %"), points the signed difference ("+0.52 points"). The value is checked to be a rate, so that a fact already
    in percent (94.03) or a share of another scale stops the build instead of being shown a hundred times too large.

    Args:
        value (Any): The rate, between 0 and 1, or for points the difference of two rates, between -1 and 1.
        specification (str): PERCENT_FORMAT, PERCENT_LABEL_FORMAT or POINTS_FORMAT.
        placeholder (str): The placeholder, for the error messages.
        context (str): Where the text is, for the error messages.

    Returns:
        str: The written rate or difference.

    Raises:
        ValueError: If the value is not a number, or is outside [0, 1] for a rate and [-1, 1] for a difference.
    """
    # A rate is a real number, never a bool, within the bounds of its kind
    lowest_value = -1.0 if specification == POINTS_FORMAT else 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lowest_value <= value <= 1.0:
        value_kind = "the difference of two rates" if specification == POINTS_FORMAT else "a rate"
        raise ValueError(f"{context}: {placeholder} writes {value_kind} between {lowest_value:g} and 1 as "
                         f"{specification}, but its value is {value!r}.")

    # Percentage rounded to the decimals of the reports, a negative zero written as zero
    rounded_percentage = round(100.0 * value, PERCENT_DECIMALS) + 0.0
    if specification == POINTS_FORMAT:
        return f"{rounded_percentage:+.{PERCENT_DECIMALS}f} points"
    percentage_text = f"{rounded_percentage:.{PERCENT_DECIMALS}f}"
    if specification == PERCENT_LABEL_FORMAT:
        percentage_text = percentage_text.rstrip("0").rstrip(".")
    return f"{percentage_text} %"


def format_fact_placeholder(match: re.Match, facts: Dict[str, Dict[str, Any]], context: str) -> str:
    """
    Gives the text of one placeholder {{series.name:format}}: the fact written by the figure scripts of the series (or
    the item its indices name), formatted with the format of the placeholder (such as .1%, ,d or words), called by
    fill_facts for every placeholder. A series whose facts are None (figures not built, for the reference check) keeps
    its placeholders.

    Args:
        match (re.Match): The placeholder matched by FACT_PATTERN.
        facts (Dict[str, Dict[str, Any]]): The facts of every figure series, keyed by series then name.
        context (str): Where the text is, for the error message.

    Returns:
        str: The formatted fact.
    """
    if match.group(1) in facts and facts[match.group(1)] is None:
        return match.group(0)
    return format_placeholder_value(value=find_fact_value(match=match, facts=facts, context=context),
                                    format_specification=match.group(4), placeholder=match.group(0), context=context)


def format_repository_placeholder(match: re.Match, repository_root: Optional[Path], context: str) -> str:
    """
    Gives the text of one placeholder {{config:...}} or {{constant:...}}: the value read from the repository,
    formatted with the format of the placeholder, called by fill_facts for every such placeholder.

    Args:
        match (re.Match): The placeholder matched by REPOSITORY_VALUE_PATTERN.
        repository_root (Optional[Path]): The repository of the project.
        context (str): Where the text is, for the error message.

    Returns:
        str: The formatted value.
    """
    return format_placeholder_value(value=find_repository_value(match=match, repository_root=repository_root,
                                                                context=context),
                                    format_specification=match.group(4), placeholder=match.group(0), context=context)


def fill_facts(value: Any, facts: Dict[str, Dict[str, Any]], context: str,
               repository_root: Optional[Path] = None) -> Any:
    """
    Fills the placeholders in a text of a scene, or in every text of a list or dictionary of texts: the facts of the
    runs ({{series.name}}) and the values of the repository ({{config:...}}, {{constant:...}}), so that a narration or
    a label quotes the numbers of the real runs and the configurations read at build time. A text that is one
    placeholder without format, such as "{{foundations.loss_panel_box}}", is replaced by the value itself, a list or a
    number, so that the boxes of the panels of a figure come from the script that drew it.

    Args:
        value (Any): A text, or a list or dictionary holding texts.
        facts (Dict[str, Dict[str, Any]]): The facts of every figure series.
        context (str): Where the value is, for the error message.
        repository_root (Optional[Path]): The repository read by the {{config:...}} and {{constant:...}} placeholders,
            None when the texts hold none.

    Returns:
        Any: The value with its facts and values.
    """
    if isinstance(value, str):
        # A text made of one placeholder without format takes the value of its fact or item as it is (a box, a number)
        whole_match = FACT_PATTERN.fullmatch(string=value.strip())
        if whole_match is not None and whole_match.group(4) is None and facts.get(whole_match.group(1)) is not None:
            return find_fact_value(match=whole_match, facts=facts, context=context)
        whole_match = REPOSITORY_VALUE_PATTERN.fullmatch(string=value.strip())
        if whole_match is not None and whole_match.group(4) is None:
            return find_repository_value(match=whole_match, repository_root=repository_root, context=context)

        # Facts of the runs, then values of the repository, formatted within the text
        text = FACT_PATTERN.sub(repl=functools.partial(format_fact_placeholder, facts=facts, context=context),
                                string=value)
        return REPOSITORY_VALUE_PATTERN.sub(repl=functools.partial(format_repository_placeholder,
                                                                   repository_root=repository_root, context=context),
                                            string=text)
    if isinstance(value, list):
        return [fill_facts(value=item, facts=facts, context=context, repository_root=repository_root)
                for item in value]
    if isinstance(value, dict):
        return {key: fill_facts(value=item, facts=facts, context=context, repository_root=repository_root)
                for key, item in value.items()}
    return value


def find_yaml_key_lines(lines: List[str]) -> List[Dict[str, Any]]:
    """
    Lists the key lines of a YAML file with their indentation and full key path (Optimization.learning_rate_schedule),
    the structure the configuration excerpts are cut from without parsing away the comments.

    Args:
        lines (List[str]): The lines of the file.

    Returns:
        List[Dict[str, Any]]: For every key line, its index, indentation and dotted path.
    """
    key_lines = []
    stack = []
    flow_depth = 0
    for line_index, line in enumerate(lines):
        stripped_line = line.strip()
        if not stripped_line or stripped_line.startswith("#"):
            continue

        # Keys inside a flow mapping or list written over several lines are values of their parent, not keys
        match = YAML_KEY_PATTERN.match(string=line) if flow_depth == 0 else None
        code_part = line.split(" #", 1)[0]
        flow_depth += code_part.count("{") + code_part.count("[") - code_part.count("}") - code_part.count("]")
        if match is None:
            continue
        indentation, key = len(match.group(1)), match.group(2).strip()
        while stack and stack[-1][0] >= indentation:
            stack.pop()
        stack.append((indentation, key))
        key_lines.append({"index": line_index, "indentation": indentation,
                          "path": ".".join(stack_key for _, stack_key in stack)})
    return key_lines


def select_yaml_excerpt_lines(lines: List[str], keys: List[str], keep_comments: bool,
                              file_path: Path) -> List[Optional[int]]:
    """
    Chooses the lines of a configuration file making the excerpt of some keys (see extract_yaml_excerpt), as their
    indices in the file, None standing for a "..." line where lines are skipped; the indices let the key highlights
    find the excerpt lines of a key from the structure of the file.

    Args:
        lines (List[str]): The lines of the YAML file.
        keys (List[str]): The dotted paths of the keys, in the order of the file.
        keep_comments (bool): Whether the comment lines, and the blank lines between them, are kept.
        file_path (Path): The YAML file, for the error message.

    Returns:
        List[Optional[int]]: The index in the file of every line of the excerpt, None for a "..." line.

    Raises:
        KeyError: If a key is not in the file.
    """
    key_lines = find_yaml_key_lines(lines=lines)
    paths = {key_line["path"]: key_line for key_line in key_lines}
    selected_indices = set()
    for key in keys:
        if key not in paths:
            raise KeyError(f"No key {key} in {file_path}, whose keys include "
                           f"{[path for path in paths if path.count('.') <= key.count('.')][:40]}.")
        key_line = paths[key]

        # The block: the key line and every following line indented under it (blank lines inside included)
        block_end = key_line["index"] + 1
        while block_end < len(lines):
            next_line = lines[block_end]
            next_indentation = len(next_line) - len(next_line.lstrip())
            if next_line.strip() and next_indentation <= key_line["indentation"]:
                break
            block_end += 1
        while block_end > key_line["index"] + 1 and not lines[block_end - 1].strip():
            block_end -= 1
        selected_indices.update(range(key_line["index"], block_end))

        # The comments just above the key, at its indentation
        comment_index = key_line["index"] - 1
        while comment_index >= 0 and lines[comment_index].strip().startswith("#") and \
                len(lines[comment_index]) - len(lines[comment_index].lstrip()) == key_line["indentation"]:
            selected_indices.add(comment_index)
            comment_index -= 1

        # The lines of the parent keys, so that the block keeps its place in the file
        for parent_line in key_lines:
            if key.startswith(parent_line["path"] + ".") and parent_line["index"] < key_line["index"]:
                selected_indices.add(parent_line["index"])

    # Lines in the order of the file, "..." (None) where lines are skipped, comments and blank lines dropped when asked
    excerpt_indices = []
    previous_index = None
    for line_index in sorted(selected_indices):
        line = lines[line_index]
        if not keep_comments and (line.strip().startswith("#") or not line.strip()):
            continue
        if previous_index is not None and line_index > previous_index + 1:
            skipped_lines = [lines[skipped] for skipped in range(previous_index + 1, line_index)]
            if any(skipped.strip() and (keep_comments or not skipped.strip().startswith("#"))
                   for skipped in skipped_lines):
                excerpt_indices.append(None)
        excerpt_indices.append(line_index)
        previous_index = line_index
    return excerpt_indices


def extract_yaml_excerpt(file_path: Path, keys: List[str], keep_comments: bool) -> List[str]:
    """
    Cuts the blocks of some keys out of a configuration file, each block under the lines of its parent keys and the
    blocks separated by "..." where lines are skipped, so that the excerpt reads like the file: a key line, its comments
    and every line indented under it. The comments describing a key, just above it, come with it when kept; without
    them, the blank lines that separated the commented keys go too, so that the excerpt stays compact.

    Args:
        file_path (Path): The YAML file.
        keys (List[str]): The dotted paths of the keys, in the order of the file.
        keep_comments (bool): Whether the comment lines, and the blank lines between them, are kept.

    Returns:
        List[str]: The lines of the excerpt, dedented.

    Raises:
        KeyError: If a key is not in the file.
    """
    lines = file_path.read_text(encoding="utf-8").splitlines()
    excerpt_indices = select_yaml_excerpt_lines(lines=lines, keys=keys, keep_comments=keep_comments,
                                                file_path=file_path)

    # The lines of the file, a "..." at the indentation of the line following it where lines are skipped
    excerpt_lines = []
    for position, line_index in enumerate(excerpt_indices):
        if line_index is None:
            next_line = lines[excerpt_indices[position + 1]]
            excerpt_lines.append(" " * (len(next_line) - len(next_line.lstrip())) + "...")
        else:
            excerpt_lines.append(lines[line_index])
    return textwrap.dedent(text="\n".join(excerpt_lines)).splitlines()


def find_python_definition(tree: ast.Module, qualified_name: str) -> ast.AST:
    """
    Finds a function, class or constant of a module by its qualified name: name for a module-level definition,
    Class.method for a method.

    Args:
        tree (ast.Module): The parsed module.
        qualified_name (str): The name of the definition.

    Returns:
        ast.AST: The FunctionDef, AsyncFunctionDef, ClassDef, Assign or AnnAssign node.

    Raises:
        KeyError: If no definition has that name.
    """
    nodes = tree.body
    found_node = None
    for name_part in qualified_name.split("."):
        found_node = next((node for node in nodes if get_definition_name(node=node) == name_part), None)
        if found_node is None:
            raise KeyError(f"No definition {qualified_name} (missing {name_part}).")
        nodes = getattr(found_node, "body", [])
    return found_node


def extract_python_excerpt(file_path: Path, qualified_name: str, keep_docstring: bool,
                           start_pattern: Optional[str], end_pattern: Optional[str]) -> List[str]:
    """
    Cuts a function, class or constant out of a Python file of the repository, found by its name, its docstring dropped
    unless asked; narrowed to the lines from the first one matching start_pattern to the first following one matching
    end_pattern when given, after the lines of its signature and "..." for the lines skipped.

    Args:
        file_path (Path): The Python file.
        qualified_name (str): The name of the function, class or constant, Class.method for a method.
        keep_docstring (bool): Whether its docstring is kept.
        start_pattern (Optional[str]): The pattern of the first line of the narrowed excerpt, or None.
        end_pattern (Optional[str]): The pattern of its last line, or None for the end of the definition.

    Returns:
        List[str]: The lines of the excerpt, dedented.

    Raises:
        KeyError: If the definition, or a line matching a pattern, is not found.
    """
    source = file_path.read_text(encoding="utf-8")
    source_lines = source.splitlines()
    node = find_python_definition(tree=ast.parse(source=source), qualified_name=qualified_name)
    first_line = min([node.lineno] + [decorator.lineno for decorator in getattr(node, "decorator_list", [])]) - 1
    body_lines = list(range(first_line, node.end_lineno))

    # Lines of the docstring left out unless asked; a constant has no docstring, its first line standing for the
    # signature of a narrowed excerpt
    body = getattr(node, "body", [])
    docstring_lines = set()
    if not keep_docstring and body and isinstance(body[0], ast.Expr) and \
            isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        docstring_lines = set(range(body[0].lineno - 1, body[0].end_lineno))
    signature_end = body[0].lineno - 1 if body else first_line + 1
    kept_lines = [line_index for line_index in body_lines if line_index not in docstring_lines]

    # Narrowed excerpt: the signature, "...", the lines between the two patterns, and "..." when the body goes on
    if start_pattern is not None:
        start_index = next((line_index for line_index in kept_lines if line_index >= signature_end and
                            re.search(pattern=start_pattern, string=source_lines[line_index])), None)
        if start_index is None:
            raise KeyError(f"No line of {qualified_name} in {file_path} matches {start_pattern!r}.")
        end_index = kept_lines[-1]
        if end_pattern is not None:
            end_index = next((line_index for line_index in kept_lines if line_index >= start_index and
                              re.search(pattern=end_pattern, string=source_lines[line_index])), None)
            if end_index is None:
                raise KeyError(f"No line of {qualified_name} in {file_path} after {start_pattern!r} matches "
                               f"{end_pattern!r}.")
        body_indentation = " " * (len(source_lines[start_index]) - len(source_lines[start_index].lstrip()))
        excerpt_lines = [source_lines[line_index] for line_index in kept_lines if line_index < signature_end]
        if start_index > signature_end and any(line_index < start_index and line_index >= signature_end
                                               for line_index in kept_lines):
            excerpt_lines.append(body_indentation + "...")
        excerpt_lines += [source_lines[line_index] for line_index in kept_lines if start_index <= line_index <=
                          end_index]
        if end_index < kept_lines[-1]:
            excerpt_lines.append(body_indentation + "...")
    else:
        excerpt_lines = [source_lines[line_index] for line_index in kept_lines]
    return textwrap.dedent(text="\n".join(excerpt_lines)).splitlines()


def find_text_excerpt_range(lines: List[str], file_path: Path, start_pattern: Optional[str],
                            end_pattern: Optional[str], line_count: Optional[int]) -> Tuple[int, int]:
    """
    Finds the first and last lines of a text excerpt (see extract_text_excerpt) in its file, also used by the key
    highlights of an excerpt of a YAML or JSON file to place the lines of a key.

    Args:
        lines (List[str]): The lines of the text file.
        file_path (Path): The text file, for the error messages.
        start_pattern (Optional[str]): The pattern of the first line, or None.
        end_pattern (Optional[str]): The pattern of the last line, or None.
        line_count (Optional[int]): The number of lines when no end pattern is given, None for the rest of the file.

    Returns:
        Tuple[int, int]: The indices of the first and last lines of the excerpt in the file.

    Raises:
        KeyError: If no line matches a pattern.
    """
    start_index = 0
    if start_pattern is not None:
        start_index = next((index for index, line in enumerate(lines) if re.search(pattern=start_pattern,
                                                                                    string=line)), None)
        if start_index is None:
            raise KeyError(f"No line of {file_path} matches {start_pattern!r}.")
    end_index = len(lines) - 1 if line_count is None else min(len(lines) - 1, start_index + line_count - 1)
    if end_pattern is not None:
        end_index = next((index for index in range(start_index, len(lines)) if re.search(pattern=end_pattern,
                                                                                       string=lines[index])), None)
        if end_index is None:
            raise KeyError(f"No line of {file_path} after {start_pattern!r} matches {end_pattern!r}.")
    return start_index, end_index


def extract_text_excerpt(file_path: Path, start_pattern: Optional[str], end_pattern: Optional[str],
                         line_count: Optional[int]) -> List[str]:
    """
    Cuts lines out of a text file (a labels.json entry written by a figure script, a log of a run): from the first
    line matching start_pattern (the first line when None) to the first following one matching end_pattern, or for
    line_count lines.

    Args:
        file_path (Path): The text file.
        start_pattern (Optional[str]): The pattern of the first line, or None.
        end_pattern (Optional[str]): The pattern of the last line, or None.
        line_count (Optional[int]): The number of lines when no end pattern is given, None for the rest of the file.

    Returns:
        List[str]: The lines of the excerpt.

    Raises:
        KeyError: If no line matches a pattern.
    """
    lines = file_path.read_text(encoding="utf-8").splitlines()
    start_index, end_index = find_text_excerpt_range(lines=lines, file_path=file_path, start_pattern=start_pattern,
                                                     end_pattern=end_pattern, line_count=line_count)
    return lines[start_index:end_index + 1]


def find_excerpt_file_lines(source: Dict[str, Any], file_path: Path, context: str) -> List[Optional[int]]:
    """
    Gives the index in its file of every line of an excerpt of a YAML or JSON file (None for a "..." line), so that a
    key highlight, which finds the lines of its key in the file, marks the same lines in the excerpt: the blocks of the
    keys of the source, or the lines between its start and end patterns.

    Args:
        source (Dict[str, Any]): The source of the excerpt: its file and keys, or start/end/count.
        file_path (Path): The file of the source.
        context (str): Where the excerpt is, for the error messages.

    Returns:
        List[Optional[int]]: The index in the file of every line of the excerpt, None for a "..." line.

    Raises:
        ValueError: If the source is not an excerpt of a YAML or JSON file.
    """
    if file_path.suffix.lower() not in YAML_SUFFIXES or "function" in source:
        raise ValueError(f"{context}: a key highlight marks a key of a YAML or JSON excerpt, but the excerpt of "
                         f"{file_path.name} is not one; use a match highlight.")
    lines = file_path.read_text(encoding="utf-8").splitlines()
    if "keys" in source:
        return select_yaml_excerpt_lines(lines=lines, keys=source["keys"], keep_comments=source.get("comments", True),
                                         file_path=file_path)
    start_index, end_index = find_text_excerpt_range(lines=lines, file_path=file_path,
                                                     start_pattern=source.get("start"), end_pattern=source.get("end"),
                                                     line_count=source.get("count"))
    return list(range(start_index, end_index + 1))


def check_highlight_keys(highlight: Dict[str, Any], context: str) -> None:
    """
    Checks the keys of a highlight of an excerpt, so that a misspelt key stops the build instead of leaving a line
    unmarked: one of match (a pattern) and key (a key path), with sentences, always or first_only.

    Args:
        highlight (Dict[str, Any]): The highlight.
        context (str): Where the excerpt is, for the error message.

    Raises:
        ValueError: If the highlight has an unknown key, or not exactly one of match and key.
    """
    if not isinstance(highlight, dict):
        raise ValueError(f"{context}: the highlight {highlight!r} is not a mapping of {EXCERPT_HIGHLIGHT_KEYS}.")
    unknown_keys = [key for key in highlight if key not in EXCERPT_HIGHLIGHT_KEYS]
    if unknown_keys:
        raise ValueError(f"{context}: the highlight {highlight} has the unknown keys "
                         f"{describe_unknown_keys(unknown_keys=unknown_keys, known_keys=EXCERPT_HIGHLIGHT_KEYS)}, "
                         f"expected keys among {EXCERPT_HIGHLIGHT_KEYS}.")
    if ("match" in highlight) == ("key" in highlight):
        raise ValueError(f"{context}: the highlight {highlight} needs one of match (a pattern) and key (a key path).")


def resolve_excerpt(source: Dict[str, Any], highlights: List[Dict[str, Any]], settings: BuildSettings, context: str,
                    figures_required: bool) -> List[Dict[str, Any]]:
    """
    Reads the lines of an excerpt (a yaml or code scene, a listing element of an HTML diagram) from its source and
    marks the lines of its highlights: every highlight gives a pattern (match) or, for an excerpt of a YAML or JSON
    file, a key path (key, found by the structure of the file whatever its value), and the sentences during which its
    lines are highlighted (or always), and must mark at least one line, so that a renamed key or function breaks the
    build instead of silently highlighting nothing.

    Args:
        source (Dict[str, Any]): The source of the excerpt: its file and keys, function or start/end/count.
        highlights (List[Dict[str, Any]]): The highlights (match or key, sentences or always, first_only).
        settings (BuildSettings): The settings of the build.
        context (str): Where the excerpt is, for the error messages.
        figures_required (bool): Whether a source among the figures of the cache must exist; when False, an excerpt
            of a figure not built yet is one placeholder line, for the reference check.

    Returns:
        List[Dict[str, Any]]: The lines of the excerpt, with their text, highlight and highlight_sentences.

    Raises:
        FileNotFoundError: If the source file does not exist.
        KeyError: If a match highlight matches no line.
        ValueError: If a highlight has unknown keys, or its key is missing from the file or not shown in the excerpt.
    """
    for highlight in highlights:
        check_highlight_keys(highlight=highlight, context=context)
    file_path = resolve_path(path_text=source["file"], settings=settings) if source["file"].startswith(PATH_PREFIXES) \
        else settings.repository_root / source["file"]
    if not file_path.exists() and not figures_required and file_path.is_relative_to(settings.figures_folder):
        return [{"text": f"({file_path.name}, figure not built)", "highlight": False, "highlight_sentences": []}]
    if not file_path.exists():
        raise FileNotFoundError(f"{context}: no file {file_path}.")

    # Lines of the excerpt from the kind of the source
    if "keys" in source:
        texts = extract_yaml_excerpt(file_path=file_path, keys=source["keys"],
                                     keep_comments=source.get("comments", True))
    elif "function" in source:
        texts = extract_python_excerpt(file_path=file_path, qualified_name=source["function"],
                                       keep_docstring=source.get("docstring", False),
                                       start_pattern=source.get("start"), end_pattern=source.get("end"))
    else:
        texts = extract_text_excerpt(file_path=file_path, start_pattern=source.get("start"),
                                     end_pattern=source.get("end"), line_count=source.get("count"))
    lines = [{"text": text, "highlight": False, "highlight_sentences": []} for text in texts]

    # Line of the file of every excerpt line, for the key highlights
    file_line_indices = []
    if any("key" in highlight for highlight in highlights):
        file_line_indices = find_excerpt_file_lines(source=source, file_path=file_path, context=context)

    # Highlights by pattern or by key, every one marking at least one line
    for highlight in highlights:
        if "key" in highlight:
            try:
                first_line, last_line = find_yaml_key_line_range(file_path=file_path, key_path=str(highlight["key"]),
                                                                 file_label=file_path.name)
            except RepositoryValueError as error:
                raise ValueError(f"{context}: the highlight key {highlight['key']!r}: {error}.") from error
            matched_lines = [line for line, line_index in zip(lines, file_line_indices)
                             if line_index is not None and first_line <= line_index <= last_line]
            if not matched_lines:
                raise ValueError(f"{context}: the highlight key {highlight['key']!r} (line {first_line + 1} of "
                                 f"{file_path.name}) is not shown in the excerpt.")
        else:
            matched_lines = [line for line in lines if re.search(pattern=highlight["match"], string=line["text"])]
            if not matched_lines:
                raise KeyError(f"{context}: the highlight {highlight['match']!r} matches no line of the excerpt of "
                               f"{file_path}.")
        if highlight.get("first_only", False):
            matched_lines = matched_lines[:1]
        for line in matched_lines:
            line["highlight"] = line["highlight"] or highlight.get("always", False)
            line["highlight_sentences"] = sorted(set(line["highlight_sentences"]) | set(highlight.get("sentences",
                                                                                                    [])))
    return lines


def resolve_scene_paths(value: Any, settings: BuildSettings) -> Any:
    """
    Turns every prefixed path of a scene (figures:, repository:, runs:, animations:) into an absolute path, wherever it
    is in the scene: its image, overlay, the images of its diagram elements, the data of its HTML page.

    Args:
        value (Any): A value of the scene.
        settings (BuildSettings): The settings of the build.

    Returns:
        Any: The value with absolute paths.
    """
    if isinstance(value, str) and value.startswith(PATH_PREFIXES):
        return str(resolve_path(path_text=value, settings=settings))
    if isinstance(value, list):
        return [resolve_scene_paths(value=item, settings=settings) for item in value]
    if isinstance(value, dict):
        return {key: resolve_scene_paths(value=item, settings=settings) for key, item in value.items()}
    return value


def load_facts(figure_series: List[str], settings: BuildSettings,
               figures_required: bool) -> Dict[str, Optional[Dict[str, Any]]]:
    """
    Reads the facts.json written by the figure scripts of every series a storyboard uses: the numbers of the real
    runs (accuracies, counts, shapes) its texts quote.

    Args:
        figure_series (List[str]): The figure series of the storyboard.
        settings (BuildSettings): The settings of the build.
        figures_required (bool): Whether the figures must be built; when False, a series without facts.json gets None
            and its placeholders stay unfilled.

    Returns:
        Dict[str, Optional[Dict[str, Any]]]: The facts keyed by series then name.

    Raises:
        FileNotFoundError: If a required series has no facts.json, its figures not being made yet.
    """
    facts = {}
    for series_name in figure_series:
        facts_path = settings.figures_folder / series_name / "facts.json"
        if not facts_path.exists() and not figures_required:
            facts[series_name] = None
            continue
        if not facts_path.exists():
            raise FileNotFoundError(f"No {facts_path}: make the figures of {series_name} first (build_tutorials.py "
                                    f"--figures-only --series ...).")
        facts[series_name] = json.loads(facts_path.read_text(encoding="utf-8"))
    return facts


def describe_unknown_keys(unknown_keys: List[str], known_keys: List[str]) -> str:
    """
    Writes the unknown keys of a storyboard, scene or highlight for an error message, each with the known key it is
    closest to when it looks misspelt, so that a typo such as exmaple points to example.

    Args:
        unknown_keys (List[str]): The unknown keys.
        known_keys (List[str]): The keys expected there.

    Returns:
        str: The keys, such as "exmaple (example?), colour".
    """
    descriptions = []
    for key in unknown_keys:
        close_keys = difflib.get_close_matches(word=str(key), possibilities=known_keys, n=1,
                                               cutoff=MISSPELT_KEY_SIMILARITY)
        descriptions.append(f"{key} ({close_keys[0]}?)" if close_keys else str(key))
    return ", ".join(descriptions)


def check_lint_keys(owner: Dict[str, Any], context: str) -> None:
    """
    Checks the values of the keys of the number lint of a scene or storyboard (text_lint.py): example a boolean,
    literal_numbers a list of numbers or texts (a number written 2 in YAML being the text "2"), exact_facts a list of
    placeholder names, so that a malformed list stops the build instead of exempting nothing.

    Args:
        owner (Dict[str, Any]): The scene or the storyboard.
        context (str): Where it is, for the error message.

    Raises:
        ValueError: If a value has the wrong type.
    """
    if "example" in owner and not isinstance(owner["example"], bool):
        raise ValueError(f"{context}: example is true or false, not {owner['example']!r}.")
    for key, allowed_types in (("literal_numbers", (str, int, float)), ("exact_facts", (str,))):
        if key not in owner:
            continue
        items = owner[key]
        if not isinstance(items, list) or any(isinstance(item, bool) or not isinstance(item, allowed_types)
                                              for item in items):
            raise ValueError(f"{context}: {key} is a list of {'texts or numbers' if int in allowed_types else 'texts'}"
                             f", not {items!r}.")


def check_scene_keys(scene: Dict[str, Any], context: str) -> None:
    """
    Checks that every key of a scene is a key of its kind or a key of every scene, so that a misspelt key (exmaple,
    literal_number, highlight) stops the build instead of being ignored. An html scene of a page of the project may
    hold keys of its own, read by its page (such as steps), unless one looks like a misspelt key of the builder.

    Args:
        scene (Dict[str, Any]): The scene as written in the storyboard, its kind known.
        context (str): Where the scene is, for the error message.

    Raises:
        ValueError: If a key is unknown, or a lint key has the wrong type.
    """
    known_keys = SCENE_COMMON_KEYS + SCENE_REQUIRED_KEYS[scene["kind"]] + SCENE_OPTIONAL_KEYS[scene["kind"]]
    unknown_keys = [key for key in scene if key not in known_keys]

    # Keys of the page of the project kept, but those close to a key of the builder
    if scene["kind"] == "html" and scene.get("page") != DIAGRAM_PAGE:
        unknown_keys = [key for key in unknown_keys if difflib.get_close_matches(
            word=str(key), possibilities=known_keys, n=1, cutoff=MISSPELT_KEY_SIMILARITY)]
    if unknown_keys:
        described_keys = describe_unknown_keys(unknown_keys=unknown_keys, known_keys=known_keys)
        raise ValueError(f"{context}: unknown keys {described_keys} for a {scene['kind']} scene, expected keys among "
                         f"{sorted(known_keys)}.")
    check_lint_keys(owner=scene, context=context)


def check_summary_items(scene: Dict[str, Any], context: str) -> None:
    """
    Checks the points of a recap (a summary scene) against its narration, so that the recap closing a chapter restates
    every point it shows rather than reading one sentence over a card of six points, which leaves the viewer wondering
    whether to pause and read: every point names in sentences the sentences of the narration restating it, a sentence
    restates one point at most, and the points are restated in the order of the card. The sentences named by no point
    (such as the one announcing the next chapter) are free. render_summary of scene_rendering.py highlights every point
    while its sentences are spoken.

    Args:
        scene (Dict[str, Any]): The summary scene as written in the storyboard, its narration a non-empty list.
        context (str): Where the scene is, for the error message.

    Raises:
        ValueError: If the points are not a list of 1 to MAXIMUM_SUMMARY_ITEMS mappings, a point has an unknown key, no
            text, a monospace flag that is not a boolean or no sentence, a sentence is outside the narration or
            restates two points, or the points are not restated in the order of the card.
    """
    items = scene["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAXIMUM_SUMMARY_ITEMS:
        raise ValueError(f"{context}: a recap holds a list of 1 to {MAXIMUM_SUMMARY_ITEMS} points, not {items!r}.")
    sentence_count = len(scene["narration"])
    restated_item_by_sentence = {}
    last_sentence_of_previous_item = -1

    # Every point checked in the order of the card, its sentences after those of the point above it
    for item_index, item in enumerate(items):
        item_context = f"{context}, point {item_index + 1}"
        if not isinstance(item, dict):
            raise ValueError(f"{item_context}: a point is a mapping of keys {SUMMARY_ITEM_KEYS}, not {item!r}.")
        unknown_keys = [key for key in item if key not in SUMMARY_ITEM_KEYS]
        if unknown_keys:
            described_keys = describe_unknown_keys(unknown_keys=unknown_keys, known_keys=SUMMARY_ITEM_KEYS)
            raise ValueError(f"{item_context}: unknown keys {described_keys}, expected keys among {SUMMARY_ITEM_KEYS}.")
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ValueError(f"{item_context}: missing or empty text.")
        if "monospace" in item and not isinstance(item["monospace"], bool):
            raise ValueError(f"{item_context}: monospace is true or false, not {item['monospace']!r}.")

        # The sentences restating the point: a non-empty list of sentence indices of the narration
        sentences = item.get("sentences")
        if not isinstance(sentences, list) or not sentences or any(
                isinstance(sentence_index, bool) or not isinstance(sentence_index, int) for sentence_index in sentences):
            raise ValueError(f"{item_context} ({item['text']!r}): sentences lists the sentences of the narration "
                             f"restating this point, counted from 0 (such as sentences: [{item_index}]), since a recap "
                             f"restates every point it shows; not {sentences!r}.")
        for sentence_index in sentences:
            if not 0 <= sentence_index < sentence_count:
                raise ValueError(f"{item_context}: sentence {sentence_index} is outside the {sentence_count} sentences "
                                 f"of the narration, counted from 0.")
            if sentence_index in restated_item_by_sentence:
                raise ValueError(f"{item_context}: sentence {sentence_index} already restates point "
                                 f"{restated_item_by_sentence[sentence_index] + 1}; give every point a sentence of its "
                                 f"own.")
            restated_item_by_sentence[sentence_index] = item_index
        if min(sentences) < last_sentence_of_previous_item:
            raise ValueError(f"{item_context}: sentence {min(sentences)} comes before sentence "
                             f"{last_sentence_of_previous_item} of point {item_index}; restate the points in the order "
                             f"of the card.")
        last_sentence_of_previous_item = max(sentences)


def check_storyboard_keys(storyboard: Dict[str, Any], storyboard_path: Path) -> None:
    """
    Checks the top-level keys of a storyboard: every required key present, and no unknown key, so that a misspelt
    optional key (refrences, literal_number) stops the build instead of being ignored.

    Args:
        storyboard (Dict[str, Any]): The storyboard as written.
        storyboard_path (Path): Its file, for the error message.

    Raises:
        ValueError: If a key is missing or unknown, or a lint key has the wrong type.
    """
    if not isinstance(storyboard, dict):
        raise ValueError(f"{storyboard_path}: a storyboard is a mapping of keys {STORYBOARD_REQUIRED_KEYS}.")
    missing_keys = [key for key in STORYBOARD_REQUIRED_KEYS if key not in storyboard]
    if missing_keys:
        raise ValueError(f"{storyboard_path}: missing keys {missing_keys}.")
    known_keys = STORYBOARD_REQUIRED_KEYS + STORYBOARD_OPTIONAL_KEYS
    unknown_keys = [key for key in storyboard if key not in known_keys]
    if unknown_keys:
        raise ValueError(f"{storyboard_path}: unknown keys "
                         f"{describe_unknown_keys(unknown_keys=unknown_keys, known_keys=known_keys)}, expected keys "
                         f"among {known_keys}.")
    check_lint_keys(owner=storyboard, context=str(storyboard_path))


def load_storyboard(storyboard_path: Path, settings: BuildSettings, figures_required: bool = True) -> Dict[str, Any]:
    """
    Loads a storyboard and prepares it for the renderers: its keys checked, the facts of its figure series and the
    values of the repository filled in its texts, its paths made absolute, the excerpts of its yaml and code scenes
    read from the repository, every image and HTML page checked on disk, its series label completed.

    Args:
        storyboard_path (Path): The YAML storyboard.
        settings (BuildSettings): The settings of the build.
        figures_required (bool): Whether the figures of the cache must be built; False for the reference check, which
            then leaves the facts unfilled and the figures unchecked.

    Returns:
        Dict[str, Any]: The storyboard ready to render.

    Raises:
        ValueError: If a key is missing or unknown, a scene kind is unknown, a scene has no narration, a point of a
            recap is not restated by sentences of its own in the order of the card, or a value of the repository named
            by a placeholder is missing.
        FileNotFoundError: If an image or an HTML page is missing.
    """
    storyboard = yaml.safe_load(storyboard_path.read_text(encoding="utf-8"))
    check_storyboard_keys(storyboard=storyboard, storyboard_path=storyboard_path)
    facts = load_facts(figure_series=storyboard.get("figures", []), settings=settings,
                       figures_required=figures_required)
    # Numbered folder of the series holding the storyboard, for its chapter count here and for the output folder of
    # its videos
    storyboard["series_folder"] = storyboard_path.parent.name
    chapter_count = len(sorted(storyboard_path.parent.glob("*.yaml")))
    storyboard["series_label"] = f"{storyboard['series_title']} · {storyboard['chapter']}/{chapter_count}"
    storyboard["storyboard_path"] = str(storyboard_path)

    # Every scene checked, its facts filled, its paths made absolute and its excerpt read
    for scene_index, scene in enumerate(storyboard["scenes"]):
        context = f"{storyboard_path.name}, scene {scene_index + 1} ({scene.get('title', scene.get('kind'))})"
        if scene.get("kind") not in SCENE_REQUIRED_KEYS:
            raise ValueError(f"{context}: unknown kind {scene.get('kind')!r}, expected one of "
                             f"{sorted(SCENE_REQUIRED_KEYS)}.")
        missing_keys = [key for key in SCENE_REQUIRED_KEYS[scene["kind"]] + ["narration"] if not scene.get(key)]
        if missing_keys:
            raise ValueError(f"{context}: missing or empty keys {missing_keys}.")
        check_scene_keys(scene=scene, context=context)

        # Points of a recap, every one restated by sentences of its own, in the order of the card
        if scene["kind"] == "summary":
            check_summary_items(scene=scene, context=context)
        for key in list(scene):
            if key in TEXT_KEYS or key in ("elements", "data", "views", "highlights", "reveals"):
                scene[key] = fill_facts(value=scene[key], facts=facts, context=context,
                                        repository_root=settings.repository_root)
        if scene["kind"] in ("yaml", "code"):
            scene.setdefault("file_label", scene["source"]["file"].split(":", 1)[-1])
        storyboard["scenes"][scene_index] = scene = resolve_scene_paths(value=scene, settings=settings)
        if scene["kind"] in ("yaml", "code"):
            scene["lines"] = resolve_excerpt(source=scene["source"], highlights=scene.get("highlights", []),
                                             settings=settings, context=context, figures_required=figures_required)
            scene.setdefault("syntax", "yaml" if scene["kind"] == "yaml" else "python")

        # Terminal windows titled with the project, as the terminal of its repository shows it
        if scene["kind"] == "terminal":
            scene["window_title"] = settings.terminal_title

        # Images of image scenes and HTML pages on disk
        if scene["kind"] == "image":
            scene["image_path"] = scene["image"]
            if "overlay" in scene:
                scene["overlay_path"] = scene["overlay"]
            for image_path in [scene["image_path"], scene.get("overlay_path")]:
                is_unbuilt_figure = not figures_required and Path(image_path or "").is_relative_to(
                    settings.figures_folder)
                if image_path is not None and not is_unbuilt_figure and not Path(image_path).exists():
                    raise FileNotFoundError(f"{context}: no image {image_path}.")
        if scene["kind"] == "html":
            page_path = find_animation_file(relative_path=f"{scene['page']}.html", settings=settings)
            if not page_path.exists():
                raise FileNotFoundError(f"{context}: no HTML page {page_path}.")
            scene["page_path"] = str(page_path)

            # Listing elements of the diagram, their lines read like the excerpts of the code scenes
            for element in scene.get("elements", []):
                if element.get("type") == "listing" and "source" in element:
                    element["lines"] = resolve_excerpt(source=element["source"],
                                                       highlights=element.get("highlights", []), settings=settings,
                                                       context=f"{context}, listing of {element['source']['file']}",
                                                       figures_required=figures_required)
    return storyboard


def find_series_folder(series_name: str, storyboards_folder: Path) -> str:
    """
    Gives the folder of a series, its name after its two-digit position in the series.yaml of the storyboards
    (01_foundations), so that the storyboards, the animations and the videos of the output folder sort in viewing
    order, while --series and the facts keep the plain name.

    Args:
        series_name (str): The name of the series in series.yaml.
        storyboards_folder (Path): The storyboards folder of the project, holding series.yaml.

    Returns:
        str: The folder name of the series.

    Raises:
        ValueError: If the series is not in series.yaml.
    """
    series_names = [series["name"] for series in
                    yaml.safe_load((storyboards_folder / "series.yaml").read_text(encoding="utf-8"))["series"]]
    if series_name not in series_names:
        raise ValueError(f"Unknown series {series_name}, expected one of {series_names}.")
    return f"{series_names.index(series_name):02d}_{series_name}"


def list_storyboards(series_names: Optional[List[str]], chapters: Optional[List[int]],
                     storyboards_folder: Path) -> List[Path]:
    """
    Lists the storyboards to build, in the order of their series (the order of series.yaml) and chapters.

    Args:
        series_names (Optional[List[str]]): The series to build, None for every series.
        chapters (Optional[List[int]]): The chapters to build within them, None for every chapter.
        storyboards_folder (Path): The storyboards folder of the project, holding series.yaml.

    Returns:
        List[Path]: The storyboard files.

    Raises:
        ValueError: If a series is unknown.
    """
    series_order = yaml.safe_load((storyboards_folder / "series.yaml").read_text(encoding="utf-8"))["series"]
    known_series = [series["name"] for series in series_order]
    unknown_series = [name for name in series_names or [] if name not in known_series]
    if unknown_series:
        raise ValueError(f"Unknown series {unknown_series}, expected some of {known_series}.")
    storyboard_paths = []
    for series_name in known_series:
        if series_names and series_name not in series_names:
            continue
        series_folder = storyboards_folder / find_series_folder(series_name=series_name,
                                                                storyboards_folder=storyboards_folder)
        for storyboard_path in sorted(series_folder.glob("*.yaml")):
            chapter = yaml.safe_load(storyboard_path.read_text(encoding="utf-8"))["chapter"]
            if chapters is None or chapter in chapters:
                storyboard_paths.append(storyboard_path)
    return storyboard_paths
