"""Writes web/icon.svg: a dot-matrix pointer on black, with one red dot."""

from pathlib import Path

GRID = 9
PITCH = 44
RADIUS = 15
SIZE = 512
ARROW = [
    "..X......",
    "..XX.....",
    "..XXX....",
    "..XXXX...",
    "..XXXXX..",
    "..XXXXXX.",
    "..XXX....",
    "..X.XX...",
    ".....XX..",
]
RED = (1, 7)


def dot(col: int, row: int, fill: str) -> str:
    origin = (SIZE - PITCH * (GRID - 1)) / 2
    return f'<circle cx="{origin + col * PITCH:g}" cy="{origin + row * PITCH:g}" r="{RADIUS}" fill="{fill}"/>'


def main() -> None:
    dots = []
    for row, line in enumerate(ARROW):
        for col, cell in enumerate(line):
            fill = "#e5262a" if (row, col) == RED else "#f2f2f2" if cell == "X" else "#1a1a1c"
            dots.append(dot(col, row, fill))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SIZE} {SIZE}">'
           f'<rect width="{SIZE}" height="{SIZE}" fill="#000"/>{"".join(dots)}</svg>\n')
    (Path(__file__).resolve().parent.parent / "web" / "icon.svg").write_text(svg)


if __name__ == "__main__":
    main()
