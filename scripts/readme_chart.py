"""Draw the README chart from the local skyledger data (no plotting library needed).

    uv run python scripts/readme_chart.py            # writes docs/img/recovery-{light,dark}.svg

Monthly passengers per country, as an index where the country's 2023 monthly average is
100, from 2020 on. Colombia counts paying passengers only (that is what Aerocivil
publishes), so its own index is built from ``passengers_paid``. Eurostat's months arrive
about a year late, so Europe's line stops earlier.
"""

from __future__ import annotations

from pathlib import Path

import skyledger as sky

OUT = Path(__file__).resolve().parents[1] / "docs" / "img"
W, H = 880, 420
LEFT, RIGHT, TOP, BOTTOM = 56, 150, 64, 48
# Reference categorical palette, fixed order (light, dark); identity also by direct label.
SERIES = {
    "BR": ("Brazil", "#257de0", "#338ced"),
    "AR": ("Argentina", "#f47230", "#e76624"),
    "CL": ("Chile", "#00b894", "#00a888"),
    "CO": ("Colombia", "#f2a600", "#d28e05"),
    "US": ("United States", "#ee7fac", "#e24d8b"),
    "EU": ("Europe", "#008a17", "#0aac23"),
}
THEMES = {
    "light": {"surface": "#ffffff", "text": "#191919", "muted": "#666666", "grid": "#e6e6e6"},
    "dark": {"surface": "#191919", "text": "#efefef", "muted": "#9c9c9c", "grid": "#333333"},
}

SQL = """
WITH monthly AS (
    -- scheduled traffic; Chile and Eurostat publish no service type, so all of it
    SELECT source_country AS country, year, month,
           sum(CASE WHEN source_country = 'CO' THEN passengers_paid ELSE passengers END) AS pax
    FROM route_monthly
    WHERE year >= 2020 AND (service = 'scheduled' OR source_country IN ('CL', 'EU'))
    GROUP BY ALL
), base AS (
    SELECT country, avg(pax) AS base FROM monthly WHERE year = 2023 GROUP BY ALL
)
SELECT m.country, m.year, m.month, 100 * m.pax / b.base AS idx
FROM monthly m JOIN base b USING (country)
WHERE m.pax > 0
ORDER BY 1, 2, 3
"""


def main() -> None:
    rows = sky.query(SQL).rows()
    series: dict[str, list[tuple[float, float]]] = {}
    for country, year, month, idx in rows:
        if country in SERIES:
            series.setdefault(country, []).append((year + (month - 1) / 12, float(idx)))
    x0 = 2020.0
    x1 = max(x for pts in series.values() for x, _ in pts)
    y1 = max(140.0, max(y for pts in series.values() for _, y in pts))
    OUT.mkdir(parents=True, exist_ok=True)
    for mode, theme in THEMES.items():
        path = OUT / f"recovery-{mode}.svg"
        path.write_text(draw(series, theme, mode, x0, x1, y1), encoding="utf-8")
        print(path)


def draw(
    series: dict[str, list[tuple[float, float]]],
    t: dict[str, str],
    mode: str,
    x0: float,
    x1: float,
    y1: float,
) -> str:
    pw, ph = W - LEFT - RIGHT, H - TOP - BOTTOM

    def sx(x: float) -> float:
        return LEFT + (x - x0) / (x1 - x0) * pw

    def sy(y: float) -> float:
        return TOP + (1 - y / y1) * ph

    font = 'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif"'
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" '
        f'height="{H}" role="img" aria-label="Monthly air passengers by country, '
        f'indexed to the 2023 average, 2020 to {int(x1)}">',
        f'<rect width="{W}" height="{H}" fill="{t["surface"]}"/>',
        f'<text x="{LEFT}" y="28" {font} font-size="17" font-weight="600" fill="{t["text"]}">'
        "Air passengers by country, monthly (2023 average = 100)</text>",
        f'<text x="{LEFT}" y="48" {font} font-size="12" fill="{t["muted"]}">'
        "Official data of ANAC Brasil, ANAC Argentina, JAC Chile, Aerocivil Colombia "
        "(paying passengers), BTS and Eurostat · skyledger</text>",
    ]
    for y in range(0, int(y1) + 1, 20):
        out.append(
            f'<line x1="{LEFT}" x2="{LEFT + pw}" y1="{sy(y):.1f}" y2="{sy(y):.1f}" '
            f'stroke="{t["grid"]}" stroke-width="{1.5 if y == 100 else 1}"/>'
        )
        out.append(
            f'<text x="{LEFT - 8}" y="{sy(y) + 4:.1f}" {font} font-size="11" '
            f'text-anchor="end" fill="{t["muted"]}">{y}</text>'
        )
    for year in range(int(x0), int(x1) + 1):
        out.append(
            f'<text x="{sx(year):.1f}" y="{TOP + ph + 20}" {font} font-size="11" '
            f'text-anchor="middle" fill="{t["muted"]}">{year}</text>'
        )
    ends: list[tuple[float, str, str]] = []
    for code, pts in series.items():
        name, light, dark = SERIES[code]
        color = light if mode == "light" else dark
        d = " ".join(
            f"{'M' if i == 0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for i, (x, y) in enumerate(pts)
        )
        out.append(
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
        )
        lx, ly = pts[-1]
        out.append(
            f'<circle cx="{sx(lx):.1f}" cy="{sy(ly):.1f}" r="4" fill="{color}" '
            f'stroke="{t["surface"]}" stroke-width="2"/>'
        )
        ends.append((sy(ly), name, color))
    # direct labels at the line ends, nudged apart so they never overlap
    ends.sort()
    placed: list[float] = []
    for y, name, color in ends:
        y = max(y, placed[-1] + 16) if placed else y
        placed.append(y)
        out.append(
            f'<rect x="{LEFT + pw + 12}" y="{y - 5:.1f}" width="10" height="10" rx="2" '
            f'fill="{color}"/>'
        )
        out.append(
            f'<text x="{LEFT + pw + 28}" y="{y + 4:.1f}" {font} font-size="12" '
            f'fill="{t["text"]}">{name}</text>'
        )
    out.append("</svg>")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    main()
