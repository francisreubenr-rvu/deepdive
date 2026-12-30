"""The AI providers a person can bring a key for: one table, one transport, one settings file.

Hosts and paths are fixed here and never taken from input, so a key only ever goes to its own provider.
Provider error bodies are never shown. Only Google's is read, to pick one of our own sentences."""

import datetime
import email.utils
import http.client
import json
import os
from pathlib import Path
import re
import socket
import threading
import time


class EngineError(RuntimeError):
    pass


class Capacity(EngineError):
    def __init__(self, message, retry_seconds=300):
        super().__init__(message)
        self.retry_seconds = max(60, min(86400, retry_seconds))


class GlobalCapacity(EngineError):
    def __init__(self, message, retry_seconds=900):
        super().__init__(message)
        self.retry_seconds = max(60, min(86400, retry_seconds))


class Stopped(EngineError):
    pass


class CutShort(Capacity):
    """The answer reached its token allowance."""


class Refused(EngineError):
    """The provider clearly turned the request down before doing any work, or it was never sent.

    lasting: it would refuse the next request too, so the run stops asking it."""

    lasting = False
    tpm = None


class BadKey(Refused):
    """HTTP 401 or 403, or Google's HTTP 400 for a key it does not know."""

    lasting = True


class NoCredit(Refused, GlobalCapacity):
    """HTTP 402."""

    lasting = True


class UnknownModel(Refused):
    """HTTP 404."""

    lasting = True


class TooLarge(Refused):
    """HTTP 413."""


class RateLimited(Refused, Capacity):
    """HTTP 429. The same request may be sent again after retry_after seconds."""

    def __init__(self, message, retry_after=60):
        Capacity.__init__(self, message, int(min(retry_after, 86400)))
        self.retry_after = retry_after
        self.lasting = retry_after > LONGEST_WAIT


class Overloaded(Refused, Capacity):
    """HTTP 503 or 529."""


class Silent(EngineError):
    """The provider took the request and then sent nothing at all. It may have been billed."""


class Unreachable(Refused):
    """No connection was made, so nothing was sent."""


# A rate limit that lasts longer than this is not waited for.
LONGEST_WAIT = 120
MAX_RESPONSE = 2_000_000
# A streamed answer keeps sending, so this long without a byte means the connection or the request is dead.
QUIET_SECONDS = 180
# Each streamed event repeats the wrapper around a few words.
MAX_STREAM = 20_000_000
# A provider's model list is larger than any answer.
MAX_LIST = 8_000_000
MAX_ERROR = 16_000
GOOGLE = 'generativelanguage.googleapis.com'
NEW_KEY = 'Make a new key at aistudio.google.com/apikey'
GOOGLE_BLOCKS = {
    'API_KEY_ANDROID_APP_BLOCKED': (
        f'Google says this key is limited to an Android app. {NEW_KEY}, or remove that limit in Google Cloud.'
    ),
    'API_KEY_SERVICE_BLOCKED': (
        f'Google says this key is limited to other services. {NEW_KEY}, or allow the Gemini API for it in Google Cloud.'
    ),
    'API_KEY_HTTP_REFERRER_BLOCKED': (
        f'Google says this key is limited to a website. {NEW_KEY}, or remove that limit in Google Cloud.'
    ),
    'SERVICE_DISABLED': (
        f"Google says the Gemini API is off for this key's project. Turn it on in Google Cloud, or {NEW_KEY.lower()}."
    ),
}
MAYBE_BILLED = ' The request may have been billed, so it was not sent again.'
MODEL_ID = re.compile(r'^[a-z0-9][a-z0-9._:/-]{1,100}$')
NOT_TEXT = ('whisper', 'tts', 'guard', 'embedding')

