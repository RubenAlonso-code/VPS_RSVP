"""The shared nested-table row convention (ADR 0022 D5; round-3 finding 16): one paragraph per
outermost-level row, cells joined with " · "; deeper rows degrade into the containing cell's
content. The DOCX and EPUB walkers share this verbatim; degradation accounting stays with the
caller (the DOCX report counts degraded rows)."""

_CELL_JOIN = " · "


def end_table_row(table_depth: int, row_cells: list[str]) -> str | None:
    """One table row's outcome under the shared convention.

    Returns the row text to emit when the row sits at the outermost table level (depth 1), or
    None when the row is nested and degrades into the containing cell's content — in that case
    row_cells is left untouched for the caller's own accounting.
    """
    if table_depth != 1:
        return None
    return _CELL_JOIN.join(cell for cell in row_cells if cell)


__all__ = ["end_table_row"]
