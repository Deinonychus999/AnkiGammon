"""
Main application window.
"""

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QMessageBox, QApplication
)
from PySide6.QtCore import Qt, Signal, Slot, QUrl, QSettings, QSize, QThread, QTimer
from PySide6.QtGui import QAction, QKeySequence, QDesktopServices, QGuiApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
import qtawesome as qta
import base64
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ankigammon import __version__
from ankigammon.collection import (
    CollectionSource,
    build_collection,
    file_key,
    load_collection,
    place_decisions,
    save_collection,
)
from ankigammon.settings import Settings
from ankigammon.renderer.svg_board_renderer import SVGBoardRenderer
from ankigammon.renderer.color_schemes import get_scheme
from ankigammon.models import Decision, Move
from ankigammon.import_filter import ensure_played_move_in_candidates, filter_decisions
from ankigammon.gui.widgets.deck_tree import DeckTreeWidget, DeckTreeItem, PositionTreeItem
from ankigammon.gui.deck_manager import DeckManager
from ankigammon.gui.dialogs import SettingsDialog, ExportDialog, InputDialog, ImportOptionsDialog, ShortcutsDialog
from ankigammon.gui.dialogs.update_dialog import UpdateDialog, CheckingUpdateDialog, NoUpdateDialog, UpdateCheckFailedDialog
from ankigammon.gui.update_checker import VersionCheckerThread
from ankigammon.gui.resources import get_resource_path
from ankigammon.gui import silent_messagebox
from ankigammon.gui.thread_lifetime import after_threads_stop
from ankigammon.utils.subprocess_env import external_subprocess_env
from ankigammon.utils.analysis_debug import DEBUG_FILENAME


class MatchAnalysisWorker(QThread):
    """
    Background thread for GnuBG match file analysis.

    Signals:
        status_message(str): status update message
        finished(bool, str, list, int): success, message, decisions, total_count
    """

    status_message = Signal(str)
    finished = Signal(bool, str, list, int)

    def __init__(self, file_path: str, settings: Settings, checker_threshold: float,
                 cube_threshold: float, include_player_x: bool, include_player_o: bool,
                 filter_func, max_moves: int):
        super().__init__()
        self.file_path = file_path
        self.settings = settings
        self.checker_threshold = checker_threshold
        self.cube_threshold = cube_threshold
        self.include_player_x = include_player_x
        self.include_player_o = include_player_o
        self.filter_func = filter_func
        self.max_moves = max_moves
        self._cancelled = False
        self._analyzer = None

    def cancel(self):
        """Request cancellation of analysis."""
        self._cancelled = True
        # Terminate GnuBG process if analyzer is running
        if self._analyzer is not None:
            self._analyzer.terminate()

    def run(self):
        """Analyze match file in background thread."""
        from ankigammon.utils.analyzer_base import create_analyzer
        import logging
        import subprocess

        logger = logging.getLogger(__name__)

        try:
            # Check for cancellation before starting
            if self._cancelled:
                self.finished.emit(False, "Cancelled", [], 0)
                return

            self.status_message.emit(f"Analyzing match...")

            self._analyzer = create_analyzer(self.settings)

            # Analyze match — parsing is now internal to each analyzer
            def progress_callback(status: str):
                # A cancel that lands before the engine starts has nothing for
                # terminate() to kill, so the engine would run the whole match.
                if self._cancelled:
                    raise InterruptedError("Cancelled")
                self.status_message.emit(status)

            all_decisions = self._analyzer.analyze_match_file(
                self.file_path,
                max_moves=self.max_moves,
                progress_callback=progress_callback
            )

            # Check for cancellation after analysis
            if self._cancelled:
                self.finished.emit(False, "Cancelled", [], 0)
                return

            total_count = len(all_decisions)
            logger.info(f"Analyzed {total_count} positions from match")

            # Filter based on user options
            self.status_message.emit("Filtering positions by error thresholds...")

            include_player_x, include_player_o = self.include_player_x, self.include_player_o
            if getattr(self._analyzer, 'seats_swapped', False):
                include_player_x, include_player_o = include_player_o, include_player_x

            decisions = self.filter_func(
                all_decisions,
                self.checker_threshold,
                self.cube_threshold,
                include_player_x,
                include_player_o
            )

            logger.info(f"Filtered to {len(decisions)} positions (checker: {self.checker_threshold}, cube: {self.cube_threshold})")

            # Final cancellation check
            if self._cancelled:
                self.finished.emit(False, "Cancelled", [], 0)
                return

            self.finished.emit(True, "Success", decisions, total_count)

        except subprocess.CalledProcessError as e:
            if self._cancelled:
                self.finished.emit(False, "Cancelled", [], 0)
            else:
                logger.error(f"Analysis failed: {e}")
                error_msg = f"Analysis failed:\n\n{e.stderr if e.stderr else str(e)}"
                self.finished.emit(False, error_msg, [], 0)

        except Exception as e:
            if self._cancelled:
                self.finished.emit(False, "Cancelled", [], 0)
            else:
                logger.error(f"Match import failed: {e}", exc_info=True)
                error_msg = f"Failed to import match file:\n\n{str(e)}"
                self.finished.emit(False, error_msg, [], 0)

        finally:
            # For XG this closes the process AnkiGammon launched; leaving it
            # running is what stranded xg2 in the background after shutdown.
            if self._analyzer is not None:
                try:
                    self._analyzer.terminate()
                except Exception:
                    logger.debug("Analyzer cleanup failed", exc_info=True)
                self._analyzer = None


@dataclass
class _QueuedImport:
    """A file waiting to be imported. A collection entry carries its filter
    options and saved deck placement, so it imports without asking."""

    path: str
    options: Optional[dict] = None
    placement: Optional[Dict[str, List[str]]] = None


def fitted_window_size(default: QSize, minimum: QSize, available: QSize) -> QSize:
    """The first-launch size: the default where it fits, else 90% of the
    screen's free area, which leaves room for the title bar that the window
    doesn't have yet; never below the minimum."""
    room = QSize(int(available.width() * 0.9), int(available.height() * 0.9))
    return default.boundedTo(room).expandedTo(minimum)