# limit_field: the request field that caps the answer. efforts: what "low" and "medium" are sent as, only to the
# models in effort_models (a model that does not accept the setting rejects the request). tpm: the starting
# tokens-a-minute limit, None for no limit until a response states one. max_output: None when it varies.
# write_room: output tokens allowed for reasoning beyond a whole report. A ceiling, not a target. DeepSeek reasons at
# length and its own default ceiling is 64K; OpenRouter holds back credit for the ceiling, so its room is small.
PROVIDERS = {
    'groq': {
        'label': 'Groq',
        'host': 'api.groq.com',
        'chat': '/openai/v1/chat/completions',
        'models': '/openai/v1/models',
        'env': 'GROQ_API_KEY',
        'key_url': 'https://console.groq.com/keys',
        'model': 'openai/gpt-oss-120b',
        'limit_field': 'max_completion_tokens',
        'efforts': {'low': 'low', 'medium': 'medium'},
        'effort_models': {'openai/gpt-oss-120b', 'openai/gpt-oss-20b'},
        'tpm': 8000,
        'write_room': 4000,
        'max_output': 65536,
        'search': False,
    },
    'deepseek': {
        'label': 'DeepSeek',
        'host': 'api.deepseek.com',
        'chat': '/chat/completions',
        'models': '/models',
        'env': 'DEEPSEEK_API_KEY',
        'key_url': 'https://platform.deepseek.com/api_keys',
        'model': 'deepseek-flash',
        'limit_field': 'max_tokens',
        # DeepSeek has no medium level: it treats it as high.
        'efforts': {'low': 'low', 'medium': 'high'},
        'effort_models': {'deepseek-flash', 'deepseek-v4-pro'},
        'tpm': None,
        'write_room': 44000,
        'max_output': 393216,
        'search': True,
        # The only model its web tools are documented with.
        'search_model': 'deepseek-flash',
    },
    'openai': {
        'label': 'OpenAI',
        'host': 'api.openai.com',
        'chat': '/v1/chat/completions',
        'models': '/v1/models',
        'env': 'OPENAI_API_KEY',
        'key_url': 'https://platform.openai.com/api-keys',
        'model': 'gpt-6.3-astra',
        'limit_field': 'max_completion_tokens',
        'efforts': {'low': 'low', 'medium': 'medium'},
        'effort_models': {'gpt-6.3-astra', 'gpt-6.2-astra', 'gpt-6.2-sol'},
        'tpm': None,
        'write_room': 16000,
        'max_output': 128000,
        'search': True,
    },
    'anthropic': {
        'label': 'Anthropic',
        'host': 'api.anthropic.com',
        'chat': '/v1/messages',
        'models': '/v1/models?limit=1000',
        'env': 'ANTHROPIC_API_KEY',
        'key_url': 'https://platform.claude.com/settings/keys',
        'model': 'claude-sonnet-5-6',
        'limit_field': 'max_tokens',
        'efforts': {'low': 'low', 'medium': 'medium'},
        'effort_models': {'claude-sonnet-5-6', 'claude-opus-5-6', 'claude-haiku-5-5'},
        'tpm': None,
        'write_room': 16000,
        'max_output': 128000,
        'search': True,
    },
    'gemini': {
        'label': 'Gemini',
        'host': 'generativelanguage.googleapis.com',
        'chat': '/v1beta/openai/chat/completions',
        'models': '/v1beta/openai/models',
        'env': 'GEMINI_API_KEY',
        'key_url': 'https://aistudio.google.com/apikey',
        'model': 'gemini-helium',
        'limit_field': 'max_tokens',
        'efforts': {'low': 'low', 'medium': 'medium'},
        'effort_models': {'gemini-helium', 'gemini-3.8-flash'},
        'tpm': None,
        'write_room': 16000,
        'max_output': 65536,
        'search': False,
        # Whole answers were seen to go silent for 15 minutes. A stream shows at once that it is alive.
        'stream': True,
    },
    'openrouter': {
        'label': 'OpenRouter',
        'host': 'openrouter.ai',
        'chat': '/api/v1/chat/completions',
        'models': '/api/v1/models',
        # The model list is public, so this is what shows whether the key works.
        'check': '/api/v1/key',
        'env': 'OPENROUTER_API_KEY',
        'key_url': 'https://openrouter.ai/settings/keys',
        'model': 'openrouter/auto',
        'limit_field': 'max_tokens',
        'efforts': {'low': 'low', 'medium': 'medium'},
        'effort_models': {'openai/gpt-oss-120b', 'openai/gpt-oss-20b'},
        'tpm': None,
        'write_room': 4000,
        'max_output': None,
        'search': True,
    },
}


def key(name):
    """A key from the environment, or nothing when it could not be a key."""
    v = os.environ.get(name, '')
    return v if re.fullmatch(r'[\x21-\x7e]{1,512}', v) else ''


