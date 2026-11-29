"""Field measurements taken along the actual walking steps of a route.

A measurement is submitted against one fixed revision, one route and one
actual step, and is expressed from that step's entry end in units of the whole
lead as it exists in that revision.  Physically the tape is a sequence of
bands; a measurement really covers a piece of *material*, so it is stored as a
set of material fragments keyed by band lifetime.  That is what lets a
measurement survive later splices of the same material while never being
credited to a freshly installed band or to a lead rebuilt under the same
number.
"""

from dataclasses import dataclass
from fractions import Fraction
import json

from drawing.bands import band_from_record, band_to_record, lead_pieces, lead_total, fraction_text
from drawing.nodes import required_text
from drawing.store import transaction
from inspection.routes import trace_route


@dataclass(frozen=True, order=True)
class Measurement:
    number: int
    drawing: str
    revision: int
    route: str
    step: int
    lead: str
    entry_side: int
    start: Fraction
    end: Fraction
    source: str
    fragments: tuple

    def fragment_records(self):
        return [band_to_record(band) for band in self.fragments]


@dataclass(frozen=True, order=True)
class CoveredFragment:
    start: Fraction
    end: Fraction
    report: int
    source: str


class MeasurementStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS measurements (
            id INTEGER PRIMARY KEY, drawing TEXT NOT NULL, revision INTEGER NOT NULL,
            route TEXT NOT NULL, step INTEGER NOT NULL, lead TEXT NOT NULL,
            entry_side INTEGER NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
            source TEXT NOT NULL, fragments TEXT NOT NULL,
            FOREIGN KEY (drawing, revision) REFERENCES drawing_revisions (drawing, number))''')
        self.db.execute('CREATE INDEX IF NOT EXISTS measurements_drawing ON measurements (drawing, id)')

    def record(self, revision, route_id, step, start, end, source):
        required_text(source, '实测出处')
        route = revision.route_map().get(route_id)
        if route is None:
            raise ValueError(f'未知路线 {route_id}')
        trace = trace_route(revision, route)
        if type(step) is not int or step < 1 or step > len(trace.steps):
            raise ValueError(f'路线 {route_id} 没有实际走到的第 {step} 步')
        walked = trace.steps[step - 1]
        lead = revision.lead_map()[walked.lead]
        fragments = material_fragments(lead, walked.entry.side, start, end)
        with transaction(self.db):
            cursor = self.db.execute('''INSERT INTO measurements
                (drawing, revision, route, step, lead, entry_side, start, end, source, fragments)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', (
                revision.drawing, revision.number, route_id, step, walked.lead, walked.entry.side,
                fraction_text(start), fraction_text(end), source,
                json.dumps([band_to_record(band) for band in fragments]),
            ))
        return Measurement(cursor.lastrowid, revision.drawing, revision.number, route_id, step,
                           walked.lead, walked.entry.side, start, end, source, fragments)

    def find(self, number):
        row = self.db.execute('''SELECT id, drawing, revision, route, step, lead, entry_side,
            start, end, source, fragments FROM measurements WHERE id = ?''', (number,)).fetchone()
        if row is None:
            return None
        return self._measurement(row)

    def list_for_drawing(self, drawing):
        rows = self.db.execute('''SELECT id, drawing, revision, route, step, lead, entry_side,
            start, end, source, fragments FROM measurements WHERE drawing = ? ORDER BY id''', (drawing,))
        return tuple(self._measurement(row) for row in rows)

    def _measurement(self, row):
        number, drawing, revision, route, step, lead, entry_side, start, end, source, fragments = row
        return Measurement(number, drawing, revision, route, step, lead, entry_side,
                           Fraction(start), Fraction(end), source,
                           tuple(band_from_record(item) for item in json.loads(fragments)))


def material_fragments(lead, entry_side, start, end):
    """Map an entry-frame interval to ``(born, material_start, material_end)``."""
    if not (0 <= start < end <= 1):
        raise ValueError('实测区间须满足 0 ≤ 起点 < 终点 ≤ 1')
    total = lead_total(lead)
    if total <= 0:
        raise ValueError('引线没有可实测的带')
    low, high = (start, end) if entry_side == 0 else (1 - end, 1 - start)
    physical_low, physical_high = low * total, high * total
    pieces, _ = lead_pieces(lead)
    fragments = []
    for band, piece_start, piece_end in pieces:
        low_cut = max(physical_low, piece_start)
        high_cut = min(physical_high, piece_end)
        if low_cut < high_cut:
            fragments.append((band.born,
                              band.start + (low_cut - piece_start),
                              band.start + (high_cut - piece_start)))
    return band_fragments(fragments)


def band_fragments(fragments):
    from drawing.bands import Band
    return tuple(Band(born, start, end) for born, start, end in fragments)


def project_fragments(lead, entry_side, measurements):
    """Return measured fragments of ``lead`` in this step's entry frame."""
    total = lead_total(lead)
    if total <= 0:
        return ()
    pieces, _ = lead_pieces(lead)
    covered = []
    for measurement in measurements:
        for fragment in measurement.fragments:
            for band, piece_start, piece_end in pieces:
                if band.born != fragment.born:
                    continue
                material_low = max(fragment.start, band.start)
                material_high = min(fragment.end, band.end)
                if material_low >= material_high:
                    continue
                physical_low = piece_start + (material_low - band.start)
                physical_high = piece_start + (material_high - band.start)
                low, high = physical_low / total, physical_high / total
                if entry_side == 0:
                    start, end = low, high
                else:
                    start, end = 1 - high, 1 - low
                covered.append(CoveredFragment(start, end, measurement.number, measurement.source))
    return tuple(sorted(covered))


def coverage_gaps(fragments):
    """Merge measured fragments and return the uncovered ``[start, end)`` runs."""
    if not fragments:
        return ((Fraction(0), Fraction(1)),)
    ordered = sorted((fragment.start, fragment.end) for fragment in fragments)
    gaps = []
    cursor = Fraction(0)
    for start, end in ordered:
        if start > cursor:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < 1:
        gaps.append((cursor, Fraction(1)))
    return tuple(gaps)
