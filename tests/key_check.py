"""iot_key by itself, on Python and on MicroPython (test_key.py): prints what the test checks."""
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
from binascii import hexlify

from sandbox_kit import iot_certificate, iot_key

x, y = iot_key._times(0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721)  # RFC 6979, A.2.5
print("%064x%064x" % (x, y))
for k in (2, 3, iot_key._N - 1):
    print("%064x%064x" % iot_key._times(k))
first = iot_key.Key(sys.argv[1])
print(first.fingerprint)
print(hexlify(first.sign(b"hello")).decode())
with open(sys.argv[1] + ".csr", "w") as f:
    f.write(iot_certificate._request(first, "lamp"))
again = iot_key.Key(sys.argv[1])
assert again.public_key == first.public_key and again.sign(b"hello") != first.sign(b"hello")
with open(sys.argv[1] + ".pub", "w") as f:
    f.write(again.public_key)
with open(sys.argv[1] + ".bad", "w") as f:
    f.write("not a key")
try:
    iot_key.Key(sys.argv[1] + ".bad").fingerprint
except ValueError as e:
    print(str(e).rsplit("/", 1)[-1])
