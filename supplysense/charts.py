"""Shared chart style for the notebooks."""
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

BLUE, ORANGE, INK, MUTED, GRID = "#257de0", "#f47230", "#191919", "#666666", "#e7e7e7"


def axes(title: str, ylabel: str = "", size=(9, 3.6)):
    fig, ax = plt.subplots(figsize=size, facecolor="white", layout="constrained")
    ax.set_title(title, loc="left", color=INK, fontsize=12)
    ax.set_ylabel(ylabel, color=MUTED)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#c2c2c2")
    ax.tick_params(colors=MUTED, length=0)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    return ax


def line(df, x, y, title, ylabel=""):
    ax = axes(title, ylabel)
    ax.plot(df[x], df[y], color=BLUE, linewidth=2, solid_capstyle="round")
    ax.set_ylim(bottom=0)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if abs(v) >= 10 or v == int(v) else f"{v:g}"))
    return ax


def bars(df, label, value, title, fmt="{:,.0f}"):
    """Horizontal bars with the value at the tip."""
    df = df.iloc[::-1]
    ax = axes(title, size=(9, 0.42 * len(df) + 1))
    b = ax.barh(df[label].astype(str), df[value], color=BLUE, height=0.55)
    ax.bar_label(b, labels=[fmt.format(v) for v in df[value]], padding=4, color=INK, fontsize=9)
    ax.grid(False)
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    ax.margins(x=0.1)
    return ax
