"""Local QR Code (ISO/IEC 18004) encoder. Byte mode, ECC M, versions 1-20."""

from __future__ import annotations

ECC_M_PER_BLOCK = [
    0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26,
]
ECC_M_BLOCKS = [
    0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16,
]

_EXP = [0] * 512
_LOG = [0] * 256
_value = 1
for _index in range(255):
    _EXP[_index] = _value
    _LOG[_value] = _index
    _value <<= 1
    if _value & 0x100:
        _value ^= 0x11D
for _index in range(255, 512):
    _EXP[_index] = _EXP[_index - 255]


def _gf_mul(left: int, right: int) -> int:
    if left == 0 or right == 0:
        return 0
    return _EXP[_LOG[left] + _LOG[right]]


def _rs_generator(degree: int) -> list[int]:
    result = [1]
    for index in range(degree):
        nxt = [0] * (len(result) + 1)
        for offset, coeff in enumerate(result):
            nxt[offset] ^= coeff
            nxt[offset + 1] ^= _gf_mul(coeff, _EXP[index])
        result = nxt
    return result


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    generator = _rs_generator(degree)
    ecc = [0] * degree
    for byte in data:
        factor = byte ^ ecc[0]
        ecc = ecc[1:] + [0]
        if factor:
            for index in range(degree):
                ecc[index] ^= _gf_mul(generator[index + 1], factor)
    return ecc


def _raw_modules(version: int) -> int:
    result = (16 * version + 128) * version + 64
    if version >= 2:
        aligns = version // 7 + 2
        result -= (25 * aligns - 10) * aligns - 55
        if version >= 7:
            result -= 36
    return result


def _data_codewords(version: int) -> int:
    return _raw_modules(version) // 8 - ECC_M_PER_BLOCK[version] * ECC_M_BLOCKS[version]


