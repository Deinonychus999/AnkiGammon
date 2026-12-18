"""Tree widget for organizing positions into decks with drag-and-drop support."""

from typing import List, Optional

from PySide6.QtWidgets import (
    QTreeWidget, QTreeWidgetItem, QWidget, QMenu, QAbstractItemView,
    QDialog, QMessageBox, QInputDialog
)
from PySide6.QtCore import Qt, Signal, Slot, QMimeData, QPoint
from PySide6.QtGui import (
    QAction, QKeyEvent, QFont, QFontMetrics, QColor, QPainter, QPen, QDrag, QPixmap
)
import qtawesome as qta

from ankigammon.models import Decision
from ankigammon.settings import Settings
from ankigammon.gui.deck_manager import DeckManager
from ankigammon.gui.dialogs.note_dialog import NoteEditDialog
from ankigammon.gui import silent_messagebox

MIME_TYPE = "application/x-ankigammon-positions"
DECK_MIME_TYPE = "application/x-ankigammon-decks"


class DeckTreeItem(QTreeWidgetItem):
    """Tree item representing a deck (may be nested under a parent deck)."""

    ITEM_TYPE = QTreeWidgetItem.UserType + 1

    def __init__(self, deck_name: str, count: int, is_virtual: bool = False):
        super().__init__(None, self.ITEM_TYPE)
        self.deck_name = deck_name
        self.is_virtual = is_virtual

        self._update_display(count)

        # Dropping onto a virtual deck creates it
        self.setFlags(
            Qt.ItemIsEnabled | Qt.ItemIsSelectable
            | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled
        )

    def _update_display(self, count: int) -> None:
        """Update the display text with deck name and count."""
        # Show short name (last segment after ::) for subdecks
        display_name = self.deck_name.split("::")[-1].strip()
        self.setText(0, f"{display_name}  ({count})")
        self.setToolTip(0, self.deck_name)

        # Bold font for deck headers to distinguish from position items
        font = QFont()
        font.setBold(True)
        self.setFont(0, font)

        # Folder icon
        if count > 0:
            self.setIcon(0, qta.icon('fa6s.folder-open', color='#f9e2af'))
        else:
            self.setIcon(0, qta.icon('fa6s.folder', color='#7f849c'))


class PositionTreeItem(QTreeWidgetItem):
    """Child tree item representing a position within a deck."""

    ITEM_TYPE = QTreeWidgetItem.UserType + 2

    def __init__(self, decision: Decision, index: int, score_format: str = "absolute"):
        super().__init__(None, self.ITEM_TYPE)
        self.decision = decision
        self.index = index
        self.score_format = score_format

        self.setText(0, f"#{index + 1}: {decision.get_short_display_text(score_format)}")

        tooltip = decision.get_metadata_text(score_format)
        if decision.note:
            tooltip += f"\n\nNote: {decision.note}"
        self.setToolTip(0, tooltip)

        # Position items are draggable but do NOT accept drops
        self.setFlags(
            Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        )


