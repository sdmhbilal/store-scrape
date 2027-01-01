def normalize_gtin(value: str) -> tuple[str, bool]:
    """Return the code to store and whether it is a valid UPC, EAN or GTIN.

    Valid codes are padded to 14 digits, so the same code always compares equal.
    """
    digits = value.strip().replace("-", "").replace(" ", "")
    if not (digits.isascii() and digits.isdigit()) or len(digits) not in (8, 12, 13, 14):
        return digits, False
    padded = digits.zfill(14)
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(padded[:13]))
    valid = int(padded) > 0 and (10 - total % 10) % 10 == int(padded[13])
    return (padded, True) if valid else (digits, False)
