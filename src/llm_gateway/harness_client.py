"""Optional Harness run transport. No Harness state, implementation imports or provider credentials."""
import json
import httpx

SCHEMA = 'harness-control/1'

class HarnessClient:
    def __init__(self, endpoint, token):
        if not token:
            raise ValueError('Harness service token is required')
        self.endpoint = endpoint.rstrip('/')
        self.token = token

    async def request(self, method, path, body=None, *, transport=None):
        async with httpx.AsyncClient(transport=transport, timeout=30) as client:
            response = await client.request(method, self.endpoint + path,
                json=body, headers={'Authorization': 'Bearer ' + self.token})
        value = response.json()
        if not isinstance(value, dict) or value.get('schema') != SCHEMA:
            raise ValueError('unsupported Harness control schema')
        return response.status_code, value

    @staticmethod
    def validate_events(packet, expected_sequence):
        if packet.get('schema') != SCHEMA or not isinstance(packet.get('events'), list):
            raise ValueError('unsupported Harness event envelope')
        accepted = []
        for event in packet['events']:
            if event.get('schema_version') != 'harness-event/v1':
                raise ValueError('unsupported Harness event schema')
            seq = event.get('sequence')
            if type(seq) is not int:
                raise ValueError('invalid event sequence')
            if seq < expected_sequence:
                continue  # reconnect may replay a previously consumed event
            if seq != expected_sequence:
                raise ValueError('Harness event gap; reconnect from last durable cursor')
            accepted.append(event)
            expected_sequence += 1
        return accepted, expected_sequence

def local_connection():
    """Only a host-managed file can opt this installation into the local tools service."""
    import os
    from pathlib import Path
    configured = os.getenv("HARNESS_CONNECTION_FILE")
    if configured:
        path = Path(configured)
    elif os.getenv("CHAT_DATA_ROOT"):
        path = Path(os.environ["CHAT_DATA_ROOT"]).parent / "harness" / "connection.json"
    else:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        port, token, python = data["port"], data["token"], Path(data["python"])
        if (type(port) is int and 1024 <= port <= 65535 and isinstance(token, str)
                and len(token) >= 32 and python.is_absolute() and python.is_file()):
            return path.resolve(), python, port, token
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def tool_status():
    from http.client import HTTPConnection, HTTPException
    config = local_connection()
    if not config:
        return {"status": "Not configured", "tools": []}
    conn = HTTPConnection("127.0.0.1", config[2], timeout=1)
    try:
        conn.request("GET", "/v1/capabilities", headers={"Authorization": "Bearer " + config[3]})
        response = conn.getresponse()
        body = json.loads(response.read(65536))
        if (response.status == 200 and isinstance(body, dict) and body.get("schema") == SCHEMA
                and "tools" in body.get("operations", []) and isinstance(body.get("tools"), list)
                and all(isinstance(item, str) and item.isidentifier() for item in body["tools"])):
            return {"status": "Connected", "tools": body["tools"],
                    "window_granted": body.get("window_granted") is True}
    except (OSError, ValueError, TypeError, HTTPException):
        pass
    finally:
        conn.close()
    return {"status": "Unavailable", "tools": []}
