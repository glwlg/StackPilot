"""Install the StackPilot presentation layer into the isolated LuCI theme."""

from pathlib import Path


HEADER_INSERT = (
    '\t\t<link rel="stylesheet" href="{{ media }}/stackpilot-openclash.css">\n'
    '\t\t<script defer src="{{ media }}/stackpilot-openclash.js"></script>\n'
)
HEADER_END = "\t</head>"


def themed_header(text: str) -> str:
    if HEADER_INSERT in text:
        return text
    if text.count(HEADER_END) != 1 or "stackpilot-openclash.css" in text or "stackpilot-openclash.js" in text:
        raise RuntimeError("无法识别 OpenClash 页面模板")
    return text.replace(HEADER_END, HEADER_INSERT + HEADER_END, 1)


def install_theme(prefix: Path) -> None:
    header = prefix / "share/ucode/luci/template/themes/bootstrap/header.ut"
    header.write_text(themed_header(header.read_text()))
    target = prefix / "www/luci-static/bootstrap"
    for extension in ("css", "js"):
        (target / f"stackpilot-openclash.{extension}").write_bytes(
            Path(__file__).with_name(f"theme.{extension}").read_bytes()
        )
