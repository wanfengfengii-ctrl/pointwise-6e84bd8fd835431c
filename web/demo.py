from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from drawing.store import DrawingStore
from junctions.history import JunctionStore, assignment_to_record
from specimens.archive import SampleArchive
from web.proofing import open_proof


SAMPLES_DIR = Path(__file__).resolve().parent.parent / 'samples'


def connection_pairs(assignment):
    return {f'{endpoint.lead}[{endpoint.side}]': node for endpoint, node in assignment}


def run_demo(initialize, connect, dispatch):
    with TemporaryDirectory(prefix='tactile-demo-') as folder:
        path = Path(folder) / 'gallery.sqlite3'
        initialize(path)
        drawing = 'gallery'
        with closing(connect(path)) as db:
            store = DrawingStore(db)

            def post(endpoint, **fields):
                result = dispatch(db, 'POST', endpoint, dict(fields, drawing=drawing))
                if result.status != 201:
                    raise RuntimeError(f'{endpoint} 未完成，HTTP {result.status}')
                return result

            def edit(command):
                return post('/edit', base=str(store.current(drawing).number), command=json.dumps(command))

            post('/merge', base='1', left='A', right='B', junction='J', name='试排接处')
            edit({'op': 'add_lead', 'id': 'p', 'name': '新引线 p', 'start': 'J', 'end': 'X'})
            edit({'op': 'add_lead', 'id': 'q', 'name': '新引线 q', 'start': 'J', 'end': 'Y'})
            edit({'op': 'put_route', 'id': 'p-q', 'name': '新引线校核', 'start': 'X', 'leads': ['p', 'q']})
            post('/observe', revision=str(store.current(drawing).number), route='p-q', at='J',
                 left='["p",0]', right='["q",0]', relation='different', source='上午触读检查')
            change = JunctionStore(db).active_change(drawing)
            proof, receipt = open_proof(db, drawing, change.number)
            expected = [{'p[0]': 'A', 'q[0]': 'B'}, {'p[0]': 'B', 'q[0]': 'A'}]
            actual = [connection_pairs(choice) for choice in proof.options]
            if actual != expected:
                raise RuntimeError(f'校样候选与手算不符 {actual}')
            post('/confirm', change=str(change.number), proof=str(receipt.number), mode='issue',
                 choice=json.dumps(assignment_to_record(proof.options[1])))
            archive = SampleArchive(db)
            sample_number, = archive.numbers_for_drawing(drawing)
            official = store.current(drawing).lead_map()
            if (official['p'].start, official['q'].start) != ('B', 'A'):
                raise RuntimeError('现图未采用第二套接法')
            edit({'op': 'title', 'title': '下午工作图'})
        initialize(path)
        with closing(connect(path)) as db:
            sample = SampleArchive(db).find(sample_number)
            print_page = dispatch(db, 'GET', '/sample', {'number': str(sample_number)})
            downstream = connection_pairs(sample.confirmation.choice)
            if downstream != expected[1] or print_page.status != 200 or '下午工作图' in print_page.body:
                raise RuntimeError('重开后试样未返回签发原件')
            evidence = {'case_id': 'v4', 'input': {'ends': ['p[0]', 'q[0]'], 'destinations': ['A', 'B'],
                                                   'relation': 'different', 'selected': 2},
                        'expected': expected, 'actual': actual, 'downstream_expected': expected[1],
                        'downstream_actual': downstream,
                        'code_paths': ['junctions/proposals.py', 'junctions/confirmation.py', 'specimens/archive.py'],
                        'oracle': '两个线端分别试 A/ B，手算排除 A/A 与 B/B；试样须采用第二套。'}
            print(f'试样 #{sample.number}，{sample.revision.title}，p[0] 接 B，q[0] 接 A。')
            print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, separators=(',', ':')))
            band_evidence = run_band_demo(dispatch, db)
            print('POINTWISE_BANDS ' + json.dumps(band_evidence, ensure_ascii=False, separators=(',', ':')))


def run_band_demo(dispatch, db):
    """Splice a lead twice and show the surviving measured pieces per step."""
    from drawing.bands import fraction_text
    from inspection.measurements import MeasurementStore, coverage_gaps, project_fragments
    from inspection.routes import trace_route

    drawing = 'band'
    document = (SAMPLES_DIR / 'band-roundtrip.json').read_text(encoding='utf-8')
    imported = dispatch(db, 'POST', '/import', {'drawing': drawing, 'document': document})
    if imported.status != 201:
        raise RuntimeError(f'导入往返样图失败 HTTP {imported.status}')

    def post(path, **fields):
        result = dispatch(db, 'POST', path, dict(fields, drawing=drawing))
        if result.status != 201:
            raise RuntimeError(f'{path} 未完成，HTTP {result.status}')
        return result

    def measured(revision, step, start, end, source):
        post('/measure', revision=str(revision), route='R', step=str(step), start=start, end=end, source=source)
        rows = MeasurementStore(db).list_for_drawing(drawing)
        return rows[-1].number

    first = measured(1, 1, '1/8', '3/4', '换带前上午实测')
    post('/splice', base='1', lead='r', start='1/4', end='1/2', length='1/2')
    second = measured(2, 1, '1/5', '2/5', '新带左段实测')
    post('/splice', base='2', lead='r', start='2/5', end='4/5', length='1/5')

    revision = DrawingStore(db).current(drawing)
    measurements = MeasurementStore(db).list_for_drawing(drawing)
    trace = trace_route(revision, revision.route_map()['R'])
    steps = []
    for step in trace.steps:
        lead = revision.lead_map()[step.lead]
        covered = project_fragments(lead, step.entry.side, measurements)
        steps.append({'step': step.position, 'entry_side': step.entry.side,
                      'covered': [[fraction_text(f.start), fraction_text(f.end), f.report] for f in covered],
                      'gaps': [[fraction_text(a), fraction_text(b)] for a, b in coverage_gaps(covered)]})
    expected = [{'step': 1, 'entry_side': 0,
                 'covered': [['1/8', '1/4', first], ['1/4', '1/2', second]],
                 'gaps': [['0', '1/8'], ['1/2', '1']]},
                {'step': 2, 'entry_side': 1,
                 'covered': [['1/2', '3/4', second], ['3/4', '7/8', first]],
                 'gaps': [['0', '1/2'], ['7/8', '1']]}]
    if steps != expected:
        raise RuntimeError(f'换带后往返覆盖与手算不符 {steps}')
    for number in (first, second):
        if dispatch(db, 'GET', '/measure', {'number': str(number)}).status != 200:
            raise RuntimeError('按报告号重开后取不回实测')
    print(f'往返换带：第 3 版正向覆测 {expected[0]["covered"]}，回向覆测 {expected[1]["covered"]}。')
    return {'case_id': 'band-roundtrip', 'input': {'drawing': drawing, 'route': 'R', 'splices': 2},
            'expected': expected, 'actual': steps,
            'code_paths': ['drawing/bands.py', 'drawing/splicing.py', 'inspection/measurements.py'],
            'oracle': '按材料身份投影旧测，新带只认本身实测；往返两步各自从进入端起算。'}
