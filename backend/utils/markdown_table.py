"""Tokenization and semantic keys for Markdown table rows."""

import re

TableCellSemanticKey = tuple[str, str]
TableRowSemanticKey = tuple[TableCellSemanticKey, ...]
_TABLE_SEP_CELL_RE = re.compile(r"^:?-+:?$")


def split_table_cells(row: str) -> list[str]:
    """Split a table row into trimmed cells.

    Honors backslash escapes (``\\|``) and inline code spans (`` `a|b` ``) so a
    pipe inside a cell is never mistaken for a column delimiter, and drops the
    optional leading/trailing outer pipes.
    """
    s = row.strip()
    cells: list[str] = []
    buf: list[str] = []
    backtick_run = 0  # length of the inline code span we're inside, or 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            buf.append(s[i : i + 2])  # keep the escape + escaped char verbatim
            i += 2
            continue
        if ch == "`":
            j = i
            while j < len(s) and s[j] == "`":
                j += 1
            run = j - i
            if backtick_run == 0:
                backtick_run = run
            elif run == backtick_run:
                backtick_run = 0
            buf.append("`" * run)
            i = j
            continue
        if ch == "|" and backtick_run == 0:
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    if cells and cells[0] == "":
        cells = cells[1:]
    if cells and cells[-1] == "":
        cells = cells[:-1]
    return cells


def is_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(_TABLE_SEP_CELL_RE.match(c) for c in cells)


def separator_cell_alignment(sep_cell: str) -> str:
    left = sep_cell.startswith(":")
    right = sep_cell.endswith(":")
    if left and right:
        return "center"
    if right:
        return "right"
    if left:
        return "left"
    return "none"


def table_row_semantic_key(row: str, *, separator: bool = False) -> TableRowSemanticKey:
    """Return a width-independent semantic key for one table row.

    Cell padding and optional outer pipes are intentionally absent.  Escaped
    pipes and pipes inside inline-code spans remain cell content because this
    delegates to the same splitter used by table formatting.  When the caller
    identifies the table's separator row, dash width is non-semantic while
    alignment remains part of the key.  A data cell containing ``---`` stays
    ordinary text and cannot be confused with the separator row.
    """

    return tuple(
        ("separator", separator_cell_alignment(cell))
        if separator and _TABLE_SEP_CELL_RE.fullmatch(cell)
        else ("text", cell)
        for cell in split_table_cells(row)
    )
