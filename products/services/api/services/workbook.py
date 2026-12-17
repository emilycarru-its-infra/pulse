"""Read the service list out of an .xlsx file, with the standard library only."""

import io
import posixpath
import re
import zipfile
from xml.etree import ElementTree

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MAX_PART = 20_000_000
# Cells that say nothing: they are left off the page instead of shown.
BLANK = re.compile(r"(|[-–—]|n/a|tbd|to be confirmed.*)", re.IGNORECASE)

UNDECIDED = {"label": "To be confirmed", "level": "idle"}


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _part(book: zipfile.ZipFile, name: str):
    if book.getinfo(name).file_size > MAX_PART:
        raise ValueError("A part of the workbook is too large")
    return ElementTree.fromstring(book.read(name))


def _text(node) -> str:
    # Phonetic hints (rPh) are not part of the text.
    runs = [t.text or "" for t in node.findall(f"{MAIN}t")]
    runs += [t.text or "" for r in node.findall(f"{MAIN}r") for t in r.findall(f"{MAIN}t")]
    return "".join(runs)


def rows(data: bytes, sheet: str | None = None) -> dict[int, dict[str, str]]:
    """Return the sheet's rows by Excel row number, with cells keyed by column."""
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        names = book.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = [_text(s) for s in _part(book, "xl/sharedStrings.xml")]
        targets = {r.get("Id"): r.get("Target") for r in _part(book, "xl/_rels/workbook.xml.rels")}
        sheets = list(_part(book, "xl/workbook.xml").iter(f"{MAIN}sheet"))
        found = next((s for s in sheets if sheet is None or s.get("name") == sheet), None)
        if found is None:
            raise ValueError("The workbook does not have the configured sheet")
        target = targets[found.get(f"{REL}id")]
        path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(f"xl/{target}")
        out = {}
        for position, row in enumerate(_part(book, path).iter(f"{MAIN}row"), 1):
            cells = {}
            for cell in row.iter(f"{MAIN}c"):
                kind, raw = cell.get("t"), cell.findtext(f"{MAIN}v")
                if kind == "s" and raw:
                    value = shared[int(raw)]
                elif kind == "inlineStr":
                    inline = cell.find(f"{MAIN}is")
                    value = _text(inline) if inline is not None else ""
                elif kind == "e":
                    value = ""
                else:
                    value = raw
                if clean(value):
                    cells[re.sub(r"\d", "", cell.get("r", ""))] = clean(value)
            out[int(row.get("r", position))] = cells
        return out


def _match(text: str, statuses: list[dict]) -> dict:
    """The configured status a cell names, or the cell's own words with no colour."""
    if not text:
        return {"label": "Not set", "level": "idle"}
    for status in statuses:
        if text.casefold() in {n.casefold() for n in [status["label"], *status.get("aliases", [])]}:
            return {"label": status["label"], "level": status["level"]}
    return {"label": text[:60], "level": "idle"}


def services(data: bytes, config: dict) -> list[dict]:
    """The service areas in sheet order, each with its services. Only the configured columns
    leave this function: the workbook may hold others that are not for the page."""
    table = list(rows(data, config.get("sheet")).values())
    if not table:
        raise ValueError("The sheet is empty")
    header = {title.casefold(): letters for letters, title in table[0].items()}
    columns = config["columns"]
    missing = [columns[k] for k in ("area", "name", "status") if columns[k].casefold() not in header]
    if missing:
        raise ValueError(f"The sheet has no column named {', '.join(missing)}")

    def cell(row, key):
        return row.get(header.get(columns.get(key, "").casefold(), ""), "")

    hidden = {n.casefold() for n in config.get("exclude", [])}
    groups: dict[str, list] = {}
    planned = []
    for row in table[1:]:
        name = cell(row, "name")
        if not name or name.casefold() in hidden:
            continue
        about = cell(row, "about")
        item = {"name": name, "status": _match(cell(row, "status"), config["statuses"])}
        if not BLANK.fullmatch(about):
            item["about"] = about
        planned.append((item, cell(row, "upcoming"), cell(row, "details")))
        groups.setdefault(cell(row, "area") or "Other", []).append(item)
    if not groups:
        raise ValueError("The sheet lists no services")
    # With one upcoming status filled in, every service gets one, so a blank reads as undecided
    # and not as unaffected.
    if any(not BLANK.fullmatch(text) for _, text, _ in planned):
        for item, text, details in planned:
            item["upcoming"] = dict(UNDECIDED) if BLANK.fullmatch(text) else _match(text, config["statuses"])
            if not BLANK.fullmatch(details):
                item["upcoming"]["details"] = details[:300]
    icons = {k.casefold(): v for k, v in config.get("icons", {}).items()}
    return [{"name": name, "services": items, **({"icon": icons[name.casefold()]} if name.casefold() in icons else {})}
            for name, items in groups.items()]


def banners(data: bytes, config: dict) -> dict[str, str]:
    """Read the independently optional notices from cells A2 and A4."""
    if not config.get("banner"):
        return {}
    try:
        table = rows(data, config["banner"])
    except ValueError:
        return {}
    notices = {"banner": table.get(2, {}).get("A"), "scopeNote": table.get(4, {}).get("A")}
    return {key: value[:600] for key, value in notices.items() if value}
