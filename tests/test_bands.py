import json
import re

from inspection.measurements import MeasurementStore
from tests.fixtures import Forms, WorkbenchTest


def intervals(document, marker):
    """Pull every ``[start, end)`` that follows ``marker`` on the page."""
    return [(start, end) for start, end in
            re.findall(re.escape(marker) + r' \[([^,\]]+), ([^)\]]+)\)', document)]


class BandTests(WorkbenchTest):
    def measure(self, drawing, revision, route, step, start, end, source, browser=None):
        browser = browser or self.browser
        reply = browser.post('/measure', {'drawing': drawing, 'revision': revision, 'route': route,
                                          'step': step, 'start': start, 'end': end, 'source': source})
        self.assertEqual(reply.status, 201, reply.body)
        number, = re.findall(r'id="measurement" data-number="(\d+)"', reply.body)
        return int(number), reply

    def splice(self, drawing, base, lead, start, end, length, browser=None):
        browser = browser or self.browser
        return browser.post('/splice', {'drawing': drawing, 'base': base, 'lead': lead,
                                        'start': start, 'end': end, 'length': length})

    def test_round_trip_walkthrough(self):
        self.import_sample('band', 'band-roundtrip.json')

        first, _ = self.measure('band', 1, 'R', 1, '1/8', '3/4', '换带前上午实测')
        crafted = self.splice('band', 1, 'r', '1/4', '1/2', '1/2')
        self.assertEqual(crafted.status, 201, crafted.body)
        self.assertEqual(self.current('band').number, 2)

        page = self.browser.get('/inspect', drawing='band')
        self.assertEqual(intervals(page.body, '覆测'), [('1/10', '1/5'), ('3/5', '4/5'),
                                                       ('1/5', '2/5'), ('4/5', '9/10')])
        self.assertIn(f'原报告 <a href="/measure?number={first}">#{first}</a>', page.body)

        second, _ = self.measure('band', 2, 'R', 1, '1/5', '2/5', '新带左段实测')
        crafted = self.splice('band', 2, 'r', '2/5', '4/5', '1/5')
        self.assertEqual(crafted.status, 201, crafted.body)
        self.assertEqual(self.current('band').number, 3)

        page = self.browser.get('/inspect', drawing='band')
        forward, reverse = page.body.split('<li id="step-2"', 1)
        self.assertEqual(intervals(forward, '覆测'), [('1/8', '1/4'), ('1/4', '1/2')])
        self.assertEqual(intervals(reverse, '覆测'), [('1/2', '3/4'), ('3/4', '7/8')])

        self.restart()
        for number, revision, source in ((first, 1, '换带前上午实测'), (second, 2, '新带左段实测')):
            report = self.browser.get('/measure', number=number)
            self.assertEqual(report.status, 200)
            self.assertIn(f'原图版 {revision}', report.body)
            self.assertIn('路线 R', report.body)
            self.assertIn(source, report.body)

    def test_stale_base_and_pending_junction_return_409_without_new_version(self):
        self.import_sample('band', 'band-roundtrip.json')
        self.edit('band', {'op': 'title', 'title': '更名后'})
        before = self.state('band')
        stale = self.splice('band', 1, 'r', '0', '1/2', '1/4')
        self.assertEqual(stale.status, 409, stale.body)
        self.assertEqual(self.state('band'), before)

        pending = self.merge('band')
        self.assertIsNotNone(pending)
        pending_before = self.state('band')
        refused = self.splice('band', self.current('band').number, 'r', '0', '1/2', '1/4')
        self.assertEqual(refused.status, 409, refused.body)
        self.assertEqual(self.state('band'), pending_before)

    def test_invalid_interval_and_length_return_422_without_new_version(self):
        self.import_sample('band', 'band-roundtrip.json')
        before = self.state('band')
        for start, end, length in [('1/2', '1/2', '1/4'), ('3/4', '1/4', '1/4'),
                                   ('0', '1', '0'), ('-1/4', '1/2', '1/4'), ('1/2', '3/2', '1/4')]:
            with self.subTest(start=start, end=end, length=length):
                reply = self.splice('band', 1, 'r', start, end, length)
                self.assertEqual(reply.status, 422, reply.body)
                self.assertEqual(self.state('band'), before)

    def test_new_band_only_counts_its_own_measurements_and_rebuild_clears(self):
        self.import_sample('band', 'band-roundtrip.json')
        self.measure('band', 1, 'R', 1, '1/8', '3/4', '换带前上午实测')
        self.splice('band', 1, 'r', '1/4', '1/2', '1/2')
        page = self.browser.get('/inspect', drawing='band')
        self.assertEqual(intervals(page.body, '覆测'), [('1/10', '1/5'), ('3/5', '4/5'),
                                                       ('1/5', '2/5'), ('4/5', '9/10')])

        self.edit('band', {'op': 'remove_lead', 'id': 'r'})
        self.edit('band', {'op': 'add_lead', 'id': 'r', 'name': '往返引线', 'start': 'A', 'end': 'X'})
        page = self.browser.get('/inspect', drawing='band')
        self.assertEqual(intervals(page.body, '覆测'), [])
        self.assertEqual(len(intervals(page.body, '欠测')), 2)

    def test_only_walked_steps_accept_measurement(self):
        self.import_sample('side', 'broken-route.json')
        before = self.state('side')
        for route, step in (('walk', 2), ('walk', 0), ('walk', 3), ('nowhere', 1)):
            with self.subTest(route=route, step=step):
                reply = self.browser.post('/measure', {'drawing': 'side', 'revision': 1, 'route': route,
                                                       'step': step, 'start': '0', 'end': '1/2', 'source': '越界'})
                self.assertEqual(reply.status, 422, reply.body)
        with self.db() as db:
            self.assertEqual(MeasurementStore(db).list_for_drawing('side'), ())
