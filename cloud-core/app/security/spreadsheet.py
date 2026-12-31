"""Safety helpers for exporting text to spreadsheet-compatible formats."""


def safe_csv_cell(value: object) -> str:
    """Keep the original cell text and prevent it from being interpreted as a formula."""
    text = "" if value is None else str(value)
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text
