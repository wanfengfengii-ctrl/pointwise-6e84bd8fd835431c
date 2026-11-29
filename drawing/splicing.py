"""Replace a piece of one lead's band material while keeping everything else."""

from dataclasses import replace

from drawing.bands import splice_bands
from drawing.revisions import build_revision
from drawing.store import Conflict, DrawingStore, transaction
from junctions.history import JunctionStore


def splice_lead(revision, lead_id, start, end, new_length):
    leads = revision.lead_map()
    if lead_id not in leads:
        raise ValueError(f'未知引线 {lead_id}')
    lead = leads[lead_id]
    bands = splice_bands(lead, start, end, new_length)
    leads[lead_id] = replace(lead, bands=bands)
    return build_revision(revision.drawing, revision.number + 1, revision.title,
                          revision.nodes, leads.values(), revision.routes,
                          f'换带 {lead_id}')


def splice_drawing(db, drawing, base, lead_id, start, end, new_length):
    with transaction(db):
        store = DrawingStore(db)
        current = store.current(drawing)
        if base != current.number:
            raise Conflict(f'换带所见版 {base} 已失效，现版为 {current.number}')
        if JunctionStore(db).active_change(drawing) is not None:
            raise Conflict('暂并在办，结清后方可换带')
        revision = splice_lead(current, lead_id, start, end, new_length)
        return store.save_revision(revision, base)
