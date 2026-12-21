from datetime import timedelta
from unittest.mock import patch

import requests
from django.test import SimpleTestCase
from django.utils import timezone

from . import sachet

MUMBAI = (19.07, 72.88)
SQUARE = '18.8,72.7 18.8,73.0 19.3,73.0 19.3,72.7 18.8,72.7'


def cap(identifier, hours=3, msg_type='Alert', references='', area='Mumbai districts of Maharashtra'):
    now = timezone.localtime()
    link = f'{sachet.HOST}cap_public_website/FetchPolygonXMLFile?identifier={identifier}'
    info = f'''<cap:info><cap:language>{{lang}}</cap:language><cap:event>Heavy Rain</cap:event>
      <cap:severity>Severe</cap:severity><cap:onset>{(now - timedelta(hours=9)).isoformat()}</cap:onset>
      <cap:expires>{(now + timedelta(hours=hours)).isoformat()}</cap:expires>
      <cap:headline>{{lang}} headline</cap:headline>
      <cap:parameter><cap:valueName>Polygon URL</cap:valueName><cap:value>{link}</cap:value></cap:parameter>
      <cap:area><cap:areaDesc>{area}</cap:areaDesc></cap:area></cap:info>'''
    return f'''<cap:alert xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2">
      <cap:identifier>{identifier}</cap:identifier><cap:status>Actual</cap:status>
      <cap:msgType>{msg_type}</cap:msgType><cap:references>{references}</cap:references>
      {info.format(lang='HI')}{info.format(lang='en-IN')}</cap:alert>'''


class FakeResponse:
    status_code = 200
    headers = {'ETag': '"1"'}

    def __init__(self, text, status_code=200):
        self.content = text.encode()
        self.status_code = status_code


class SachetTests(SimpleTestCase):
    def setUp(self):
        sachet._states.clear()
        sachet._feeds.clear()
        sachet._alerts.clear()
        sachet._status.update(running=False, fetched_at=None, next_at=0.0, ok=False, partial=False,
                              via=None, error=None)
        self.caps = {}
        self.polygon = f'<alert><polygon>{SQUARE}</polygon></alert>'
        self.etags = []
        patcher = patch.object(sachet, '_get', side_effect=self.get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, url, etag=None):
        if 'rss_' in url:
            self.etags.append(etag)
            if etag:
                return FakeResponse('', 304)
            date = timezone.now().strftime('%a, %d %b %Y %H:%M:%S GMT')
            items = ''.join(
                f'<item><link>{sachet.HOST}FetchXMLFile?identifier={key}</link>'
                f'<pubDate>{date}</pubDate></item>' for key in self.caps
            )
            return FakeResponse(f'<rss><channel>{items}</channel></rss>')
        if 'Polygon' in url:
            if self.polygon is None:
                raise requests.ConnectionError('down')
            return FakeResponse(self.polygon)
        return FakeResponse(self.caps[url.split('=')[-1]])

    def ids(self, where=MUMBAI, key='active', places=()):
        return [alert['id'] for alert in sachet.alerts_for(*where, places)[key]]

    def test_only_alerts_covering_the_location(self):
        self.caps = {'1': cap('1')}
        self.assertEqual(sachet.refresh(), ('ndma', False, None))
        self.assertEqual(self.ids(), ['1'])
        self.assertEqual(self.ids((28.61, 77.20), places=['Mumbai']), [])
        self.assertEqual(sachet.alerts_for(*MUMBAI)['active'][0]['headline'], 'en-IN headline')

    def test_expired_cancelled_and_replaced(self):
        self.caps = {
            '1': cap('1', hours=-1),
            '2': cap('2', msg_type='Cancel'),
            '3': cap('3'),
            '4': cap('4', msg_type='Update', references='a@b.in,3,2026-12-21T00:00:00+05:30'),
        }
        sachet.refresh()
        self.assertEqual(self.ids(), ['4'])
        self.assertEqual(self.ids(key='recent', places=['Mumbai']), ['1'])

    def test_name_match_when_polygon_is_missing(self):
        self.caps, self.polygon = {'1': cap('1')}, None
        sachet.refresh()
        self.assertEqual(self.ids(places=['Mumbai']), ['1'])
        self.assertEqual(self.ids(places=['Pune', '']), [])

    def test_etag_is_reused(self):
        self.caps = {'1': cap('1')}
        sachet.refresh()
        sachet.refresh()
        self.assertEqual(self.etags, [None, '"1"'])
        self.assertEqual(self.ids(), ['1'])

    def test_failed_feed_is_reported_and_keeps_old_alerts(self):
        self.caps = {'1': cap('1')}
        sachet._refresh_in_background()
        with patch.object(sachet, '_get', side_effect=requests.ConnectionError):
            sachet._refresh_in_background()
        result = sachet.alerts_for(*MUMBAI)
        self.assertFalse(result['available'])
        self.assertEqual(len(result['active']), 1)

    def test_mirror_is_used_when_ndma_is_unreachable(self):
        now = timezone.localtime()
        payload = {'data': [{
            'id': 'M1', 'sender': 'Uttar-Pradesh-SDMA', 'sent': now.isoformat(), 'status': 'Actual',
            'msgType': 'Update', 'references': ['IMD,OLD,x'], 'source_url': sachet.HOST + 'x',
            'info': [{'language': 'en-IN', 'event': 'Dense Fog', 'severity': 'Severe',
                      'onset': now.isoformat(), 'expires': (now + timedelta(hours=5)).isoformat(),
                      'headline': 'Dense fog', 'areas': [{
                          'areaDesc': '10 districts of Uttar Pradesh',
                          'lgd': {'districts': [{'name': 'Meerut'}]}}]}],
        }]}

        def get(url, etag=None):
            if url != sachet.MIRROR_URL:
                raise requests.exceptions.SSLError('blocked')
            response = FakeResponse('')
            response.json = lambda: payload
            return response

        with patch.object(sachet, '_get', side_effect=get):
            sachet._refresh_in_background()
        meerut = sachet.alerts_for(28.98, 77.7, ['Meerut'], 'Uttar Pradesh')
        self.assertTrue(meerut['available'])
        self.assertEqual((meerut['via'], meerut['error']), ('mirror', 'SSLError'))
        self.assertEqual([len(meerut['active']), meerut['wider']], [1, []])
        lucknow = sachet.alerts_for(26.85, 80.95, ['Lucknow'], 'Uttar Pradesh')
        self.assertEqual((lucknow['scope'], len(lucknow['wider'])), ('state', 1))
        mumbai = sachet.alerts_for(*MUMBAI, ['Mumbai'], 'Maharashtra')
        self.assertEqual((mumbai['active'], mumbai['scope'], len(mumbai['wider'])), ([], 'india', 1))

    def test_endpoint(self):
        with patch.object(sachet, 'ensure_fresh') as ensure_fresh:
            response = self.client.get('/api/disasters/sachet/?lat=19.07&lng=72.88&state=Maharashtra')
            self.assertEqual(response.status_code, 200)
            ensure_fresh.assert_called_once_with('Maharashtra')
            for query in ('', '?lat=x&lng=1', '?lat=nan&lng=1', '?lat=99&lng=1'):
                self.assertEqual(self.client.get('/api/disasters/sachet/' + query).status_code, 400)
