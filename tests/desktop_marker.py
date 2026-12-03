"""Independent decoder for the disposable Windows test window."""

def decode(raw, width, height, stride):
    assert bytes.fromhex("13f7a1") * 12 not in raw, (
        "В кадр попал индикатор диалога согласия"
    )
    assert bytes.fromhex("4fd721") * 12 not in raw, "В кадр попало перекрывающее окно"
    left = bytes.fromhex("fa14ce")
    right = bytes.fromhex("12e5cf")
    for y in range(height):
        row = raw[y * stride : y * stride + width * 3]
        a, b = row.find(left), row.find(right)
        if a >= 0 and a % 3 == 0 and b > a and b % 3 == 0:
            start, step = a / 3, (b - a) / (3 * 33)
            if step < 2:
                continue
            bits = [
                row[3 * int(start + (i + 1.5) * step)] > 128
                for i in range(32)
            ]
            return f"{int(''.join('1' if bit else '0' for bit in bits), 2):08X}"
    raise AssertionError("Код тестового окна отсутствует в пикселях")
