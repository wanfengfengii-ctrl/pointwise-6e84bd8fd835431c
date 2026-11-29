import json

from drawing.bands import fraction_text, lead_total
from drawing.store import DrawingStore
from inspection.findings import inspect_drawing, observation_label
from inspection.measurements import MeasurementStore, coverage_gaps, project_fragments
from inspection.observations import ObservationStore, applicable_observations
from inspection.routes import route_ends, trace_route
from web.views import form, hidden, input_field, link, number, page, required, select_field, text


def selected_revision(db, fields):
    drawing = required(fields, 'drawing')
    revision = number(fields, 'revision', optional=True)
    drawings = DrawingStore(db)
    return drawings.current(drawing) if revision is None else drawings.get_revision(drawing, revision)


def interval_text(start, end):
    return f'[{fraction_text(start)}, {fraction_text(end)})'


def step_report(revision, step, measurements):
    lead = revision.lead_map().get(step.lead)
    if lead is None:
        return f'<li>第 {step.position} 步 {text(step.lead)}：引线缺失</li>'
    covered = project_fragments(lead, step.entry.side, measurements)
    total = lead_total(lead)
    content = (f'<li id="step-{step.position}"><strong>第 {step.position} 步</strong> '
               f'{text(step.lead)}：{text(step.start)} → {text(step.end)}，'
               f'从端位 {step.entry.side} 进入（整长 {text(fraction_text(total))}）')
    if covered:
        content += '<ul>'
        for fragment in covered:
            content += (f'<li>覆测 {text(interval_text(fragment.start, fragment.end))}，'
                        f'原报告 {link(f"#{fragment.report}", "/measure", number=fragment.report)}，'
                        f'出处 {text(fragment.source)}</li>')
        content += '</ul>'
    gaps = coverage_gaps(covered)
    if gaps:
        listed = '、'.join(text(interval_text(start, end)) for start, end in gaps)
        content += f'<p>欠测 {listed}</p>'
    else:
        content += '<p>全段已测</p>'
    return content + '</li>'


def measure_fields(drawing, revision, route_id, step):
    route = revision.route_map().get(route_id)
    if route is None:
        return ''
    trace = trace_route(revision, route)
    if not (1 <= step <= len(trace.steps)):
        return ''
    walked = trace.steps[step - 1]
    lead = revision.lead_map().get(walked.lead)
    if lead is None:
        return ''
    identity = hidden('drawing', drawing) + hidden('revision', revision.number)
    controls = identity + hidden('route', route_id) + hidden('step', step)
    caption = f'第 {step} 步 {walked.lead}（从端位 {walked.entry.side} 进入）实测'
    controls += input_field('start', '起点（从进入端 0 起）', '0')
    controls += input_field('end', '终点（从进入端 0 起）')
    controls += input_field('source', '实测出处')
    return form('/measure', controls + f'<button>{text(caption)}</button>')


