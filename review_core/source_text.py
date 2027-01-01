"""Use physical source lines, not Unicode display-line separators."""


def normalize_newlines(code: str) -> str:
    return code.replace("\r\n", "\n").replace("\r", "\n")


def source_lines(code: str) -> list:
    if not code:
        return []
    lines = normalize_newlines(code).split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines
