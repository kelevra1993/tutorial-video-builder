"""
Values read from the files of the repository at build time, for the storyboards of a project: a value of a
configuration file found by its key path (Data.image_settings.size, list items as [0]), a constant of a Python module
read from its source with ast.literal_eval, without importing the module, and the lines of a key in a YAML file found
from the structure of the file (the marks of yaml.compose) rather than from its value. storyboard_loading.py fills the
{{config:...}} and {{constant:...}} placeholders of the texts with them and places the key highlights of the YAML
excerpts, so that a sentence and a highlight follow the repository when a value changes; a missing file, key or
constant raises a RepositoryValueError, which the loading turns into a problem of the reference check naming the
storyboard, the scene and the placeholder.
"""

import ast
import copy
import functools
import re

import yaml

from pathlib import Path
from typing import Any, List, Optional, Tuple, Union

# Key path of a value: names separated by dots, every name followed by optional list indices (Data.types[0].name)
KEY_PATH_PATTERN = re.compile(pattern=r"[^.\[\]\s][^.\[\]]*(?:\[\d+\])*(?:\.[^.\[\]\s][^.\[\]]*(?:\[\d+\])*)*")

# One name or list index of a key path
KEY_PATH_PART_PATTERN = re.compile(pattern=r"([^.\[\]]+)|\[(\d+)\]")

# Suffixes of the files whose keys can be highlighted, JSON being read as YAML
YAML_SUFFIXES = (".yaml", ".yml", ".json")

# Number of names listed by the messages of a missing key or constant
LISTED_NAME_COUNT = 30


class RepositoryValueError(ValueError):
    """
    A value named by a storyboard that the repository does not hold: missing file, key or constant, a value that is
    not a literal, or an index outside its list. Its message names the file and the key, the loading of the storyboard
    adding the scene and the placeholder.
    """


def parse_key_path(key_path: str) -> List[Union[str, int]]:
    """
    Splits a key path of a placeholder or of a key highlight into its names and list indices, so that a value or a
    YAML line is found by walking the structure of the file: "Data.types[0].name" gives ["Data", "types", 0, "name"].

    Args:
        key_path (str): The key path, names separated by dots, list items as [index].

    Returns:
        List[Union[str, int]]: The names (str) and list indices (int), in order.

    Raises:
        RepositoryValueError: If the key path is empty or malformed (empty name, unclosed bracket).
    """
    if not KEY_PATH_PATTERN.fullmatch(string=key_path.strip()):
        raise RepositoryValueError(f"the key path {key_path!r} is not names separated by dots with optional list "
                                   f"indices such as Data.types[0]")
    return [int(match.group(2)) if match.group(2) is not None else match.group(1).strip()
            for match in KEY_PATH_PART_PATTERN.finditer(string=key_path.strip())]


def format_key_path(parts: List[Union[str, int]]) -> str:
    """
    Writes back the parts of a key path, for the messages naming how far a missing key path was found.

    Args:
        parts (List[Union[str, int]]): The names and list indices.

    Returns:
        str: The key path, such as Data.types[0].
    """
    text = ""
    for part in parts:
        text += f"[{part}]" if isinstance(part, int) else (f".{part}" if text else part)
    return text


def select_value_item(value: Any, parts: List[Union[str, int]], description: str) -> Any:
    """
    Walks a value read from a file (a configuration loaded from YAML, a constant evaluated from Python) down a key
    path: a name takes a key of a mapping, an index an item of a list or tuple.

    Args:
        value (Any): The value at the start of the path.
        parts (List[Union[str, int]]): The names and list indices of the path from that value.
        description (str): What the value is (the file, or the constant of the file), for the messages.

    Returns:
        Any: The value at the end of the path.

    Raises:
        RepositoryValueError: If a name is not a key of its mapping, or an index is outside its list.
    """
    for part_index, part in enumerate(parts):
        path_text = format_key_path(parts=parts[:part_index + 1])

        # A list index takes an item of a list or tuple
        if isinstance(part, int):
            if not isinstance(value, (list, tuple)):
                raise RepositoryValueError(f"{path_text} of {description} takes item {part} of {value!r}, which is "
                                           f"not a list")
            if part >= len(value):
                raise RepositoryValueError(f"{path_text} of {description} takes item {part} of a list of "
                                           f"{len(value)} items")
            value = value[part]
            continue

        # A name takes a key of a mapping, compared as text so that a YAML key 1: is found by the name "1"
        if not isinstance(value, dict):
            raise RepositoryValueError(f"no key {path_text} in {description}, its parent holding {value!r} rather "
                                       f"than keys")
        matching_keys = [key for key in value if str(key) == part]
        if not matching_keys:
            raise RepositoryValueError(f"no key {path_text} in {description}, the keys there being "
                                       f"{sorted(str(key) for key in value)[:LISTED_NAME_COUNT]}")
        value = value[matching_keys[0]]
    return value


