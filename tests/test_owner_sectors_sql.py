"""docs/sql/owner-sectors.sql is pinned to the code's vocabularies (SectorSetInApp
T-SQL): the DDL's `sector IN (...)` list must equal `sector_vocab.CURATED_SECTORS`
and its `set_via IN (...)` list must equal `owner_sectors.SET_VIA`. Renaming or
adding a curated label forces an edit of the SQL file here, and the owner must
re-apply the CHECK in Supabase (plan scenario 18)."""
import pathlib
import re

from stock_analyzer import owner_sectors, sector_vocab

_SQL = pathlib.Path(__file__).resolve().parent.parent / "docs" / "sql" / "owner-sectors.sql"


def _sql_without_comments() -> str:
    return "\n".join(line.split("--", 1)[0] for line in _SQL.read_text(encoding="utf-8").splitlines())


def _in_list(column: str) -> set:
    m = re.search(rf"\b{column}\s+IN\s*\((.*?)\)", _sql_without_comments(), re.S | re.I)
    assert m, f"no `{column} IN (...)` list in {_SQL.name}"
    return set(re.findall(r"'([^']*)'", m.group(1)))


def test_sector_check_list_equals_curated_sectors():
    assert _in_list("sector") == set(sector_vocab.CURATED_SECTORS)


def test_sector_check_list_has_no_duplicates():
    m = re.search(r"\bsector\s+IN\s*\((.*?)\)", _sql_without_comments(), re.S | re.I)
    labels = re.findall(r"'([^']*)'", m.group(1))
    assert len(labels) == len(set(labels))


def test_set_via_check_list_equals_set_via():
    assert _in_list("set_via") == set(owner_sectors.SET_VIA)
