"""Tests for moving decks (drag & drop, rename) and the Move to Deck menu order."""

import tempfile
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QMenu

from ankigammon.models import Decision, DecisionType, Position, Player
from ankigammon.settings import Settings
from ankigammon.gui.deck_manager import DeckManager
from ankigammon.gui.widgets.deck_tree import (
    DECK_MIME_TYPE, MIME_TYPE, DeckTreeItem, DeckTreeWidget, PositionTreeItem
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def make_decision() -> Decision:
    return Decision(
        position=Position(),
        on_roll=Player.X,
        decision_type=DecisionType.CUBE_ACTION,
        candidate_moves=[]
    )


class TestDeckManagerMoveDeck:

    def setup_method(self):
        self.dm = DeckManager("Root")
        for name in ["A", "A::B", "A::B::C", "D"]:
            self.dm.create_deck(name)
        self.c_decision = make_decision()
        self.dm.add_decisions([self.c_decision], "A::B::C")

    def test_moves_subdecks_and_positions_along(self):
        assert self.dm.move_deck("A::B", "D") == "D::B"
        names = self.dm.get_deck_names()
        assert "D::B" in names and "D::B::C" in names
        assert "A::B" not in names and "A::B::C" not in names
        assert self.dm.get_deck_decisions("D::B::C") == [self.c_decision]

    def test_move_to_top_level(self):
        assert self.dm.move_deck("A::B", None) == "B"
        assert {"B", "B::C"} <= set(self.dm.get_deck_names())

    def test_refuses_moving_into_own_subtree(self):
        assert self.dm.move_deck("A", "A::B") is None
        assert self.dm.move_deck("A", "A") is None
        assert "A::B::C" in self.dm.get_deck_names()

    def test_refuses_name_clash_and_changes_nothing(self):
        self.dm.create_deck("D::B")
        before = self.dm.get_deck_names()
        assert self.dm.move_deck("A::B", "D") is None
        assert self.dm.get_deck_names() == before

    def test_moves_hierarchy_only_node(self):
        self.dm.create_deck("X::Y")
        assert self.dm.move_deck("X", "D") == "D::X"
        assert "D::X::Y" in self.dm.get_deck_names()

    def test_unknown_path_fails(self):
        assert self.dm.move_deck("Nope", "D") is None

    def test_into_lands_last_among_new_siblings(self):
        self.dm.create_deck("D::Old")
        self.dm.move_deck("A::B", "D")
        assert self.dm.get_deck_names() == ["Root", "A", "D", "D::Old", "D::B", "D::B::C"]

    def test_before_sibling_reorders_without_renaming(self):
        assert self.dm.move_deck("D", None, before="A") == "D"
        assert self.dm.get_deck_names() == ["Root", "D", "A", "A::B", "A::B::C"]

    def test_before_sibling_under_new_parent(self):
        self.dm.create_deck("D::Old")
        assert self.dm.move_deck("A::B", "D", before="D::Old") == "D::B"
        assert self.dm.get_deck_names() == ["Root", "A", "D", "D::B", "D::B::C", "D::Old"]

    def test_refuses_anchor_inside_moved_subtree(self):
        assert self.dm.move_deck("A", None, before="A::B") is None

    def test_restore_order_puts_default_back_where_saved(self):
        dm = DeckManager("Root")
        for name in ["A", "B"]:
            dm.create_deck(name)
        dm.restore_order(["B", "Root", "A"])
        assert dm.get_deck_names() == ["B", "Root", "A"]

    def test_default_deck_follows_move(self):
        self.dm.create_deck("Root::Sub")
        assert self.dm.move_deck("Root", "D") == "D::Root"
        assert self.dm.default_deck_name == "D::Root"
        assert "D::Root::Sub" in self.dm.get_deck_names()

    def test_rename_carries_subdecks(self):
        assert self.dm.rename_deck("A", "Z")
        names = self.dm.get_deck_names()
        assert {"Z", "Z::B", "Z::B::C"} <= set(names)
        assert not any(n == "A" or n.startswith("A::") for n in names)


def test_tree_order_places_hierarchy_only_parent_by_its_first_subdeck():
    names = ["Root", "V::x", "B", "B::y"]
    assert DeckTreeWidget._tree_order(names) == ["Root", "V::x", "B", "B::y"]
    # V has no entry of its own; its subtree first appears before B
    first_levels = [n for n in DeckTreeWidget._tree_order(names) if "::" not in n]
    assert first_levels == ["Root", "B"]


class TestDeckTreeDeckDrag:

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()
        self.settings = Settings(config_path=Path(self.temp_dir) / "config.json")
        self.dm = DeckManager("Root")
        for name in ["A", "A::B", "D"]:
            self.dm.create_deck(name)
        self.dm.add_decisions([make_decision()], "A::B")
        self.dm.add_decisions([make_decision()], "D")

    def _tree(self) -> DeckTreeWidget:
        tree = DeckTreeWidget(self.dm, self.settings)
        tree.resize(300, 600)
        tree.show()
        tree.expandAll()
        return tree

    def _deck(self, tree, name) -> DeckTreeItem:
        return next(d for d in tree._iter_deck_items() if d.deck_name == name)

    def _drag_and_drop(self, tree, mime, point: QPoint) -> bool:
        move = QDragMoveEvent(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        tree.dragMoveEvent(move)
        if not move.isAccepted():
            return False
        drop = QDropEvent(QPointF(point), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        tree.dropEvent(drop)
        return drop.isAccepted()

    def _center_of(self, tree, item) -> QPoint:
        return tree.visualItemRect(item).center()

    def test_decks_are_draggable(self, qapp):
        tree = self._tree()
        assert self._deck(tree, "A::B").flags() & Qt.ItemIsDragEnabled

    def test_deck_drag_carries_outermost_deck_paths(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A"), self._deck(tree, "A::B")])
        assert mime.hasFormat(DECK_MIME_TYPE)
        assert bytes(mime.data(DECK_MIME_TYPE)).decode() == "A"

    def test_position_drag_stays_a_position_drag(self, qapp):
        tree = self._tree()
        pos_item = self._deck(tree, "D").child(0)
        assert isinstance(pos_item, PositionTreeItem)
        mime = tree.mimeData([pos_item])
        assert mime.hasFormat(MIME_TYPE) and not mime.hasFormat(DECK_MIME_TYPE)

    def test_drop_deck_onto_deck(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A::B")])
        assert self._drag_and_drop(tree, mime, self._center_of(tree, self._deck(tree, "D")))
        assert "D::B" in self.dm.get_deck_names()
        assert "A::B" not in self.dm.get_deck_names()
        assert self._deck(tree, "D::B").parent() is self._deck(tree, "D")

    def test_drop_on_position_targets_its_deck(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A::B")])
        pos_item = self._deck(tree, "D").child(0)
        assert self._drag_and_drop(tree, mime, self._center_of(tree, pos_item))
        assert "D::B" in self.dm.get_deck_names()

    def test_drop_on_empty_space_moves_to_top_level(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A::B")])
        empty = QPoint(10, tree.viewport().height() - 5)
        assert tree.itemAt(empty) is None
        assert self._drag_and_drop(tree, mime, empty)
        assert "B" in self.dm.get_deck_names()

    def test_cannot_drop_deck_into_its_own_subdeck(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A")])
        assert not self._drag_and_drop(tree, mime, self._center_of(tree, self._deck(tree, "A::B")))
        assert "A::B" in self.dm.get_deck_names()

    def test_drop_target_outline_survives_app_stylesheet(self, qapp):
        # The stylesheet's ::item rule used to paint over a setBackground() highlight
        from ankigammon.gui.resources import load_stylesheet
        tree = self._tree()
        tree.setStyleSheet(load_stylesheet())
        target = self._deck(tree, "D")
        mime = tree.mimeData([self._deck(tree, "A::B")])
        point = self._center_of(tree, target)
        tree.dragMoveEvent(QDragMoveEvent(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))
        image = tree.viewport().grab().toImage()
        y = tree.visualItemRect(target).center().y()
        edge = [image.pixelColor(x, y) for x in range(4)]
        assert any(c.blue() > 200 and c.red() > 100 for c in edge)

    def _top_level_names(self, tree):
        return [tree.topLevelItem(i).deck_name for i in range(tree.topLevelItemCount())]

    def _edge(self, tree, item, where: str, column: int = 0) -> QPoint:
        """A point in the gap above or below item, over the given indent column."""
        rect = tree.visualItemRect(item)
        first_column = tree.visualItemRect(tree.topLevelItem(0)).left() - tree.indentation()
        x = first_column + column * tree.indentation() + tree.indentation() // 2
        return QPoint(x, rect.top() + 1 if where == "above" else rect.bottom() - 1)

    def test_drop_above_deck_reorders(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "D")])
        assert self._drag_and_drop(tree, mime, self._edge(tree, self._deck(tree, "A"), "above"))
        assert self._top_level_names(tree) == ["Root", "D", "A"]

    def test_drop_below_collapsed_deck_reorders(self, qapp):
        tree = self._tree()
        tree.collapseItem(self._deck(tree, "D"))
        mime = tree.mimeData([self._deck(tree, "A")])
        assert self._drag_and_drop(tree, mime, self._edge(tree, self._deck(tree, "D"), "below"))
        assert self._top_level_names(tree) == ["Root", "D", "A"]

    def test_leftmost_column_lifts_subdeck_to_top_level(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A::B")])
        assert self._drag_and_drop(tree, mime, self._edge(tree, self._deck(tree, "Root"), "below"))
        assert self._top_level_names(tree) == ["Root", "B", "A", "D"]

    @pytest.mark.parametrize("column, expected", [
        (0, "D"),
        (1, "A::D"),
        (5, "A::D"),
    ])
    def test_cursor_column_picks_depth_among_existing_subdecks(self, qapp, column, expected):
        # Above D sits a position of A::B: D can join A's subdecks or stay top-level,
        # but A::B has no subdecks, so becoming one takes a drop on its row
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "D")])
        point = self._edge(tree, self._deck(tree, "D"), "above", column)
        assert self._drag_and_drop(tree, mime, point)
        assert expected in self.dm.get_deck_names()
        assert "A::B::D" not in self.dm.get_deck_names()

    def test_gap_never_makes_a_first_subdeck(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "D")])
        point = self._edge(tree, self._deck(tree, "Root"), "below", 3)
        assert self._drag_and_drop(tree, mime, point)
        assert self._top_level_names(tree) == ["Root", "D", "A"]

    def test_gap_never_nests_into_collapsed_deck(self, qapp):
        tree = self._tree()
        tree.collapseItem(self._deck(tree, "A"))
        mime = tree.mimeData([self._deck(tree, "D")])
        point = self._edge(tree, self._deck(tree, "A"), "below", 1)
        tree.dragMoveEvent(QDragMoveEvent(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))
        assert tree._drop_mode == "between" and tree._drop_parent is None

    def test_line_starts_at_the_cursor_column(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "D")])
        point = self._edge(tree, self._deck(tree, "D"), "above", 1)
        tree.dragMoveEvent(QDragMoveEvent(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))
        assert tree._drop_parent == "A"
        line_x = tree._drop_line.x()
        assert line_x <= point.x() < line_x + tree.indentation()

    def test_start_drag_drops_through_and_forgets_deleted_rows(self, qapp, monkeypatch):
        import ankigammon.gui.widgets.deck_tree as deck_tree_module
        tree = self._tree()
        source = self._deck(tree, "D")
        tree.setCurrentItem(source)
        target_point = self._center_of(tree, self._deck(tree, "A"))
        seen = {}

        def fake_exec(drag, actions):
            seen["actions"] = actions
            seen["dimmed"] = list(tree._dragged_items)
            mime = drag.mimeData()
            self._drag_and_drop(tree, mime, target_point)
            # The drop rebuilt the tree; painting deleted rows would raise
            seen["after_drop"] = list(tree._dragged_items)
            return Qt.MoveAction

        monkeypatch.setattr(deck_tree_module.QDrag, "exec", fake_exec)
        tree.startDrag(Qt.MoveAction | Qt.CopyAction)
        assert seen["actions"] == Qt.MoveAction
        assert [i.deck_name for i in seen["dimmed"]] == ["D"]
        assert seen["after_drop"] == []
        assert "A::D" in self.dm.get_deck_names()
        assert tree._dragged_items == [] and tree._drop_mode is None

    def test_drag_image_is_translucent(self, qapp):
        tree = self._tree()
        image = tree._drag_pixmap([self._deck(tree, "A")]).toImage()
        center = image.pixelColor(image.width() // 2, image.height() // 2)
        assert 0 < center.alpha() < 255

    def test_bottom_edge_of_expanded_deck_means_into(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A::B")])
        assert self._drag_and_drop(tree, mime, self._edge(tree, self._deck(tree, "D"), "below"))
        assert "D::B" in self.dm.get_deck_names()

    def test_between_line_is_painted(self, qapp):
        from ankigammon.gui.resources import load_stylesheet
        tree = self._tree()
        tree.setStyleSheet(load_stylesheet())
        target = self._deck(tree, "A")
        mime = tree.mimeData([self._deck(tree, "D")])
        point = self._edge(tree, target, "above")
        tree.dragMoveEvent(QDragMoveEvent(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))
        assert tree._drop_mode == "between"
        image = tree.viewport().grab().toImage()
        rect = tree.visualItemRect(target)
        x = (rect.left() + tree.viewport().width()) // 2
        column = [image.pixelColor(x, y) for y in range(rect.top() - 2, rect.top() + 3)]
        assert any(c.blue() > 200 and c.red() > 100 for c in column)

    def test_dropping_on_current_parent_is_rejected(self, qapp):
        tree = self._tree()
        mime = tree.mimeData([self._deck(tree, "A::B")])
        assert not self._drag_and_drop(tree, mime, self._center_of(tree, self._deck(tree, "A")))


class TestMoveToDeckMenu:

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()
        self.settings = Settings(config_path=Path(self.temp_dir) / "config.json")
        self.dm = DeckManager("Root")
        # Created out of tree order on purpose
        for name in ["Z", "A::Child", "A", "Z::Sub"]:
            self.dm.create_deck(name)
        self.dm.add_decisions([make_decision()], "Root")

    def _menu_actions(self, qapp):
        tree = DeckTreeWidget(self.dm, self.settings)
        root = next(d for d in tree._iter_deck_items() if d.deck_name == "Root")
        tree.setCurrentItem(root.child(0))
        root.child(0).setSelected(True)
        menu = QMenu()
        tree._build_position_context_menu(menu)
        move_menu = next(a.menu() for a in menu.actions() if a.menu())
        return move_menu.actions()

    def test_lists_decks_in_tree_order_indented(self, qapp):
        actions = self._menu_actions(qapp)
        assert [a.toolTip() for a in actions] == ["Root", "Z", "Z::Sub", "A", "A::Child"]
        sub = next(a for a in actions if a.toolTip() == "Z::Sub")
        assert sub.text() == " Sub"

    def test_current_deck_shown_disabled(self, qapp):
        actions = self._menu_actions(qapp)
        enabled = {a.toolTip(): a.isEnabled() for a in actions}
        assert enabled["Root"] is False
        assert enabled["Z::Sub"] is True
