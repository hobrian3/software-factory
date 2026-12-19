"""Executed only in the trusted loopback probe container."""

import http.client
import json
import sys
import time


def ready(spec):
    connection = http.client.HTTPConnection("127.0.0.1", spec["port"], timeout=0.4)
    try:
        connection.request("GET", spec["path"])
        response = connection.getresponse()
        if response.status != spec["status"]:
            return False
        data = response.read(65537)
        if len(data) > 65536:
            return False
        body = json.loads(data)
        return isinstance(body, dict) and body.get(spec["field"]) == spec["value"]
    except OSError:
        return None
    except (ValueError, http.client.HTTPException, RecursionError):
        return False
    finally:
        connection.close()


def probe(spec):
    deadline = time.monotonic() + spec["timeout_seconds"]
    since = None
    responded = False
    while True:
        ok = ready(spec)
        responded |= ok is not None
        now = time.monotonic()
        if since is None:
            if now >= deadline:
                return "readiness_mismatch" if responded else "startup_timeout"
            if ok:
                since = now
        elif not ok:
            return "unstable"
        elif now - since >= 1:
            return "ready"
        time.sleep(0.15)


if __name__ == "__main__":
    print(probe(json.loads(sys.argv[1])))
