"""
Official alerts from NDMA's SACHET feed (CAP 1.2), matched to one location.

The feed is refreshed on a background thread and kept in memory. Requests only read
that memory, so a slow NDMA server never holds up SOS or alert polling.

NDMA refuses or drops connections from some hosting providers. When its feed cannot be
loaded, the same alerts are read from a public JSON mirror instead.
"""
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

HOST = 'https://sachet.ndma.gov.in/'
RSS_URL = HOST + 'cap_public_website/rss/rss_{}.xml'
MIRROR_URL = 'https://india-disaster-alerts-api.vercel.app/v1/alerts/active'
# States whose feed name is simply the lower-case state name. The all-India feed covers the rest.
STATE_FEEDS = {
    'assam', 'bihar', 'chhattisgarh', 'delhi', 'goa', 'gujarat', 'haryana', 'jharkhand',
    'karnataka', 'kerala', 'maharashtra', 'manipur', 'meghalaya', 'mizoram', 'nagaland',
    'odisha', 'punjab', 'rajasthan', 'sikkim', 'telangana', 'tripura', 'uttarakhand',
}
REFRESH_SECONDS = 180
RETRY_SECONDS = 30
STALE_SECONDS = 1800
HISTORY = timedelta(days=30)
TIMEOUT = (4, 12)
MAX_WIDER_ALERTS = 20
WORKERS = 6
MAX_RING_POINTS = 2000
SEVERITY_ORDER = {'Extreme': 0, 'Severe': 1, 'Moderate': 2, 'Minor': 3}

_lock = threading.Lock()
_states = set()
_feeds = {}  # url -> {'etag', 'items'}
_alerts = {}  # CAP link -> parsed alert
_status = {'running': False, 'fetched_at': None, 'next_at': 0.0, 'ok': False, 'partial': False,
           'via': None, 'error': None}


# --- XML parsing -----------------------------------------------------------

def _name(element):
    return element.tag.rsplit('}', 1)[-1]


def _children(element, name):
    return [child for child in element if _name(child) == name]


def _text(element, name):
    for child in _children(element, name):
        return (child.text or '').strip()
    return ''


