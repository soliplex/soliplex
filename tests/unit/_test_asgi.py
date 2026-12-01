"""Call ASGI responses directly, recording the messages they send"""

import anyio


def scope(spec_version, request_headers=()):
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "method": "GET",
        "headers": [
            # Starlette decodes header bytes as latin-1
            (name.encode("latin-1"), value.encode("latin-1"))
            for name, value in request_headers
        ],
    }


async def receive_until_cancelled():
    await anyio.sleep_forever()


def recording_send():
    sent = []

    async def send(message):
        sent.append(message)

    return sent, send


def body(sent):
    return b"".join(
        message["body"]
        for message in sent
        if message["type"] == "http.response.body"
    )


async def get(response, request_headers=()):
    """Return the status, headers and body 'response' sends to a GET"""
    sent, send = recording_send()

    await response(
        scope("2.4", request_headers), receive_until_cancelled, send
    )

    start = sent[0]
    names = [name for name, _ in start["headers"]]
    assert len(names) == len(set(names)), names  # a dict would hide repeats
    headers = {
        name.decode(): value.decode() for name, value in start["headers"]
    }
    return start["status"], headers, body(sent)
