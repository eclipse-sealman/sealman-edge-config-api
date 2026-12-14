"""Field level difference between two normalized section configs.

Lists of objects (e.g. the rules) are matched by an identity field when one is configured and unique, so
removing the first rule doesn't mark every following rule as modified. Otherwise they are matched by index."""
from typing import Any, Dict, List, Optional


def _is_row_list(items: Any, key: Optional[str]) -> bool:
    if not key or not isinstance(items, list):
        return False
    if not all(isinstance(item, dict) and key in item for item in items):
        return False
    return len({item[key] for item in items}) == len(items)


def _change(path: List[str], change: str, old: Any, new: Any, row_index: Optional[int] = None,
            row_key: Optional[str] = None, field: Optional[str] = None) -> Dict[str, Any]:
    def safe(value: Any, name: Optional[str] = None) -> Any:
        if name and name.lower() in {"password", "pin"} and value not in (None, ""):
            return "<redacted>"
        if isinstance(value, dict):
            return {key: safe(item, key) for key, item in value.items()}
        if isinstance(value, list):
            return [safe(item) for item in value]
        return value

    return {
        "path": ".".join(path),
        "change": change,
        "row_index": row_index,
        "row_key": row_key,
        "field": field,
        "old": safe(old, field),
        "new": safe(new, field),
    }


def _diff_row(current: Dict[str, Any], desired: Dict[str, Any], path: List[str], row_index: int,
              row_key: Optional[str], out: List[Dict[str, Any]]) -> None:
    for field in list(desired.keys()) + [k for k in current.keys() if k not in desired]:
        old, new = current.get(field), desired.get(field)
        if old == new:
            continue
        kind = "added" if field not in current else "removed" if field not in desired else "modified"
        out.append(_change(path + [field], kind, old, new, row_index=row_index, row_key=row_key, field=field))


def _diff_list(current: List[Any], desired: List[Any], path: List[str], key: Optional[str],
               out: List[Dict[str, Any]]) -> None:
    if _is_row_list(current, key) and _is_row_list(desired, key):
        current_by_key = {row[key]: row for row in current}
        desired_keys = set()
        for index, row in enumerate(desired):
            desired_keys.add(row[key])
            row_path = path + [str(index)]
            if row[key] in current_by_key:
                _diff_row(current_by_key[row[key]], row, row_path, index, str(row[key]), out)
            else:
                out.append(_change(row_path, "added", None, row, row_index=index, row_key=str(row[key])))
        for index, row in enumerate(current):
            if row[key] not in desired_keys:
                out.append(_change(path + [str(index)], "removed", row, None, row_key=str(row[key])))
        return

    for index in range(max(len(current), len(desired))):
        row_path = path + [str(index)]
        if index >= len(current):
            out.append(_change(row_path, "added", None, desired[index], row_index=index))
        elif index >= len(desired):
            out.append(_change(row_path, "removed", current[index], None))
        elif isinstance(current[index], dict) and isinstance(desired[index], dict):
            _diff_row(current[index], desired[index], row_path, index, None, out)
        elif current[index] != desired[index]:
            out.append(_change(row_path, "modified", current[index], desired[index], row_index=index))


def _diff_value(current: Any, desired: Any, path: List[str], list_keys: Dict[str, str],
                out: List[Dict[str, Any]]) -> None:
    if isinstance(current, dict) and isinstance(desired, dict):
        for name in list(desired.keys()) + [k for k in current.keys() if k not in desired]:
            if name not in current:
                out.append(_change(path + [name], "added", None, desired[name], field=name))
            elif name not in desired:
                out.append(_change(path + [name], "removed", current[name], None, field=name))
            else:
                _diff_value(current[name], desired[name], path + [name], list_keys, out)
    elif isinstance(current, list) and isinstance(desired, list):
        _diff_list(current, desired, path, list_keys.get(".".join(path)), out)
    elif current != desired:
        out.append(_change(path, "modified", current, desired, field=path[-1] if path else None))


def compute_changes(current: Dict[str, Any], desired: Dict[str, Any],
                    list_keys: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Changes needed to get from `current` to `desired`. Paths are relative to the section config, indexes
    refer to the desired list (to the current list for removed rows)."""
    out: List[Dict[str, Any]] = []
    _diff_value(current or {}, desired or {}, [], list_keys or {}, out)
    return out
