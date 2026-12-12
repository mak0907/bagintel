"""Qt item models over the service results (presentation only)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

from bagintel.core.models import BagSummary, Issue, SchemaSource, Severity

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
TOPIC_ROLE = Qt.ItemDataRole.UserRole + 2

SEVERITY_COLORS = {
    Severity.ERROR: QColor("#b3261e"),
    Severity.WARNING: QColor("#a15c00"),
    Severity.INFO: QColor("#1f6fb2"),
}
_SEV_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}

Index = QModelIndex | QPersistentModelIndex


class TopicTableModel(QAbstractTableModel):
    """One row per topic: inventory columns plus rates and quality once computed."""

    COLUMNS = ("Topic", "Type", "Messages", "Avg rate (Hz)", "Log median (Hz)",
               "Header median (Hz)", "Gaps", "Schema", "Issues")
    NUMERIC = frozenset({2, 3, 4, 5, 6, 8})

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[dict[str, Any]] = []

    def set_data(self, summary: BagSummary | None, rates: Any = None,
                 issues: list[Issue] | None = None) -> None:
        self.beginResetModel()
        self._rows = []
        if summary is not None:
            by_rate = {t.topic: t for t in rates.topics} if rates else {}
            dur = (summary.duration_ns or 0) / 1e9
            for t in summary.topics:
                r = by_rate.get(t.name)
                topic_issues = [i for i in (issues or []) if i.topic == t.name]
                worst = min((i.severity for i in topic_issues), key=_SEV_ORDER.__getitem__,
                            default=None)
                gaps = None
                if r is not None:
                    gaps = sum(s.gap_count for s in (r.log_time, r.header_time) if s)
                self._rows.append({
                    "topic": t.name, "type": t.message_type, "count": t.message_count,
                    "avg": (t.message_count / dur) if t.message_count and dur > 0 else None,
                    "log": r.log_time.median_rate_hz if r and r.log_time else None,
                    "hdr": r.header_time.median_rate_hz if r and r.header_time else None,
                    "gaps": gaps, "schema": t.schema_source, "issues": len(topic_issues),
                    "worst": worst,
                })
        self.endResetModel()

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        return None

    def topic_at(self, row: int) -> str:
        return self._rows[row]["topic"]

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row, col = self._rows[index.row()], index.column()
        key = ("topic", "type", "count", "avg", "log", "hdr", "gaps", "schema", "issues")[col]
        value = row[key]
        if role == TOPIC_ROLE:
            return row["topic"]
        if role == SORT_ROLE:
            if col in self.NUMERIC:
                return -1.0 if value is None else float(value)
            return str(value.value if isinstance(value, SchemaSource) else value).lower()
        if role == Qt.ItemDataRole.DisplayRole:
            if value is None:
                return "-" if col in (3, 4, 5, 6) else ""
            if col == 2:
                return f"{value:,}"
            if col in (3, 4, 5):
                return f"{value:.2f}"
            if col == 7:
                return value.value
            if col == 8:
                return str(value) if value else ""
            return str(value)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in self.NUMERIC:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 7 and value in (SchemaSource.MISSING, SchemaSource.SCHEMALESS):
                return QBrush(SEVERITY_COLORS[Severity.ERROR])
            if col == 8 and row["worst"] is not None:
                return QBrush(SEVERITY_COLORS[row["worst"]])
            if col == 6 and value:
                return QBrush(SEVERITY_COLORS[Severity.WARNING])
        if role == Qt.ItemDataRole.ToolTipRole and col in (0, 1):
            return f"{row['topic']}\n{row['type']}"
        return None


def sorted_issues(issues: list[Issue]) -> list[Issue]:
    return sorted(issues, key=lambda i: (_SEV_ORDER[i.severity], i.topic or "", i.code))