class DeckTreeWidget(QTreeWidget):
    """Tree widget showing decks with positions as children.

    Supports drag-and-drop of positions between decks and of decks within
    the hierarchy, context menus
    for deck/position management, and inline deck renaming.

    Signals:
        position_selected(Decision): Emitted when user selects a position
        positions_changed(): Emitted when positions are added/removed/moved
        deck_structure_changed(): Emitted when decks are created/renamed/deleted
        sync_from_anki_requested(): Emitted when user requests deck sync from Anki
    """

    position_selected = Signal(Decision)
    positions_changed = Signal()
    deck_structure_changed = Signal()
    sync_from_anki_requested = Signal()

    def __init__(self, deck_manager: DeckManager, settings: Settings, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.deck_manager = deck_manager
        self.settings = settings
        self._drop_mode: Optional[str] = None
        self._drop_target_item: Optional[DeckTreeItem] = None
        self._drop_parent: Optional[str] = None
        self._drop_before: Optional[str] = None
        self._drop_cursor: Optional[QPoint] = None
        self._drop_line: Optional[QPoint] = None
        self._dragged_items: list = []

        # Single column tree
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setIndentation(20)

        # Override palette highlight to prevent Windows system blue bleeding
        # into the branch/gutter area (QSS ::branch rules don't fully override
        # palette-based branch painting on Windows)
        pal = self.palette()
        pal.setColor(pal.ColorRole.Highlight, QColor(0, 0, 0, 0))
        self.setPalette(pal)

        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setAnimated(True)
        self.setExpandsOnDoubleClick(False)  # We handle double-click for rename

        # Drag & Drop configuration
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)

        # Context menu
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        # Selection handling
        self.currentItemChanged.connect(self._on_selection_changed)

        # Double-click to rename decks
        self.itemDoubleClicked.connect(self._on_item_double_clicked)

        # Build initial tree
        self.rebuild_tree()

    def rebuild_tree(self) -> None:
        """Rebuild the entire tree from DeckManager state.

        Builds hierarchical tree structure from ::-separated deck names.
        Preserves expansion state and tries to re-select the previously selected item.
        """
        expansion_state = self._collect_expansion_state()

        selected_decision = None
        selected_deck = None
        current = self.currentItem()
        if isinstance(current, PositionTreeItem):
            selected_decision = current.decision
            parent = current.parent()
            if isinstance(parent, DeckTreeItem):
                selected_deck = parent.deck_name
        elif isinstance(current, DeckTreeItem):
            selected_deck = current.deck_name

        # Clear and rebuild
        self.clear()

        score_format = self.settings.score_format
        item_to_select = None

        # Map of full deck path -> tree item (for nesting)
        node_map: dict = {}

        deck_names = self._tree_order(self.deck_manager.get_deck_names())

        for deck_name in deck_names:
            decisions = self.deck_manager.get_deck_decisions(deck_name)
            deck_item = DeckTreeItem(deck_name, len(decisions))

            # Determine where to add this item in the hierarchy
            if "::" in deck_name:
                parent_path = deck_name.rsplit("::", 1)[0]
                parent_item = node_map.get(parent_path)

                if parent_item is None:
                    # Parent doesn't exist as a real deck — create virtual chain
                    parent_item = self._ensure_parent_chain(parent_path, node_map)

                parent_item.addChild(deck_item)
            else:
                self.addTopLevelItem(deck_item)

            node_map[deck_name] = deck_item

            # Add position children
            for i, decision in enumerate(decisions):
                pos_item = PositionTreeItem(decision, i, score_format)
                deck_item.addChild(pos_item)

                # Try to re-select the same decision
                if (selected_decision is not None
                        and decision is selected_decision
                        and deck_name == selected_deck):
                    item_to_select = pos_item

            # If we had a deck selected, re-select it
            if selected_deck == deck_name and item_to_select is None and selected_decision is None:
                item_to_select = deck_item

        # Update parent deck icons based on recursive position counts
        self._update_parent_icons()

        self._restore_expansion_state(expansion_state)

        if item_to_select is None and self.topLevelItemCount() > 0:
            first_deck = self.topLevelItem(0)
            first_child = first_deck.child(0) if first_deck.childCount() > 0 else None
            if isinstance(first_child, PositionTreeItem):
                item_to_select = first_child
            else:
                item_to_select = first_deck
        if item_to_select:
            self._set_current_item_keeping_collapsed(item_to_select)

    @staticmethod
    def _tree_order(deck_names: List[str]) -> List[str]:
        """Parents before children; siblings by where their subtree first appears.

        Keying a node on its subtree's first appearance (not its own) places
        hierarchy-only parents, which have no entry of their own.
        """
        first: dict = {}
        for i, name in enumerate(deck_names):
            parts = name.split("::")
            for depth in range(1, len(parts) + 1):
                first.setdefault("::".join(parts[:depth]), i)

        def key(name: str) -> tuple:
            parts = name.split("::")
            return tuple(first["::".join(parts[:d])] for d in range(1, len(parts) + 1))

        return sorted(deck_names, key=key)

    def _iter_deck_items(self):
        """Yield every DeckTreeItem in the tree, parents before children."""
        def _walk(item):
            if isinstance(item, DeckTreeItem):
                yield item
                for j in range(item.childCount()):
                    yield from _walk(item.child(j))

        for i in range(self.topLevelItemCount()):
            yield from _walk(self.topLevelItem(i))

    def _collect_expansion_state(self) -> dict:
        """Map deck name -> expanded, for decks that currently have children.

        Childless decks are left out: their isExpanded() is always False, so
        recording it would keep a deck shut after its first import.
        """
        return {
            item.deck_name: item.isExpanded()
            for item in self._iter_deck_items()
            if item.childCount() > 0
        }

    def _restore_expansion_state(self, expansion_state: dict) -> None:
        """Reapply the user's expand/collapse choices; unseen decks open."""
        for item in self._iter_deck_items():
            item.setExpanded(expansion_state.get(item.deck_name, item.childCount() > 0))

    def _set_current_item_keeping_collapsed(self, item: QTreeWidgetItem) -> None:
        """Select an item without expanding its collapsed ancestors.

        With autoScroll on, setCurrentItem() calls scrollTo(), which expands
        every collapsed ancestor, undoing the user's collapse on each rebuild.
        """
        auto_scroll = self.hasAutoScroll()
        self.setAutoScroll(False)
        try:
            self.setCurrentItem(item)
        finally:
            self.setAutoScroll(auto_scroll)

        visible = item
        parent = item.parent()
        while parent:
            if not parent.isExpanded():
                visible = parent
            parent = parent.parent()
        self.scrollToItem(visible)

    def set_expanded_recursive(self, item: QTreeWidgetItem, expanded: bool) -> None:
        """Expand or collapse a deck and every deck nested under it."""
        if not isinstance(item, DeckTreeItem):
            return
        item.setExpanded(expanded)
        for i in range(item.childCount()):
            self.set_expanded_recursive(item.child(i), expanded)

    def _update_parent_icons(self) -> None:
        """Update deck icons and counts so parents reflect all descendant positions.

        A parent deck shows the total count across itself and all subdecks,
        and the 'has content' icon if any descendant contains positions.
        """
        def _count_positions_recursive(item: QTreeWidgetItem) -> int:
            """Count all PositionTreeItem descendants (direct + nested subdecks)."""
            total = 0
            for i in range(item.childCount()):
                child = item.child(i)
                if isinstance(child, PositionTreeItem):
                    total += 1
                elif isinstance(child, DeckTreeItem):
                    total += _count_positions_recursive(child)
            return total

        def _update(item: QTreeWidgetItem) -> None:
            if isinstance(item, DeckTreeItem):
                # Recurse into children first (bottom-up)
                for i in range(item.childCount()):
                    _update(item.child(i))
                # Update display with recursive count
                total = _count_positions_recursive(item)
                item._update_display(total)

        for i in range(self.topLevelItemCount()):
            _update(self.topLevelItem(i))

    def _expand_and_select_deck(self, deck_name: str) -> None:
        """Find a deck item by name, expand its ancestors, and select it."""
        def _walk(item: QTreeWidgetItem) -> Optional[DeckTreeItem]:
            if isinstance(item, DeckTreeItem) and item.deck_name == deck_name:
                return item
            for i in range(item.childCount()):
                found = _walk(item.child(i))
                if found:
                    return found
            return None

        for i in range(self.topLevelItemCount()):
            found = _walk(self.topLevelItem(i))
            if found:
                # Expand all ancestors so the item is visible
                parent = found.parent()
                while parent:
                    parent.setExpanded(True)
                    parent = parent.parent()
                self.setCurrentItem(found)
                self.scrollToItem(found)
                return

    def select_decision(self, decision: Decision) -> bool:
        """Find a position item by decision identity, expand its ancestors, and select it.

        setCurrentItem fires currentItemChanged synchronously, so the
        position_selected signal is emitted via _on_selection_changed.

        Returns True if the decision was found and selected, False otherwise.
        """
        def _walk(item: QTreeWidgetItem) -> Optional[PositionTreeItem]:
            if isinstance(item, PositionTreeItem) and item.decision is decision:
                return item
            for i in range(item.childCount()):
                found = _walk(item.child(i))
                if found:
                    return found
            return None

        for i in range(self.topLevelItemCount()):
            found = _walk(self.topLevelItem(i))
            if found:
                # Expand all ancestors so the item is visible
                parent = found.parent()
                while parent:
                    parent.setExpanded(True)
                    parent = parent.parent()
                self.setCurrentItem(found)
                self.scrollToItem(found)
                return True
        return False

    def _ensure_parent_chain(self, path: str, node_map: dict) -> 'DeckTreeItem':
        """Ensure all ancestor nodes exist, creating virtual ones as needed.

        Returns the DeckTreeItem for the given path.
        """
        if path in node_map:
            return node_map[path]

        parts = path.split("::")
        current_path = ""
        parent_item = None

        for part in parts:
            current_path = f"{current_path}::{part}" if current_path else part

            if current_path in node_map:
                parent_item = node_map[current_path]
                continue

            # Create virtual parent node (not a real deck in DeckManager)
            virtual_item = DeckTreeItem(current_path, 0, is_virtual=True)

            if parent_item is not None:
                parent_item.addChild(virtual_item)
            else:
                self.addTopLevelItem(virtual_item)

            node_map[current_path] = virtual_item
            parent_item = virtual_item

        return parent_item

    def get_selected_decision(self) -> Optional[Decision]:
        """Get currently selected decision, or None if a deck is selected."""
        item = self.currentItem()
        if isinstance(item, PositionTreeItem):
            return item.decision
        return None

    def get_active_deck_name(self) -> str:
        """Get the deck name of the currently selected item.

        If a position is selected, returns its parent deck.
        If a real deck is selected, returns that deck.
        Virtual deck nodes (hierarchy-only) fall back to the default deck.
        """
        item = self.currentItem()
        if isinstance(item, PositionTreeItem):
            parent = item.parent()
            if isinstance(parent, DeckTreeItem) and not parent.is_virtual:
                return parent.deck_name
        elif isinstance(item, DeckTreeItem) and not item.is_virtual:
            return item.deck_name
        return self.deck_manager.default_deck_name

    # -- Selection handling --

    @Slot(QTreeWidgetItem, QTreeWidgetItem)
    def _on_selection_changed(self, current, previous):
        """Handle selection change — emit position_selected for position items."""
        if isinstance(current, PositionTreeItem):
            self.position_selected.emit(current.decision)

    @Slot(QTreeWidgetItem, int)
    def _on_item_double_clicked(self, item, column):
        """Handle double-click: rename for deck items."""
        if isinstance(item, DeckTreeItem):
            self._rename_deck_dialog(item)

    # -- Drag & Drop --

    def mimeData(self, items: list) -> QMimeData:
        """Mark the drag as a deck move if a deck was dragged, else a position move.

        Position drops read selectedItems(); deck drops carry the deck paths.
        """
        data = QMimeData()
        decks = self._outermost_decks(items)
        if decks:
            data.setData(DECK_MIME_TYPE, "\n".join(decks).encode("utf-8"))
        else:
            data.setData(MIME_TYPE, b"positions")
        return data

    def mimeTypes(self) -> list:
        return [MIME_TYPE, DECK_MIME_TYPE]

    @staticmethod
    def _outermost_decks(items: list) -> List[str]:
        """Deck paths among items, leaving out any nested under another of them."""
        names = [i.deck_name for i in items if isinstance(i, DeckTreeItem)]
        return [
            n for n in names
            if not any(n.startswith(other + "::") for other in names)
        ]

    @staticmethod
    def _dragged_decks(event) -> List[str]:
        raw = bytes(event.mimeData().data(DECK_MIME_TYPE)).decode("utf-8")
        return [n for n in raw.split("\n") if n]

    def _target_deck_at(self, point: QPoint) -> Optional['DeckTreeItem']:
        item = self.itemAt(point)
        if isinstance(item, PositionTreeItem):
            item = item.parent()
        return item if isinstance(item, DeckTreeItem) else None

    def _set_drop_target(self, mode: Optional[str] = None,
                         item: Optional['DeckTreeItem'] = None,
                         new_parent: Optional[str] = None, before: Optional[str] = None,
                         cursor: Optional[QPoint] = None,
                         line: Optional[QPoint] = None) -> None:
        """mode is "into", "between", "top" or None (no valid drop).

        "between" draws a line from `line` (its left end) across the viewport.
        """
        self._drop_mode = mode
        self._drop_target_item = item
        self._drop_parent = new_parent
        self._drop_before = before
        self._drop_cursor = cursor
        self._drop_line = line
        self.viewport().update()

    def _clear_drop_target(self) -> None:
        self._set_drop_target()

    @staticmethod
    def _row_depth(item: QTreeWidgetItem) -> int:
        depth = 0
        parent = item.parent()
        while parent is not None:
            depth += 1
            parent = parent.parent()
        return depth

    def _last_visible_row(self, item: Optional[QTreeWidgetItem]) -> Optional[QTreeWidgetItem]:
        """The bottom row of item's visible subtree (of the whole tree for None)."""
        if item is None:
            if self.topLevelItemCount() == 0:
                return None
            item = self.topLevelItem(self.topLevelItemCount() - 1)
        while item.isExpanded() and item.childCount() > 0:
            item = item.child(item.childCount() - 1)
        return item

    def _plan_deck_drop(self, point: QPoint, dragged: List[str]) -> Optional[dict]:
        """Where dropping the dragged decks at point would put them, or None if nowhere.

        The middle of a deck row (or any position row) means into that deck;
        the top or bottom third of a deck row means the gap above or below it,
        or into that deck when the gap has no place for it; empty space means
        the end of the top level.
        """
        def inside_dragged(name: Optional[str]) -> bool:
            return name is not None and any(
                name == d or name.startswith(d + "::") for d in dragged)

        item = self.itemAt(point)
        if isinstance(item, DeckTreeItem):
            rect = self.visualItemRect(item)
            edge = max(4, rect.height() // 3)
            plan = None
            if point.y() < rect.top() + edge:
                plan = self._plan_gap(self.itemAbove(item), item, point, inside_dragged)
            elif point.y() > rect.bottom() - edge:
                plan = self._plan_gap(item, self.itemBelow(item), point, inside_dragged)
            if plan:
                return plan
        elif isinstance(item, PositionTreeItem):
            item = item.parent()

        if not isinstance(item, DeckTreeItem):
            if {d.count("::") for d in dragged} == {0}:
                return None
            return {"mode": "top", "item": None, "new_parent": None, "before": None}

        current_parents = {d.rsplit("::", 1)[0] if "::" in d else None for d in dragged}
        if current_parents == {item.deck_name} or inside_dragged(item.deck_name):
            return None
        return {"mode": "into", "item": item, "new_parent": item.deck_name, "before": None}

    def _plan_gap(self, above: Optional[QTreeWidgetItem], below: Optional[QTreeWidgetItem],
                  point: QPoint, inside_dragged) -> Optional[dict]:
        """Plan a drop into the gap between two visible rows, or None if none fits.

        A gap only places decks beside existing subdecks: becoming the first
        subdeck of a deck, or one of a collapsed deck, takes a drop on its
        row. The indent column under the cursor picks among the depths left.
        """
        if above is None:
            deepest = 0
        elif isinstance(above, DeckTreeItem):
            deepest = self._row_depth(above) + 1
        else:
            deepest = self._row_depth(above)
        shallowest = min(self._row_depth(below) if below is not None else 0, deepest)

        reference = above if above is not None else below
        base_x = self.visualItemRect(reference).left() - self._row_depth(reference) * self.indentation()
        if self.rootIsDecorated():
            # Columns start at each depth's arrow, so a top-level line spans the full width
            base_x -= self.indentation()
        column = (point.x() - base_x) // self.indentation()

        def parent_at(depth: int) -> Optional[QTreeWidgetItem]:
            parent = above if isinstance(above, DeckTreeItem) else (above.parent() if above else None)
            while parent is not None and self._row_depth(parent) >= depth:
                parent = parent.parent()
            return parent

        def holds_subdecks(parent: Optional[QTreeWidgetItem]) -> bool:
            return parent is None or (parent.isExpanded() and any(
                isinstance(parent.child(i), DeckTreeItem) for i in range(parent.childCount())))

        depths = [d for d in range(shallowest, deepest + 1) if holds_subdecks(parent_at(d))]
        if not depths:
            return None
        depth = min(depths, key=lambda d: (abs(d - column), -d))
        parent = parent_at(depth)
        new_parent = parent.deck_name if parent is not None else None
        if inside_dragged(new_parent):
            return None

        gap_y = self.visualItemRect(below).top() if below is not None else None
        siblings = (
            [parent.child(i) for i in range(parent.childCount())] if parent is not None
            else [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        )
        before_item = None
        if gap_y is not None and (parent is None or parent.isExpanded()):
            before_item = next((
                c for c in siblings
                if isinstance(c, DeckTreeItem) and not inside_dragged(c.deck_name)
                and self.visualItemRect(c).top() >= gap_y
            ), None)

        # Draw the line where the decks will really land, which can differ
        # from the gap under the cursor (subdecks always follow positions)
        if before_item is not None:
            line_y = self.visualItemRect(before_item).top()
        else:
            last = self._last_visible_row(parent)
            line_y = self.visualItemRect(last).bottom() + 1 if last is not None else 2

        return {
            "mode": "between", "item": parent, "new_parent": new_parent,
            "before": before_item.deck_name if before_item else None,
            "line": QPoint(base_x + depth * self.indentation(), line_y),
        }

    def startDrag(self, supported_actions) -> None:
        """Drag with a translucent copy of the row and dim the original while dragging.

        Replaces Qt's drag, whose image is the bright selected row. Only moves
        are offered, so Windows doesn't badge the cursor with a copy "+".
        """
        items = [i for i in self.selectedItems() if i.flags() & Qt.ItemIsDragEnabled]
        if not items:
            return
        decks = [i for i in items if isinstance(i, DeckTreeItem)]
        if decks:
            items = [i for i in decks if i.deck_name in self._outermost_decks(decks)]

        drag = QDrag(self)
        drag.setMimeData(self.mimeData(items))
        pixmap = self._drag_pixmap(items)
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(-14, pixmap.height() + 2))

        self._dragged_items = items
        try:
            drag.exec(Qt.MoveAction)
        finally:
            self._dragged_items = []
            self._clear_drop_target()

    def _drag_pixmap(self, items: list) -> QPixmap:
        first = items[0]
        label = first.text(0)
        if len(items) > 1:
            label += f"  +{len(items) - 1}"
        metrics = self.fontMetrics()
        bold = QFont(self.font())
        bold.setBold(isinstance(first, DeckTreeItem))
        text_width = QFontMetrics(bold).horizontalAdvance(label)
        icon_size = 16
        width = 10 + icon_size + 8 + text_width + 12
        height = max(metrics.height(), icon_size) + 12

        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(int(width * ratio), int(height * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(0.8)
        painter.setPen(QPen(QColor(137, 180, 250), 1))
        painter.setBrush(QColor(49, 50, 68))
        painter.drawRoundedRect(0, 0, width - 1, height - 1, 5, 5)
        first.icon(0).paint(painter, 10, (height - icon_size) // 2, icon_size, icon_size)
        painter.setFont(bold)
        painter.setPen(QColor(205, 214, 244))
        painter.drawText(10 + icon_size + 8, 0, text_width + 4, height, Qt.AlignVCenter, label)
        painter.end()
        return pixmap

    def dragMoveEvent(self, event) -> None:
        """Show where the drop would land, or refuse it."""
        cursor = event.position().toPoint()

        if event.mimeData().hasFormat(DECK_MIME_TYPE):
            plan = self._plan_deck_drop(cursor, self._dragged_decks(event))
            if plan:
                self._set_drop_target(cursor=cursor, **plan)
                event.setDropAction(Qt.MoveAction)
                event.accept()
            else:
                self._clear_drop_target()
                event.ignore()
            return

        target_deck = self._target_deck_at(cursor)
        if target_deck:
            source_decks = {
                sel.parent().deck_name for sel in self.selectedItems()
                if isinstance(sel, PositionTreeItem) and isinstance(sel.parent(), DeckTreeItem)
            }
            if source_decks != {target_deck.deck_name}:
                self._set_drop_target("into", target_deck, target_deck.deck_name, cursor=cursor)
                event.setDropAction(Qt.MoveAction)
                event.accept()
                return

        self._clear_drop_target()
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._dragged_items and self._drop_mode is None:
            return

        accent = QColor(137, 180, 250)
        background = QColor(30, 30, 46)
        width = self.viewport().width()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing)

        dim = QColor(background)
        dim.setAlpha(170)
        for dragged in self._dragged_items:
            row = self.visualItemRect(dragged)
            if row.isValid():
                row.setLeft(0)
                row.setRight(width - 1)
                painter.fillRect(row, dim)

        if self._drop_mode is None:
            painter.end()
            return

        painter.setPen(QPen(accent, 2))
        item = self._drop_target_item
        short = item.deck_name.split("::")[-1].strip() if item else ""

        if self._drop_mode == "into":
            row = self.visualItemRect(item)
            row.setLeft(0)
            row.setRight(width - 1)
            fill = QColor(accent)
            fill.setAlpha(60)
            painter.setBrush(fill)
            painter.drawRoundedRect(row.adjusted(1, 1, -1, -1), 4, 4)
            label = f"Move into {short}"
        elif self._drop_mode == "top":
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(self.viewport().rect().adjusted(1, 1, -2, -2), 6, 6)
            label = "Move to top level"
        else:
            x = self._drop_line.x()
            y = min(max(self._drop_line.y(), 2), self.viewport().height() - 3)
            # Dark halo keeps the line visible against a selected row's accent fill
            painter.setPen(QPen(background, 7, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(x + 10, y, width - 4, y)
            painter.setPen(QPen(accent, 3, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(x + 10, y, width - 4, y)
            painter.setPen(QPen(accent, 2))
            painter.setBrush(background)
            painter.drawEllipse(QPoint(x + 6, y), 4, 4)
            label = f"Move into {short}" if item else "Move to top level"

        metrics = painter.fontMetrics()
        pill = metrics.boundingRect(label).adjusted(-8, -4, 8, 4)
        pill.moveTopLeft(self._drop_cursor + QPoint(16, 16))
        if pill.right() > width - 2:
            pill.moveRight(width - 2)
        if pill.bottom() > self.viewport().height() - 2:
            pill.moveBottom(self._drop_cursor.y() - 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(pill, 4, 4)
        painter.setPen(background)
        painter.drawText(pill, Qt.AlignCenter, label)
        painter.end()

    def dropEvent(self, event) -> None:
        """Handle drop: move dragged decks or positions where dragMoveEvent showed."""
        # Use the validated target from dragMoveEvent — re-querying itemAt()
        # can return a different item if Qt's drag machinery shifted the layout
        mode = self._drop_mode
        target_deck_item = self._drop_target_item
        new_parent, before = self._drop_parent, self._drop_before
        # The drop rebuilds the tree, deleting these rows while the drag still runs
        self._dragged_items = []
        self._clear_drop_target()

        if mode is None:
            event.ignore()
            return

        if event.mimeData().hasFormat(DECK_MIME_TYPE):
            self._move_decks(self._dragged_decks(event), new_parent, before)
            event.setDropAction(Qt.MoveAction)
            event.accept()
            return

        if not event.mimeData().hasFormat(MIME_TYPE) or target_deck_item is None:
            event.ignore()
            return
        target_deck_name = target_deck_item.deck_name

        # Auto-create the deck if dropping on a virtual (hierarchy-only) node
        if not self.deck_manager.has_deck(target_deck_name):
            self.deck_manager.create_deck(target_deck_name)
            self.deck_structure_changed.emit()

        decisions_to_move = [
            sel.decision for sel in self.selectedItems() if isinstance(sel, PositionTreeItem)
        ]
        if not decisions_to_move:
            event.ignore()
            return

        self.deck_manager.move_decisions(decisions_to_move, target_deck_name)

        event.setDropAction(Qt.MoveAction)
        event.accept()
        self.rebuild_tree()
        self.positions_changed.emit()

    def dragLeaveEvent(self, event) -> None:
        self._clear_drop_target()
        super().dragLeaveEvent(event)

    # -- Context menus --

    @Slot()
    def _show_context_menu(self, pos: QPoint) -> None:
        """Show context menu appropriate for the clicked item."""
        item = self.itemAt(pos)
        menu = QMenu(self)
        menu.setCursor(Qt.PointingHandCursor)

        if isinstance(item, DeckTreeItem):
            self._build_deck_context_menu(menu, item)
        elif isinstance(item, PositionTreeItem):
            self._build_position_context_menu(menu)
        else:
            # Empty area
            self._build_empty_context_menu(menu)

        if menu.actions():
            menu.exec(self.mapToGlobal(pos))

    def _build_deck_context_menu(self, menu: QMenu, deck_item: DeckTreeItem) -> None:
        """Build context menu for a deck node."""
        # New Subdeck
        new_subdeck_action = QAction(
            qta.icon('fa6s.folder-plus', color='#a6e3a1'),
            "New Subdeck...",
            self
        )
        new_subdeck_action.triggered.connect(lambda: self._create_subdeck_dialog(deck_item))
        menu.addAction(new_subdeck_action)

        subdecks = [
            deck_item.child(i) for i in range(deck_item.childCount())
            if isinstance(deck_item.child(i), DeckTreeItem)
        ]
        if subdecks:
            menu.addSeparator()
            expand_action = QAction(
                qta.icon('fa6s.angles-down', color='#a6adc8'),
                "Expand Subdecks",
                self
            )
            expand_action.triggered.connect(
                lambda: self.set_expanded_recursive(deck_item, True)
            )
            menu.addAction(expand_action)

            collapse_action = QAction(
                qta.icon('fa6s.angles-up', color='#a6adc8'),
                "Collapse Subdecks",
                self
            )
            def _collapse_subdecks():
                for sub in subdecks:
                    self.set_expanded_recursive(sub, False)
            collapse_action.triggered.connect(_collapse_subdecks)
            menu.addAction(collapse_action)

        # Virtual nodes (hierarchy-only) don't support rename/delete
        if deck_item.is_virtual:
            return

        menu.addSeparator()

        # Rename
        rename_action = QAction(
            qta.icon('fa6s.pencil', color='#89b4fa'),
            "Rename Deck...",
            self
        )
        rename_action.triggered.connect(lambda: self._rename_deck_dialog(deck_item))
        menu.addAction(rename_action)

        # Delete (only if more than one deck exists)
        if len(self.deck_manager.get_deck_names()) > 1:
            selected_decks = [
                s for s in self.selectedItems()
                if isinstance(s, DeckTreeItem) and not s.is_virtual
            ]
            deck_count = max(len(selected_decks), 1)
            delete_text = "Delete Deck..." if deck_count == 1 else f"Delete {deck_count} Decks..."
            delete_action = QAction(
                qta.icon('fa6s.trash', color='#f38ba8'),
                delete_text,
                self
            )
            delete_action.triggered.connect(self._delete_selected_decks)
            menu.addAction(delete_action)

    def _build_position_context_menu(self, menu: QMenu) -> None:
        """Build context menu for position item(s)."""
        selected_items = [s for s in self.selectedItems() if isinstance(s, PositionTreeItem)]
        if not selected_items:
            return

        # Edit Note (single selection only)
        if len(selected_items) == 1:
            edit_note_action = QAction(
                qta.icon('fa6s.note-sticky', color='#f9e2af'),
                "Edit Note...",
                self
            )
            edit_note_action.triggered.connect(lambda: self._edit_note(selected_items[0]))
            menu.addAction(edit_note_action)
            menu.addSeparator()

        # Move to Deck submenu (only if multiple decks exist)
        deck_items = list(self._iter_deck_items())
        if len(deck_items) > 1:
            move_menu = QMenu("Move to Deck", self)
            move_menu.setIcon(qta.icon('fa6s.arrow-right', color='#89b4fa'))
            move_menu.setToolTipsVisible(True)

            source_decks = {
                s.parent().deck_name for s in selected_items
                if isinstance(s.parent(), DeckTreeItem)
            }

            for deck_item in deck_items:
                deck_name = deck_item.deck_name
                depth = deck_name.count("::")
                action = QAction(
                    qta.icon('fa6s.folder', color='#7f849c'),
                    " " * depth + deck_name.split("::")[-1].strip(),
                    self
                )
                action.setToolTip(deck_name)
                # Kept but disabled, so the indented hierarchy still reads right
                action.setEnabled(source_decks != {deck_name})
                action.triggered.connect(
                    lambda checked=False, dn=deck_name: self._move_selected_to_deck(dn)
                )
                move_menu.addAction(action)

            menu.addMenu(move_menu)
            menu.addSeparator()

        # Delete
        delete_text = "Delete" if len(selected_items) == 1 else f"Delete {len(selected_items)} Items"
        delete_action = QAction(
            qta.icon('fa6s.trash', color='#f38ba8'),
            delete_text,
            self
        )
        delete_action.triggered.connect(self._delete_selected_positions)
        menu.addAction(delete_action)

    def _build_empty_context_menu(self, menu: QMenu) -> None:
        """Build context menu for empty area."""
        new_deck_action = QAction(
            qta.icon('fa6s.folder-plus', color='#a6e3a1'),
            "New Deck...",
            self
        )
        new_deck_action.triggered.connect(self.create_new_deck_dialog)
        menu.addAction(new_deck_action)

        menu.addSeparator()

        expand_all_action = QAction(
            qta.icon('fa6s.angles-down', color='#a6adc8'),
            "Expand All",
            self
        )
        expand_all_action.triggered.connect(self.expandAll)
        menu.addAction(expand_all_action)

        collapse_all_action = QAction(
            qta.icon('fa6s.angles-up', color='#a6adc8'),
            "Collapse All",
            self
        )
        collapse_all_action.triggered.connect(self.collapseAll)
        menu.addAction(collapse_all_action)

        menu.addSeparator()

        sync_action = QAction(
            qta.icon('fa6s.rotate', color='#89b4fa'),
            "Sync Decks from Anki",
            self
        )
        sync_action.triggered.connect(self.sync_from_anki_requested.emit)
        menu.addAction(sync_action)

    # -- Deck operations --

    def create_new_deck_dialog(self) -> None:
        """Show dialog to create a new deck."""
        name, ok = QInputDialog.getText(
            self, "New Deck", "Deck name:",
            text=""
        )
        if ok and name and name.strip():
            if self.deck_manager.create_deck(name.strip()):
                self.rebuild_tree()
                self.deck_structure_changed.emit()
            else:
                silent_messagebox.warning(
                    self, "Deck Exists",
                    f"A deck named \"{name.strip()}\" already exists."
                )

    def _create_subdeck_dialog(self, parent_item: DeckTreeItem) -> None:
        """Show dialog to create a subdeck."""
        name, ok = QInputDialog.getText(
            self, "New Subdeck",
            f"Subdeck name (under {parent_item.deck_name}):",
            text=""
        )
        if ok and name and name.strip():
            full_name = self.deck_manager.create_subdeck(parent_item.deck_name, name.strip())
            if full_name:
                self.rebuild_tree()
                self._expand_and_select_deck(full_name)
                self.deck_structure_changed.emit()
            else:
                silent_messagebox.warning(
                    self, "Subdeck Exists",
                    f"A deck named \"{parent_item.deck_name}::{name.strip()}\" already exists."
                )

    def _rename_deck_dialog(self, deck_item: DeckTreeItem) -> None:
        """Show dialog to rename a deck."""
        old_name = deck_item.deck_name
        # For subdecks, suggest editing just the last segment
        if "::" in old_name:
            prefix = old_name.rsplit("::", 1)[0]
            current_short = old_name.rsplit("::", 1)[1]
            new_short, ok = QInputDialog.getText(
                self, "Rename Deck",
                f"Rename subdeck (under {prefix}):",
                text=current_short
            )
            if ok and new_short and new_short.strip():
                new_name = f"{prefix}::{new_short.strip()}"
                if self.deck_manager.rename_deck(old_name, new_name):
                    self.rebuild_tree()
                    self.deck_structure_changed.emit()
                else:
                    silent_messagebox.warning(
                        self, "Rename Failed",
                        f"A deck named \"{new_name}\" already exists."
                    )
        else:
            new_name, ok = QInputDialog.getText(
                self, "Rename Deck", "New deck name:",
                text=old_name
            )
            if ok and new_name and new_name.strip():
                if self.deck_manager.rename_deck(old_name, new_name.strip()):
                    self.rebuild_tree()
                    self.deck_structure_changed.emit()
                else:
                    silent_messagebox.warning(
                        self, "Rename Failed",
                        f"A deck named \"{new_name.strip()}\" already exists."
                    )

    def _move_decks(self, decks: List[str], new_parent: Optional[str],
                    before: Optional[str] = None) -> None:
        """Move decks with their subdecks under new_parent (None = top level), ahead of before."""
        moved = []
        failed = []
        for path in decks:
            new_path = self.deck_manager.move_deck(path, new_parent, before)
            if new_path is None:
                failed.append(path)
            else:
                moved.append(new_path)

        if moved:
            self.rebuild_tree()
            self._expand_and_select_deck(moved[-1])
            self.deck_structure_changed.emit()

        if failed:
            where = f"\"{new_parent}\"" if new_parent else "the top level"
            names = ", ".join(f"\"{p.rsplit('::', 1)[-1]}\"" for p in failed)
            silent_messagebox.warning(
                self, "Move Failed",
                f"Couldn't move {names}: {where} already has a deck with that name."
            )

    def _delete_deck_dialog(self, deck_item: DeckTreeItem) -> None:
        """Show dialog to delete a deck, optionally moving its positions."""
        deck_name = deck_item.deck_name
        decisions = self.deck_manager.get_deck_decisions(deck_name)
        other_decks = [n for n in self.deck_manager.get_deck_names() if n != deck_name]

        if not other_decks:
            return

        if decisions:
            # Ask where to move positions (or discard them)
            DELETE_SENTINEL = "⛔ Delete positions"
            display_names = [n.split("::")[-1].strip() for n in other_decks]
            choices = display_names + [DELETE_SENTINEL]
            choice, ok = QInputDialog.getItem(
                self, "Delete Deck",
                f"Deck \"{deck_name}\" has {len(decisions)} position(s).\n"
                f"Move them to:",
                choices, 0, False
            )
            if not ok:
                return
            if choice == DELETE_SENTINEL:
                move_to = None
            else:
                move_to = other_decks[display_names.index(choice)]
        else:
            reply = silent_messagebox.question(
                self, "Delete Deck",
                f"Delete empty deck \"{deck_name}\"?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                default_button=QMessageBox.StandardButton.Yes
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            move_to = None

        if self.deck_manager.delete_deck(deck_name, move_to=move_to):
            self.rebuild_tree()
            self.positions_changed.emit()
            self.deck_structure_changed.emit()

    # -- Position operations --

    def _edit_note(self, item: PositionTreeItem) -> None:
        """Edit the note for a position."""
        current_note = item.decision.note or ""
        dialog = NoteEditDialog(current_note, f"Note for position #{item.index + 1}:", self)

        if dialog.exec() == QDialog.Accepted:
            new_note = dialog.get_text()
            item.decision.note = new_note.strip() if new_note.strip() else None

            tooltip = item.decision.get_metadata_text(self.settings.score_format)
            if item.decision.note:
                tooltip += f"\n\nNote: {item.decision.note}"
            item.setToolTip(0, tooltip)

    def _move_selected_to_deck(self, target_deck: str) -> None:
        """Move selected positions to a target deck."""
        selected = [s for s in self.selectedItems() if isinstance(s, PositionTreeItem)]
        if not selected:
            return

        if not self.deck_manager.has_deck(target_deck):
            self.deck_manager.create_deck(target_deck)
            self.deck_structure_changed.emit()

        decisions = [item.decision for item in selected]
        self.deck_manager.move_decisions(decisions, target_deck)
        self.rebuild_tree()
        self.positions_changed.emit()

    def _delete_selected_positions(self) -> None:
        """Delete selected position items with confirmation."""
        selected = [s for s in self.selectedItems() if isinstance(s, PositionTreeItem)]
        if not selected:
            return

        if len(selected) == 1:
            item = selected[0]
            message = (
                f"Delete position #{item.index + 1}?\n\n"
                f"{item.decision.get_short_display_text(self.settings.score_format)}"
            )
            title = "Delete Position"
        else:
            message = f"Delete {len(selected)} selected position(s)?"
            title = "Delete Positions"

        reply = silent_messagebox.question(
            self, title, message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            default_button=QMessageBox.StandardButton.Yes
        )

        if reply == QMessageBox.StandardButton.Yes:
            # Build removal list: (deck_name, decision) pairs
            removals = []
            for item in selected:
                parent = item.parent()
                if isinstance(parent, DeckTreeItem):
                    removals.append((parent.deck_name, item.decision))

            self.deck_manager.remove_decisions_by_identity(removals)
            self.rebuild_tree()
            self.positions_changed.emit()

    # -- Keyboard shortcuts --

    def _delete_selected_decks(self) -> None:
        """Delete all selected deck items with a single confirmation."""
        selected_decks = [
            s for s in self.selectedItems()
            if isinstance(s, DeckTreeItem) and not s.is_virtual
        ]
        if not selected_decks:
            return

        all_deck_names = self.deck_manager.get_deck_names()
        names_to_delete = {item.deck_name for item in selected_decks}

        # Must keep at least one deck
        remaining = [n for n in all_deck_names if n not in names_to_delete]
        if not remaining:
            silent_messagebox.warning(
                self, "Cannot Delete",
                "Cannot delete all decks. At least one deck must remain."
            )
            return

        # Single deck selected — use the existing detailed dialog
        if len(selected_decks) == 1:
            self._delete_deck_dialog(selected_decks[0])
            return

        # Collect total positions across all decks being deleted
        total_positions = sum(
            len(self.deck_manager.get_deck_decisions(name))
            for name in names_to_delete
        )

        if total_positions > 0:
            DELETE_SENTINEL = "⛔ Delete positions"
            display_names = [n.split("::")[-1].strip() for n in remaining]
            choices = display_names + [DELETE_SENTINEL]
            choice, ok = QInputDialog.getItem(
                self, "Delete Decks",
                f"Delete {len(selected_decks)} decks with {total_positions} position(s).\n"
                f"Move positions to:",
                choices, 0, False
            )
            if not ok:
                return
            if choice == DELETE_SENTINEL:
                move_to = None
            else:
                move_to = remaining[display_names.index(choice)]
        else:
            reply = silent_messagebox.question(
                self, "Delete Decks",
                f"Delete {len(selected_decks)} empty decks?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                default_button=QMessageBox.StandardButton.Yes
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            move_to = None

        for name in names_to_delete:
            self.deck_manager.delete_deck(name, move_to=move_to)

        self.rebuild_tree()
        self.positions_changed.emit()
        self.deck_structure_changed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle keyboard shortcuts."""
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            # Check if any selected items are positions or decks
            selected = self.selectedItems()
            has_positions = any(isinstance(s, PositionTreeItem) for s in selected)
            has_decks = any(
                isinstance(s, DeckTreeItem) and not s.is_virtual for s in selected
            )

            if has_positions:
                self._delete_selected_positions()
            if has_decks:
                self._delete_selected_decks()
        elif event.key() == Qt.Key_F2:
            current = self.currentItem()
            if isinstance(current, DeckTreeItem) and not current.is_virtual:
                self._rename_deck_dialog(current)
        else:
            super().keyPressEvent(event)
