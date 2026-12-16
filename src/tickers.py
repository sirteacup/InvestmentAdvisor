"""One ticker format everywhere: Yahoo's.

Every ticker is converted where it enters the program (config load, model output),
so the rest of the code only ever compares normalized tickers.
"""


def normalize(ticker: str) -> str:
    """Trim, upper case, and dash Canadian class/unit suffixes: bip.un.to -> BIP-UN.TO."""
    t = ticker.strip().upper()
    if t.count(".") > 1:
        base, exch = t.rsplit(".", 1)
        t = f"{base.replace('.', '-')}.{exch}"
    return t
