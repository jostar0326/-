def _mmh3_32(data, seed=0):
    data = bytes(data)
    length = len(data)
    nblocks = length // 4
    h1 = seed & 0xffffffff
    c1 = 0xcc9e2d51
    c2 = 0x1b873593
    for i in range(nblocks):
        k1 = int.from_bytes(data[i*4:i*4+4], 'little')
        k1 = (k1 * c1) & 0xffffffff
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xffffffff
        k1 = (k1 * c2) & 0xffffffff
        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & 0xffffffff
        h1 = (h1 * 5 + 0xe6546b64) & 0xffffffff
    tail = data[nblocks*4:]
    k1 = 0
    if len(tail) >= 3:
        k1 ^= tail[2] << 16
    if len(tail) >= 2:
        k1 ^= tail[1] << 8
    if len(tail) >= 1:
        k1 ^= tail[0]
        k1 = (k1 * c1) & 0xffffffff
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xffffffff
        k1 = (k1 * c2) & 0xffffffff
        h1 ^= k1
    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85ebca6b) & 0xffffffff
    h1 ^= h1 >> 13
    h1 = (h1 * 0xc2b2ae35) & 0xffffffff
    h1 ^= h1 >> 16
    return h1 & 0xffffffff

def mmh3_32_uintdigest(data, seed=0):
    return _mmh3_32(data, seed)

def hash(data, seed=0):
    return _mmh3_32(data, seed)
