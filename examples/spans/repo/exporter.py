import json
import sys

records = json.load(sys.stdin)
print(json.dumps(list({r["trace_id"]: r for r in records}.values())))
