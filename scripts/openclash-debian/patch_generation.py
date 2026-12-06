"""Remove OpenWrt-specific generated hosts from the Debian runtime."""

from pathlib import Path


def patch_generation(path: Path) -> None:
    text = path.read_text()
    marker = "      # Built-in hosts for common OpenWrt router hostnames, resolve to router LAN IP\n"
    end_marker = "      # DNS Loop Check\n"
    assert text.count(marker) == 1 and text.count(end_marker) == 1
    start = text.index(marker)
    end = text.index(end_marker, start)
    text = text[:start] + text[end:]
    old = "(Value['experimental'] ||= {})['quic-go-disable-gso'] = true if quic_gso"
    new = "(Value['experimental'] ||= {})['quic-go-disable-gso'] = quic_gso"
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))
