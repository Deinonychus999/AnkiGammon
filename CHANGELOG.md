# Changelog

## [1.21.0] - 2026-12-18

### Added
- Decks can be dragged in the deck tree. Drop a deck on another deck's row to make it a subdeck, between two decks to reorder it (a line shows where it will land, and moving sideways picks how deep), or on empty space to make it a top-level deck. Its subdecks and positions come along. Your deck order is kept the next time you open AnkiGammon.

### Changed
- The Move to Deck menu lists decks in the same order and nesting as the deck tree.
- Dragging positions now outlines the deck they will land in.

### Fixed
- Renaming a deck now takes its subdecks with it, instead of leaving them under the old name.

## [1.20.1] - 2026-12-17

### Fixed
- Comments written in eXtreme Gammon now appear on the positions they were written for. When positions in a match were annotated out of order, comments could land on other positions, appear twice, or go missing. Matches imported that way are worth importing again.

## [1.20.0] - 2026-11-04

### Added
- BGBlitz match files (.bgf) open directly with BGBlitz's analysis, using the same mistake filter as XG match files. Match equities show as normalized equity, as BGBlitz shows them, and comments written in BGBlitz come along as notes.
- Position files (.pos), as BGBlitz and JellyFish save them, open too. The position is analyzed by your engine when you export it.

### Fixed
- Analyzing a match with GnuBG no longer fails when a player's name has accented or other non-English characters.

## [1.19.1] - 2026-10-22

### Changed
- Saved analysis now keeps the engine's answers rather than the finished tables. A later fix to how score matrices or cube comparisons are worked out or drawn reaches your cards the next time you regenerate them, without analyzing again. Tables saved by 1.19.0 are made once more.
- If HedgeHog refuses part way through a score matrix, the analyses it already answered are kept, so trying again only pays for the rest.
- The HedgeHog allowance warning before an export no longer counts analyses that are already saved.

## [1.19.0] - 2026-10-22

### Added
- Score matrices, move score matrices and cube-position comparisons are now saved on your computer once they are made. Regenerating cards, changing the theme, or exporting the same positions again reuses them instead of analyzing again, so HedgeHog allowance is only spent the first time. Cards made before this version get their tables saved the next time you regenerate or export them. Settings shows how many tables are saved and has a Clear button.

## [1.18.1] - 2026-10-06

### Fixed
- When HedgeHog analyzes a .mat or .sgf match file, ticking only your own name imports your mistakes. Before, it imported your opponent's, so matches imported that way with one player ticked are worth importing again.

## [1.18.0] - 2026-10-06

### Added
- File → Open Collection lists the collection's decks, all ticked: untick the ones you don't want to open. After opening only some, Save Collection suggests a new file name and warns before saving over the original.

### Changed
- When a score matrix, move score matrix or cube-position comparison that your settings ask for can't be made (the connection to HedgeHog drops, or an engine fails on a position), the export or regenerate stops before that card instead of writing it without the table. Every card written before it is complete. Press Export to try again, and Send to Anki picks up where it stopped; if one position keeps failing, "Export Without Missing Tables" finishes the rest and lists the cards missing a table. An exhausted HedgeHog free allowance still finishes without the tables, as the warning before the export says.

### Fixed
- Cancelling an export, a regenerate or a match import no longer crashes AnkiGammon, and Esc in those windows now cancels the work instead of closing the window while it carries on in the background.
- When HedgeHog answers "Too many requests", an export stops there with HedgeHog's message. Before, it went on and replaced cards in Anki with versions that had lost their score matrices.
- Quitting right after cancelling a match import no longer crashes, and cancelling before the engine has started stops it.
- A failed move score matrix is listed in the export summary like the other tables.

## [1.17.3] - 2026-09-30