def read_repository_file(file_path: Path) -> str:
    """
    Reads a file of the repository quoted by a placeholder or a key highlight, its text being the cache key of its
    parsed content, so that a file edited during a build is parsed again.

    Args:
        file_path (Path): The file.

    Returns:
        str: The text of the file.

    Raises:
        RepositoryValueError: If the file does not exist.
    """
    if not file_path.is_file():
        raise RepositoryValueError(f"no file {file_path}")
    return file_path.read_text(encoding="utf-8")


@functools.lru_cache(maxsize=128)
def load_yaml_document(file_text: str, file_label: str) -> Any:
    """
    Parses a configuration file once per content, the many placeholders of the storyboards quoting the same few
    configurations.

    Args:
        file_text (str): The text of the file.
        file_label (str): The path of the file, for the error message.

    Returns:
        Any: The document, which the callers copy before handing it out.

    Raises:
        RepositoryValueError: If the file is not valid YAML.
    """
    try:
        return yaml.safe_load(stream=file_text)
    except yaml.YAMLError as error:
        raise RepositoryValueError(f"{file_label} is not valid YAML ({error})") from error


@functools.lru_cache(maxsize=128)
def compose_yaml_document(file_text: str, file_label: str) -> Optional[yaml.Node]:
    """
    Parses the node tree of a YAML file once per content, the nodes keeping the line of every key and value (their
    start and end marks), for the key highlights of the excerpts.

    Args:
        file_text (str): The text of the file.
        file_label (str): The path of the file, for the error message.

    Returns:
        Optional[yaml.Node]: The root node, None for an empty file.

    Raises:
        RepositoryValueError: If the file is not valid YAML.
    """
    try:
        return yaml.compose(stream=file_text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as error:
        raise RepositoryValueError(f"{file_label} is not valid YAML ({error})") from error


@functools.lru_cache(maxsize=128)
def parse_python_module(file_text: str, file_label: str) -> ast.Module:
    """
    Parses a Python module of the repository once per content, for the constants the storyboards quote.

    Args:
        file_text (str): The text of the module.
        file_label (str): The path of the module, for the error message.

    Returns:
        ast.Module: The parsed module.

    Raises:
        RepositoryValueError: If the module is not valid Python.
    """
    try:
        return ast.parse(source=file_text)
    except SyntaxError as error:
        raise RepositoryValueError(f"{file_label} is not valid Python ({error})") from error


def read_configuration_value(file_path: Path, key_path: str, file_label: str) -> Any:
    """
    Reads the value of a key of a configuration file of the repository by its key path, for a {{config:...}}
    placeholder of a storyboard: a sentence quoting the image size or a probability of a configuration then follows
    the file instead of a number typed by hand.

    Args:
        file_path (Path): The YAML (or JSON) file.
        key_path (str): The key path, list items as [index].
        file_label (str): The path of the file in the repository, for the messages.

    Returns:
        Any: A copy of the value.

    Raises:
        RepositoryValueError: If the file, a key or a list item is missing, or the file is not valid YAML.
    """
    parts = parse_key_path(key_path=key_path)
    document = load_yaml_document(file_text=read_repository_file(file_path=file_path), file_label=file_label)
    return copy.deepcopy(x=select_value_item(value=document, parts=parts, description=file_label))


def get_definition_name(node: ast.AST) -> Optional[str]:
    """
    Gives the name a statement of a module or class defines, for the excerpts and chips naming it and the constants of
    the placeholders: a function, a class, or a constant assigned to a single name (the type lists and strength tables
    of the augmentation code, for instance).

    Args:
        node (ast.AST): The statement.

    Returns:
        Optional[str]: The name, or None for a statement defining no single name.
    """
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    return None


def read_python_constant(file_path: Path, name_path: str, file_label: str) -> Any:
    """
    Reads a constant of a Python module of the repository from its source, without importing the module (which would
    need the environment of the repository), for a {{constant:...}} placeholder: NAME for a module-level constant,
    Class.NAME for a class-level one, followed by optional keys and indices into its value (NAME.key, NAME[0]). The
    value must be a literal (numbers, strings, lists, tuples, dicts, sets), evaluated by ast.literal_eval; a name
    assigned several times takes its last assignment, as the module would at import.

    Args:
        file_path (Path): The Python module.
        name_path (str): The name of the constant, then optional keys and list indices.
        file_label (str): The path of the module in the repository, for the messages.

    Returns:
        Any: The value of the constant, or of its item.

    Raises:
        RepositoryValueError: If the module, the class or the constant is missing, if the name is a function or a
            class, or if the value is not a literal.
    """
    parts = parse_key_path(key_path=name_path)
    tree = parse_python_module(file_text=read_repository_file(file_path=file_path), file_label=file_label)
    statements = tree.body

    # Down the classes to the assignment of the constant, the rest of the path indexing its value
    for part_index, part in enumerate(parts):
        path_text = format_key_path(parts=parts[:part_index + 1])
        if isinstance(part, int):
            raise RepositoryValueError(f"{path_text} of {file_label} takes an item of a class or module, not of a "
                                       f"constant")
        matching_nodes = [node for node in statements if get_definition_name(node=node) == part]
        if not matching_nodes:
            names = [name for name in (get_definition_name(node=node) for node in statements) if name is not None]
            raise RepositoryValueError(f"no constant {path_text} in {file_label}, whose names there are "
                                       f"{names[:LISTED_NAME_COUNT]}")
        node = matching_nodes[-1]
        if isinstance(node, ast.ClassDef):
            statements = node.body
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            raise RepositoryValueError(f"{path_text} of {file_label} is a function, not a constant")
        if node.value is None:
            raise RepositoryValueError(f"{path_text} of {file_label} is annotated without a value")

        # The value of the assignment evaluated as a literal, without running the module
        try:
            value = ast.literal_eval(node_or_string=node.value)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as error:
            raise RepositoryValueError(f"{path_text} of {file_label} is not a literal value but "
                                       f"{ast.unparse(ast_obj=node.value)[:80]!r}") from error
        return select_value_item(value=value, parts=parts[part_index + 1:], description=f"{path_text} of {file_label}")
    raise RepositoryValueError(f"{name_path} of {file_label} is a class, not a constant")


def find_node_last_line(node: yaml.Node) -> int:
    """
    Gives the last line of a YAML node, its end mark of a block collection pointing at the next key: the last line of
    its last child for a block mapping or list, else the line of its end mark (the line before when the mark is at the
    start of a line, as after a block scalar).

    Args:
        node (yaml.Node): The node.

    Returns:
        int: The last line of the node, from 0.
    """
    if isinstance(node, (yaml.MappingNode, yaml.SequenceNode)) and not node.flow_style and node.value:
        last_child = node.value[-1][1] if isinstance(node, yaml.MappingNode) else node.value[-1]
        return find_node_last_line(node=last_child)
    end_mark = node.end_mark
    if end_mark.column == 0 and end_mark.line > node.start_mark.line:
        return end_mark.line - 1
    return end_mark.line


def find_yaml_key_line_range(file_path: Path, key_path: str, file_label: str) -> Tuple[int, int]:
    """
    Finds the lines of a key of a YAML file by the structure of the file, for a key highlight of an excerpt: the line
    of the key and, unless its value is a block mapping (whose keys have lines of their own), every line of its value
    (a list, a flow mapping over several lines, a block scalar); a list item [index] takes all its lines. The value
    of the key does not matter, so that the highlight follows the key when its value changes.

    Args:
        file_path (Path): The YAML (or JSON) file.
        key_path (str): The key path, list items as [index].
        file_label (str): The path of the file, for the messages.

    Returns:
        Tuple[int, int]: The first and last lines of the key, from 0.

    Raises:
        RepositoryValueError: If the file is not valid YAML, or a key or list item of the path is missing.
    """
    parts = parse_key_path(key_path=key_path)
    node = compose_yaml_document(file_text=read_repository_file(file_path=file_path), file_label=file_label)
    first_line = 0

    # Down the mappings and lists of the file, keeping the line of the last key or item
    for part_index, part in enumerate(parts):
        path_text = format_key_path(parts=parts[:part_index + 1])
        if isinstance(part, int):
            if not isinstance(node, yaml.SequenceNode) or part >= len(node.value):
                length = f"a list of {len(node.value)} items" if isinstance(node, yaml.SequenceNode) else "not a list"
                raise RepositoryValueError(f"{path_text} of {file_label} takes item {part} of {length}")
            node = node.value[part]
            first_line = node.start_mark.line
            continue
        if not isinstance(node, yaml.MappingNode):
            raise RepositoryValueError(f"no key {path_text} in {file_label}, its parent holding no keys")
        pair = next(((key_node, value_node) for key_node, value_node in node.value
                     if isinstance(key_node, yaml.ScalarNode) and key_node.value == part), None)
        if pair is None:
            keys = [key_node.value for key_node, _ in node.value if isinstance(key_node, yaml.ScalarNode)]
            raise RepositoryValueError(f"no key {path_text} in {file_label}, the keys there being "
                                       f"{keys[:LISTED_NAME_COUNT]}")
        first_line, node = pair[0].start_mark.line, pair[1]

    # The key line alone for a block mapping named by its key, else down to the last line of the value
    if isinstance(parts[-1], str) and isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return first_line, first_line
    return first_line, max(first_line, find_node_last_line(node=node))
