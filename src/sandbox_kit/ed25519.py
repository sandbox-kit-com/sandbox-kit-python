"""Checks Ed25519 signatures (RFC 8032), for boards that cannot do it themselves. Only checking: nothing here is
secret, so it need not take the same time for every value."""

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)
_M = (1 << 64) - 1


def _primes(count):
    found, n = [], 2
    while len(found) < count:
        if all(n % p for p in found):
            found.append(n)
        n += 1
    return found


def _root(n, k):
    """The k-th root of n, rounded down."""
    low, high = 0, 1 << 72
    while low < high:
        mid = (low + high + 1) // 2
        if mid ** k <= n:
            low = mid
        else:
            high = mid - 1
    return low


def sha512(data):
    """MicroPython has no SHA-512 of its own. For short data."""
    primes = _primes(80)
    k = [_root(p << 192, 3) & _M for p in primes]
    h = [_root(p << 128, 2) & _M for p in primes[:8]]
    data = data + b"\x80" + bytes((111 - len(data)) % 128) + (len(data) * 8).to_bytes(16, "big")
    for at in range(0, len(data), 128):
        w = [int.from_bytes(data[i:i + 8], "big") for i in range(at, at + 128, 8)]
        for i in range(16, 80):
            x, y = w[i - 15], w[i - 2]
            x = (x >> 1 | x << 63) ^ (x >> 8 | x << 56) ^ x >> 7
            y = (y >> 19 | y << 45) ^ (y >> 61 | y << 3) ^ y >> 6
            w.append((w[i - 16] + (x & _M) + w[i - 7] + (y & _M)) & _M)
        a, b, c, d, e, f, g, j = h
        for i in range(80):
            s = (e >> 14 | e << 50) ^ (e >> 18 | e << 46) ^ (e >> 41 | e << 23)
            t = j + (s & _M) + (e & f ^ (e ^ _M) & g) + k[i] + w[i]
            s = (a >> 28 | a << 36) ^ (a >> 34 | a << 30) ^ (a >> 39 | a << 25)
            u = (s & _M) + (a & b ^ a & c ^ b & c)
            a, b, c, d, e, f, g, j = (t + u) & _M, a, b, c, (d + t) & _M, e, f, g
        h = [(x + y) & _M for x, y in zip(h, (a, b, c, d, e, f, g, j))]
    return b"".join(x.to_bytes(8, "big") for x in h)


def _point(data):
    """(X, Y, Z, T) of a point in its 32 bytes, or None."""
    y = int.from_bytes(data, "little")
    sign, y = y >> 255, y & (1 << 255) - 1
    if y >= _P:
        return None
    u, v = (y * y - 1) % _P, (_D * y * y + 1) % _P
    x = u * pow(v, 3, _P) * pow(u * pow(v, 7, _P) % _P, (_P - 5) // 8, _P) % _P
    if (v * x * x - u) % _P:
        x = x * _I % _P
        if (v * x * x - u) % _P:
            return None
    if x == 0 and sign:
        return None
    if x & 1 != sign:
        x = _P - x
    return x, y, 1, x * y % _P


def _add(p, q):
    a, b = (p[1] - p[0]) * (q[1] - q[0]) % _P, (p[1] + p[0]) * (q[1] + q[0]) % _P
    c, d = 2 * p[3] * q[3] * _D % _P, 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def verify(public, signature, message):
    """Is the signature (64 bytes) of the message made with the key of public (32 bytes)?"""
    if len(public) != 32 or len(signature) != 64:
        return False
    a, r = _point(public), _point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if a is None or r is None or s >= _L:
        return False
    h = int.from_bytes(sha512(signature[:32] + public + message), "little") % _L
    # s * B - h * A has to be R. Both products in one go.
    a = (_P - a[0], a[1], 1, _P - a[3])
    b = _point(b"\x58" + b"\x66" * 31)
    both, q = _add(a, b), (0, 1, 1, 0)
    for i in range(252, -1, -1):
        q = _add(q, q)
        x, y = s >> i & 1, h >> i & 1
        if x or y:
            q = _add(q, both if x and y else b if x else a)
    return (q[0] - r[0] * q[2]) % _P == 0 and (q[1] - r[1] * q[2]) % _P == 0