### Fixed
- Score matrices show the right errors when not doubling is correct (No double/Take, Too good/Take and Too good/Pass): the first number is the doubler's error and the second the taker's, as in double cells. Before, a Too good/Pass cell could read 38/122 instead of 122/160, and Too good/Take showed 0 for doubling. The trainer at [ankigammon.com/train](https://ankigammon.com/train/) shows the corrected numbers for packs from this version on.
- HedgeHog analysis keeps one connection open instead of opening a new one for every request, and retries a status check the network dropped, so a single slow connection no longer stops a whole analysis.

## [1.17.2] - 2026-09-28

### Fixed
- Connecting HedgeHog works in the Linux AppImage on Fedora and other distributions that keep their certificates somewhere other than Ubuntu does; before, it stopped with "certificate verify failed".
- On KDE with Wayland, links from the Linux AppImage open in your browser; 1.17.1 fixed this on X11 only.
- On first launch the window fits the screen, so on smaller laptop screens its bottom no longer runs off the edge.

## [1.17.1] - 2026-09-28

### Fixed
- The Linux AppImage's page in the [AppImage catalog](https://appimage.github.io/AnkiGammon/) shows AnkiGammon's own description and screenshots.

## [1.17.0] - 2026-09-28

### Added
- Notes written on a move or a cube decision in HedgeHog come along in .ogxm files and appear on the back of the card, like comments from eXtreme Gammon.

### Fixed
- In the Linux AppImage, links open in your browser again on desktops with a newer Qt than the one AnkiGammon bundles, such as Fedora KDE. Before, HedgeHog's Connect, the trainer, update downloads and the About links did nothing there.
- Links in the release notes of the update dialog open in your browser, and are easy to read on the dark background.

## [1.16.0] - 2026-09-27

### Added
- HedgeHog as a third analysis engine, next to GNU Backgammon and eXtreme Gammon. [HedgeHog](https://hedgehog-bg.com) analyzes on its own servers with your HedgeHog account: pick it under Settings → Analysis Engine, click Connect and approve AnkiGammon in your browser. It analyzes positions, match files, score matrices and the other card-back tables, and every analysis counts toward your own HedgeHog plan; on the free plan, AnkiGammon asks before an export would need more analyses than you have left today.
- HedgeHog .ogxm files open directly, with the same mistake filter as XG match files.
- The browser version at [ankigammon.com/app](https://ankigammon.com/app/) analyzes too, with HedgeHog: open a .mat, .sgf or .txt match or paste XGID, GNU BG or OGID positions, and turn on score matrices in HedgeHog's settings. It also opens .ogxm files.
- The Linux AppImage can update itself with AppImageUpdate, and lists its details in AppImage catalogs.

### Fixed
- OGID positions with White to move are read the right way round; before, the player on roll and the board were swapped.

## [1.15.0] - 2026-09-26

### Added
- A third export method, Trainer (browser): Send to Trainer runs the same analysis as an Anki export, including the score matrix, move score matrix and cube-position comparison, and hands the positions to the [trainer](https://ankigammon.com/train/), which shows those tables on the answer. Choose it under Settings → Default Export Method.

## [1.14.0] - 2026-09-25

### Added
- File → Study in Trainer opens the [trainer](https://ankigammon.com/train/) in your browser and hands it the loaded positions directly, with no file to save and pick. It works in Chrome, Edge and Firefox; the first time, allow the browser to reach devices on your local network. Safari can't connect, so AnkiGammon offers to save the file instead.

### Changed
- New logo: a small deck of cards topped by a die, on the app icon, the startup screen and the website.

### Fixed
- In the browser version, pasting XG text without analysis while a file was open no longer breaks exporting the positions still on screen.

## [1.13.0] - 2026-09-25

### Added
- Study without Anki: the new trainer at [ankigammon.com/train](https://ankigammon.com/train/) runs in the browser on a computer or phone, with no account. It asks for the best move or cube action, shows the analysis, grades your answer and schedules reviews with FSRS, the same scheduler modern Anki uses. It works offline once added to your Home Screen.
- File → Export to Trainer saves the loaded positions as a study pack to open in the trainer. The trainer also opens AnkiGammon .apkg decks and the community decks.

## [1.12.0] - 2026-09-25

### Added
- The browser version at [ankigammon.com/app](https://ankigammon.com/app/) can send cards straight to Anki running on your computer through AnkiConnect, in Chrome, Edge and Firefox. Like the desktop export, sending again updates the cards instead of duplicating them. It also loads faster on a first visit.

### Fixed
- Card text follows Anki's theme colors directly, instead of relying on a fallback newer Anki versions no longer guarantee. Existing cards pick this up the next time you export or re-import them.
- The hint under the multiple-choice options is easier to read in light mode.

## [1.11.0] - 2026-09-25

### Added
- AnkiGammon also runs in your browser at [ankigammon.com/app](https://ankigammon.com/app/), with nothing to install: drop an eXtreme Gammon .xg or .xgp file or paste XG analysis, pick the mistakes, preview the cards and download an .apkg deck. It makes the same cards as the desktop app, but has no analysis engine, so position IDs and .mat files still need the desktop app.

### Fixed
- Help → Send Diagnostic Logs now includes the crash log.
- Installing with `pip install ankigammon` now includes the bundled Kazaross XG2 match equity table, which match equity lookups need.

## [1.10.0] - 2026-09-23

### Added
- Collection files: File → Save Collection saves the loaded positions and their decks, and File → Open Collection rebuilds them later. Positions from XG files are re-imported from the file, so new rollouts are picked up and existing cards are updated on export.
- The deck tree keeps decks expanded or collapsed as you left them across imports, and has buttons to expand or collapse all decks.

### Fixed
- Re-rendering cards with Regenerate no longer drops the "Rollout" and ply labels from the move analysis.

## [1.9.0] - 2026-09-12

### Added
- Match cube cards show the same position as an unlimited game under the score matrix, with a click to switch the Jacoby rule.

### Fixed
- The move analysis by score tooltip no longer calls its Neutral column an unlimited game.
- eXtreme Gammon no longer logs a false "analysis may not have started" warning when a position finishes quickly.

## [1.8.4] - 2026-09-07

### Fixed
- Exporting a card that already carried its analysis could leave eXtreme Gammon running afterwards when a score matrix was built for it.
- The regenerate progress log now counts positions from 1 instead of showing "0/5".

## [1.8.3] - 2026-09-07

### Added
- Regenerate can be limited to cards that are missing a score matrix or cube comparison.

### Fixed
- A regenerate whose table fails to rebuild no longer replaces the card's existing table with nothing. The card is left as it was and the summary says so.
- If eXtreme Gammon exits partway through a run, it is relaunched and the position retried, instead of every remaining card losing its score matrix.
- Closing a position after analysis no longer answers Yes to eXtreme Gammon's "Save Game?" prompt, which could leave a save dialog in the way of the next analysis.
- Analyzing when a position failed to load into eXtreme Gammon now fails within seconds and the position is imported again, instead of waiting ten minutes for an analysis that never started.
- Importing a position right after eXtreme Gammon starts could lose the first characters of the file path in its Open dialog; the path is now re-entered until it reads back correctly.
- A selected radio button no longer turns into a rounded square, and checkboxes now show a check mark.

## [1.8.2] - 2026-09-06

### Fixed
- Cube cards analyzed with eXtreme Gammon always had the correct answer as option A.
- Regenerating cards no longer starts a second copy of eXtreme Gammon and leaves it running.
- A score matrix that fails to build is now reported instead of the card quietly losing its table.
- eXtreme Gammon's version is now read from the program itself rather than its window title, which could be read too early and send menu commands astray.
- An eXtreme Gammon file dialog timeout now reports what XG was showing, so it can be diagnosed.

## [1.8.1] - 2026-08-23

### Fixed
- Regenerating cards no longer deletes the notes you wrote on them.
- Comments on positions eXtreme Gammon has not analyzed are no longer lost when you paste them in. Only positions XG had already analyzed kept their comment.
- A note that mentions another position by XGID no longer disappears.
- eXtreme Gammon 2 no longer stays running in the background once AnkiGammon is done with it. One you opened yourself is left alone.
- An eXtreme Gammon custom level named after a built-in one (a custom "Deep") could never be selected, so analysis quietly ran at the built-in level. It is no longer offered, and Settings tells you to rename it.
- Match-play positions can now be analyzed with GnuBG set to show equity as MWC. Checker plays failed outright, and cube decisions produced cards whose equities were really MWC percentages (45.85 in place of -0.4585). Unlimited games were unaffected.
- When GnuBG returns nothing usable, the error now quotes what GnuBG actually said.
- A position ID that cannot be parsed now says why, and valid IDs pasted alongside bad ones are still imported.
- Create Bug Report now includes the GnuBG version and the engine's reply for any position that failed to analyze.

## [1.8.0] - 2026-08-23

### Added
- Cube score matrix cells can now show the real No-Double and Double/Take equities instead of the two error costs; click the small label under the matrix title, or any cell, to switch the whole matrix.

### Fixed
- Exporting a position where the roll has no legal play (dancing against a closed board) no longer fails with "Analysis failed: No moves found in gnubg output for checker_play"; GnuBG-analyzed positions now show "Cannot move", matching eXtreme Gammon.
- A position that still cannot be analyzed is now skipped with a warning instead of cancelling the export of every other position in the batch.
- GnuBG is now asked for English output, so an installation set to another language no longer risks unparseable analysis.

## [1.7.0] - 2026-07-08

### Added
- Optional analysis of each checker play across all three cube positions (centered, yours, opponent's); when the best move differs, the card back shows a collapsible comparison. Off by default.

### Improved
- On wide screens (1200px+) the card back now places the answer, notes, and analysis beside the board instead of stacking everything below it.
- The first imported position is shown automatically instead of staying on the welcome screen.
- Move score matrix moves are color-coded by error severity (green/yellow/red) to match the Top Moves table.

### Fixed
- Yellow and red analysis-table rows are now readable in Anki's light mode.
- Checkers on the bar are now clearly visible in every board theme.
- The move score matrix's Neutral column no longer ignores the position's cube ownership.
- The board preview no longer appears stale or zoomed in right after an import.

## [1.6.2] - 2026-05-15

### Added
- Custom analysis profiles defined in eXtreme Gammon 2 now appear in the level dropdown alongside the built-in levels.

### Improved
- Score matrix dialog now handles unlimited (money) games and caps the matrix size to keep large matches usable.
- Windows release zips are now named `ankigammon-windows-<version>.zip`, so successive downloads no longer pile up as `ankigammon-windows(1).zip`, `(2).zip`, etc. in your Downloads folder.

### Fixed
- Crawford flag is no longer carried over into individual score matrix cells, which could distort cube equity for those cells.

## [1.6.1] - 2026-05-11

### Fixed
- GnuBG detection now works in the Linux AppImage build. The AppImage's bundled library path was leaking into the GnuBG subprocess, causing the validator to report "Not GNU Backgammon" and SGF imports to fail silently (most visibly affecting Fedora users).
- GnuBG validation now shows a clearer error message when the executable fails to launch (previously it always reported "Not GNU Backgammon", even for unrelated launch failures).

## [1.6.0] - 2026-05-10

### Added
- Optional setting to split cube decisions into two focused cards — one for the doubler (should you double?) and one for the receiver (take or pass?). Applies only when importing positions filtered to a single player.
- Batch import options dialog for configuring multi-file imports in one step

### Improved
- Lower-tier candidate moves are now kept and tagged with their analysis level instead of being discarded, giving a fuller picture of the analysis
- Anki subdecks now always sync from a deck named `AnkiGammon` (the deck name setting was removed)

### Fixed
- Windows Qt6Core fast-fail crash on startup
- Trailing free-text notes are now captured from XG analysis exports
- Score in the card metadata now matches the board orientation (bottom player's score shown first)

## [1.5.0] - 2026-04-28

### Added
- **eXtreme Gammon (XG) as an analysis engine** alongside GNU Backgammon (Windows only)
  - **⚠ Experimental — likely to fail on setups different from those tested. Fall back to GNU Backgammon if it doesn't work and send diagnostic logs (Help → Send Diagnostic Logs).**
  - Supports eXtreme Gammon 2.10 and 2.19 with auto-detected menu commands
  - Works on non-English Windows (German, French, Spanish, Japanese, Greek, Russian)
- **Deck tree** for organizing positions into named decks with drag-and-drop support
  - Sync deck structure from Anki via AnkiConnect (automatic on startup, manual via File menu or right-click)
  - Drop files directly onto a deck in the tree to import into that deck
- Color-coded analysis table rows: yellow for minor errors, red for blunders
- Cubeless and doubled cubeless equity for XG text and binary parsing
- "Send Diagnostic Logs" button in the Help menu and persistent debug logging to `~/.ankigammon/ankigammon.log`

### Improved
- Faster startup with a native splash screen
- Card regeneration is decoupled from analysis, so existing rollouts are preserved when changing card settings
- Pip count is always shown on the back card, regardless of the show_pip_count setting
- Number of moves shown on the back card is now independent of MCQ mode
- APKG and AnkiConnect export errors include the failing position for easier troubleshooting
- Anki model renamed from "XG Backgammon Decision" to "AnkiGammon"
- File dialog confirmation more robust across Windows versions and locales
- Faster score matrix export by reusing the analysis engine
- Cancelling analysis/export now terminates immediately instead of waiting for timeout
- Version number is now shown in the main window title bar
- Reduced minimum size of the Add Positions dialog

### Fixed
- AnkiConnect no longer creates duplicate cards after the note type is renamed.
  - **If you already have duplicates from an earlier beta:** in Anki's Browse window, search `"note:AnkiGammon" prop:reps=0`, verify the results are unstudied duplicates of cards you already have under `"note:XG Backgammon Decision"`, then select all and delete. Your reviewed cards under the legacy note type will be updated in place by future re-exports.
- Distinct XGIDs are no longer silently deduplicated on Anki import
- .xgp imports no longer mix screening-ply and rollout candidates within the same analysis
- .xgp move imports no longer create a spurious cube card alongside the checker card
- XG binary bear-off parsing now handles excess pip values correctly
- Notes from source files are no longer lost when importing multiple files at once
- .mat file import correctly detects "point match" format and tolerates text headers
- XG position import uses a temp file instead of the clipboard, preventing interference with copy/paste
- XG automation correctly imports .txt and other non-native file formats (e.g. from Backgammon Studio)
- Startup dialogs in XG no longer block automated analysis
- Headless XG automation works reliably on Windows 11
- File dialog path corruption in XG automation
- Board preview scaling in the Add Positions dialog
- XGP comments are extracted correctly when the comment index exceeds the embedded RTF document count

## [1.3.0] - 2026-01-31

### Added
- Regenerate all existing cards in Anki with current settings (File → Regenerate Cards in Anki)
- Cubeless equity display for moves and cube decisions

### Fixed
- "Too good to double" MCQ now marks wrong answers correctly and shows correct equities

### Improved
- Re-exporting positions no longer creates duplicates; existing cards are updated instead
- Score matrix row count now respects max MCQ options setting

## [1.2.0] - 2026-01-26

### Added
- Move score matrix showing best moves across different match scores
- XGID copy button on card back for easy position sharing
- Option to display match scores as "absolute" or "away" format
- Option to show original position on card back
- XGID field in Anki notes for position-based sorting and searching

### Improved
- Clear error message when GNU Backgammon is not configured for export analysis

## [1.1.7] - 2026-01-25

### Fixed
- GNU Backgammon parser now correctly extracts winning probabilities and identifies played moves in cube decisions
- Cube action display now handles "too good to double" scenarios correctly
- Board elements (bearoff trays, bar checkers, pip counts) now flip correctly when changing board perspective

### Changed
- "Money games" renamed to "unlimited games" for clarity

## [1.1.6] - 2026-01-13

### Added
- Monochrome color scheme for a clean, minimalist board appearance
- Option to swap checker colors (play as the other side)
- Option to keep positions in the list after export

### Fixed
- Match import now works when GNU Backgammon uses MWC output mode
- Winning chances circles now display correct colors based on board perspective
- Linux AppImage compatibility with modern distributions

### Improved
- Error display now matches XG convention: signed values for cube actions, negative for checker plays
- Analysis table highlights the move that was actually played
- Export dialog shows "Done" button after successful export for better workflow

## [1.1.5] - 2025-12-02

### Added
- Option to split checker and cube decisions into separate subdecks
- Random board orientation option
- Option to toggle pip count display on cards

### Fixed
- Score and cube owner display now correct across all position formats
- AnkiDroid cards now auto-flip correctly after answering
- Clockwise board orientation now positions cube and bearoff correctly
- Linux AppImage missing dependency
- Unanalyzed XGP files can now be imported

### Improved
- Flashcard layout on mobile devices

## [1.1.4] - 2025-11-23

### Added
- Move preview option in settings to view checker movements before submitting answers on flashcards

## [1.1.3] - 2025-11-22

### Added
- XGP position files can now be imported (supports multiple files at once)
- SGF position files (without game records) can now be imported

### Improved
- Score matrix generation can now be cancelled more reliably during export
- GNU Backgammon validation in the settings dialog doesn't make sound anymore

### Fixed
- Winning chances table now displays correctly for cube decisions at all analysis depths

## [1.1.2] - 2025-11-21

### Fixed
- GNU Backgammon analysis now works correctly for users with European locale settings (comma decimal separators)

## [1.1.1] - 2025-11-20

### Added
- Score matrix now supports redouble positions in match play

### Improved
- GNU Backgammon can now analyze longer matches at high ply levels without timing out
- GNU Backgammon no longer plays sounds during analysis

### Fixed
- Score matrix now uses correct cube ownership, matching the main analysis equity values
- Player names with spaces now import correctly from match files

## [1.1.0] - 2025-11-15

### Added
- Comments and notes from XG text files or pasted XG analyzed position text are now automatically imported
- Cards now display source information (position format, analysis depth, and source file)

### Improved
- Pip counts now display in larger, more readable font on board diagrams
- Position list automatically clears after successful export to keep workspace tidy

### Fixed
- XG binary file imports no longer fail when temporary rollout files are present
- XG text exports from European locale systems now import correctly (comma decimal separators)

## [1.0.10] - 2025-11-10

### Added
- Tips & Shortcuts dialog in Help menu to improve feature discoverability

### Improved
- Disabled system beep sounds in message dialogs for better user experience

## [1.0.9] - 2025-11-10

### Improved
- Import dialog now supports separate error thresholds for checker play and cube decisions

### Fixed
- Windows executable no longer spawns multiple instances during score matrix generation

## [1.0.8] - 2025-11-09

### Improved
- Update dialog now renders release notes with markdown formatting for better readability
- Update notifications now show cumulative changelogs from all missed versions instead of just the latest
- Update check cache duration reduced from 24 hours to 6 hours for faster update discovery

### Fixed
- Release date in update dialog now displays in local timezone instead of UTC

## [1.0.7] - 2025-11-09

### Fixed
- XGID cube position encoding to correctly handle perspective changes
- GNUBG parser Double vs Redouble terminology

## [1.0.6] - 2025-11-09

### Added
- Automatic update notifications to alert users when new versions are available
- Manual update check via Help menu
- Update notification caching to avoid excessive GitHub API calls
- Direct download links for platform-specific installers in update dialog

## [1.0.5] - 2025-11-09

### Fixed
- UnboundLocalError when generating card backs for certain decision types
- Score matrix generation now correctly handles redouble positions
- Score matrix styling improvements for better readability

## [1.0.4] - 2025-11-08

### Improved
- Import dialog now remembers player selection by name across multiple file imports
- Cube action analysis table on flashcards now uses cleaner "Action" column header
- Card back layout simplified by removing redundant rank column from cube decisions

### Fixed
- Layout shift issue in import dialog during player selection

## [1.0.3] - 2025-11-04

### Improved
- Multi-file import process for better handling of batch imports
- Linux build configuration now targets Ubuntu 22.04 for better compatibility

## [1.0.2] - 2025-11-03

### Fixed
- Linux missing dependencies in AppImage
- XG binary parser now correctly handles hit markers in move notation
- Improved accuracy of move notation for positions with intermediate hits

### Changed
- Migrated test suite from unittest to pytest
- Enhanced XG binary parser move notation conversion algorithm

### Removed
- Removed unused BeautifulSoup4 and lxml dependencies to reduce package size

## [1.0.1] - 2025-11-02

### Added
- SGF (Smart Game Format) file import support for backgammon positions
- Match file import support (.mat format and plain text match files)
- Player name extraction from match file headers
- Import options dialog for filtering positions by player and decision type
- Winning chances extraction from GNU Backgammon cube analysis
- Score matrix display on cube decision flashcards
- Match analysis progress feedback in GUI

### Improved
- File import responsiveness with background processing
- XG binary parser now extracts cube decisions and winning probabilities
- XGID generation for score matrix position encoding
- Format detection for multiple file types (XG, MAT, SGF, plain text)
- Main window button layout for better workflow
- Card generation with enhanced metadata display


## [1.0.0] - 2025-10-31

### Added
- Initial release
- Windows, macOS, and Linux executable support
- XG text parser with XGID and OGID support
- Interactive flashcard generation
- AnkiConnect and APKG export options
- GUI with position preview and card customization
- 6 color schemes for board rendering
