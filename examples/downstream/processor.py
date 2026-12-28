"""Double one JSON integer from standard input."""

import json
import sys

value = json.load(sys.stdin)
if type(value) is not int:
    sys.exit("Expected a JSON integer")
json.dump(value * 2, sys.stdout)
