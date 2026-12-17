"""XG comments must land on the decision whose CommentMove/CommentCube points at them."""

import io
from pathlib import Path
from types import SimpleNamespace

from ankigammon.models import DecisionType
from ankigammon.parsers.xg_binary_parser import XGBinaryParser
from ankigammon.thirdparty.xgdatatools import xgimport, xgstruct

SAMPLE = Path(__file__).parent / "data" / "sample_match.xg"


def _rtf(text: str) -> str:
    return "{\\rtf1\\ansi\\ansicpg1252\\deff0\x01\x02\\pard\\fs20 " + text + "\\par\x01\x02}\x01\x02\r"


def _parse_with_comments(monkeypatch, order):
    """Give the n-th MoveEntry of the sample match the comment index order[n].

    The document at that index reads "move n", so each note names the entry it belongs to.
    """
    docs = [None] * len(order)
    for n, idx in enumerate(order):
        docs[idx] = _rtf(f"move {n}")
    comment_bytes = "".join(docs).encode("cp1252")

    original_segments = xgimport.Import.getfilesegment

    def getfilesegment(self):
        yield from original_segments(self)
        yield SimpleNamespace(type=xgimport.Import.Segment.XG_COMMENT, fd=io.BytesIO(comment_bytes))

    original_fromstream = xgstruct.GameFileRecord.fromstream
    seen = {}

    def fromstream(self, stream):
        record = original_fromstream(self, stream)
        if isinstance(record, xgstruct.MoveEntry):
            # The parser reads the game file once per pass; number entries per stream position.
            n = seen.setdefault(stream.tell(), len(seen))
            record["CommentMove"] = order[n] if n < len(order) else -1
        return record

    monkeypatch.setattr(xgimport.Import, "getfilesegment", getfilesegment)
    monkeypatch.setattr(xgstruct.GameFileRecord, "fromstream", fromstream)
    return XGBinaryParser.parse_file(str(SAMPLE))


def test_comments_written_out_of_game_order_stay_on_their_positions(monkeypatch):
    # Comment 0 written after 1-3, and 6-7 after 8-9, as when a player annotates
    # a later move first; the jump from 0 to 4 once made the parser shift every
    # following comment onto the wrong position.
    order = [1, 2, 3, 0, 4, 5, 8, 9, 6, 7, 10]

    decisions = _parse_with_comments(monkeypatch, order)
    notes = [d.note for d in decisions if d.decision_type == DecisionType.CHECKER_PLAY and d.note]

    assert len(notes) >= 8
    numbers = [int(note.split()[1]) for note in notes]
    assert numbers == sorted(set(numbers)), notes
    assert all(note == f"move {n}" for note, n in zip(notes, numbers))
