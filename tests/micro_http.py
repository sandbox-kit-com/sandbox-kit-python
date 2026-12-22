"""Run by MicroPython (test_micropython.py): asks the odd server for each path, and says what came."""
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
from time import sleep_ms, ticks_diff, ticks_ms

from sandbox_kit.http import BUSY, DONE, FAILED, Http

http = Http(sys.argv[1], max_answer=4000)
for path in sys.argv[2:]:
    if path == "sleep":
        sleep_ms(1500)
        continue
    longest, start = 0, ticks_ms()
    state = BUSY if http.post("/" + path, "x" * 3000 if path == "chunked" else "{}", "tt_1", "k-1") else FAILED
    while state == BUSY and ticks_diff(ticks_ms(), start) < 5000:
        t = ticks_ms()
        state = http.poll()
        longest = max(longest, ticks_diff(ticks_ms(), t))
        sleep_ms(1)
    print(path, "done" if state == DONE else "failed", http.status, len(http.answer), http.retry_after, "blocked" if longest > 100 else "free")
