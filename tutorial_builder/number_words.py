"""
English words of the numbers, for the storyboards of a project: the words format of the placeholders
({{series.name:words}}, {{config:file.yaml#Key.path:words}}) writes a whole number read from a run or from the
repository as words, so that the narration says "eight" rather than a digit the voice may read in another way, and the
number lint of the reference check (text_lint.py) finds the number words typed by hand in the narration and the texts
of the scenes with the same vocabulary.
"""

# Words of the numbers below twenty, by value
SMALL_NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                      "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]

# Words of the tens from twenty, by their tens digit
TENS_WORDS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety"}

# Words of the scales, from the largest, with their value
SCALE_WORDS = [(1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")]

# Largest number written in words, below a thousand billions
LARGEST_NUMBER_IN_WORDS = 999_999_999_999

# Number words the number lint finds in a text typed by hand: every word of a number but "one", too common in English
# ("one of the heads") to be read as a number
LINT_NUMBER_WORDS = frozenset([word for word in SMALL_NUMBER_WORDS if word != "one"] + list(TENS_WORDS.values()) +
                              ["hundred", "thousand", "million"])


def convert_hundreds_to_words(number: int) -> str:
    """
    Writes a number from 1 to 999 in words, the group of three digits every scale of convert_number_to_words is made
    of: "three hundred four", "forty-two", the tens and units joined by a hyphen and no "and".

    Args:
        number (int): The number, from 1 to 999.

    Returns:
        str: The words of the number.
    """
    words = []

    # Hundreds, then the rest below a hundred
    hundreds, rest = divmod(number, 100)
    if hundreds:
        words.append(f"{SMALL_NUMBER_WORDS[hundreds]} hundred")
    if rest >= 20:
        tens, units = divmod(rest, 10)
        words.append(TENS_WORDS[tens] + (f"-{SMALL_NUMBER_WORDS[units]}" if units else ""))
    elif rest:
        words.append(SMALL_NUMBER_WORDS[rest])
    return " ".join(words)


def convert_number_to_words(number: int) -> str:
    """
    Writes a whole number in English words, in the American way the voice of the narration speaks (en-us): no "and"
    after the hundreds and a hyphen between the tens and the units, 2304 giving "two thousand three hundred four" and
    -42 "minus forty-two", for the words format of the placeholders of the storyboards.

    Args:
        number (int): The number, between -LARGEST_NUMBER_IN_WORDS and LARGEST_NUMBER_IN_WORDS.

    Returns:
        str: The words of the number.

    Raises:
        ValueError: If the number is not an int, or is outside the range written in words.
    """
    if isinstance(number, bool) or not isinstance(number, int):
        raise ValueError(f"Only a whole number is written in words, not {number!r}.")
    if abs(number) > LARGEST_NUMBER_IN_WORDS:
        raise ValueError(f"{number} is beyond the numbers written in words, up to {LARGEST_NUMBER_IN_WORDS:,}.")
    if number == 0:
        return SMALL_NUMBER_WORDS[0]
    if number < 0:
        return f"minus {convert_number_to_words(number=-number)}"

    # Every scale from the largest, then the last three digits
    words = []
    rest = number
    for scale_value, scale_word in SCALE_WORDS:
        scale_count, rest = divmod(rest, scale_value)
        if scale_count:
            words.append(f"{convert_hundreds_to_words(number=scale_count)} {scale_word}")
    if rest:
        words.append(convert_hundreds_to_words(number=rest))
    return " ".join(words)