def show_inspection(db, fields, status=200, recorded=None):
    revision = selected_revision(db, fields)
    observations = ObservationStore(db).list_for_drawing(revision.drawing)
    measurements = MeasurementStore(db).list_for_drawing(revision.drawing)
    report = inspect_drawing(revision, observations)
    content = link('打开所阅图版', '/drawing', drawing=revision.drawing, revision=revision.number)
    if recorded is not None:
        content += (f'<p id="measurement" data-number="{recorded.number}">已记录实测 '
                    f'{link(f"#{recorded.number}", "/measure", number=recorded.number)}</p>')
    if not report.traces:
        content += '<p>本版无具名路线。</p>'
    for trace in report.traces:
        reachable = '、'.join(text(item) for item in trace.reachable)
        steps = ''.join(f'<li>{text(step.lead)}: {text(step.start)} → {text(step.end)}</li>'
                        for step in trace.steps)
        content += (f'<section><h2>{text(trace.route.id)} · {text(trace.route.name)}</h2>'
                    f'<p>可达接点 {reachable}</p><ol>{steps}</ol>')
        if trace.steps:
            content += '<h3>实际步次实测</h3><ul>'
            for step in trace.steps:
                content += step_report(revision, step, measurements)
            content += '</ul>'
            for step in trace.steps:
                content += measure_fields(revision.drawing, revision, trace.route.id, step.position)
        content += '</section>'
    findings = ''.join(f'<li>{text(item.text)}</li>' for item in report.findings)
    if findings:
        content += f'<h2>路线与接法问题</h2><ul>{findings}</ul>'
    current_facts = {fact.number for fact in applicable_observations(revision, observations)}
    if observations:
        content += '<h2>核校依据</h2><ul>'
        for fact in observations:
            state = '适用' if fact.number in current_facts else '历史依据'
            content += f'<li>{text(observation_label(fact))}（{state}）</li>'
        content += '</ul>'
    identity = hidden('drawing', revision.drawing) + hidden('revision', revision.number)
    if revision.routes:
        controls = identity + select_field('route', '具名路线', [(route.id, route.name) for route in revision.routes])
        controls += select_field('at', '所核接处', [(node.id, f'{node.id} · {node.name}') for node in revision.nodes])
        content += form('/inspect', controls + '<button>查看线端</button>', method='get')
        if 'route' in fields or 'at' in fields:
            content += observation_fields(revision, identity, required(fields, 'route'), required(fields, 'at'))
    return page('路线核校', content, status)


def observation_fields(revision, identity, route_id, at):
    route = revision.route_map().get(route_id)
    if route is None:
        raise ValueError(f'未知路线 {route_id}')
    ends = route_ends(revision, route, at)
    if len(ends) < 2:
        return '<p>该路线在所选接处少于两个可核线端。</p>'
    options = [(json.dumps([end.lead, end.side], ensure_ascii=False), f'{end.lead}[{end.side}]') for end in ends]
    controls = identity + hidden('route', route_id) + hidden('at', at)
    controls += select_field('left', '第一个线端', options) + select_field('right', '第二个线端', options)
    controls += select_field('relation', '核校关系', [('same', '同接'), ('different', '分接')])
    controls += input_field('source', '核校出处')
    return form('/observe', controls + '<button>记录核校</button>')


def submitted_end(revision, value):
    record = json.loads(value)
    if not isinstance(record, list) or len(record) != 2 or not isinstance(record[0], str):
        raise ValueError('须以引线号和端位选择线端')
    lead = revision.lead_map().get(record[0])
    if lead is None:
        raise ValueError(f'未知引线 {record[0]}')
    return lead.ref(record[1])


def submit_observation(db, fields):
    number(fields, 'revision')
    revision = selected_revision(db, fields)
    fact = ObservationStore(db).record(
        revision, required(fields, 'route'), required(fields, 'at'),
        submitted_end(revision, required(fields, 'left')), submitted_end(revision, required(fields, 'right')),
        required(fields, 'relation'), required(fields, 'source'),
    )
    return show_inspection(db, fields, status=201, recorded=fact)


def submit_measurement(db, fields):
    from drawing.bands import parse_fraction
    revision = selected_revision(db, fields)
    route = required(fields, 'route')
    step = number(fields, 'step')
    start = parse_fraction(fields.get('start'), '实测起点')
    end = parse_fraction(fields.get('end'), '实测终点')
    report = MeasurementStore(db).record(revision, route, step, start, end, required(fields, 'source'))
    return show_inspection(db, {'drawing': revision.drawing, 'revision': str(revision.number)},
                           status=201, recorded=report)


def show_measurement(db, fields):
    requested = number(fields, 'number')
    report = MeasurementStore(db).find(requested)
    if report is None:
        raise LookupError(f'实测报告 #{requested} 不存在')
    content = (f'<article id="measurement" data-number="{report.number}">'
               f'<p>展图 {text(report.drawing)}，原图版 {report.revision}</p>'
               f'<p>路线 {text(report.route)}，第 {report.step} 步，引线 {text(report.lead)}'
               f'（从端位 {report.entry_side} 进入）</p>'
               f'<p>实测区间 {text(interval_text(report.start, report.end))}</p>'
               f'<p>出处 {text(report.source)}</p></article>')
    return page(f'实测报告 #{report.number}', content)
