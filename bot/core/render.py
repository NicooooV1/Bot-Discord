"""Matplotlib (Agg) graph engine -> discord.File PNG. Dark theme blends with Discord.

Rules: Agg backend; the object-oriented Figure API (NOT pyplot) so renders are safe
from the concurrent asyncio.to_thread worker threads the callers use — pyplot's
global state is not thread-safe. Figures are created standalone (Figure()) and never
registered with pyplot, so they need no explicit close (GC reclaims them). The dark
theme is applied by hand on each axes since we no longer rely on a global rc style.
"""
import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
import discord  # noqa: E402

BG = "#2b2d31"
FG = "#dbdee1"
GRID = "#404249"
SERIES = ["#5865F2", "#57F287", "#FEE75C", "#EB459E", "#ED4245", "#00A8FC",
          "#F0B232", "#B47CFF", "#1ABC9C", "#FFFFFF"]


def _new_fig(title, ylabel, size=(8, 3.2)):
    fig = Figure(figsize=size, dpi=130)
    ax = fig.subplots()
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    for s in ax.spines.values():
        s.set_color(GRID)
    ax.tick_params(colors=FG)
    ax.yaxis.label.set_color(FG)
    ax.title.set_color(FG)
    ax.grid(True, color=GRID, linewidth=0.6, alpha=0.7)
    ax.set_title(title, fontsize=11, fontweight="bold")
    ax.set_ylabel(ylabel, fontsize=9)
    return fig, ax


def _file(fig, filename):
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", facecolor=BG)
    buf.seek(0)
    return discord.File(buf, filename=filename)


def timeseries(title, ylabel, series, filename="graph.png", pct=False):
    """series = {label: (times, values)}. Returns discord.File (or None if all empty)."""
    # drop None points so matplotlib never sees a non-finite value
    clean = {}
    for label, (ts, vals) in series.items():
        pts = [(t, v) for t, v in zip(ts or [], vals or []) if v is not None]
        if pts:
            clean[label] = ([t for t, _ in pts], [v for _, v in pts])
    if not clean:
        return None
    many = len(clean) > 4          # graphe « tout d'un coup » : lisible sans aplats superposés
    fig, ax = _new_fig(title, ylabel, (9, 5) if many else (8, 3.2))
    multi = len(clean) > 1
    for i, (label, (ts, vals)) in enumerate(clean.items()):
        c = SERIES[i % len(SERIES)]
        ts, vals = _cut_gaps(ts, vals)
        ax.plot(ts, vals, color=c, linewidth=1.4 if many else 1.6, label=label)
        if not many:
            ax.fill_between(ts, vals, color=c, alpha=0.12)
    if pct:
        ax.set_ylim(0, 100)
    span = max(max(ts) - min(ts) for ts, _ in clean.values())
    # au-delà de 2 jours, « %H:%M » ne montrait que des « 00:00 » (7d/30d)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m" if span.days >= 2 else "%H:%M"))
    fig.autofmt_xdate(rotation=0, ha="center")
    if many:
        ax.legend(facecolor=BG, edgecolor=GRID, labelcolor=FG, fontsize=7.5, ncol=3,
                  loc="upper center", bbox_to_anchor=(0.5, -0.1))
    elif multi:
        ax.legend(facecolor=BG, edgecolor=GRID, labelcolor=FG, fontsize=8, loc="upper left")
    return _file(fig, filename)


def _cut_gaps(ts, vals):
    """NaN dans les trous de collecte (serveur éteint la nuit) : matplotlib coupe la ligne
    au lieu de tracer une droite trompeuse entre deux jours."""
    if len(ts) < 3:
        return ts, vals
    steps = sorted(b - a for a, b in zip(ts, ts[1:]))
    limit = steps[len(steps) // 2] * 3
    out_t, out_v = [ts[0]], [vals[0]]
    for a, b, v in zip(ts, ts[1:], vals[1:]):
        if b - a > limit:
            out_t.append(a + (b - a) / 2)
            out_v.append(float("nan"))
        out_t.append(b)
        out_v.append(v)
    return out_t, out_v


def barchart(title, ylabel, labels, values, warn=None, crit=None, filename="bar.png"):
    if not values:
        return None
    fig, ax = _new_fig(title, ylabel)
    colors = []
    for v in values:
        if crit is not None and v is not None and v >= crit:
            colors.append("#ED4245")
        elif warn is not None and v is not None and v >= warn:
            colors.append("#FEE75C")
        else:
            colors.append("#57F287")
    ax.bar(range(len(values)), [v or 0 for v in values], color=colors)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=35, ha="right", fontsize=8)
    if warn is not None:
        ax.axhline(warn, color="#FEE75C", linewidth=0.8, linestyle="--", alpha=0.6)
    if crit is not None:
        ax.axhline(crit, color="#ED4245", linewidth=0.8, linestyle="--", alpha=0.6)
    return _file(fig, filename)
