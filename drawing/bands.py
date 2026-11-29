"""Band material carried by a lead.

A lead is a sequence of physical *bands* (segments of tactile tape) joined end
to end.  Each band remembers the lifetime of the material it came from.  When a
segment is spliced the old material on both sides is kept: a band that is cut
through survives as two pieces that still share the same material identity, so
measurements taken on that material stay valid on the surviving pieces, while a
freshly installed band starts with a new identity and carries no measurement.

Coordinates
-----------
Every band piece stores an interval in its material frame as exact fractions,
with absolute physical length ``end - start``.  A lead's total physical length
is the sum of the piece lengths.  Positions shown to people are normalised by
that total, so the whole lead of the version being looked at is always ``1``.
"""

from dataclasses import dataclass
from fractions import Fraction
import re
import uuid

from drawing.nodes import required_text


_FRACTION = re.compile(r'[0-9]+(?:/[0-9]+)?\Z')


@dataclass(frozen=True, order=True)
class Band:
    born: str
    start: Fraction
    end: Fraction

    def __post_init__(self):
        required_text(self.born, '带号')
        if not isinstance(self.start, Fraction) or not isinstance(self.end, Fraction):
            raise ValueError('带长须以精确分数记录')
        if self.start < 0 or self.end <= self.start:
            raise ValueError('带区间须满足 0 ≤ 起点 < 终点')

    @property
    def length(self):
        return self.end - self.start


def fresh_band_id():
    return uuid.uuid4().hex


def make_band(length):
    return Band(fresh_band_id(), Fraction(0), Fraction(length))


def parse_fraction(value, label):
    """Parse an integer or a ``p/q`` fraction with a positive denominator."""
    if not isinstance(value, str):
        raise ValueError(f'{label}须为整数或分数')
    text = value.strip()
    if not text or not text.isascii() or not _FRACTION.match(text):
        raise ValueError(f'{label}须为整数或分数 p/q')
    if '/' in text:
        numerator, denominator = text.split('/', 1)
        if int(denominator) == 0:
            raise ValueError(f'{label}的分母须为正整数')
        return Fraction(int(numerator), int(denominator))
    return Fraction(int(text))


def fraction_text(value):
    value = Fraction(value)
    if value.denominator == 1:
        return str(value.numerator)
    return f'{value.numerator}/{value.denominator}'


def band_to_record(band):
    return {'born': band.born, 'start': fraction_text(band.start), 'end': fraction_text(band.end)}


def band_from_record(record):
    if not isinstance(record, dict):
        raise ValueError('无效的带记录')
    return Band(record.get('born'), parse_fraction(record.get('start'), '带起点'),
                parse_fraction(record.get('end'), '带终点'))


def lead_total(lead):
    return sum((band.length for band in lead.bands), Fraction(0))


def lead_pieces(lead):
    """Return ``((band, physical_start, physical_end), ...), total``."""
    cursor = Fraction(0)
    pieces = []
    for band in lead.bands:
        pieces.append((band, cursor, cursor + band.length))
        cursor += band.length
    return tuple(pieces), cursor


def initial_bands():
    return (make_band(Fraction(1)),)


def splice_bands(lead, start, end, new_length, new_born=None):
    """Replace the normalised ``[start, end)`` of ``lead`` with a fresh band.

    ``new_length`` is measured in the same unit as the pre-splice lead: the
    whole current lead is ``1``.  Existing material on either side is kept,
    splitting a band that is cut through while keeping its material identity.
    """
    if not (0 <= start < end <= 1):
        raise ValueError('切段区间须满足 0 ≤ 起点 < 终点 ≤ 1')
    if new_length <= 0:
        raise ValueError('新带长度须大于零')
    pieces, total = lead_pieces(lead)
    if total <= 0:
        raise ValueError('引线没有可切分的带')
    cut_start = start * total
    cut_end = end * total
    left, right = [], []
    for band, physical_start, physical_end in pieces:
        if physical_end <= cut_start:
            left.append(band)
        elif physical_start >= cut_end:
            right.append(band)
        else:
            if physical_start < cut_start:
                keep = cut_start - physical_start
                left.append(Band(band.born, band.start, band.start + keep))
            if physical_end > cut_end:
                drop = cut_end - physical_start
                right.append(Band(band.born, band.start + drop, band.end))
    new_band = Band(new_born or fresh_band_id(), Fraction(0), Fraction(new_length) * total)
    return tuple(left) + (new_band,) + tuple(right)
