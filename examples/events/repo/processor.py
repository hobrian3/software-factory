import json
import sys


def process(events):
    return events


if __name__ == "__main__":
    print(json.dumps(process(json.load(sys.stdin))))