def _time(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def parse_rss(content):
    """Return [(CAP link, published datetime)] for every item in a feed."""
    items = []
    for item in ET.fromstring(content).iter('item'):
        link = _text(item, 'link')
        if not link.startswith(HOST):
            continue
        try:
            published = parsedate_to_datetime(_text(item, 'pubDate'))
            if timezone.is_naive(published):
                published = timezone.make_aware(published)
        except (TypeError, ValueError):
            published = timezone.now()
        items.append((link, published))
    return items


def parse_polygons(content):
    """CAP polygons are 'lat,lon lat,lon ...'. Very dense borders are thinned out."""
    rings = []
    for element in ET.fromstring(content).iter():
        if _name(element) != 'polygon' or not element.text:
            continue
        points = [
            (float(lat), float(lon))
            for lat, lon in (pair.split(',')[:2] for pair in element.text.split())
        ]
        if len(points) >= 3:
            rings.append(points[::len(points) // MAX_RING_POINTS + 1])
    return rings


def parse_mirror(payload):
    """Return {CAP link: alert} from the mirror, in the same shape as parse_cap()."""
    alerts = {}
    for item in payload['data']:
        infos = item.get('info') or []
        if not infos:
            continue
        info = next((i for i in infos if i.get('language', '').lower().startswith('en')), infos[0])
        areas = info.get('areas') or []
        districts = [
            district['name']
            for area in areas for district in (area.get('lgd') or {}).get('districts') or []
        ]
        starts = _time(info.get('onset') or info.get('effective') or item['sent']) or timezone.now()
        alerts[item['source_url']] = {
            'id': item['id'],
            'status': item.get('status', ''),
            'type': item.get('msgType', ''),
            'replaces': [ref.split(',')[1] for ref in item.get('references') or [] if ',' in ref],
            'event': info.get('event') or 'Alert',
            'severity': info.get('severity') or 'Unknown',
            'urgency': info.get('urgency') or '',
            'headline': info.get('headline') or '',
            'description': info.get('description') or '',
            'instruction': info.get('instruction') or '',
            'area': ', '.join(area.get('areaDesc') or '' for area in areas),
            'issued_by': item.get('sender') or '',
            'starts_at': starts,
            'expires_at': _time(info.get('expires') or '') or starts + timedelta(hours=24),
            'districts': ', '.join(districts),
            'polygon_url': '',
            'polygons': [],
        }
    return alerts


def parse_cap(content, published):
    root = ET.fromstring(content)
    infos = _children(root, 'info')
    if not infos:
        return None
    info = next((i for i in infos if _text(i, 'language').lower().startswith('en')), infos[0])
    areas = _children(info, 'area')
    polygon_url = ''
    for element in info.iter():
        if _name(element) == 'parameter' and 'polygon' in _text(element, 'valueName').lower():
            polygon_url = _text(element, 'value')
    starts = _time(_text(info, 'onset')) or _time(_text(info, 'effective')) or published
    return {
        'id': _text(root, 'identifier'),
        'status': _text(root, 'status'),
        'type': _text(root, 'msgType'),
        'replaces': re.findall(r'[^\s,]+,([^\s,]+),[^\s,]+', _text(root, 'references')),
        'event': _text(info, 'event') or 'Alert',
        'severity': _text(info, 'severity') or 'Unknown',
        'urgency': _text(info, 'urgency'),
        'headline': _text(info, 'headline'),
        'description': _text(info, 'description'),
        'instruction': _text(info, 'instruction'),
        'area': ', '.join(filter(None, (_text(a, 'areaDesc') for a in areas))),
        'issued_by': _text(info, 'senderName') or _text(root, 'sender'),
        'starts_at': starts,
        'expires_at': _time(_text(info, 'expires')) or starts + timedelta(hours=24),
        'districts': '',
        'polygon_url': polygon_url if polygon_url.startswith(HOST) else '',
        'polygons': parse_polygons(content),
    }


# --- Location matching -----------------------------------------------------

def _in_ring(lat, lon, ring):
    inside = False
    lat2, lon2 = ring[-1]
    for lat1, lon1 in ring:
        if (lat1 > lat) != (lat2 > lat) and (
            lon < (lon2 - lon1) * (lat - lat1) / (lat2 - lat1) + lon1
        ):
            inside = not inside
        lat2, lon2 = lat1, lon1
    return inside


def covers(alert, lat, lon, places):
    """The official danger zone decides. District names are used only when it is missing."""
    if alert['polygons']:
        return any(_in_ring(lat, lon, ring) for ring in alert['polygons'])
    return mentions(alert, places)


def mentions(alert, places):
    text = f"{alert['area']} {alert['districts']} {alert['headline']}".lower()
    return any(re.search(rf'\b{re.escape(place)}\b', text) for place in places)


# --- Refreshing ------------------------------------------------------------

def _get(url, etag=None):
    headers = {'User-Agent': 'RESQ-Disaster-App/1.0'}
    if etag:
        headers['If-None-Match'] = etag
    response = requests.get(url, headers=headers, timeout=TIMEOUT)
    response.raise_for_status()
    return response


def _load_feed(name):
    url = RSS_URL.format(name)
    cached = _feeds.get(url, {})
    response = _get(url, cached.get('etag'))
    if response.status_code != 304:
        cached = {'etag': response.headers.get('ETag'), 'items': parse_rss(response.content)}
        _feeds[url] = cached
    return cached['items']


def _load_alert(link, published):
    alert = _alerts.get(link) or parse_cap(_get(link).content, published)
    if alert is None:
        return
    # District names still match when a polygon is missing, and it is tried again next time
    if alert['polygon_url'] and not alert['polygons'] and alert['expires_at'] > timezone.now():
        try:
            alert['polygons'] = parse_polygons(_get(alert['polygon_url']).content)
        except (requests.RequestException, ET.ParseError, ValueError) as error:
            logger.warning('SACHET polygon failed for %s: %s', alert['id'], error)
    _alerts[link] = alert


def _refresh_from_mirror():
    alerts = parse_mirror(_get(MIRROR_URL).json())
    _alerts.update(alerts)
    for link in set(_alerts) - set(alerts):
        _alerts.pop(link, None)


def _refresh_from_ndma():
    """The all-India feed must load; state feeds are extra. Returns True if alerts are missing."""
    wanted = dict(_load_feed('india'))
    for state in sorted(_states):
        try:
            wanted.update(_load_feed(state))
        except (requests.RequestException, ET.ParseError) as error:
            logger.warning('SACHET feed for %s failed: %s', state, error)

    cutoff = timezone.now() - HISTORY
    wanted = {link: published for link, published in wanted.items() if published >= cutoff}
    for link in set(_alerts) - set(wanted):
        _alerts.pop(link, None)

    partial = False
    newest_first = sorted(wanted.items(), key=lambda item: item[1], reverse=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        jobs = [pool.submit(_load_alert, *item) for item in newest_first]
        for job in as_completed(jobs):
            try:
                job.result()
            except (requests.RequestException, ET.ParseError, ValueError) as error:
                logger.warning('SACHET alert failed: %s', error)
                partial = True
    if wanted and not _alerts:
        raise requests.ConnectionError('No SACHET alert could be loaded')
    return partial


def refresh():
    """Update the in-memory alerts. Returns (source used, partial, NDMA error if any)."""
    try:
        return 'ndma', _refresh_from_ndma(), None
    except (requests.RequestException, ET.ParseError) as error:
        logger.warning('NDMA feed failed, using the mirror: %s', error)
        _refresh_from_mirror()
        return 'mirror', False, type(error).__name__


def _refresh_in_background():
    ok = partial = False
    via = error = None
    try:
        via, partial, error = refresh()
        ok = True
    except Exception as failure:
        error = type(failure).__name__
        logger.exception('SACHET refresh failed')
    with _lock:
        _status.update(
            running=False,
            ok=ok,
            partial=partial,
            error=error,
            next_at=time.monotonic() + (REFRESH_SECONDS if ok and not partial else RETRY_SECONDS),
        )
        if ok:
            _status.update(fetched_at=timezone.now(), via=via)


def ensure_fresh(state=''):
    """Start a refresh when the data is old, without waiting for it."""
    state = state.strip().lower()
    with _lock:
        new_state = state in STATE_FEEDS and state not in _states
        if new_state:
            _states.add(state)
        if _status['running'] or (time.monotonic() < _status['next_at'] and not new_state):
            return
        _status['running'] = True
    threading.Thread(target=_refresh_in_background, name='sachet', daemon=True).start()


# --- Reading ---------------------------------------------------------------

PUBLIC_FIELDS = (
    'id', 'event', 'severity', 'urgency', 'headline', 'description', 'instruction',
    'area', 'issued_by', 'starts_at', 'expires_at',
)


def _widen(alerts, state):
    """Alerts for the state, or for all of India when the state has none either."""
    in_state = [alert for alert in alerts if state and mentions(alert, [state])]
    return ('state', in_state) if in_state else ('india', alerts)


def alerts_for(lat, lon, places=(), state=''):
    """Alerts covering one point: current or upcoming ones, plus a few that have ended.
    When nothing is active there, 'wider' holds alerts from the state or all of India.
    """
    now = timezone.now()
    places = [place.strip().lower() for place in places if len(place.strip()) >= 3]
    alerts = list(_alerts.copy().values())
    replaced = {ref for alert in alerts for ref in alert['replaces']}
    valid = [
        alert for alert in alerts
        if alert['status'] == 'Actual'
        and alert['type'] != 'Cancel'
        and alert['id'] not in replaced
    ]
    matching = [alert for alert in valid if covers(alert, lat, lon, places)]

    def public(alert):
        return {field: alert[field] for field in PUBLIC_FIELDS}

    def current(items):
        return sorted(
            (alert for alert in items if alert['expires_at'] > now),
            key=lambda alert: (SEVERITY_ORDER.get(alert['severity'], 4), alert['starts_at']),
        )

    active, scope, wider = current(matching), 'local', []
    if not active and getattr(settings, 'SACHET_WIDEN_AREA', True):
        scope, wider = _widen(current(valid), state.strip().lower())
    ended = sorted(
        (alert for alert in matching if alert['expires_at'] <= now),
        key=lambda alert: alert['expires_at'],
        reverse=True,
    )
    fetched_at = _status['fetched_at']
    fresh = fetched_at is not None and (now - fetched_at).total_seconds() < STALE_SECONDS
    return {
        'source': 'NDMA SACHET',
        'ready': fetched_at is not None,
        'updating': _status['running'],
        'available': fresh and _status['ok'],
        'partial': _status['partial'],
        'fetched_at': fetched_at,
        'via': _status['via'],
        'error': _status['error'],
        'scope': scope,
        'active': [public(alert) for alert in active],
        'wider': [public(alert) for alert in wider[:MAX_WIDER_ALERTS]],
        'recent': [public(alert) for alert in ended[:3]],
    }
