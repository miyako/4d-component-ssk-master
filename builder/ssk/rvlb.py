"""Read and write the format produced by 4D's VARIABLE TO BLOB ("RVLB").

Only the value types found in the released .data files are supported; anything
else raises instead of being guessed.
"""
import struct

HEADER = b'RVLB&\x05\x00\x00\x00"bin"'[:14]


class Ref:
    """Pointer to an object that is stored elsewhere in the same blob."""
    __slots__ = ('path',)

    def __init__(self, path):
        self.path = path

    def __eq__(self, other):
        return isinstance(other, Ref) and self.path == other.path

    def __repr__(self):
        return f'Ref({self.path!r})'


class Native:
    """4D-specific object payload (Folder, class name), kept as raw bytes."""
    __slots__ = ('code', 'payload')

    def __init__(self, code, payload):
        self.code, self.payload = code, payload

    def __eq__(self, other):
        return isinstance(other, Native) and (self.code, self.payload) == (other.code, other.payload)

    def __repr__(self):
        return f'Native({self.code!r}, {self.payload.hex()})'


NATIVE = '$native'  # key under which an object's Native payload is kept


def _text(s):
    raw = s.encode('utf-16-le')
    return len(raw) // 2, raw


def _write(value, out):
    if value is None:
        out.append(b'\x00')
    elif isinstance(value, str):
        n, raw = _text(value)
        out.append(b'\x03' + struct.pack('<I', n) + raw)
    elif isinstance(value, bool):
        raise TypeError('booleans are not used in these files')
    elif isinstance(value, (int, float)):
        out.append(b'\x04' + struct.pack('<d', value))
    elif isinstance(value, dict):
        out.append(b'\x05')
        native = None
        for key, item in value.items():
            if key == NATIVE:
                native = item
                continue
            n, raw = _text(key)
            out.append(struct.pack('<H', n) + raw)
            _write(item, out)
        if native is None:
            out.append(b'\xff\xff')
        else:
            out.append(b'\xfd\xff' + native.code.encode('latin-1')[::-1]
                       + struct.pack('<Q', len(native.payload)) + native.payload)
    elif isinstance(value, (list, tuple)):
        out.append(b'\x06' + struct.pack('<I', len(value)))
        for item in value:
            _write(item, out)
    elif isinstance(value, Ref):
        n, raw = _text(value.path)
        out.append(b'\xff' + struct.pack('<I', n) + raw)
    else:
        raise TypeError(f'cannot encode {type(value).__name__}')


def dumps(value):
    out = []
    _write(value, out)
    body = b''.join(out)
    return HEADER + struct.pack('<Q', len(body)) + body


class _Reader:
    def __init__(self, data):
        self.data, self.pos = data, 22

    def num(self, fmt):
        value, = struct.unpack_from('<' + fmt, self.data, self.pos)
        self.pos += struct.calcsize('<' + fmt)
        return value

    def raw(self, n):
        value = self.data[self.pos:self.pos + n]
        if len(value) != n:
            raise ValueError('truncated data')
        self.pos += n
        return value

    def text(self, n):
        return self.raw(2 * n).decode('utf-16-le')

    def value(self):
        kind = self.num('B')
        if kind == 0:
            return None
        if kind == 3:
            return self.text(self.num('I'))
        if kind == 4:
            return self.num('d')
        if kind == 5:
            result = {}
            while True:
                n = self.num('H')
                if n == 0xFFFF:
                    return result
                if n == 0xFFFD:
                    code = self.raw(4)[::-1].decode('latin-1')
                    result[NATIVE] = Native(code, self.raw(self.num('Q')))
                    return result
                key = self.text(n)
                result[key] = self.value()
        if kind == 6:
            return [self.value() for _ in range(self.num('I'))]
        if kind == 0xFF:
            return Ref(self.text(self.num('I')))
        raise ValueError(f'unknown value type {kind} at byte {self.pos - 1}')


def loads(data):
    if data[:14] != HEADER:
        raise ValueError('not an RVLB blob')
    size, = struct.unpack_from('<Q', data, 14)
    if size != len(data) - 22:
        raise ValueError('RVLB length does not match the file')
    reader = _Reader(data)
    value = reader.value()
    if reader.pos != len(data):
        raise ValueError('unread bytes after the value')
    return value


# The two payloads every released file carries.
RESOURCES_FOLDER = {NATIVE: Native('JFol', bytes.fromhex(
    '000000000b0000002f005200450053004f00550052004300450053002f0000000000'))}
EXPORT_CLASS = Native('****', bytes.fromhex('000007005f004500780070006f0072007400'))