class MainWindow(QMainWindow):
    """Main application window for AnkiGammon."""

    # Signals
    decisions_parsed = Signal(list)  # List[Decision]

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.deck_manager = DeckManager(settings.deck_name)
        # Restore saved deck structure from previous session
        for deck_name in settings.saved_deck_names:
            if deck_name != settings.deck_name:
                self.deck_manager.create_deck(deck_name)
        self.deck_manager.restore_order(settings.saved_deck_names)
        scheme = get_scheme(settings.color_scheme)
        if settings.swap_checker_colors:
            scheme = scheme.with_swapped_checkers()
        self.renderer = SVGBoardRenderer(
            color_scheme=scheme,
            orientation=settings.board_orientation
        )
        self.color_scheme_actions = {}  # Store references to color scheme menu actions
        self._gnubg_check_shown = False  # Track if we've shown GnuBG config dialog in current import batch
        self._import_queue: List[_QueuedImport] = []
        self._import_filters: Dict[str, CollectionSource] = {}  # by file_key, for Save Collection
        self._partial_collection: Optional[Tuple[str, List[str]]] = None  # (path, decks not opened)
        self._import_in_progress = False  # Track if an import is currently being processed
        self._finishing_workers: List[MatchAnalysisWorker] = []
        self._batch_import_results = []  # Accumulate results from batch imports (for combined success message)
        self._in_batch_import = False  # Flag to track whether we are in a multi-file batch import
        self._batch_import_options: Optional[dict] = None  # Cached ImportOptionsDialog choices for the current batch
        self._batch_notes: List[str] = []
        self._batch_skipped_files: list = []  # (file_path, reason) tuples for files skipped during the current batch
        self._import_target_deck: Optional[str] = None  # Target deck for file drops on specific deck
        self._file_drag_deck_item: Optional[DeckTreeItem] = None  # Deck highlighted during file drag
        self._drag_expand_timer = QTimer(self)  # Auto-expand collapsed decks during drag hover
        self._drag_expand_timer.setSingleShot(True)
        self._drag_expand_timer.setInterval(600)
        self._drag_expand_timer.timeout.connect(self._on_drag_expand_timeout)
        self._version_checker_thread = None  # Version checker thread
        self._deck_sync_thread = None  # Deck sync thread

        # Enable drag and drop
        self.setAcceptDrops(True)

        self._setup_ui()
        self._setup_menu_bar()
        self._setup_connections()
        self._restore_window_state()

        self._update_export_labels()

        # Create drop overlay (will be shown during drag operations)
        self._create_drop_overlay()
        self._create_deck_drop_highlight()

        # Start background version check if enabled
        if self.settings.check_for_updates:
            QTimer.singleShot(2000, self._check_for_updates_background)

        # Start background deck sync from Anki if using AnkiConnect
        if self.settings.export_method == "ankiconnect":
            QTimer.singleShot(1000, self._sync_decks_from_anki)

    def _setup_ui(self):
        """Initialize the user interface."""
        self.setWindowTitle(f"AnkiGammon v{__version__} - Backgammon Analysis to Anki")
        self.setMinimumSize(800, 600)
        self.resize(1300, 720)  # Optimal default size for board display

        # Hide the status bar for a cleaner, modern look
        self.statusBar().hide()

        # Central widget with horizontal layout
        central = QWidget()
        central.setAcceptDrops(False)  # Let drag events propagate to main window
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Left panel: Controls
        left_panel = self._create_left_panel()
        left_panel.setAcceptDrops(False)  # Let drag events propagate to main window
        layout.addWidget(left_panel, stretch=1)

        # Right panel: Preview
        self.preview = QWebEngineView()
        self.preview.setContextMenuPolicy(Qt.NoContextMenu)  # Disable browser context menu
        self.preview.setAcceptDrops(False)  # Let drag events propagate to main window

        # Load icon and convert to base64 for embedding in HTML
        icon_path = get_resource_path("ankigammon/gui/resources/icon.png")
        icon_data_url = ""
        if icon_path.exists():
            with open(icon_path, "rb") as f:
                icon_bytes = f.read()
                icon_b64 = base64.b64encode(icon_bytes).decode('utf-8')
                icon_data_url = f"data:image/png;base64,{icon_b64}"

        self.welcome_html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{
                    margin: 0;
                    padding: 0;
                    display: flex;
                    flex-direction: column;
                    justify-content: center;
                    align-items: center;
                    min-height: 100vh;
                    background: linear-gradient(135deg, #1e1e2e 0%, #181825 100%);
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    color: #cdd6f4;
                }}
                .welcome {{
                    text-align: center;
                    padding: 40px;
                }}
                h1 {{
                    color: #f5e0dc;
                    font-size: 32px;
                    margin-bottom: 16px;
                    font-weight: 700;
                }}
                p {{
                    color: #a6adc8;
                    font-size: 16px;
                    margin: 8px 0;
                }}
                .icon {{
                    margin-bottom: 24px;
                    opacity: 0.6;
                }}
                .icon img {{
                    width: 140px;
                    height: auto;
                }}
            </style>
        </head>
        <body>
            <div class="welcome">
                <div class="icon">
                    <img src="{icon_data_url}" alt="AnkiGammon Icon" />
                </div>
                <h1>No Position Loaded</h1>
                <p>Add positions to get started</p>
            </div>
        </body>
        </html>
        """
        # Serialize preview loads: setHtml while a previous load is still in
        # flight (e.g. auto-displaying the first import while the deferred
        # welcome page is still spawning Chromium) leaves the compositor
        # showing the stale page, or painting at a wrong scale until the
        # window is minimized/restored.
        self._preview_load_in_flight = False
        self._pending_preview_html = None
        self.preview.loadFinished.connect(self._on_preview_load_finished)

        # Defer setHtml until after the window paints — Chromium subprocess
        # spawn (~500ms) would otherwise block first paint of the main window.
        QTimer.singleShot(0, lambda: self._set_preview_html(self.welcome_html))
        layout.addWidget(self.preview, stretch=2)

        # Status bar
        self.statusBar().showMessage("Ready")

    def _create_left_panel(self) -> QWidget:
        """Create the left control panel."""
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # Title
        title = QLabel("<h2>AnkiGammon</h2>")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        # Button row: Import File and Add Positions
        btn_row = QWidget()
        btn_row_layout = QHBoxLayout(btn_row)
        btn_row_layout.setContentsMargins(0, 0, 0, 0)
        btn_row_layout.setSpacing(8)

        # Import File button (equal primary) - full-sized with text + icon
        self.btn_import_file = QPushButton("  Import Files...")
        self.btn_import_file.setIcon(qta.icon('fa6s.file-import', color='#1e1e2e'))
        self.btn_import_file.setIconSize(QSize(18, 18))
        self.btn_import_file.clicked.connect(self.on_import_file_clicked)
        self.btn_import_file.setToolTip("Import .xg, .xgp, .ogxm, .bgf, .pos, .mat, .txt, or .sgf files (supports multi-select)")
        self.btn_import_file.setCursor(Qt.PointingHandCursor)
        btn_row_layout.addWidget(self.btn_import_file, stretch=1)

        # Add Positions button (primary) - blue background needs dark icons
        self.btn_add_positions = QPushButton("  Add Positions...")
        self.btn_add_positions.setIcon(qta.icon('fa6s.clipboard-list', color='#1e1e2e'))
        self.btn_add_positions.setIconSize(QSize(18, 18))
        self.btn_add_positions.clicked.connect(self.on_add_positions_clicked)
        self.btn_add_positions.setToolTip("Add position IDs (XGID/OGID/GNUID) or full XG analysis")
        self.btn_add_positions.setCursor(Qt.PointingHandCursor)
        btn_row_layout.addWidget(self.btn_add_positions, stretch=1)

        layout.addWidget(btn_row)

        # Position list with integrated Clear All button
        list_container = QWidget()
        list_container_layout = QVBoxLayout(list_container)
        list_container_layout.setContentsMargins(0, 0, 0, 0)
        list_container_layout.setSpacing(0)

        # Header row: New Deck, expand/collapse all, Clear All
        self.btn_new_deck = QPushButton("  New Deck")
        self.btn_new_deck.setIcon(qta.icon('fa6s.folder-plus', color='#a6adc8'))
        self.btn_new_deck.setIconSize(QSize(11, 11))
        self.btn_new_deck.setCursor(Qt.PointingHandCursor)
        self.btn_new_deck.clicked.connect(self._on_new_deck_clicked)
        self.btn_new_deck.setToolTip("Create a new deck")
        self.btn_new_deck.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: #6c7086;
                border: none;
                padding: 6px 10px;
                font-size: 11px;
                font-weight: 500;
                border-radius: 4px;
            }
            QPushButton:hover:enabled {
                background-color: rgba(166, 227, 161, 0.15);
                color: #a6e3a1;
            }
            QPushButton:pressed:enabled {
                background-color: rgba(166, 227, 161, 0.25);
            }
        """)

        self.btn_clear_all = QPushButton("  Clear All")
        self.btn_clear_all.setIcon(qta.icon('fa6s.trash-can', color='#a6adc8'))
        self.btn_clear_all.setIconSize(QSize(11, 11))
        self.btn_clear_all.setCursor(Qt.PointingHandCursor)
        self.btn_clear_all.clicked.connect(self.on_clear_all_clicked)
        self.btn_clear_all.setToolTip("Clear all positions")
        self.btn_clear_all.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: #6c7086;
                border: none;
                padding: 6px 10px;
                font-size: 11px;
                font-weight: 500;
                border-radius: 4px;
            }
            QPushButton:hover:enabled {
                background-color: rgba(243, 139, 168, 0.15);
                color: #f38ba8;
            }
            QPushButton:pressed:enabled {
                background-color: rgba(243, 139, 168, 0.25);
            }
        """)

        tree_toggle_style = """
            QPushButton {
                background-color: transparent;
                border: none;
                padding: 6px 8px;
                border-radius: 4px;
            }
            QPushButton:hover:enabled {
                background-color: rgba(137, 180, 250, 0.15);
            }
            QPushButton:pressed:enabled {
                background-color: rgba(137, 180, 250, 0.25);
            }
        """
        self.btn_expand_all = QPushButton()
        self.btn_expand_all.setIcon(qta.icon('fa6s.angles-down', color='#a6adc8'))
        self.btn_expand_all.setIconSize(QSize(11, 11))
        self.btn_expand_all.setCursor(Qt.PointingHandCursor)
        self.btn_expand_all.setToolTip("Expand all decks")
        self.btn_expand_all.setStyleSheet(tree_toggle_style)

        self.btn_collapse_all = QPushButton()
        self.btn_collapse_all.setIcon(qta.icon('fa6s.angles-up', color='#a6adc8'))
        self.btn_collapse_all.setIconSize(QSize(11, 11))
        self.btn_collapse_all.setCursor(Qt.PointingHandCursor)
        self.btn_collapse_all.setToolTip("Collapse all decks")
        self.btn_collapse_all.setStyleSheet(tree_toggle_style)

        self.list_header_row = QWidget()
        header_layout = QHBoxLayout(self.list_header_row)
        header_layout.setContentsMargins(0, 0, 0, 4)
        header_layout.setSpacing(0)
        header_layout.addWidget(self.btn_new_deck)
        header_layout.addWidget(self.btn_expand_all)
        header_layout.addWidget(self.btn_collapse_all)
        header_layout.addStretch()
        header_layout.addWidget(self.btn_clear_all)
        list_container_layout.addWidget(self.list_header_row)

        # Deck tree widget (replaces flat position list)
        self.deck_tree = DeckTreeWidget(self.deck_manager, self.settings)
        self.deck_tree.position_selected.connect(self.show_decision)
        self.deck_tree.positions_changed.connect(self._on_positions_changed)
        self.deck_tree.deck_structure_changed.connect(self._on_deck_structure_changed)
        self.deck_tree.sync_from_anki_requested.connect(self._sync_decks_from_anki_manual)
        self.btn_expand_all.clicked.connect(self.deck_tree.expandAll)
        self.btn_collapse_all.clicked.connect(self.deck_tree.collapseAll)
        list_container_layout.addWidget(self.deck_tree, stretch=1)

        layout.addWidget(list_container, stretch=1)

        layout.addSpacing(12)

        # Settings button
        self.btn_settings = QPushButton("  Settings")
        self.btn_settings.setIcon(qta.icon('fa6s.gear', color='#cdd6f4'))
        self.btn_settings.setIconSize(QSize(18, 18))
        self.btn_settings.setObjectName("btn_settings")
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.on_settings_clicked)
        layout.addWidget(self.btn_settings)

        # Export button - blue background needs dark icons
        self.btn_export = QPushButton("  Export to Anki")
        self.btn_export.setIcon(qta.icon('fa6s.file-export', color='#1e1e2e'))
        self.btn_export.setIconSize(QSize(18, 18))
        self.btn_export.setEnabled(False)
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.clicked.connect(self.on_export_clicked)
        layout.addWidget(self.btn_export)

        return panel

    def _setup_menu_bar(self):
        """Create application menu bar."""
        menubar = self.menuBar()

        # File menu
        file_menu = menubar.addMenu("&File")

        act_add_positions = QAction("&Add Positions...", self)
        act_add_positions.setShortcut("Ctrl+N")
        act_add_positions.triggered.connect(self.on_add_positions_clicked)
        file_menu.addAction(act_add_positions)

        act_import_file = QAction("&Import Files...", self)
        act_import_file.setShortcut("Ctrl+O")
        act_import_file.triggered.connect(self.on_import_file_clicked)
        file_menu.addAction(act_import_file)

        file_menu.addSeparator()

        act_open_collection = QAction("Open &Collection...", self)
        act_open_collection.setShortcut("Ctrl+Shift+O")
        act_open_collection.triggered.connect(self.on_open_collection_clicked)
        file_menu.addAction(act_open_collection)

        act_save_collection = QAction("&Save Collection...", self)
        act_save_collection.setShortcut("Ctrl+Shift+S")
        act_save_collection.triggered.connect(self.on_save_collection_clicked)
        file_menu.addAction(act_save_collection)

        file_menu.addSeparator()

        act_export = QAction("&Export to Anki...", self)
        act_export.setShortcut("Ctrl+E")
        act_export.triggered.connect(self.on_export_clicked)
        file_menu.addAction(act_export)
        self.act_export = act_export

        act_study_trainer = QAction("St&udy in Trainer", self)
        act_study_trainer.triggered.connect(self.on_study_in_trainer_clicked)
        file_menu.addAction(act_study_trainer)

        act_export_pack = QAction("Export to &Trainer...", self)
        act_export_pack.triggered.connect(self.on_export_pack_clicked)
        file_menu.addAction(act_export_pack)

        act_regenerate = QAction("&Regenerate Cards in Anki...", self)
        act_regenerate.setShortcut("Ctrl+R")
        act_regenerate.triggered.connect(self.on_regenerate_clicked)
        file_menu.addAction(act_regenerate)

        act_sync_decks = QAction("Sync Decks from &Anki", self)
        act_sync_decks.setShortcut("Ctrl+Shift+D")
        act_sync_decks.triggered.connect(self._sync_decks_from_anki_manual)
        file_menu.addAction(act_sync_decks)

        file_menu.addSeparator()

        act_quit = QAction("&Quit", self)
        act_quit.setShortcut(QKeySequence.Quit)
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        # Edit menu
        edit_menu = menubar.addMenu("&Edit")

        act_settings = QAction("&Settings...", self)
        act_settings.setShortcut("Ctrl+,")
        act_settings.triggered.connect(self.on_settings_clicked)
        edit_menu.addAction(act_settings)

        # Board Theme menu
        board_theme_menu = menubar.addMenu("&Board Theme")

        # Add theme options directly (no submenu)
        from ankigammon.renderer.color_schemes import list_schemes
        for scheme in list_schemes():
            act_scheme = QAction(scheme.title(), self)
            act_scheme.setCheckable(True)
            act_scheme.setChecked(scheme == self.settings.color_scheme)
            act_scheme.triggered.connect(
                lambda checked, s=scheme: self.change_color_scheme(s)
            )
            board_theme_menu.addAction(act_scheme)
            self.color_scheme_actions[scheme] = act_scheme  # Store reference

        # Add separator and swap checker colors option
        board_theme_menu.addSeparator()
        self.act_swap_checkers = QAction("Swap Checker Colors", self)
        self.act_swap_checkers.setCheckable(True)
        self.act_swap_checkers.setChecked(self.settings.swap_checker_colors)
        self.act_swap_checkers.triggered.connect(self.toggle_swap_checker_colors)
        board_theme_menu.addAction(self.act_swap_checkers)

        # Help menu
        help_menu = menubar.addMenu("&Help")

        act_shortcuts = QAction("&Tips && Shortcuts", self)
        act_shortcuts.setShortcut("Ctrl+/")
        act_shortcuts.triggered.connect(self.show_shortcuts_dialog)
        help_menu.addAction(act_shortcuts)

        help_menu.addSeparator()

        act_check_updates = QAction("&Check for Updates...", self)
        act_check_updates.triggered.connect(self.check_for_updates_manual)
        help_menu.addAction(act_check_updates)

        act_send_logs = QAction("Send &Diagnostic Logs...", self)
        act_send_logs.triggered.connect(self.send_diagnostic_logs)
        help_menu.addAction(act_send_logs)

        help_menu.addSeparator()

        act_website = QAction("&Visit Website", self)
        act_website.triggered.connect(self.show_website)
        help_menu.addAction(act_website)

        act_about = QAction("&About AnkiGammon", self)
        act_about.triggered.connect(self.show_about_dialog)
        help_menu.addAction(act_about)

    def _setup_connections(self):
        """Connect signals and slots."""
        self.decisions_parsed.connect(self.on_decisions_loaded)

    def _on_new_deck_clicked(self):
        """Handle New Deck button click."""
        self.deck_tree.create_new_deck_dialog()

    def _on_positions_changed(self):
        """Handle position changes (add/remove/move) from deck tree."""
        has_positions = not self.deck_manager.is_empty
        self.btn_export.setEnabled(has_positions)
        if not has_positions:
            self._set_preview_html(self.welcome_html)

    def _on_deck_structure_changed(self):
        """Handle deck create/rename/delete — save deck names to settings."""
        self.settings.saved_deck_names = self.deck_manager.get_deck_names()

    # -- Anki deck sync --

    @Slot()
    def _sync_decks_from_anki(self):
        """Silently sync deck structure from Anki (startup)."""
        from ankigammon.gui.deck_sync import DeckSyncThread

        self._deck_sync_thread = DeckSyncThread(self.settings.deck_name)
        self._deck_sync_thread.decks_loaded.connect(self._on_anki_decks_loaded)
        self._deck_sync_thread.finished.connect(self._deck_sync_thread.deleteLater)
        self._deck_sync_thread.start()

    @Slot()
    def _sync_decks_from_anki_manual(self):
        """Manually sync deck structure from Anki with user feedback."""
        from ankigammon.gui.deck_sync import DeckSyncThread

        if self._deck_sync_thread and self._deck_sync_thread.isRunning():
            return

        self._deck_sync_thread = DeckSyncThread(self.settings.deck_name)
        self._deck_sync_thread.decks_loaded.connect(self._on_anki_decks_loaded_manual)
        self._deck_sync_thread.sync_failed.connect(self._on_anki_sync_failed_manual)
        self._deck_sync_thread.finished.connect(self._deck_sync_thread.deleteLater)
        self._deck_sync_thread.start()

    @Slot(list)
    def _on_anki_decks_loaded(self, deck_names: list):
        """Handle deck names from silent startup sync."""
        created = self.deck_manager.merge_deck_names(deck_names)
        if created > 0:
            self.deck_tree.rebuild_tree()
            self._on_deck_structure_changed()

    @Slot(list)
    def _on_anki_decks_loaded_manual(self, deck_names: list):
        """Handle deck names from manual sync with user feedback."""
        created = self.deck_manager.merge_deck_names(deck_names)
        if created > 0:
            self.deck_tree.rebuild_tree()
            self._on_deck_structure_changed()
            silent_messagebox.information(
                self, "Deck Sync",
                f"Added {created} new deck(s) from Anki."
            )
        else:
            silent_messagebox.information(
                self, "Deck Sync",
                "Deck tree is already up to date with Anki."
            )

    @Slot(str)
    def _on_anki_sync_failed_manual(self, error_message: str):
        """Handle manual sync failure with user feedback."""
        silent_messagebox.warning(
            self, "Deck Sync Failed",
            f"Could not sync decks from Anki.\n\n{error_message}\n\n"
            "Make sure Anki is running with the AnkiConnect addon installed."
        )

    def _fit_to_screen(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        self.resize(fitted_window_size(self.size(), self.minimumSize(), available.size()))
        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        self.move(frame.topLeft())

    def _restore_window_state(self):
        """Restore window size and position from QSettings."""
        settings = QSettings()

        # Window geometry
        geometry = settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        else:
            self._fit_to_screen()

        # Window state (splitter positions, etc.)
        state = settings.value("window/state")
        if state:
            self.restoreState(state)

    def _create_drop_overlay(self):
        """Create a visual overlay for drag-and-drop feedback."""
        # Make overlay a child of central widget for proper positioning
        self.drop_overlay = QWidget(self.centralWidget())
        self.drop_overlay.setStyleSheet("""
            QWidget {
                background-color: rgba(137, 180, 250, 0.15);
                border: 3px dashed #89b4fa;
                border-radius: 12px;
            }
        """)

        # Create layout for overlay content
        overlay_layout = QVBoxLayout(self.drop_overlay)
        overlay_layout.setAlignment(Qt.AlignCenter)

        # Icon
        icon_label = QLabel()
        icon_label.setPixmap(qta.icon('fa6s.file-import', color='#89b4fa').pixmap(64, 64))
        icon_label.setAlignment(Qt.AlignCenter)
        overlay_layout.addWidget(icon_label)

        # Text
        text_label = QLabel("Drop file to import")
        text_label.setStyleSheet("""
            QLabel {
                color: #89b4fa;
                font-size: 18px;
                font-weight: 600;
                background: transparent;
                border: none;
                padding: 12px;
            }
        """)
        text_label.setAlignment(Qt.AlignCenter)
        overlay_layout.addWidget(text_label)

        # Initially hidden
        self.drop_overlay.hide()
        self.drop_overlay.setAttribute(Qt.WA_TransparentForMouseEvents)  # Don't block mouse events

    def _create_deck_drop_highlight(self):
        """Create a small overlay widget for highlighting deck drop targets.

        Positioned over a specific tree item during file drags.
        Bypasses QSS ::item:hover rules that override setBackground().
        """
        self._deck_highlight = QWidget(self.deck_tree.viewport())
        self._deck_highlight.setStyleSheet("""
            QWidget {
                background-color: rgba(137, 180, 250, 0.25);
                border: 2px solid rgba(137, 180, 250, 0.6);
                border-radius: 4px;
            }
        """)
        self._deck_highlight.hide()
        self._deck_highlight.setAttribute(Qt.WA_TransparentForMouseEvents)

    @Slot()
    def on_add_positions_clicked(self):
        """Handle add positions button click."""
        dialog = InputDialog(self.settings, self)
        dialog.positions_added.connect(self._on_positions_added)

        dialog.exec()

    @Slot(list)
    def _on_positions_added(self, decisions):
        """Handle positions added from input dialog."""
        if not decisions:
            return

        # Add to the currently active deck
        active_deck = self.deck_tree.get_active_deck_name()
        self.deck_manager.add_decisions(decisions, active_deck)
        self.btn_export.setEnabled(True)

        # Rebuild tree to show new positions
        self.deck_tree.rebuild_tree()
        self._show_first_imported(decisions)

    def _set_preview_html(self, html: str):
        """Load HTML into the preview, one load at a time.

        If a load is already in flight, the HTML is queued and applied on
        loadFinished (only the most recent request is kept). Calling
        setHtml mid-load makes QWebEngineView keep compositing the old
        page or paint the new one at a wrong scale.
        """
        if self._preview_load_in_flight:
            self._pending_preview_html = html
            return
        self._preview_load_in_flight = True
        self.preview.setHtml(html)

    def _on_preview_load_finished(self, ok: bool):
        self._preview_load_in_flight = False
        if self._pending_preview_html is not None:
            pending, self._pending_preview_html = self._pending_preview_html, None
            self._set_preview_html(pending)
        else:
            self.preview.update()  # Force repaint to avoid black screen issue

    def _show_first_imported(self, decisions: List[Decision]):
        """Auto-display the first imported position if nothing is shown yet.

        Selecting the position in the deck tree emits position_selected,
        which drives show_decision. Skipped when a position is already
        selected so imports don't yank the user's current view.
        """
        if decisions and self.deck_tree.get_selected_decision() is None:
            self.deck_tree.select_decision(decisions[0])

    def _check_empty_state(self):
        """Update UI state when positions may have changed."""
        if self.deck_manager.is_empty:
            self.btn_export.setEnabled(False)
            self._set_preview_html(self.welcome_html)

    @Slot()
    def on_clear_all_clicked(self):
        """Handle clear all button click."""
        if self.deck_manager.is_empty:
            return

        # Show confirmation dialog
        reply = silent_messagebox.question(
            self,
            "Clear All Positions",
            f"Are you sure you want to clear all {self.deck_manager.total_count} position(s)?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            # Clear all decisions but preserve deck structure
            self.deck_manager.clear_all()
            self.deck_tree.rebuild_tree()
            self.btn_export.setEnabled(False)

            # Show welcome screen
            self._set_preview_html(self.welcome_html)

    @Slot(list)
    def on_decisions_loaded(self, decisions):
        """Handle newly loaded decisions."""
        active_deck = self.deck_tree.get_active_deck_name()
        self.deck_manager.add_decisions(decisions, active_deck)
        self.btn_export.setEnabled(True)

        # Update deck tree
        self.deck_tree.rebuild_tree()
        self._show_first_imported(decisions)

    def show_decision(self, decision: Decision):
        """Display a decision in the preview pane."""
        # Mirror the split-cube variant rendering in CardGenerator.generate_card
        # so the preview matches what the exported Anki card will look like.
        from ankigammon.models import DecisionType, Player, CubeState
        from ankigammon.anki.card_generator import CardGenerator

        position = decision.position
        on_roll = decision.on_roll
        cube_value = decision.cube_value
        cube_owner = decision.cube_owner
        score_x = decision.score_x
        score_o = decision.score_o
        cube_offered = False

        if (
            self.settings.split_cube_decisions
            and decision.decision_type == DecisionType.CUBE_ACTION
            and decision.user_player is not None
        ):
            doubler = decision.on_roll
            responder = Player.X if doubler == Player.O else Player.O
            if decision.user_player == responder:
                # Take card: physically flip the position so the receiver sits
                # at the bottom (the parser had put the doubler there for the
                # standard 5-option card view).
                position = CardGenerator._flip_position_for_pov(position)
                score_x, score_o = score_o, score_x
                on_roll = Player.O if on_roll == Player.X else Player.X
                if cube_owner == CubeState.X_OWNS:
                    cube_owner = CubeState.O_OWNS
                elif cube_owner == CubeState.O_OWNS:
                    cube_owner = CubeState.X_OWNS
                cube_value = decision.cube_value * 2
                cube_offered = True

        svg = self.renderer.render_svg(
            position,
            dice=decision.dice,
            on_roll=on_roll,
            cube_value=cube_value,
            cube_owner=cube_owner,
            score_x=score_x,
            score_o=score_o,
            match_length=decision.match_length,
            score_format=self.settings.score_format,
            cube_offered=cube_offered,
        )

        # Wrap SVG in minimal HTML with dark theme
        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                html, body {{
                    margin: 0;
                    padding: 0;
                    height: 100%;
                    overflow: hidden;
                }}
                body {{
                    padding: 20px;
                    display: flex;
                    justify-content: center;
                    align-items: center;
                    background: linear-gradient(135deg, #1e1e2e 0%, #181825 100%);
                    box-sizing: border-box;
                }}
                svg {{
                    max-width: 100%;
                    max-height: 100%;
                    height: auto;
                    filter: drop-shadow(0 10px 30px rgba(0, 0, 0, 0.5));
                    border-radius: 12px;
                }}
            </style>
        </head>
        <body>
            {svg}
        </body>
        </html>
        """

        self._set_preview_html(html)

    @Slot()
    def on_settings_clicked(self):
        """Handle settings button click."""
        dialog = SettingsDialog(self.settings, self)
        dialog.settings_changed.connect(self.on_settings_changed)
        dialog.exec()

    def _update_export_labels(self):
        """Name the export after where it goes: Anki, or the browser trainer."""
        to_trainer = self.settings.export_method == "trainer"
        self.btn_export.setText("  Send to Trainer" if to_trainer else "  Export to Anki")
        self.act_export.setText("&Send to Trainer..." if to_trainer else "&Export to Anki...")

    @Slot(Settings)
    def on_settings_changed(self, settings: Settings):
        """Handle settings changes."""
        self._update_export_labels()
        # Update renderer with new color scheme and orientation
        scheme = get_scheme(settings.color_scheme)
        if settings.swap_checker_colors:
            scheme = scheme.with_swapped_checkers()
        self.renderer = SVGBoardRenderer(
            color_scheme=scheme,
            orientation=settings.board_orientation
        )

        # Update menu checkmarks if color scheme changed
        for scheme_name, action in self.color_scheme_actions.items():
            action.setChecked(scheme_name == settings.color_scheme)

        # Update swap checkers checkbox
        self.act_swap_checkers.setChecked(settings.swap_checker_colors)

        # Refresh deck tree with new score format
        self.deck_tree.rebuild_tree()

        # Refresh current preview if a decision is displayed
        selected = self.deck_tree.get_selected_decision()
        if selected:
            self.show_decision(selected)

    @Slot()
    def on_export_clicked(self):
        """Handle export button click."""
        if self.deck_manager.is_empty:
            silent_messagebox.warning(
                self,
                "No Positions",
                "Please add positions first"
            )
            return

        grouped = self.deck_manager.get_grouped_decisions()
        dialog = ExportDialog(grouped, self.settings, self)
        dialog.export_succeeded.connect(self.on_export_succeeded)
        dialog.exec()

    @Slot()
    def on_regenerate_clicked(self):
        """Handle regenerate cards menu action."""
        from ankigammon.gui.dialogs.regenerate_dialog import RegenerateDialog
        dialog = RegenerateDialog(self.settings, self)
        dialog.exec()

    @Slot()
    def on_export_succeeded(self):
        """Handle successful export by optionally clearing the positions list."""
        if self.deck_manager.is_empty:
            return

        if not self.settings.clear_positions_after_export:
            return

        # Clear all decisions but preserve deck structure
        self.deck_manager.clear_all()
        self.deck_tree.rebuild_tree()
        self.btn_export.setEnabled(False)

        # Show welcome screen
        self._set_preview_html(self.welcome_html)

    @Slot(str)
    def change_color_scheme(self, scheme: str):
        """Change the color scheme."""
        self.settings.color_scheme = scheme

        # Update checkmarks: uncheck all, then check the selected one
        for scheme_name, action in self.color_scheme_actions.items():
            action.setChecked(scheme_name == scheme)

        self.on_settings_changed(self.settings)

    @Slot(bool)
    def toggle_swap_checker_colors(self, checked: bool):
        """Toggle the swap checker colors setting."""
        self.settings.swap_checker_colors = checked
        self.on_settings_changed(self.settings)

    @Slot()
    def show_website(self):
        """Open the project website."""
        QDesktopServices.openUrl(QUrl("https://ankigammon.com/"))

    @Slot()
    def show_shortcuts_dialog(self):
        """Show keyboard shortcuts reference dialog."""
        dialog = ShortcutsDialog(self)
        dialog.exec()

    @Slot()
    def show_about_dialog(self):
        """Show about dialog."""
        QMessageBox.about(
            self,
            "About AnkiGammon",
            f"""<style>
            a {{ color: #3daee9; text-decoration: none; font-weight: bold; }}
            a:hover {{ text-decoration: underline; }}
            </style>
            <h2>AnkiGammon</h2>
            <p>Version {__version__}</p>
            <p>Convert backgammon position analysis into interactive Anki flashcards.</p>
            <p>Built with PySide6 and Qt.</p>

            <h3>Special Thanks</h3>
            <p>OilSpillDuckling<br>Eran & OpenGammon<br>Orad & Backgammon101<br>HerJe</p>

            <p><a href="https://github.com/Deinonychus999/AnkiGammon">GitHub Repository</a> | <a href="https://ko-fi.com/ankigammon">Donate</a></p>
            """
        )

    def _gnubg_version(self) -> str:
        """First line of "gnubg --version"; the engine build matters."""
        if not self.settings.gnubg_path:
            return '(not configured)'
        try:
            kwargs = {
                'capture_output': True,
                'text': True,
                'encoding': 'utf-8',
                'errors': 'replace',
                'timeout': 15,
                'env': external_subprocess_env(),
            }
            if sys.platform == 'win32':
                kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
            result = subprocess.run(
                [self.settings.gnubg_path, '--version'], **kwargs
            )
            output = (result.stdout or result.stderr or '').strip()
            return output.splitlines()[0] if output else '(no output)'
        except Exception as e:
            return f'(failed to query: {e})'

    @Slot()
    def send_diagnostic_logs(self):
        """Collect diagnostic logs and system info into a ZIP file."""
        import os
        import zipfile
        import platform
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog

        config_dir = Path.home() / ".ankigammon"

        # Ask user where to save the ZIP
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Diagnostic Logs",
            str(Path.home() / "ankigammon-diagnostics.zip"),
            "ZIP Files (*.zip)"
        )

        if not save_path:
            return

        save_path = Path(save_path)

        try:
            with zipfile.ZipFile(str(save_path), 'w', zipfile.ZIP_DEFLATED) as zf:
                # Log files (current + rotated backups)
                for log_name in ["ankigammon.log", "ankigammon.log.1",
                                 "ankigammon.log.2", "ankigammon.log.3"]:
                    log_path = config_dir / log_name
                    if log_path.exists():
                        zf.write(str(log_path), log_name)

                fault_log = config_dir / "faulthandler.log"
                if fault_log.exists():
                    zf.write(str(fault_log), "faulthandler.log")

                # Config file
                config_path = config_dir / "config.json"
                if config_path.exists():
                    zf.write(str(config_path), "config.json")

                # GnuBG debug output if present
                gnubg_debug = config_dir / "debug_gnubg_output.txt"
                if gnubg_debug.exists():
                    zf.write(str(gnubg_debug), "debug_gnubg_output.txt")

                # Engine replies that could not be parsed
                failed_analysis = config_dir / DEBUG_FILENAME
                if failed_analysis.exists():
                    zf.write(str(failed_analysis), DEBUG_FILENAME)

                # System information
                from PySide6 import __version__ as pyside_version

                system_info_lines = [
                    f"AnkiGammon Version: {__version__}",
                    f"Python Version: {sys.version}",
                    f"PySide6 Version: {pyside_version}",
                    f"OS: {platform.system()} {platform.release()} ({platform.version()})",
                    f"Platform: {platform.platform()}",
                    f"Machine: {platform.machine()}",
                    f"Analyzer Type: {self.settings.analyzer_type}",
                    f"GnuBG Path: {self.settings.gnubg_path or '(not configured)'}",
                    f"GnuBG Version: {self._gnubg_version()}",
                    f"XG Path: {self.settings.xg_exe_path or '(not configured)'}",
                    f"XG Analysis Level: {self.settings.xg_analysis_level}",
                    "HedgeHog: " + ("connected" if self.settings.is_hedgehog_available() else "not connected"),
                ]
                zf.writestr("system_info.txt", "\n".join(system_info_lines) + "\n")

            QMessageBox.information(
                self,
                "Diagnostic Logs Saved",
                f"Diagnostic logs saved to:\n{save_path}\n\n"
                "Please send this file to the developer for troubleshooting."
            )

            # Open containing folder
            folder = str(save_path.parent)
            if sys.platform == 'win32':
                os.startfile(folder)
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', folder])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

        except Exception as e:
            QMessageBox.critical(
                self,
                "Error",
                f"Failed to create diagnostic logs:\n{e}"
            )

    def _ensure_played_move_in_candidates(self, decision: Decision, played_move: Move) -> None:
        ensure_played_move_in_candidates(decision, played_move, self.settings.max_moves)

    def _prescan_player_names(self, file_paths: List[str]) -> Tuple[dict, int, List[str]]:
        """
        Read just the headers of every queued match file and collect distinct
        player names with occurrence counts.

        Returns:
            (name_counts, match_file_count, files_without_names) where:
              - name_counts: Dict[name, count] across all match files
              - match_file_count: number of files that need filtering (.xg/.mat/.sgf match)
              - files_without_names: list of paths whose header could not be parsed
        """
        from collections import Counter
        from pathlib import Path
        from ankigammon.parsers.xg_binary_parser import XGBinaryParser
        from ankigammon.parsers.gnubg_match_parser import GNUBGMatchParser
        from ankigammon.parsers.sgf_parser import extract_player_names_from_sgf, is_sgf_position_file
        import logging
        logger = logging.getLogger(__name__)

        name_counts: Counter = Counter()
        match_file_count = 0
        files_without_names: List[str] = []

        for file_path in file_paths:
            ext = Path(file_path).suffix.lower()
            names: Tuple[Optional[str], Optional[str]] = (None, None)
            is_match = False

            try:
                if ext == '.xg':
                    names = XGBinaryParser.extract_player_names(file_path)
                    is_match = True
                elif ext == '.ogxm':
                    from ankigammon.parsers.ogxm_parser import extract_player_names
                    names = extract_player_names(file_path)
                    is_match = True
                elif ext == '.bgf':
                    from ankigammon.parsers.bgf_parser import extract_player_names
                    names = extract_player_names(file_path)
                    is_match = True
                elif ext in ('.mat', '.txt'):
                    names = GNUBGMatchParser.extract_player_names_from_mat(file_path)
                    is_match = True
                elif ext == '.sgf':
                    if not is_sgf_position_file(file_path):
                        names = extract_player_names_from_sgf(file_path)
                        is_match = True
                # .xgp position files: no filtering needed, skip
            except Exception as e:
                logger.warning(f"Pre-scan: could not extract names from {file_path}: {e}")

            if not is_match:
                continue

            match_file_count += 1
            extracted = [n for n in names if n]
            if not extracted:
                files_without_names.append(file_path)
                continue
            for name in extracted:
                name_counts[name] += 1

        return dict(name_counts), match_file_count, files_without_names

    def _configure_batch_options(self, file_paths: List[str]) -> bool:
        """
        Pre-scan player names and show the batch ImportOptionsDialog once.

        Populates self._batch_import_options on success.

        Returns:
            False if the user cancelled the dialog (caller should abort import).
            True otherwise — including the case where no batch dialog was needed
            (e.g. all files are position files).
        """
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            name_counts, match_file_count, _ = self._prescan_player_names(file_paths)
        finally:
            QApplication.restoreOverrideCursor()

        if match_file_count == 0:
            # Only position files queued — no filtering needed.
            return True

        if not name_counts:
            # Match files exist but no headers parsed. Skip the dialog and let
            # the per-file path record each one as skipped via _resolve_player_flags
            # returning (False, False) — keeps the summary the single source of truth.
            self._batch_import_options = {
                'checker_threshold': self.settings.import_checker_error_threshold,
                'cube_threshold': self.settings.import_cube_error_threshold,
                'selected_player_names': [],
            }
            return True

        dialog = ImportOptionsDialog(
            self.settings,
            batch_player_counts=name_counts,
            batch_file_count=match_file_count,
            parent=self
        )
        if not dialog.exec():
            return False

        checker_threshold, cube_threshold, _, _ = dialog.get_options()
        self._batch_import_options = {
            'checker_threshold': checker_threshold,
            'cube_threshold': cube_threshold,
            'selected_player_names': list(self.settings.import_selected_player_names),
        }
        return True

    @staticmethod
    def _resolve_player_flags(
        player1_name: Optional[str],
        player2_name: Optional[str],
        selected_names: list[str]
    ) -> Tuple[bool, bool]:
        """
        Resolve (include_player_x, include_player_o) by name-matching.

        XG/match files use player1 = internal Player.O, player2 = Player.X.
        Returns (False, False) when neither file player is in the selected list,
        which the caller should treat as 'skip this file'.
        """
        selected_lower = {n.strip().lower() for n in selected_names if n}
        p1 = (player1_name or "").strip().lower()
        p2 = (player2_name or "").strip().lower()
        p1_match = bool(p1) and p1 in selected_lower
        p2_match = bool(p2) and p2 in selected_lower
        return p2_match, p1_match

    def _filter_from_options(
        self,
        file_path: str,
        player1_name: Optional[str],
        player2_name: Optional[str],
        opts: dict
    ) -> Optional[Tuple[float, float, bool, bool]]:
        """
        Resolve (checker_threshold, cube_threshold, include_player_x,
        include_player_o) from preset batch or collection options.

        selected_player_names of None keeps both players. Returns None, and
        records the file as skipped, when neither of the file's players is
        selected.
        """
        import logging
        logger = logging.getLogger(__name__)

        names = opts['selected_player_names']
        if names is None:
            include_player_x = include_player_o = True
        else:
            include_player_x, include_player_o = self._resolve_player_flags(
                player1_name, player2_name, names
            )

        if not (include_player_x or include_player_o):
            reason = (
                opts.get('unselected_reason', "neither player was selected in the batch dialog")
                if (player1_name or player2_name)
                else "could not extract player names"
            )
            logger.info(
                f"Skipping {file_path}: {reason}. "
                f"File players: {player1_name!r}, {player2_name!r}; "
                f"selected: {names!r}"
            )
            self._batch_skipped_files.append((file_path, reason))
            return None

        return opts['checker_threshold'], opts['cube_threshold'], include_player_x, include_player_o

    @staticmethod
    def _source_for(
        file_path: str,
        filter_used: Optional[Tuple[float, float, bool, bool]],
        player1_name: Optional[str] = None,
        player2_name: Optional[str] = None
    ) -> CollectionSource:
        """Describe an import so opening the collection can repeat it."""
        path = os.path.abspath(file_path)
        if filter_used is None:
            return CollectionSource(path=path)
        checker_threshold, cube_threshold, include_player_x, include_player_o = filter_used
        players = None
        if not (include_player_x and include_player_o):
            # Player.X is the file's player 2, Player.O its player 1
            chosen = player2_name if include_player_x else player1_name
            players = [chosen] if chosen else []
        return CollectionSource(
            path=path,
            checker_threshold=checker_threshold,
            cube_threshold=cube_threshold,
            players=players,
        )

    def _filter_decisions_by_import_options(
        self,
        decisions: list[Decision],
        checker_threshold: float,
        cube_threshold: float,
        include_player_x: bool,
        include_player_o: bool
    ) -> list[Decision]:
        return filter_decisions(
            decisions, checker_threshold, cube_threshold,
            include_player_x, include_player_o, self.settings.max_moves,
        )

    @staticmethod
    def _needs_engine(path: str) -> bool:
        """Whether importing the file again runs the analysis engine."""
        lower = path.lower()
        if lower.endswith(('.xg', '.xgp', '.ogxm')):
            return False
        if lower.endswith('.bgf'):
            from ankigammon.parsers import bgf_parser
            try:
                return not bgf_parser.has_analysis(bgf_parser.read_bgf(Path(path).read_bytes()))
            except (OSError, ValueError):
                return False
        return True

    def _import_unanalyzed_bgf(
        self, file_path: str, options: Optional[dict], placement: Optional[Dict[str, List[str]]]
    ) -> Tuple[Optional[List[Decision]], Optional[int], Optional[CollectionSource]]:
        """Offer to analyze a BGBlitz match saved without analysis: it goes to
        the engine as a .mat file, and the collection remembers the .bgf.

        Returns (decisions, total_count, source), or (None, None, None).
        """
        import dataclasses
        import shutil
        import tempfile
        from PySide6.QtWidgets import QMessageBox
        from ankigammon.parsers import bgf_parser

        match = bgf_parser.read_bgf(Path(file_path).read_bytes())
        mat_text = bgf_parser.to_mat(match)
        # Reopening a collection analyzes its match files again without asking.
        # Without an engine, _import_match_file offers the set-up instead.
        if placement is None and self.settings.is_engine_available():
            answer = silent_messagebox.question(
                self,
                "No Analysis in File",
                f"{Path(file_path).name} has no analysis.\n\n"
                f"Analyze it with {self.settings.engine_display_name()}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                if self._in_batch_import:
                    self._batch_skipped_files.append((file_path, "no analysis, not analyzed"))
                return None, None, None

        temp_dir = Path(tempfile.mkdtemp(prefix="bgf_import_"))
        try:
            mat_path = temp_dir / f"{Path(file_path).stem}.mat"
            mat_path.write_text(mat_text, encoding="utf-8")
            decisions, total_count, source = self._import_match_file(str(mat_path), options)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
        if decisions is None:
            return None, None, None
        return decisions, total_count, dataclasses.replace(source, path=os.path.abspath(file_path))

    def _import_match_file(self, file_path: str, options: Optional[dict] = None):
        """
        Import match file with analysis via GnuBG.

        Supports both .mat (Jellyfish) and .sgf (Smart Game Format) files.

        Args:
            file_path: Path to match file (.mat or .sgf)
            options: Preset filter options; asks the user when None

        Returns:
            Tuple of (filtered_decisions, total_count, collection_source), or
            (None, None, None) if cancelled/failed
        """
        from PySide6.QtWidgets import QMessageBox, QProgressDialog
        from PySide6.QtCore import Qt
        from ankigammon.gui.dialogs.import_options_dialog import ImportOptionsDialog
        import logging

        logger = logging.getLogger(__name__)

        engine_name = self.settings.engine_display_name()
        if not self.settings.is_engine_available():
            # Only show the dialog once per import batch
            if not self._gnubg_check_shown:
                self._gnubg_check_shown = True
                result = silent_messagebox.question(
                    self,
                    f"{engine_name} Required",
                    f"Match file analysis requires {engine_name}.\n\n"
                    "Would you like to set it up in Settings?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                )
                if result == QMessageBox.StandardButton.Yes:
                    self.on_settings_clicked()
            return None, None, None

        from ankigammon.parsers.gnubg_match_parser import extract_match_player_names
        player1_name, player2_name = extract_match_player_names(file_path)

        # Resolve filter options from preset options or by showing the dialog
        if options is not None:
            filter_used = self._filter_from_options(file_path, player1_name, player2_name, options)
            if filter_used is None:
                # None signals to the caller: don't add to deck, don't count in batch totals
                return None, None, None
            checker_threshold, cube_threshold, include_player_x, include_player_o = filter_used
        else:
            # Single-file import: per-file dialog
            import_dialog = ImportOptionsDialog(
                self.settings,
                player1_name=player1_name,
                player2_name=player2_name,
                parent=self
            )

            if not import_dialog.exec():
                # User cancelled
                return None, None, None

            checker_threshold, cube_threshold, include_player_x, include_player_o = import_dialog.get_options()
            filter_used = (checker_threshold, cube_threshold, include_player_x, include_player_o)

        # Create progress dialog with spinner
        progress = QProgressDialog(
            "Analyzing match...",
            "Cancel",
            0,
            0,
            self
        )
        progress.setWindowTitle("Analyzing Match")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)  # Show immediately
        progress.setMinimumWidth(500)

        # Store results
        self._analysis_results = None

        # Create and configure worker thread
        self._analysis_worker = MatchAnalysisWorker(
            file_path=file_path,
            settings=self.settings,
            checker_threshold=checker_threshold,
            cube_threshold=cube_threshold,
            include_player_x=include_player_x,
            include_player_o=include_player_o,
            filter_func=self._filter_decisions_by_import_options,
            max_moves=self.settings.max_moves
        )

        # Connect signals
        self._analysis_worker.status_message.connect(
            lambda msg: progress.setLabelText(msg)
        )
        self._analysis_worker.finished.connect(
            lambda success, message, decisions, total: self._on_analysis_finished(
                success, message, decisions, total, progress
            )
        )
        progress.canceled.connect(self._analysis_worker.cancel)

        # Start worker
        self._analysis_worker.start()

        # Show progress dialog (blocks until worker emits finished signal or user cancels)
        result = progress.exec()

        # Check if user cancelled
        if progress.wasCanceled() or self._analysis_results is None:
            logger.info("Analysis cancelled by user")
            # Wait for worker to finish cleanup
            if hasattr(self, '_analysis_worker'):
                self._analysis_worker.wait(2000)
            return None, None, None

        decisions, total_count = self._analysis_results
        if decisions is None:
            return None, None, None
        return decisions, total_count, self._source_for(
            file_path, filter_used, player1_name, player2_name
        )

    @Slot(bool, str, list, int, object)
    def _on_analysis_finished(self, success: bool, message: str,
                             decisions: List[Decision], total_count: int,
                             progress_dialog):
        """Handle completion of match analysis worker."""
        from PySide6.QtWidgets import QMessageBox
        import logging

        logger = logging.getLogger(__name__)

        if success:
            logger.info(f"Analysis completed: {len(decisions)} positions filtered from {total_count} total")
            self._analysis_results = (decisions, total_count)
            progress_dialog.accept()
        else:
            # Show error message unless user cancelled
            if message != "Cancelled":
                silent_messagebox.critical(
                    self,
                    "Analysis Failed",
                    message
                )
            self._analysis_results = (None, None)
            progress_dialog.close()

        self._release_analysis_worker()

    def _release_analysis_worker(self) -> None:
        if hasattr(self, '_analysis_worker'):
            worker = self._analysis_worker
            del self._analysis_worker
            self._finishing_workers.append(worker)

            def release():
                self._finishing_workers.remove(worker)
                worker.deleteLater()
            after_threads_stop((worker,), release, self)

    def _collection_dialog_start(self) -> str:
        last = self.settings.last_collection_path
        if last:
            return last
        return str(Path.home() / "AnkiGammon Collection.json")

    @Slot()
    def on_open_collection_clicked(self):
        """Replace the loaded positions with a collection's, re-importing its files."""
        from PySide6.QtWidgets import QFileDialog

        if self._import_in_progress or self._import_queue:
            silent_messagebox.information(
                self, "Import in Progress",
                "Wait for the current import to finish before opening a collection."
            )
            return

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Collection",
            self._collection_dialog_start(),
            "AnkiGammon Collection (*.json);;All Files (*)"
        )
        if not path:
            return

        try:
            collection = load_collection(path)
        except (OSError, ValueError) as e:
            silent_messagebox.critical(
                self, "Open Collection Failed",
                f"Could not read {Path(path).name}:\n\n{e}"
            )
            return

        if collection.position_count == 0:
            silent_messagebox.information(
                self, "Empty Collection", f"{Path(path).name} contains no positions."
            )
            return

        from ankigammon.gui.dialogs.collection_open_dialog import CollectionOpenDialog

        warning = None
        if not self.deck_manager.is_empty:
            warning = (
                f"This replaces the {self.deck_manager.total_count} position(s) "
                "currently in AnkiGammon."
            )
        notes = []
        missing_count = sum(1 for s in collection.files if not os.path.isfile(s.path))
        if missing_count:
            notes.append(f"{missing_count} source file(s) could not be found and will be skipped.")
        if any(self._needs_engine(s.path) for s in collection.files):
            notes.append("Files without analysis are analyzed again by the engine.")
        deck_counts = collection.deck_position_counts()
        dialog = CollectionOpenDialog(Path(path).name, deck_counts, warning, notes, self)
        if not dialog.exec():
            return
        selected = dialog.selected_decks()
        left_out = [d for d in deck_counts if d not in selected]
        self._partial_collection = (path, left_out) if left_out else None
        collection = collection.only_decks(selected)
        missing = {s.path for s in collection.files if not os.path.isfile(s.path)}

        self.settings.last_collection_path = path
        self.deck_manager.clear_all()
        self._import_filters = {}
        self.deck_manager.merge_deck_names(collection.deck_names())
        for deck, decisions in collection.positions.items():
            self.deck_manager.add_decisions(decisions, deck)
        self.deck_tree.rebuild_tree()
        self._on_deck_structure_changed()
        self._on_positions_changed()

        self._gnubg_check_shown = False
        self._in_batch_import = True
        restored = sum(len(decisions) for decisions in collection.positions.values())
        if restored:
            self._batch_notes.append(f"Restored {restored} position(s) not imported from a file.")
        for source in collection.files:
            if source.path in missing:
                self._batch_skipped_files.append((source.path, "file not found"))
                continue
            options = {
                'checker_threshold': (
                    source.checker_threshold if source.checker_threshold is not None
                    else self.settings.import_checker_error_threshold
                ),
                'cube_threshold': (
                    source.cube_threshold if source.cube_threshold is not None
                    else self.settings.import_cube_error_threshold
                ),
                'selected_player_names': source.players,
                'unselected_reason': "neither player is listed in the collection",
            }
            self._import_queue.append(_QueuedImport(source.path, options, source.placement))
        self._process_import_queue()

    @Slot()
    def on_study_in_trainer_clicked(self):
        """Hand the loaded positions straight to the browser trainer on this computer."""
        from ankigammon.gui.dialogs.trainer_handoff_dialog import TrainerHandoffDialog
        from ankigammon.study_pack import build_pack

        decisions = [d for group in self.deck_manager.get_grouped_decisions().values() for d in group]
        pack = build_pack(decisions, self.settings.deck_name.split('::')[-1])
        count = len(pack["positions"])
        if not count:
            silent_messagebox.information(
                self, "Nothing to Study",
                "No analyzed positions are loaded. Import files or add positions first."
            )
            return

        dialog = TrainerHandoffDialog(self, pack, count)
        dialog.exec()
        if dialog.outcome == "save_file":
            self.on_export_pack_clicked()

    @Slot()
    def on_export_pack_clicked(self):
        """Save the loaded positions as a study pack for the browser trainer."""
        from PySide6.QtWidgets import QFileDialog
        from ankigammon.study_pack import write_pack

        decisions = [d for group in self.deck_manager.get_grouped_decisions().values() for d in group]
        if not decisions:
            silent_messagebox.information(
                self, "Nothing to Export",
                "No positions are loaded. Import files or add positions first."
            )
            return

        start_dir = Path(self.settings.last_collection_path).parent if self.settings.last_collection_path else Path.home()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export to Trainer",
            str(start_dir / f"{self.settings.deck_name.split('::')[-1]}.json"),
            "AnkiGammon Study Pack (*.json)"
        )
        if not path:
            return

        try:
            count = write_pack(decisions, Path(path), Path(path).stem)
        except OSError as e:
            silent_messagebox.critical(self, "Export Failed", f"Could not save the study pack:\n\n{e}")
            return

        answer = silent_messagebox.question(
            self, "Study Pack Saved",
            f"Saved {count} position(s) to:\n{path}\n\n"
            "To study them without Anki, open the trainer at ankigammon.com/train and "
            "choose this file. On a phone, send the file to the phone first.\n\n"
            "Open the trainer in your browser now?",
            default_button=QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl("https://ankigammon.com/train/"))

    @Slot()
    def on_save_collection_clicked(self):
        """Save the loaded positions, and the files they were imported from."""
        from PySide6.QtWidgets import QFileDialog

        collection = build_collection(self.deck_manager.get_grouped_decisions(), self._import_filters)
        if collection.position_count == 0:
            silent_messagebox.information(
                self, "Nothing to Save",
                "No positions are loaded. Import files or add positions first.\n\n"
                "The position list is cleared after each export unless you turn off "
                "\"Clear position list after export\" in Settings, so save the "
                "collection before exporting."
            )
            return

        start = self._collection_dialog_start()
        partial = self._partial_collection
        if partial:
            source = Path(partial[0])
            start = str(source.with_name(f"{source.stem} (part){source.suffix}"))
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Collection",
            start,
            "AnkiGammon Collection (*.json)"
        )
        if not path:
            return

        overwrites_source = partial is not None and file_key(path) == file_key(partial[0])
        if overwrites_source:
            left_out = partial[1]
            shown = "\n".join(f"  • {deck}" for deck in left_out[:10])
            if len(left_out) > 10:
                shown += f"\n  …and {len(left_out) - 10} more"
            reply = silent_messagebox.question(
                self, "Overwrite Collection?",
                f"You opened only part of {Path(path).name}. Saving over it removes "
                f"the {len(left_out)} deck(s) you didn't open:\n\n{shown}\n\n"
                "Save over it anyway?"
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        try:
            save_collection(path, collection)
        except OSError as e:
            silent_messagebox.critical(
                self, "Save Collection Failed", f"Could not save the collection:\n\n{e}"
            )
            return

        self.settings.last_collection_path = path
        if overwrites_source:
            self._partial_collection = None
        silent_messagebox.information(
            self, "Collection Saved",
            f"Saved {collection.position_count} position(s) in "
            f"{len(collection.deck_names())} deck(s) to:\n{path}"
        )

    @Slot()
    def on_import_file_clicked(self):
        """Handle import file menu action."""
        from PySide6.QtWidgets import QFileDialog

        # Show file dialog (allow multiple file selection)
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Backgammon File(s)",
            "",
            "All Supported Files (*.xg *.xgp *.ogxm *.bgf *.pos *.mat *.txt *.sgf);;XG Files (*.xg *.xgp);;"
            "HedgeHog Files (*.ogxm);;BGBlitz Files (*.bgf *.pos);;Match Files (*.mat *.txt *.sgf);;All Files (*)"
        )

        if not file_paths:
            return

        # Reset GnuBG check flag for this batch of imports
        self._gnubg_check_shown = False

        # Multi-file selection: pre-scan headers and show a single batch dialog
        # before any file is processed. Single-file imports keep the per-file
        # dialog flow.
        if len(file_paths) > 1:
            self._in_batch_import = True
            if not self._configure_batch_options(file_paths):
                # User cancelled the batch dialog; abort the import entirely
                self._reset_batch_state()
                return

        # Add to import queue and start processing
        self._import_queue.extend(_QueuedImport(p) for p in file_paths)
        self._process_import_queue()

    def dragEnterEvent(self, event):
        """Handle drag enter event - accept if it contains valid files."""
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                if url.isLocalFile():
                    # Don't show overlay here — dragMoveEvent manages it
                    # based on whether cursor is over the tree or not
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragMoveEvent(self, event):
        """Track cursor over deck tree to highlight drop targets."""
        if not event.mimeData().hasUrls():
            event.ignore()
            return

        # Map cursor to the tree viewport coordinates
        global_pos = self.mapToGlobal(event.position().toPoint())
        viewport = self.deck_tree.viewport()
        viewport_pos = viewport.mapFromGlobal(global_pos)
        over_tree = viewport.rect().contains(viewport_pos)

        if over_tree:
            # Cursor is over the deck tree — resolve to a deck item
            item = self.deck_tree.itemAt(viewport_pos)

            target_deck = None
            if isinstance(item, DeckTreeItem):
                target_deck = item
            elif isinstance(item, PositionTreeItem):
                parent = item.parent()
                if isinstance(parent, DeckTreeItem):
                    target_deck = parent

            prev_target = self._file_drag_deck_item
            self._file_drag_deck_item = target_deck

            # Auto-expand: restart timer when hovering over a new collapsed deck
            if target_deck is not prev_target:
                self._drag_expand_timer.stop()
                if (target_deck and not target_deck.isExpanded()
                        and target_deck.childCount() > 0):
                    self._drag_expand_timer.start()

            # Position highlight overlay on the target deck item
            if target_deck:
                rect = self.deck_tree.visualItemRect(target_deck)
                self._deck_highlight.setGeometry(rect)
                self._deck_highlight.show()
                self._deck_highlight.raise_()
            else:
                self._deck_highlight.hide()

            self._hide_drop_overlay()
        else:
            # Cursor is outside the tree — show overlay, hide deck highlight
            self._file_drag_deck_item = None
            self._deck_highlight.hide()
            self._drag_expand_timer.stop()
            self._show_drop_overlay()

        event.acceptProposedAction()

    def _on_drag_expand_timeout(self):
        """Expand the deck item currently being hovered during a file drag."""
        if self._file_drag_deck_item and not self._file_drag_deck_item.isExpanded():
            self._file_drag_deck_item.setExpanded(True)

    def dragLeaveEvent(self, event):
        """Handle drag leave event - hide overlay and clear tree highlight."""
        self._hide_drop_overlay()
        self._deck_highlight.hide()
        self._drag_expand_timer.stop()
        self._file_drag_deck_item = None
        event.accept()

    def dropEvent(self, event):
        """Handle drop event - import the dropped backgammon files."""
        self._hide_drop_overlay()

        import logging
        logger = logging.getLogger(__name__)

        # Capture targeted deck from tree highlight before clearing
        self._deck_highlight.hide()
        self._drag_expand_timer.stop()
        if self._file_drag_deck_item:
            self._import_target_deck = self._file_drag_deck_item.deck_name
            self._file_drag_deck_item = None
            # Auto-create deck if it's a virtual node (hierarchy-only, not in DeckManager)
            if not self.deck_manager.has_deck(self._import_target_deck):
                self.deck_manager.create_deck(self._import_target_deck)
                logger.info(f"Auto-created deck: {self._import_target_deck}")
            logger.info(f"File dropped on deck: {self._import_target_deck}")
        else:
            self._import_target_deck = None
            logger.info("File dropped on window (no deck target)")

        if not event.mimeData().hasUrls():
            event.ignore()
            return

        # Collect file paths to import
        file_paths = []
        urls = event.mimeData().urls()
        for url in urls:
            if url.isLocalFile():
                file_paths.append(url.toLocalFile())

        # Accept the drop event immediately
        event.acceptProposedAction()

        # Reset GnuBG check flag for this batch of imports
        self._gnubg_check_shown = False

        # Multi-file drop: pre-scan headers and show a single batch dialog
        # before any file is processed.
        if len(file_paths) > 1:
            self._in_batch_import = True
            if not self._configure_batch_options(file_paths):
                self._reset_batch_state()
                return

        # Add files to import queue
        self._import_queue.extend(_QueuedImport(p) for p in file_paths)

        # Start processing the queue
        self._process_import_queue()

    def _show_drop_overlay(self):
        """Show the drop overlay with proper sizing."""
        # Resize overlay to cover the entire parent (central widget)
        self.drop_overlay.setGeometry(self.drop_overlay.parentWidget().rect())
        self.drop_overlay.raise_()  # Bring to front
        self.drop_overlay.show()

    def _hide_drop_overlay(self):
        """Hide the drop overlay."""
        self.drop_overlay.hide()

    def _process_import_queue(self):
        """Process files from the import queue sequentially."""
        # If already processing, do nothing
        if self._import_in_progress:
            return

        # If queue is empty, show accumulated batch results and return
        if not self._import_queue:
            self._import_target_deck = None
            self._show_batch_import_results()
            self._reset_batch_state()
            return

        # Mark as in progress
        self._import_in_progress = True

        item = self._import_queue.pop(0)

        # Use QTimer to defer processing to avoid blocking the UI
        # This also ensures the dialog from the previous import has fully closed
        def process_file():
            try:
                self._import_file(item.path, item.options, item.placement)
            finally:
                # Mark as not in progress and process next file
                self._import_in_progress = False
                # Use QTimer to ensure UI updates properly between imports
                QTimer.singleShot(100, self._process_import_queue)

        QTimer.singleShot(0, process_file)

    def _reset_batch_state(self):
        """Clear all batch-import bookkeeping. Called when the queue empties or aborts."""
        self._batch_import_results.clear()
        self._batch_skipped_files.clear()
        self._batch_notes.clear()
        self._batch_import_options = None
        self._in_batch_import = False

    def _show_batch_import_results(self):
        """Show combined success message for batch imports."""
        # If nothing was imported and nothing was skipped, stay silent
        if not (self._batch_import_results or self._batch_skipped_files or self._batch_notes):
            return

        total_positions = sum(self._batch_import_results)
        file_count = len(self._batch_import_results)
        skipped_count = len(self._batch_skipped_files)

        lines = [f"Imported {total_positions} position(s) from {file_count} file(s)."]
        if skipped_count:
            lines.append("")
            lines.append(f"Skipped {skipped_count} file(s):")
            from pathlib import Path
            shown = self._batch_skipped_files[:10]
            for path, reason in shown:
                lines.append(f"  • {Path(path).name} — {reason}")
            if skipped_count > len(shown):
                lines.append(f"  …and {skipped_count - len(shown)} more")
        if self._batch_notes:
            lines.append("")
            lines.extend(self._batch_notes)

        silent_messagebox.information(
            self,
            "Import Successful" if total_positions else "Import Finished",
            "\n".join(lines)
        )

    def _import_file(
        self,
        file_path: str,
        options: Optional[dict] = None,
        placement: Optional[Dict[str, List[str]]] = None
    ):
        """
        Import a file at the given path.
        This is a helper method that can be called from both the menu action
        and the drag-and-drop handler.

        options and placement come from a collection entry: its positions go
        back to their saved decks. Without them the file goes to the drop
        target or active deck, filtered with the batch options or the
        per-file dialog.
        """
        from ankigammon.gui.format_detector import FormatDetector, InputFormat
        from ankigammon.parsers.xg_binary_parser import XGBinaryParser
        import logging

        logger = logging.getLogger(__name__)

        try:
            # Read file
            with open(file_path, 'rb') as f:
                data = f.read()

            # Detect format
            detector = FormatDetector(self.settings)
            result = detector.detect_binary(data, file_path=file_path)

            logger.info(f"Detected format: {result.format}, count: {result.count}")

            if options is None:
                options = self._batch_import_options

            # Parse based on format
            decisions = []
            total_count = 0  # Track total before filtering (for XG binary)
            source = self._source_for(file_path, None)

            unanalyzed_bgf = False
            if result.format == InputFormat.BGF_FILE:
                from ankigammon.parsers import bgf_parser
                unanalyzed_bgf = not bgf_parser.has_analysis(bgf_parser.read_bgf(data))

            if unanalyzed_bgf:
                decisions, total_count, source = self._import_unanalyzed_bgf(file_path, options, placement)
                if decisions is None:
                    return

            elif result.format in (InputFormat.XG_BINARY, InputFormat.OGXM_FILE, InputFormat.BGF_FILE):
                # Analyzed files: parsed directly, then filtered like a match
                if result.format == InputFormat.OGXM_FILE:
                    from ankigammon.parsers import ogxm_parser
                    parse_file = ogxm_parser.parse_ogxm_file
                    extract_player_names = ogxm_parser.extract_player_names
                elif result.format == InputFormat.BGF_FILE:
                    from ankigammon.parsers import bgf_parser
                    parse_file = bgf_parser.parse_bgf_file
                    extract_player_names = bgf_parser.extract_player_names
                else:
                    parse_file = XGBinaryParser.parse_file
                    extract_player_names = XGBinaryParser.extract_player_names
                is_position_file = file_path.lower().endswith('.xgp')

                if is_position_file:
                    # Position files contain a single position - import directly without filtering
                    decisions = parse_file(file_path)
                    total_count = len(decisions)
                    logger.info(f"Imported {len(decisions)} position(s) from .xgp file")
                else:
                    # Match files may contain many positions - need filtering options
                    player1_name, player2_name = extract_player_names(file_path)

                    if options is not None:
                        filter_used = self._filter_from_options(
                            file_path, player1_name, player2_name, options
                        )
                        if filter_used is None:
                            return
                        checker_threshold, cube_threshold, include_player_x, include_player_o = filter_used
                        all_decisions = parse_file(file_path)
                        total_count = len(all_decisions)
                        decisions = self._filter_decisions_by_import_options(
                            all_decisions,
                            checker_threshold,
                            cube_threshold,
                            include_player_x,
                            include_player_o
                        )
                        logger.info(f"Filtered {len(decisions)} positions from {total_count} total (preset options)")
                    else:
                        # Single-file import: per-file dialog
                        import_dialog = ImportOptionsDialog(
                            self.settings,
                            player1_name=player1_name,
                            player2_name=player2_name,
                            parent=self
                        )
                        if import_dialog.exec():
                            filter_used = import_dialog.get_options()
                            checker_threshold, cube_threshold, include_player_x, include_player_o = filter_used
                            all_decisions = parse_file(file_path)
                            total_count = len(all_decisions)
                            decisions = self._filter_decisions_by_import_options(
                                all_decisions,
                                checker_threshold,
                                cube_threshold,
                                include_player_x,
                                include_player_o
                            )
                            logger.info(f"Filtered {len(decisions)} positions from {total_count} total")
                        else:
                            # User cancelled
                            return
                    source = self._source_for(file_path, filter_used, player1_name, player2_name)

            elif result.format == InputFormat.MATCH_FILE or result.format == InputFormat.SGF_FILE:
                # Check if this is an SGF position file (vs a match file)
                is_sgf_position = False
                if result.format == InputFormat.SGF_FILE:
                    from ankigammon.parsers.sgf_parser import is_sgf_position_file
                    is_sgf_position = is_sgf_position_file(file_path)

                if is_sgf_position:
                    # Position files are imported directly without analysis
                    # Analysis happens later when exporting
                    from pathlib import Path
                    from ankigammon.parsers.sgf_parser import SGFParser
                    from ankigammon.models import Decision, DecisionType, Player
                    from ankigammon.utils.gnubg_analyzer import GNUBGAnalyzer
                    import tempfile
                    import subprocess

                    try:
                        # Convert SGF to .mat format using GnuBG (just to get the GNUID position)
                        analyzer = GNUBGAnalyzer(self.settings.gnubg_path, 0)
                        temp_dir = Path(tempfile.mkdtemp(prefix="sgf_import_"))
                        mat_path = temp_dir / "position.mat"

                        # Just load and export the position without analysis
                        gnubg_commands = [
                            f'load match "{Path(file_path).absolute()}"',
                            f'export match text "{mat_path.absolute()}"'
                        ]
                        cmd_file = analyzer._create_command_file_from_list(gnubg_commands)

                        kwargs = {
                            'stdout': subprocess.PIPE,
                            'stderr': subprocess.PIPE,
                            'text': True,
                            'encoding': 'utf-8',
                            'errors': 'replace',
                            'env': external_subprocess_env(),
                        }
                        if sys.platform == 'win32':
                            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW

                        gnubg_result = subprocess.run(
                            [self.settings.gnubg_path, "-t", "-q", "-c", cmd_file],
                            **kwargs,
                            timeout=30
                        )

                        if gnubg_result.returncode != 0:
                            err = (gnubg_result.stderr or "").strip()
                            detail = err if err else f"exit {gnubg_result.returncode}, no output (likely library path issue)"
                            raise RuntimeError(f"GnuBG failed: {detail}")

                        # Parse the exported match file to get position
                        with open(mat_path, 'r', encoding='utf-8', errors='replace') as f:
                            mat_content = f.read()

                        # Extract GNUID from the exported file
                        import re
                        gnuid_match = re.search(r'Position ID:\s+([A-Za-z0-9+/=]+)', mat_content)
                        match_id_match = re.search(r'Match ID\s*:\s+([A-Za-z0-9+/=]+)', mat_content)

                        if not gnuid_match:
                            raise ValueError("Could not extract position from SGF file")

                        from ankigammon.utils.gnuid import parse_gnuid
                        gnuid_str = gnuid_match.group(1)
                        if match_id_match:
                            gnuid_str += ":" + match_id_match.group(1)

                        position, metadata = parse_gnuid(gnuid_str)

                        # Generate XGID for the position. Field 7 polymorphism
                        # (Crawford in match / Jacoby+Beavers in unlimited) is
                        # encapsulated in GameRules.
                        from ankigammon.models import GameRules
                        match_len = metadata.get('match_length', 0)
                        crawford_jacoby = GameRules(
                            match_length=match_len,
                            crawford=metadata.get('crawford', False) if match_len > 0 else False,
                            jacoby=metadata.get('jacoby', False) if match_len == 0 else False,
                            beavers_allowed=metadata.get('beavers_allowed', False) if match_len == 0 else False,
                        ).to_xgid_field()
                        xgid = position.to_xgid(
                            cube_value=metadata.get('cube_value', 1),
                            cube_owner=metadata.get('cube_owner'),
                            dice=metadata.get('dice'),
                            on_roll=metadata.get('on_roll', Player.X),
                            score_x=metadata.get('score_x', 0),
                            score_o=metadata.get('score_o', 0),
                            match_length=match_len,
                            crawford_jacoby=crawford_jacoby,
                        )

                        # Create a decision with no analysis
                        decision = Decision(
                            position=position,
                            on_roll=metadata.get('on_roll', Player.X),
                            dice=metadata.get('dice'),
                            decision_type=DecisionType.CHECKER_PLAY if metadata.get('dice') else DecisionType.CUBE_ACTION,
                            candidate_moves=[],  # No analysis yet
                            score_x=metadata.get('score_x', 0),
                            score_o=metadata.get('score_o', 0),
                            match_length=metadata.get('match_length', 0),
                            cube_value=metadata.get('cube_value', 1),
                            cube_owner=metadata.get('cube_owner'),
                            crawford=metadata.get('crawford', False),
                            xgid=xgid,
                            source_description=f"Position from SGF file '{Path(file_path).name}'"
                        )

                        decisions = [decision]
                        total_count = 1

                        # Cleanup
                        import shutil
                        shutil.rmtree(temp_dir, ignore_errors=True)

                        logger.info(f"Imported 1 position from SGF position file (no analysis)")

                    except Exception as e:
                        logger.error(f"Failed to import SGF position file: {e}", exc_info=True)
                        silent_messagebox.critical(
                            self,
                            "Import Failed",
                            f"Failed to import SGF position file:\n\n{str(e)}"
                        )
                        return
                else:
                    # Import match file with analysis
                    decisions, total_count, source = self._import_match_file(file_path, options)
                    if decisions is None:
                        # User cancelled or error occurred
                        return

            elif result.format == InputFormat.BGBLITZ_POSITION:
                from ankigammon.parsers.bgblitz_pos_parser import parse_position_file
                try:
                    decisions = parse_position_file(file_path)
                except ValueError as e:
                    silent_messagebox.critical(
                        self, "Import Failed", f"Failed to import BGBlitz position file:\n\n{e}"
                    )
                    return
                total_count = len(decisions)

            else:
                silent_messagebox.warning(
                    self,
                    "Unknown Format",
                    "Could not detect file format.\n\n"
                    "Supported formats:\n"
                    "- XG files (.xg, .xgp)\n"
                    "- HedgeHog files (.ogxm)\n"
                    "- BGBlitz files (.bgf, .pos)\n"
                    "- Match files (.mat, .txt)\n"
                    "- SGF files (.sgf)\n"
                    "- Text with XGID/OGID/GNUID position IDs or XG analysis\n\n"
                    f"{result.details}"
                )
                return

            for decision in decisions:
                if decision.source_file is None:
                    decision.source_file = source.path
            self._import_filters[file_key(source.path)] = source

            target_deck = None
            if placement is not None:
                by_deck, unplaced, missing = place_decisions(decisions, placement)
                logger.info(
                    f"{file_path}: {unplaced} position(s) not in the collection left out, "
                    f"{missing} saved position(s) not found"
                )
                if missing:
                    self._batch_notes.append(
                        f"{os.path.basename(file_path)}: {missing} saved position(s) no longer "
                        "found (the file or its analysis may have changed)"
                    )
                for deck, placed in by_deck.items():
                    self.deck_manager.add_decisions(placed, deck)
                decisions = [d for placed in by_deck.values() for d in placed]
            else:
                # Add to target deck (from tree drop) or currently active deck
                target_deck = self._import_target_deck
                active_deck = target_deck or self.deck_tree.get_active_deck_name()
                self.deck_manager.add_decisions(decisions, active_deck)
            self.deck_tree.rebuild_tree()
            # Capture before deck selection below replaces the current item
            had_selection = self.deck_tree.get_selected_decision() is not None
            # Expand and scroll to the target deck so the user sees the result
            if target_deck:
                self.deck_tree._expand_and_select_deck(target_deck)
            # Auto-display the first imported position if nothing was shown yet
            if decisions and not had_selection:
                self.deck_tree.select_decision(decisions[0])
            self.btn_export.setEnabled(True)

            # Show success message (or accumulate for batch)
            from pathlib import Path
            filename = Path(file_path).name

            if self._in_batch_import:
                # Accumulate results across the batch; one combined dialog at the end.
                self._batch_import_results.append(len(decisions))
                logger.info(f"Accumulated import result: {len(decisions)} positions from {file_path}")
            else:
                # Show immediate success message for single-file imports
                filtered_count = len(decisions)
                message = f"Imported {filtered_count} position(s) from {filename}"
                if total_count > filtered_count:
                    message += f"\n(filtered from {total_count} total positions)"

                silent_messagebox.information(
                    self,
                    "Import Successful",
                    message
                )
                logger.info(f"Successfully imported {len(decisions)} positions from {file_path}")

        except FileNotFoundError:
            self._handle_import_error(file_path, "file not found", logger)
        except ValueError as e:
            self._handle_import_error(file_path, f"invalid format: {e}", logger)
        except Exception as e:
            logger.error(f"Failed to import file {file_path}: {e}", exc_info=True)
            self._handle_import_error(file_path, f"import error: {e}", logger)

    def _handle_import_error(self, file_path: str, reason: str, logger):
        """Record or surface an import error depending on batch state.

        In a batch, accumulate so the end-of-batch summary can list it; surface
        immediately for single-file imports where the user expects per-file feedback.
        """
        if self._in_batch_import:
            self._batch_skipped_files.append((file_path, reason))
            logger.warning(f"Skipping {file_path}: {reason}")
        else:
            from pathlib import Path
            silent_messagebox.critical(
                self,
                "Import Failed",
                f"Could not import {Path(file_path).name}:\n{reason}"
            )

    def _check_for_updates_background(self):
        """Check for updates in the background (non-blocking)."""
        from datetime import datetime

        # Check if snoozed
        snooze_until = self.settings.snooze_update_until
        if snooze_until:
            try:
                snooze_time = datetime.fromisoformat(snooze_until)
                if datetime.now() < snooze_time:
                    return  # Still snoozed
            except (ValueError, AttributeError):
                pass

        # Start background check
        self._version_checker_thread = VersionCheckerThread(
            current_version=__version__,
            force_check=False
        )
        self._version_checker_thread.update_available.connect(self._on_update_available)
        self._version_checker_thread.finished.connect(self._version_checker_thread.deleteLater)
        self._version_checker_thread.start()

    @Slot()
    def check_for_updates_manual(self):
        """Manually check for updates (triggered by menu item)."""
        # Show checking dialog
        checking_dialog = CheckingUpdateDialog(self)
        checking_dialog.show()
        QApplication.processEvents()

        # Start version check
        self._version_checker_thread = VersionCheckerThread(
            current_version=__version__,
            force_check=True  # Force check even if recently checked
        )

        def on_check_complete():
            checking_dialog.close()

        def on_check_failed():
            checking_dialog.close()
            failed_dialog = UpdateCheckFailedDialog(self, __version__)
            failed_dialog.exec()

        self._version_checker_thread.update_available.connect(self._on_update_available)
        self._version_checker_thread.check_failed.connect(on_check_failed)
        self._version_checker_thread.check_complete.connect(on_check_complete)
        self._version_checker_thread.finished.connect(lambda: self._on_manual_check_no_update(checking_dialog))
        self._version_checker_thread.finished.connect(self._version_checker_thread.deleteLater)
        self._version_checker_thread.start()

    def _on_manual_check_no_update(self, checking_dialog):
        """Handle manual check when no update is found."""
        # Only show "no update" dialog if update_available or check_failed wasn't emitted
        if not hasattr(self._version_checker_thread, '_update_emitted') and not hasattr(self._version_checker_thread, '_check_failed'):
            checking_dialog.close()
            no_update = NoUpdateDialog(self, __version__)
            no_update.exec()

    @Slot(dict)
    def _on_update_available(self, release_info: dict):
        """Handle update availability notification.

        Args:
            release_info: Release information from GitHub API
        """
        from datetime import datetime

        # Mark that update was emitted (for manual check)
        if self._version_checker_thread:
            self._version_checker_thread._update_emitted = True

        # Show update dialog
        dialog = UpdateDialog(self, release_info, __version__)
        result = dialog.exec()

        # Handle user action
        if dialog.user_action == 'snooze':
            # Snooze for 24 hours
            self.settings.snooze_update_until = dialog.get_snooze_until()
        elif dialog.user_action == 'skip':
            # Skip this version entirely (set snooze to far future)
            self.settings.snooze_update_until = (
                datetime(2099, 1, 1).isoformat()
            )

    def resizeEvent(self, event):
        """Handle window resize - update overlay size."""
        super().resizeEvent(event)
        if hasattr(self, 'drop_overlay') and hasattr(self, 'centralWidget'):
            # Update overlay to match central widget size
            self.drop_overlay.setGeometry(self.drop_overlay.parentWidget().rect())

    def closeEvent(self, event):
        """Save window state and deck structure on close."""
        settings = QSettings()
        settings.setValue("window/geometry", self.saveGeometry())
        settings.setValue("window/state", self.saveState())

        # Persist deck names for next session
        self.settings.saved_deck_names = self.deck_manager.get_deck_names()

        # Stop any background threads before teardown so queued signals
        # cannot fire on receivers that QApplication is about to destroy.
        # The thread C++ objects may already be scheduled for deletion via
        # deleteLater(), so guard each access with RuntimeError.
        for attr in ("_version_checker_thread", "_deck_sync_thread"):
            thread = getattr(self, attr, None)
            if thread is None:
                continue
            try:
                if thread.isRunning():
                    thread.quit()
                    thread.wait(2000)
            except RuntimeError:
                pass

        # Quitting while a cancelled import's engine still runs would destroy
        # its worker mid-run, which aborts the app.
        for worker in [getattr(self, '_analysis_worker', None), *self._finishing_workers]:
            if worker is not None:
                worker.cancel()
                worker.wait()

        event.accept()
