"""Transport for the Raspberry Pi APIs; independent of the local ML runtime."""
import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request


class DeviceError(Exception):
    """Device unavailable or returned an invalid response."""


class DeviceEventsUnsupported(DeviceError):
    """The connected device predates the optional voice event endpoint."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def validate_host(host):
    if not isinstance(host, str) or not host or len(host) > 253 or host != host.strip():
        raise ValueError('invalid_request')
    if not re.fullmatch(r'[A-Za-z0-9.-]+', host):
        raise ValueError('invalid_request')
    if re.fullmatch(r'[0-9.]+', host):
        try:
            return str(ipaddress.IPv4Address(host))
        except ValueError:
            raise ValueError('invalid_request') from None
    labels = host.split('.')
    if any(not label or len(label) > 63 or label[0] == '-' or label[-1] == '-' for label in labels):
        raise ValueError('invalid_request')
    return host


def _url(host, path, params=None):
    host = validate_host(host)
    url = f'http://{host}:8080{path}'
    return url + ('?' + urllib.parse.urlencode(params) if params else '')


def _open(host, path, *, params=None, body=None, timeout=5):
    url = _url(host, path, params)
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    headers = {'Content-Type': 'application/json'} if data is not None else {}
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        return _opener.open(request, timeout=timeout)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise DeviceError('device_unreachable') from exc


def request_json(host, path, *, params=None, body=None, timeout=5):
    try:
        with _open(host, path, params=params, body=body, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise DeviceError('invalid_device_response')
        return json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DeviceError('invalid_device_response') from exc


def voice_poll(host):
    data = request_json(host, '/voice-text', timeout=3)
    if (not isinstance(data, dict) or type(data.get('seq')) is not int
            or data['seq'] < 0 or not isinstance(data.get('text'), str)):
        raise DeviceError('invalid_device_response')
    result = {'seq': data['seq'], 'text': data['text']}
    if 'session_id' in data:
        session = data['session_id']
        if not isinstance(session, str) or not session or len(session) > 128:
            raise DeviceError('invalid_device_response')
        result['session_id'] = session
    return result


def validate_voice_event_cursor(after, session_id):
    if isinstance(after, str):
        if not after.isascii() or not after.isdigit() or len(after) > 16:
            raise ValueError('invalid_request')
        after = int(after)
    if (type(after) is not int or not 0 <= after <= 9007199254740991
            or not isinstance(session_id, str) or not session_id
            or len(session_id) > 128 or session_id != session_id.strip()):
        raise ValueError('invalid_request')
    return after


def voice_events(host, after, session_id):
    """Read an optional non-consuming event slice from a compatible Pi."""
    after = validate_voice_event_cursor(after, session_id)
    url = _url(host, '/voice-events', {'after': after, 'session_id': session_id})
    request = urllib.request.Request(url)
    try:
        with _opener.open(request, timeout=3) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise DeviceError('invalid_device_response')
        data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise DeviceEventsUnsupported('unsupported') from exc
        raise DeviceError('device_unreachable') from exc
    except (OSError, urllib.error.URLError) as exc:
        raise DeviceError('device_unreachable') from exc
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise DeviceError('invalid_device_response') from exc

    if not isinstance(data, dict):
        raise DeviceError('invalid_device_response')
    current, session = data.get('seq'), data.get('session_id')
    events, overflow, reset = data.get('events'), data.get('overflow'), data.get('reset')
    has_more = data.get('has_more', False)
    if (type(current) is not int or not 0 <= current <= 9007199254740991
            or not isinstance(session, str) or not session or len(session) > 128
            or session != session.strip() or not isinstance(events, list) or len(events) > 128
            or type(overflow) is not bool or type(reset) is not bool or type(has_more) is not bool):
        raise DeviceError('invalid_device_response')
    if reset:
        if events or overflow or has_more or (session == session_id and after <= current):
            raise DeviceError('invalid_device_response')
    elif session != session_id or current < after:
        raise DeviceError('invalid_device_response')
    previous = None
    clean_events = []
    for event in events:
        if not isinstance(event, dict) or type(event.get('seq')) is not int or not isinstance(event.get('text'), str):
            raise DeviceError('invalid_device_response')
        sequence = event['seq']
        too_large = event.get('too_large', False)
        if type(too_large) is not bool or (too_large and event['text']):
            raise DeviceError('invalid_device_response')
        if not after < sequence <= current or (previous is not None and sequence != previous + 1):
            raise DeviceError('invalid_device_response')
        previous = sequence
        clean = {'seq': sequence, 'text': event['text']}
        if 'too_large' in event:
            clean['too_large'] = too_large
        clean_events.append(clean)
    if not reset:
        if clean_events:
            first, last = clean_events[0]['seq'], clean_events[-1]['seq']
            if (first != after + 1) != overflow or (has_more and last >= current) or (not has_more and last != current):
                raise DeviceError('invalid_device_response')
        elif current != after or overflow or has_more:
            raise DeviceError('invalid_device_response')
    result = {'session_id': session, 'seq': current, 'events': clean_events,
              'overflow': overflow, 'reset': reset}
    if 'has_more' in data:
        result['has_more'] = has_more
    return result


def llm_infer(host, user_content, history):
    # Model loading may take over a minute, but a device that cannot be reached
    # should not hold an HTTP request open for that entire time.
    import httpx

    url = _url(host, '/llm-infer')
    timeout = httpx.Timeout(connect=5, read=120, write=120, pool=5)
    try:
        with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            with client.stream('POST', url, json={'user_content': user_content, 'history': history}) as response:
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    raw.extend(chunk)
                    if len(raw) > 1024 * 1024:
                        raise DeviceError('invalid_device_response')
        data = json.loads(raw)
    except httpx.HTTPError as exc:
        raise DeviceError('device_unreachable') from exc
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise DeviceError('invalid_device_response') from exc
    if not isinstance(data, dict):
        raise DeviceError('invalid_device_response')
    return json.dumps(data, ensure_ascii=False)


def signal(host, path, params):
    data = request_json(host, path, params=params, timeout=5)
    if not isinstance(data, dict) or data.get('ok') is not True:
        raise DeviceError('device_unavailable')


def open_camera(host):
    return _open(host, '/stream.mjpg', timeout=10)
