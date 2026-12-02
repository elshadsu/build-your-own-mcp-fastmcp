"""The error texts of CONTRACT.md, section 5. Each text is built in one place here."""
from __future__ import annotations


def e6_unknown_scan(scan_id: str) -> str:
    """E6: the scan_id is unknown, expired, or belongs to another caller."""
    return f'scan "{scan_id}" is unknown or has expired. Call summarize_logs again for a new scan_id.'

def e1_outside_root(path: str) -> str:
    """E1: the path leaves the log root or passes through a symlink."""
    return (
        f'path "{path}" is outside the log root. '
        'Pass a path relative to the log root; list_logs with path "." shows what is there.'
    )


def e2_missing(path: str) -> str:
    """E2: the path passed screening and does not exist."""
    return f'path "{path}" does not exist under the log root. Call list_logs to see what is there.'


def e7_unknown_group(group_id: str, scan_id: str) -> str:
    """E7: the group is not one the scan kept."""
    return f'group "{group_id}" is not in scan "{scan_id}". Use a group_id from that scan\'s groups.'


def e8_past_the_end(line: int, file: str, total: int) -> str:
    """E8: the line is past the last line of the file."""
    return f'line {line} is past the end of "{file}", which has {total} lines.'


def e10_is_a_folder(path: str) -> str:
    """E10: a folder was given where one file is needed."""
    return f'"{path}" is a folder. This needs one file; call list_logs to pick one.'


def e3_bad_time(field: str) -> str:
    """E3: a since or until that does not read."""
    return f"{field} must be a date like 2026-01-31 or a time like 2026-01-31T14:00:00Z."


def e4_until_not_later() -> str:
    """E4: until is not later than since."""
    return "until must be later than since."


def e5_bad_pattern(field: str) -> str:
    """E5: a pattern that does not compile."""
    return (
        f"{field} is not a valid regular expression. "
        "Escape special characters such as ( [ . * with a backslash, or search for a plain word."
    )


def e9_finding_exists(name: str) -> str:
    """E9: a finding with that file name already exists."""
    return f'a finding named "{name}" already exists. Choose a different title.'


def e11_value_pattern_groups() -> str:
    """E11: a value_pattern without exactly one capture group."""
    return 'value_pattern must contain exactly one capture group, for example "size=(\\d+)".'


def e12_too_many_buckets(buckets: int) -> str:
    """E12: the window needs more than 500 buckets."""
    return f"the window needs {buckets} buckets and the limit is 500. Pass a larger bucket_minutes."


def e13_read_only_caller() -> str:
    """E13: a read-only caller called save_finding."""
    return "save_finding is not available to this caller."
