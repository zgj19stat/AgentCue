"""Decode host envelopes without assuming every tool result is a JSON object."""
import json


def response_body(content):
    # A malformed host envelope is evidence corruption, not an ordinary tool result.
    if not isinstance(content, dict) or not isinstance(content.get('text'), str):
        raise ValueError('INVALID_TOOL_RESPONSE_CONTENT')
    body = json.loads(content['text'])
    if not isinstance(body, dict) or type(body.get('ok')) is not bool:
        raise ValueError('INVALID_TOOL_RESPONSE_ENVELOPE')
    return body


def object_result(content):
    body = response_body(content)
    result = body.get('result')
    return result if body['ok'] and isinstance(result, dict) else {}


def request_body(arguments):
    # Invalid model arguments are ordinary rejected actions and remain countable.
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
        if not isinstance(args, dict) or set(args) != {'request'} or not isinstance(args['request'], str):
            return {}
        body = json.loads(args['request'])
        return body if isinstance(body, dict) else {}
    except (ValueError, TypeError):
        return {}