def _alignment_positions(version: int) -> list[int]:
    if version == 1:
        return []
    count = version // 7 + 2
    size = version * 4 + 17
    step = 26 if version == 32 else ((version * 4 + count * 2 + 1) // (count * 2 - 2)) * 2
    positions = [6]
    cursor = size - 7
    for _ in range(count - 1):
        positions.insert(1, cursor)
        cursor -= step
    return positions


def _choose_version(byte_count: int) -> int:
    for version in range(1, 21):
        header_bits = 4 + (8 if version < 10 else 16)
        needed = (header_bits + byte_count * 8 + 7) // 8
        if needed <= _data_codewords(version):
            return version
    raise ValueError("QR payload is too large.")


def _encode_data(payload: bytes, version: int) -> list[int]:
    bits: list[int] = []

    def append(value: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((value >> shift) & 1)

    append(0b0100, 4)
    append(len(payload), 8 if version < 10 else 16)
    for byte in payload:
        append(byte, 8)
    capacity = _data_codewords(version) * 8
    append(0, min(4, capacity - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    data = [int("".join(str(bit) for bit in bits[index:index + 8]), 2) for index in range(0, len(bits), 8)]
    pad = 0xEC
    while len(data) < _data_codewords(version):
        data.append(pad)
        pad ^= 0xEC ^ 0x11
    return data


def _interleave(data: list[int], version: int) -> list[int]:
    block_count = ECC_M_BLOCKS[version]
    ecc_len = ECC_M_PER_BLOCK[version]
    raw = _raw_modules(version) // 8
    short_blocks = block_count - raw % block_count
    short_len = raw // block_count - ecc_len
    blocks: list[list[int]] = []
    ecc_blocks: list[list[int]] = []
    offset = 0
    for index in range(block_count):
        length = short_len + (0 if index < short_blocks else 1)
        chunk = data[offset:offset + length]
        offset += length
        blocks.append(chunk)
        ecc_blocks.append(_rs_remainder(chunk, ecc_len))
    result: list[int] = []
    max_len = max(len(block) for block in blocks)
    for index in range(max_len):
        for block in blocks:
            if index < len(block):
                result.append(block[index])
    for index in range(ecc_len):
        for block in ecc_blocks:
            result.append(block[index])
    return result


class _Canvas:
    def __init__(self, version: int) -> None:
        self.version = version
        self.size = version * 4 + 17
        self.modules = [[False] * self.size for _ in range(self.size)]
        self.reserved = [[False] * self.size for _ in range(self.size)]

    def set(self, row: int, col: int, dark: bool, reserve: bool = True) -> None:
        self.modules[row][col] = dark
        if reserve:
            self.reserved[row][col] = True

    def in_bounds(self, row: int, col: int) -> bool:
        return 0 <= row < self.size and 0 <= col < self.size


def _draw_finder(canvas: _Canvas, row: int, col: int) -> None:
    for dy in range(-1, 8):
        for dx in range(-1, 8):
            rr, cc = row + dy, col + dx
            if not canvas.in_bounds(rr, cc):
                continue
            dark = 0 <= dy <= 6 and 0 <= dx <= 6 and (dy in {0, 6} or dx in {0, 6} or (2 <= dy <= 4 and 2 <= dx <= 4))
            canvas.set(rr, cc, dark)


def _draw_alignment(canvas: _Canvas, row: int, col: int) -> None:
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            canvas.set(row + dy, col + dx, max(abs(dx), abs(dy)) != 1)


def _draw_function_patterns(canvas: _Canvas) -> None:
    size = canvas.size
    _draw_finder(canvas, 0, 0)
    _draw_finder(canvas, 0, size - 7)
    _draw_finder(canvas, size - 7, 0)
    for index in range(8, size - 8):
        canvas.set(6, index, index % 2 == 0)
        canvas.set(index, 6, index % 2 == 0)
    positions = _alignment_positions(canvas.version)
    last = len(positions) - 1
    for i, row in enumerate(positions):
        for j, col in enumerate(positions):
            if (i == 0 and j == 0) or (i == 0 and j == last) or (i == last and j == 0):
                continue
            _draw_alignment(canvas, row, col)
    canvas.set(size - 8, 8, True)
    for index in range(9):
        canvas.reserved[8][index] = True
        canvas.reserved[index][8] = True
    for index in range(8):
        canvas.reserved[8][size - 1 - index] = True
        canvas.reserved[size - 1 - index][8] = True
    if canvas.version >= 7:
        for index in range(6):
            for offset in range(3):
                canvas.reserved[index][size - 11 + offset] = True
                canvas.reserved[size - 11 + offset][index] = True


def _mask_bit(mask: int, row: int, col: int) -> bool:
    if mask == 0:
        return (row + col) % 2 == 0
    if mask == 1:
        return row % 2 == 0
    if mask == 2:
        return col % 3 == 0
    if mask == 3:
        return (row + col) % 3 == 0
    if mask == 4:
        return (row // 2 + col // 3) % 2 == 0
    if mask == 5:
        return (row * col) % 2 + (row * col) % 3 == 0
    if mask == 6:
        return ((row * col) % 2 + (row * col) % 3) % 2 == 0
    return ((row + col) % 2 + (row * col) % 3) % 2 == 0


def _place_data(canvas: _Canvas, codewords: list[int], mask: int) -> None:
    bits = [(byte >> shift) & 1 for byte in codewords for shift in range(7, -1, -1)]
    remainder = _raw_modules(canvas.version) % 8
    bits.extend([0] * remainder)
    index = 0
    size = canvas.size
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for delta in (0, 1):
                cc = col - delta
                if canvas.reserved[row][cc]:
                    continue
                dark = bool(bits[index]) if index < len(bits) else False
                index += 1
                if _mask_bit(mask, row, cc):
                    dark = not dark
                canvas.modules[row][cc] = dark
        upward = not upward
        col -= 2


def _format_bits(mask: int) -> int:
    data = (0b00 << 3) | mask  # ECC M
    bits = data << 10
    generator = 0b10100110111
    for shift in range(14, 9, -1):
        if (bits >> shift) & 1:
            bits ^= generator << (shift - 10)
    return ((data << 10) | bits) ^ 0b101010000010010


def _version_bits(version: int) -> int:
    bits = version << 12
    generator = 0b1111100100101
    for shift in range(17, 11, -1):
        if (bits >> shift) & 1:
            bits ^= generator << (shift - 12)
    return (version << 12) | bits


def _draw_format(canvas: _Canvas, mask: int) -> None:
    bits = _format_bits(mask)
    size = canvas.size

    def bit(index: int) -> bool:
        return ((bits >> index) & 1) == 1

    for index in range(6):
        canvas.set(8, index, bit(index))
    canvas.set(8, 7, bit(6))
    canvas.set(8, 8, bit(7))
    canvas.set(7, 8, bit(8))
    for index in range(9, 15):
        canvas.set(14 - index, 8, bit(index))
    for index in range(8):
        canvas.set(size - 1 - index, 8, bit(index))
    for index in range(8, 15):
        canvas.set(8, size - 15 + index, bit(index))
    canvas.set(size - 8, 8, True)
    if canvas.version >= 7:
        version_bits = _version_bits(canvas.version)
        for index in range(18):
            dark = ((version_bits >> index) & 1) == 1
            row, col = index // 3, size - 11 + index % 3
            canvas.set(row, col, dark)
            canvas.set(col, row, dark)


def _penalty(modules: list[list[bool]]) -> int:
    size = len(modules)
    score = 0
    for row in modules:
        run = 1
        for index in range(1, size):
            if row[index] == row[index - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for col in range(size):
        run = 1
        for row in range(1, size):
            if modules[row][col] == modules[row - 1][col]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for row in range(size - 1):
        for col in range(size - 1):
            if modules[row][col] == modules[row][col + 1] == modules[row + 1][col] == modules[row + 1][col + 1]:
                score += 3
    finder = [True, False, True, True, True, False, True, False, False, False, False]
    finder_rev = list(reversed(finder))
    for row in range(size):
        for col in range(size - 10):
            window = modules[row][col:col + 11]
            if window == finder or window == finder_rev:
                score += 40
    for col in range(size):
        for row in range(size - 10):
            window = [modules[row + offset][col] for offset in range(11)]
            if window == finder or window == finder_rev:
                score += 40
    dark = sum(cell for row in modules for cell in row)
    percent = dark * 100 / (size * size)
    score += int(abs(percent - 50) // 5) * 10
    return score


def encode_matrix(text: str) -> list[list[bool]]:
    payload = text.encode("utf-8")
    version = _choose_version(len(payload))
    data = _interleave(_encode_data(payload, version), version)
    best: list[list[bool]] | None = None
    best_score = 10**9
    for mask in range(8):
        canvas = _Canvas(version)
        _draw_function_patterns(canvas)
        _place_data(canvas, data, mask)
        _draw_format(canvas, mask)
        score = _penalty(canvas.modules)
        if score < best_score:
            best_score = score
            best = [row[:] for row in canvas.modules]
    assert best is not None
    return best


def qr_svg(text: str, size: int = 280) -> str:
    matrix = encode_matrix(text)
    modules = len(matrix)
    quiet = 4
    dim = modules + quiet * 2
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" width="{size}" height="{size}" shape-rendering="crispEdges">',
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>',
    ]
    for row, values in enumerate(matrix):
        col = 0
        while col < modules:
            if not values[col]:
                col += 1
                continue
            start = col
            while col < modules and values[col]:
                col += 1
            parts.append(
                f'<rect x="{start + quiet}" y="{row + quiet}" width="{col - start}" height="1" fill="#000000"/>'
            )
    parts.append("</svg>")
    return "".join(parts)