def has_key(pid):
    return bool(key(PROVIDERS[pid]['env']))


def model_id(value):
    if not isinstance(value, str) or not MODEL_ID.fullmatch(value) or any(x in value for x in NOT_TEXT):
        raise ValueError('Enter a text model ID.')
    return value


def headers(pid):
    secret = key(PROVIDERS[pid]['env'])
    if pid == 'anthropic':
        return {'x-api-key': secret, 'anthropic-version': '2026-10-21'}
    return {'Authorization': 'Bearer ' + secret}


def token_limit(value):
    """A sane per-minute limit from a response header, else None."""
    if isinstance(value, str) and re.fullmatch(r'[1-9]\d{0,8}', value.strip()):
        return int(value)
    return None


def seconds_until(retry_after):
    """retry-after is a number of seconds or a date. None when it is neither."""
    text = str(retry_after).strip()
    if re.fullmatch(r'\d{1,6}(?:\.\d+)?', text):
        return float(text)
    try:
        at = email.utils.parsedate_to_datetime(text)
        return max(0.0, (at - datetime.datetime.now(datetime.timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def google_problem(code, body):
    """Our sentence for Google's error, or None to treat it like any other provider's. Google's words are never kept."""
    try:
        data = json.loads(body)
        error = (data[0] if isinstance(data, list) else data)['error']
        message = str(error.get('message', '')).lower()
        reasons = {str(d.get('reason')) for d in _dicts(error.get('details'))}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        message, reasons = '', set()
    if code == 400:
        words = ('valid api key', 'api key not valid', 'invalid auth key', 'api key expired')
        if 'API_KEY_INVALID' in reasons or any(w in message for w in words):
            return f'Google says this key is not valid. Copy the whole key, or {NEW_KEY.lower()}.'
        return None
    if code == 402:
        return 'Google says there is no prepaid credit left. Add credit in Google AI Studio.'
    if code not in (401, 403):
        return None
    for reason, sentence in GOOGLE_BLOCKS.items():
        if reason in reasons:
            return sentence
    if 'FREE_TIER_VERIFICATION_REQUIRED' in reasons or 'free_tier_verification_required' in message:
        return 'Google wants this account verified. Verify a phone number or set up billing in Google AI Studio.'
    if 'leaked' in message:
        return f'Google blocked this key because it was reported leaked. Delete it. {NEW_KEY}.'
    if 'BILLING_DISABLED' in reasons or 'billing' in message:
        return "Google reports a billing problem on this key's project. Check billing in Google AI Studio."
    if 'denied' in message and 'project' in message:
        return "Google denied this key's project access. Make a key in another project, or contact Google support."
    if code == 401:
        return f'Google did not accept this key. A new key can take a minute to work: test again. If not, {NEW_KEY.lower()}.'
    return f'Google refused access for this key. {NEW_KEY}. An older AIza key must be restricted to the Gemini API.'


def error_body(host, r):
    """The start of Google's explanation of a failure. Nothing is read from other providers."""
    if host != GOOGLE or r.status == 200:
        return b''
    try:
        return r.read(MAX_ERROR)
    except (OSError, http.client.HTTPException):
        return b''


def check_status(host, code, retry_after=None, body=b''):
    if code == 200:
        return
    problem = google_problem(code, body) if host == GOOGLE else None
    if problem:
        raise (NoCredit if code == 402 else BadKey)(problem)
    if code in (401, 403):
        raise BadKey(host + ' rejected authentication or access.')
    if code == 402:
        raise NoCredit(host + ' credits or billing allowance exhausted.')
    if code == 404:
        raise UnknownModel(host + ' does not know that model or address.')
    if code == 413:
        raise TooLarge(host + ' refused a request that is too large for its limits.')
    if code == 429:
        wait = seconds_until(retry_after)
        if wait is None:
            # Anthropic leaves retry-after off a spend cap, which does not lift by itself.
            wait = 3600.0 if host == 'api.anthropic.com' else 60.0
        raise RateLimited(host + ' rate limit reached.', wait)
    if code in (503, 529):
        raise Overloaded(host + ' is overloaded.')
    message = host + ' returned HTTP ' + str(code) + '.'
    if 400 <= code < 500 and code != 408:
        raise Refused(message)
    raise EngineError(message + MAYBE_BILLED)


def read_stream(r, heard):
    """Join a streamed Chat Completions answer into the shape of a whole one. heard() marks every line that arrives."""
    text, finish, usage, size = [], None, None, 0
    while line := r.readline(MAX_STREAM + 1):
        heard()
        size += len(line)
        if size > MAX_STREAM:
            raise EngineError('Provider response exceeded the size limit.' + MAYBE_BILLED)
        if not line.startswith(b'data:') or line[5:].strip() == b'[DONE]':
            continue
        event = json.loads(line[5:])
        if not isinstance(event, dict):
            continue
        # Google counts so far in every event, others only in the last. The latest is the total either way.
        usage = event.get('usage') or usage
        for choice in _dicts(event.get('choices'))[:1]:
            delta = choice.get('delta')
            if isinstance(delta, dict) and isinstance(delta.get('content'), str):
                text.append(delta['content'])
            finish = choice.get('finish_reason') or finish
    if finish is None:
        raise ValueError('The stream ended early.')
    return {'choices': [{'finish_reason': finish, 'message': {'content': ''.join(text)}}], 'usage': usage}


def http_chat(host, path, body, send_headers, seconds, cancel=lambda: False):
    """POST a request and return (response object, tokens-a-minute limit or None).

    A watcher ends the call at the deadline, as soon as the person presses Stop, or when a streamed answer
    goes quiet. Only connecting is retried: once the request has been sent it may be billed, whatever happens to the connection afterwards."""
    end = time.monotonic() + seconds
    done = threading.Event()
    stopped = []
    streamed = bool(body.get('stream'))
    last = [time.monotonic(), False]  # when something last arrived, and whether anything has
    for attempt in range(2):
        conn = http.client.HTTPSConnection(host, timeout=20)
        try:
            conn.connect()
            break
        except OSError:
            conn.close()
            if cancel():
                raise Stopped('Stopped.') from None
            if attempt:
                raise Unreachable(host + ' could not be reached. Nothing was sent.') from None
    sock = conn.sock

    def watch():
        while not done.wait(0.25):
            now = time.monotonic()
            quiet = streamed and now - last[0] > QUIET_SECONDS
            if cancel() or now > end or quiet:
                stopped.append('cancel' if cancel() else 'time' if now > end else 'quiet')
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return

    def heard():
        last[:] = time.monotonic(), True

    try:
        last[0] = time.monotonic()
        sock.settimeout(None)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        threading.Thread(target=watch, daemon=True).start()
        conn.request(
            'POST',
            path,
            json.dumps(body, ensure_ascii=False).encode(),
            {'Accept': 'application/json', 'Content-Type': 'application/json', 'User-Agent': 'DeepDive/1.0'}
            | send_headers,
        )
        r = conn.getresponse()
        limit = token_limit(r.getheader('x-ratelimit-limit-tokens'))
        try:
            check_status(host, r.status, r.getheader('retry-after'), error_body(host, r))
        except EngineError as exc:
            exc.tpm = limit
            raise
        if streamed:
            return read_stream(r, heard), limit
        blob = r.read(MAX_RESPONSE + 1)
        if len(blob) > MAX_RESPONSE:
            raise EngineError('Provider response exceeded the size limit.' + MAYBE_BILLED)
        response = json.loads(blob)
        if isinstance(response, dict):
            return response, limit
    except (OSError, http.client.HTTPException, ValueError):
        pass
    finally:
        done.set()
        conn.close()
    if 'cancel' in stopped:
        raise Stopped('Stopped.')
    if 'quiet' in stopped:
        why = f'{host} sent nothing for {round(QUIET_SECONDS / 60)} minutes.'
        raise EngineError(why + MAYBE_BILLED) if last[1] else Silent(why + ' The request may have been billed.')
    if stopped:
        raise EngineError(f'{host} did not finish within {round(seconds / 60)} minutes.' + MAYBE_BILLED)
    raise EngineError('The connection to ' + host + ' ended before its answer was complete.' + MAYBE_BILLED)


def get_json(host, path, send_headers, timeout=15):
    """A free GET, used to test a key and list its models."""
    conn = http.client.HTTPSConnection(host, timeout=timeout)
    try:
        conn.request('GET', path, None, {'Accept': 'application/json', 'User-Agent': 'DeepDive/1.0'} | send_headers)
        r = conn.getresponse()
        check_status(host, r.status, r.getheader('retry-after'), error_body(host, r))
        blob = r.read(MAX_LIST + 1)
        if len(blob) > MAX_LIST:
            raise EngineError(host + ' sent a list that is too large.')
        return json.loads(blob)
    except (OSError, http.client.HTTPException, ValueError):
        raise EngineError(host + ' connection or response failed.') from None
    finally:
        conn.close()


def effort_value(pid, model, effort):
    p = PROVIDERS[pid]
    return p['efforts'].get(effort) if model in p['effort_models'] else None


def _cap(pid, maximum):
    return min(maximum, PROVIDERS[pid]['max_output'] or maximum)


def _usage(raw, prompt_field, answer_field):
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for name, field in (('input_tokens', prompt_field), ('output_tokens', answer_field), ('total_tokens', None)):
        value = raw.get(field or name)
        if type(value) == int:
            out[name] = value
    details = raw.get(answer_field + '_details')
    if isinstance(details, dict) and type(details.get('reasoning_tokens')) == int:
        out['reasoning_tokens'] = details['reasoning_tokens']
    if 'total_tokens' not in out and {'input_tokens', 'output_tokens'} <= set(out):
        out['total_tokens'] = out['input_tokens'] + out['output_tokens']
    return out


def _dicts(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _message(response):
    """The first choice of a Chat Completions answer, and its message."""
    choice = (_dicts(response.get('choices')) or [{}])[0]
    message = choice.get('message')
    return choice, message if isinstance(message, dict) else {}


def send(pid, model, system, prompt, maximum, effort, seconds, cancel):
    """One request for text. Returns {text, finish, usage, tpm}; finish is "stop" or "length" when usable."""
    p = PROVIDERS[pid]
    level = effort_value(pid, model, effort)
    user = {'role': 'user', 'content': prompt}
    body = {'model': model, p['limit_field']: _cap(pid, maximum)}
    if pid == 'anthropic':
        body.update(system=system, messages=[user])
        if level:
            body['output_config'] = {'effort': level}
    else:
        body['messages'] = [{'role': 'system', 'content': system}, user]
        if level and pid == 'openrouter':
            body['reasoning'] = {'effort': level}
        elif level:
            body['reasoning_effort'] = level
        if p.get('stream'):
            body.update(stream=True, stream_options={'include_usage': True})
        if level and pid == 'groq':
            body['include_reasoning'] = False
    response, tpm = http_chat(p['host'], p['chat'], body, headers(pid), seconds, cancel)
    if pid == 'anthropic':
        blocks = _dicts(response.get('content'))
        text = ''.join(b['text'] for b in blocks if b.get('type') == 'text' and isinstance(b.get('text'), str))
        finish = {'end_turn': 'stop', 'max_tokens': 'length'}.get(response.get('stop_reason'))
        usage = _usage(response.get('usage'), 'input_tokens', 'output_tokens')
    else:
        choice, message = _message(response)
        text = message.get('content') if isinstance(message.get('content'), str) else ''
        finish = choice.get('finish_reason') if message else None
        usage = _usage(response.get('usage'), 'prompt_tokens', 'completion_tokens')
    return {'text': text, 'finish': finish, 'usage': usage, 'tpm': tpm}


def search_prompt(queries):
    return (
        'Search the web for each of these queries, once each: '
        + json.dumps(queries, ensure_ascii=False)
        + '\nCite every page that the searches return. Write nothing else.'
    )


def search(pid, model, queries, maximum, seconds, cancel):
    """One request that runs a round of searches with the provider's own web search.

    Returns {sources: [{url, title, snippet}], searches, usage, tpm}. The model's own words are thrown away."""
    p = PROVIDERS[pid]
    model = p.get('search_model', model)
    level = effort_value(pid, model, 'low')
    prompt = search_prompt(queries)
    user = {'role': 'user', 'content': prompt}
    count = len(queries)
    found = []  # (url, title, snippet)
    reported = None
    if pid == 'openai':
        path = '/v1/responses'
        body = {
            'model': model,
            'input': prompt,
            'tools': [{'type': 'web_search'}],
            'include': ['web_search_call.action.sources'],
            'max_tool_calls': count,
            'max_output_tokens': _cap(pid, maximum),
            'store': False,
        }
        if level:
            body['reasoning'] = {'effort': level}
    elif pid == 'anthropic':
        path = p['chat']
        body = {
            'model': model,
            'max_tokens': _cap(pid, maximum),
            'messages': [user],
            'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': count}],
        }
        if level:
            body['output_config'] = {'effort': level}
    elif pid == 'openrouter':
        path = p['chat']
        tool = {'max_results': 5, 'max_uses': count, 'max_total_results': min(36, 5 * count)}
        body = {
            'model': model,
            'messages': [user],
            'max_tokens': _cap(pid, maximum),
            'tools': [{'type': 'openrouter:web_search', 'parameters': tool}],
        }
        if level:
            body['reasoning'] = {'effort': level}
    elif pid == 'deepseek':
        path = p['chat']
        body = {
            'model': model,
            'messages': [user],
            'max_tokens': _cap(pid, maximum),
            'tools': [{'type': 'deepseek_web_search'}],
        }
        if level:
            body['reasoning_effort'] = level
    else:
        raise Refused(p['label'] + ' has no web search here.')
    response, tpm = http_chat(p['host'], path, body, headers(pid), seconds, cancel)
    fields = ('prompt_tokens', 'completion_tokens')
    if pid == 'openai':
        fields = ('input_tokens', 'output_tokens')
        for item in _dicts(response.get('output')):
            if item.get('type') == 'web_search_call':
                action = item.get('action') if isinstance(item.get('action'), dict) else {}
                found += [(s.get('url'), '', '') for s in _dicts(action.get('sources'))]
            for part in _dicts(item.get('content')):
                found += [
                    (a.get('url'), a.get('title'), '')
                    for a in _dicts(part.get('annotations'))
                    if a.get('type') == 'url_citation'
                ]
    elif pid == 'anthropic':
        fields = ('input_tokens', 'output_tokens')
        for block in _dicts(response.get('content')):
            if block.get('type') == 'web_search_tool_result':
                found += [(r.get('url'), r.get('title'), '') for r in _dicts(block.get('content'))]
            found += [(c.get('url'), c.get('title'), c.get('cited_text')) for c in _dicts(block.get('citations'))]
        usage = response.get('usage') if isinstance(response.get('usage'), dict) else {}
        reported = (usage.get('server_tool_use') or {}).get('web_search_requests')
    else:
        message = _message(response)[1]
        if pid == 'deepseek':
            for step in _dicts(message.get('server_tool_calls')):
                for call in _dicts(step.get('calls')):
                    found += [(s.get('url'), s.get('title'), s.get('snippet')) for s in _dicts(call.get('sources'))]
        else:
            for a in _dicts(message.get('annotations')):
                cite = a.get('url_citation')
                if isinstance(cite, dict):
                    found.append((cite.get('url'), cite.get('title'), cite.get('content')))
            usage = response.get('usage') if isinstance(response.get('usage'), dict) else {}
            reported = (usage.get('server_tool_use_details') or {}).get('web_search_requests')
    # One row for each address, with whichever title and snippet any mention of it carried.
    sources = {}
    for url, title, snippet in found:
        if isinstance(url, str):
            row = sources.setdefault(url, {'url': url, 'title': '', 'snippet': ''})
            row['title'] = row['title'] or str(title or '')
            row['snippet'] = row['snippet'] or str(snippet or '')
    return {
        'sources': list(sources.values()),
        'searches': max(count, reported) if type(reported) == int else count,
        'usage': _usage(response.get('usage'), *fields),
        'tpm': tpm,
    }


def refusal(pid, exc):
    """What went wrong with a provider, and what to do about it, for someone who has never seen an HTTP status."""
    p = PROVIDERS[pid]
    # Google's refusals already carry our sentence for the cause.
    if p['host'] == GOOGLE and isinstance(exc, (BadKey, NoCredit)):
        return str(exc)
    if isinstance(exc, BadKey):
        return p['label'] + ' rejected this key.'
    if isinstance(exc, NoCredit):
        return p['label'] + ' says there is no credit left on this account. Add credit there, or use another provider.'
    if isinstance(exc, RateLimited):
        return p['label'] + ' is rate limiting this key. Try again later.'
    if isinstance(exc, Overloaded):
        return p['label'] + ' is overloaded. Try again later.'
    if isinstance(exc, UnknownModel):
        return p['label'] + ' does not offer the chosen model. Pick another in Workspace, Providers.'
    if isinstance(exc, Refused) and not isinstance(exc, Unreachable):
        return p['label'] + ' refused the request. Check that the whole key was saved.'
    return p['label'] + ' could not be reached or did not answer as expected. Check your connection and test again.'


def check_key(pid):
    """Check a saved key with a request that spends no tokens. Returns {ok, reason, models}."""
    p = PROVIDERS[pid]
    if not has_key(pid):
        return {'ok': False, 'reason': 'No key was supplied. Save it in Settings and reopen DeepDive.', 'models': []}
    try:
        if 'check' in p:
            get_json(p['host'], p['check'], headers(pid))
        listed = get_json(p['host'], p['models'], headers(pid))
    except EngineError as exc:
        reason = refusal(pid, exc)
    else:
        names = [str(m.get('id', '')).removeprefix('models/') for m in _dicts((listed or {}).get('data'))]
        return {'ok': True, 'reason': 'The key works.', 'models': sorted(n for n in names if MODEL_ID.fullmatch(n))}
    return {'ok': False, 'reason': reason, 'models': []}


def defaults():
    return {
        'order': list(PROVIDERS),
        'enabled': {p: True for p in PROVIDERS},
        'models': {p: PROVIDERS[p]['model'] for p in PROVIDERS},
        'use_free': False,
    }


def load_settings(folder):
    """The saved choices, none of them secret. A missing or damaged file gives the defaults."""
    out = defaults()
    try:
        saved = json.loads((Path(folder) / 'providers.json').read_text())
        order = [p for p in dict.fromkeys(saved['order']) if p in PROVIDERS]
        out['order'] = order + [p for p in PROVIDERS if p not in order]
        for p in PROVIDERS:
            out['enabled'][p] = saved['enabled'].get(p, True) is True
            try:
                out['models'][p] = model_id(saved['models'].get(p))
            except ValueError:
                pass
        out['use_free'] = saved['use_free'] is True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return out


def save_settings(folder, body):
    rows = body.get('providers')
    if (
        not isinstance(rows, list)
        or not all(isinstance(r, dict) and set(r) <= {'id', 'enabled', 'model'} for r in rows)
        or not all(isinstance(r.get('id'), str) and r['id'] in PROVIDERS for r in rows)
        or len({r['id'] for r in rows}) != len(rows)
        or type(body.get('use_free')) is not bool
        or set(body) - {'providers', 'use_free'}
    ):
        raise ValueError('Send each provider once, with whether it is used and its model.')
    out = load_settings(folder)
    out['order'] = [r['id'] for r in rows] + [p for p in out['order'] if p not in {r['id'] for r in rows}]
    for r in rows:
        if type(r.get('enabled')) is not bool:
            raise ValueError('Say whether each provider is used.')
        out['enabled'][r['id']] = r['enabled']
        out['models'][r['id']] = model_id(r.get('model') or PROVIDERS[r['id']]['model'])
    out['use_free'] = body['use_free']
    path = Path(folder) / 'providers.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(out, indent=2))
    tmp.replace(path)
    return out


def describe(folder):
    """What the settings screen shows. Whether a key is present, never the key."""
    s = load_settings(folder)
    return {
        'providers': [
            {
                'id': p,
                'label': PROVIDERS[p]['label'],
                'key_url': PROVIDERS[p]['key_url'],
                'key_present': has_key(p),
                'enabled': s['enabled'][p],
                'model': s['models'][p],
                'default_model': PROVIDERS[p]['model'],
                'search': PROVIDERS[p]['search'],
            }
            for p in s['order']
        ],
        'order': s['order'],
        'use_free': s['use_free'],
        'tavily': bool(key('TAVILY_API_KEY')),
    }


def route(settings):
    """The providers a run may use, in the person's order."""
    return [
        {'provider': p, 'model': settings['models'][p]}
        for p in settings['order']
        if settings['enabled'][p] and has_key(p)
    ]


def search_source(route_rows):
    """ "tavily", the first provider on the route with its own web search, or None."""
    if key('TAVILY_API_KEY'):
        return 'tavily'
    return next((r['provider'] for r in route_rows if PROVIDERS[r['provider']]['search']), None)
