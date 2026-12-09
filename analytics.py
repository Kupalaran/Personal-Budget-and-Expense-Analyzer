"""Analytics and chart generation with pandas + Matplotlib.

Syllabus topics: VARIABLES, ARITHMETIC, DICTIONARIES, LOOPS, FUNCTIONS, RECURSION,
POLYMORPHISM, EXCEPTIONS, FILE I/O
* pandas turns the transaction rows into a DataFrame and aggregates them.
* ``group_totals()`` walks the nested CATEGORY_TREE recursively (50/30/20 report).
* ``budget_status()`` asks each Budget object to evaluate itself (polymorphism).
* Results are returned as plain dictionaries so templates and tests can use them.
* Charts are drawn with Matplotlib's non-GUI "Agg" backend into PNG bytes, which
  the dashboard embeds as base64 data URIs (no files left on the server).
"""
import base64
import io
import os

import matplotlib

matplotlib.use("Agg")  # must be set before pyplot is imported; no display on servers
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402
import pandas as pd  # noqa: E402

from config import CATEGORY_TREE, GROUP_TARGETS  # noqa: E402
from models.budget import Budget, classify_usage, safe_percent  # noqa: E402,F401  (re-exported)

# Chart colours (validated colour-blind-safe pair) and neutral inks.
INCOME_COLOR = "#257de0"
EXPENSE_COLOR = "#f47230"
SINGLE_SERIES_COLOR = "#257de0"
TEXT_COLOR = "#191919"
MUTED_TEXT = "#666666"
GRID_COLOR = "#e6e6e6"

DF_COLUMNS = ["id", "date", "type", "category", "amount", "note"]


# ---------------------------------------------------------------------------
# DataFrame helpers
# ---------------------------------------------------------------------------
def transactions_to_dataframe(rows):
    """Convert a list of transaction dicts into a typed DataFrame.

    Adds a 'month' column ('YYYY-MM'). Always returns the same columns, even
    when there are no rows, so later code never has to special-case it.
    """
    if not rows:
        df = pd.DataFrame(columns=DF_COLUMNS + ["month"])
        df["amount"] = df["amount"].astype(float)
        return df
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d", errors="coerce")
    df = df.dropna(subset=["date"])
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    df["month"] = df["date"].dt.strftime("%Y-%m")
    return df


def month_totals(df, month):
    """Income, expense, net and savings rate for one month as a dictionary."""
    month_df = df[df["month"] == month]
    income = float(month_df.loc[month_df["type"] == "income", "amount"].sum())
    expense = float(month_df.loc[month_df["type"] == "expense", "amount"].sum())
    net = income - expense
    return {
        "income": round(income, 2),
        "expense": round(expense, 2),
        "net": round(net, 2),
        "savings_rate": safe_percent(net, income),  # None when there is no income
        "count": int(len(month_df)),
    }


def category_breakdown(df, month=None, type_="expense"):
    """Totals per category {category: amount}, largest first."""
    subset = df[df["type"] == type_]
    if month:
        subset = subset[subset["month"] == month]
    if subset.empty:
        return {}
    totals = subset.groupby("category")["amount"].sum().sort_values(ascending=False)
    return {category: round(float(amount), 2) for category, amount in totals.items()}


def monthly_summary(df, months=None):
    """{'YYYY-MM': {'income': x, 'expense': y, 'net': z}} in chronological order.

    If ``months`` is given, those months are always present (zero-filled).
    """
    summary = {}
    if not df.empty:
        pivot = df.pivot_table(index="month", columns="type", values="amount",
                               aggfunc="sum", fill_value=0.0)
        for month, row in pivot.iterrows():
            income = float(row.get("income", 0.0))
            expense = float(row.get("expense", 0.0))
            summary[month] = {"income": round(income, 2), "expense": round(expense, 2),
                              "net": round(income - expense, 2)}
    if months:
        for month in months:
            summary.setdefault(month, {"income": 0.0, "expense": 0.0, "net": 0.0})
        summary = {m: summary[m] for m in months}
    return dict(sorted(summary.items()))


def last_n_months(end_month, n=6):
    """['2026-07', ..., '2026-12'] ending at end_month inclusive."""
    end = pd.Period(end_month, freq="M")
    return [str(end - offset) for offset in range(n - 1, -1, -1)]


def category_month_table(df):
    """Nested dict {month: {category: total_expense}} for the summary table."""
    expenses = df[df["type"] == "expense"]
    table = {}
    for (month, category), amount in expenses.groupby(["month", "category"])["amount"].sum().items():
        table.setdefault(month, {})[category] = round(float(amount), 2)
    return dict(sorted(table.items(), reverse=True))


# ---------------------------------------------------------------------------
# Budget warnings
# ---------------------------------------------------------------------------
def budget_status(spending, limits):
    """Compare spending against limits.

    spending: {category: amount spent this month}
    limits:   {category or 'Overall': monthly limit}
    Returns a list of dicts (one per limit) with spent, remaining, percent,
    bar width and status, ready for progress bars in the template. Each limit
    becomes a Budget or OverallBudget object; ``evaluate()`` is polymorphic.
    """
    return [Budget.for_category(category, limit).evaluate(spending) for category, limit in limits.items()]


def budget_alerts(statuses):
    """Only the budgets that need attention, worst first."""
    order = {"over": 0, "warning": 1}
    alerts = [s for s in statuses if s["status"] in order]
    return sorted(alerts, key=lambda s: (order[s["status"]], -s["percent"]))


# ---------------------------------------------------------------------------
# Needs vs wants (50/30/20 rule) - recursion over a category tree
# ---------------------------------------------------------------------------
def group_totals(node, spending, name="All spending", depth=0):
    """Recursively add up spending for a tree of category groups.

    ``node`` is either a category name (str), a list of nodes, or a dict of
    {group name: node}. Base case: a single category name, whose total is read
    straight from ``spending``. Every other node's total is the sum of its
    children's totals, so groups can be nested to any depth.
    Returns {"name", "total", "depth", "children"}.
    """
    if isinstance(node, str):  # base case: a leaf category
        return {"name": node, "total": round(float(spending.get(node, 0.0)), 2), "depth": depth, "children": []}
    if isinstance(node, dict):
        children = [group_totals(child, spending, child_name, depth + 1) for child_name, child in node.items()]
    else:  # list or tuple of nodes
        children = [group_totals(child, spending, child, depth + 1) for child in node]
    return {"name": name, "total": round(sum(c["total"] for c in children), 2), "depth": depth, "children": children}


def flatten_groups(group):
    """Turn the nested result of group_totals() into table rows (recursive, depth-first)."""
    rows = [{"name": group["name"], "total": group["total"], "depth": group["depth"],
             "is_group": bool(group["children"])}]
    for child in group["children"]:
        rows.extend(flatten_groups(child))
    return rows


def needs_wants_report(spending, income, tree=None):
    """50/30/20 check: share of income spent on needs and wants, and what was saved."""
    tree = tree or CATEGORY_TREE
    root_name = next(iter(tree))
    root = group_totals(tree[root_name], spending, root_name)
    shares = []
    for group in root["children"]:
        if group["name"] in GROUP_TARGETS:
            shares.append({"name": group["name"], "total": group["total"],
                           "share": safe_percent(group["total"], income),
                           "target": GROUP_TARGETS[group["name"]]})
    saved = round(income - root["total"], 2)
    shares.append({"name": "Savings", "total": saved, "share": safe_percent(saved, income),
                   "target": 100 - sum(GROUP_TARGETS.values())})
    return {"tree": root, "rows": flatten_groups(root), "shares": shares}


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------
def _style_axes(ax):
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID_COLOR)
    ax.tick_params(colors=MUTED_TEXT, labelsize=9, length=0)
    ax.set_axisbelow(True)


def _money_formatter(currency):
    def fmt(value, _pos):
        if abs(value) >= 1000:
            return f"{currency}{value / 1000:,.0f}k" if value % 1000 == 0 else f"{currency}{value / 1000:,.1f}k"
        return f"{currency}{value:,.0f}"
    return FuncFormatter(fmt)


def figure_to_png(fig):
    """Render a Matplotlib figure into PNG bytes and free its memory."""
    buffer = io.BytesIO()
    try:
        fig.savefig(buffer, format="png", dpi=144, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)  # always release the figure, even if saving failed
    return buffer.getvalue()


def png_to_data_uri(png_bytes):
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")


def save_png(png_bytes, path):
    """Write chart bytes to a file (used by the `flask export-charts` command)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(png_bytes)
    return path


def category_chart(breakdown, currency="₱", title="Spending by category"):
    """Horizontal bar chart of {category: amount}. Returns PNG bytes or None if empty."""
    if not breakdown:
        return None
    items = sorted(breakdown.items(), key=lambda kv: kv[1])  # smallest at bottom
    labels = [label for label, _ in items]
    values = [value for _, value in items]
    total = sum(values)

    fig, ax = plt.subplots(figsize=(6.4, 0.5 * len(labels) + 1.2))
    bars = ax.barh(labels, values, color=SINGLE_SERIES_COLOR, height=0.6)
    _style_axes(ax)
    ax.grid(axis="x", color=GRID_COLOR, linewidth=0.8)
    ax.xaxis.set_major_formatter(_money_formatter(currency))
    ax.tick_params(axis="y", colors=TEXT_COLOR, labelsize=10)
    ax.set_title(title, loc="left", fontsize=12, color=TEXT_COLOR, pad=12, fontweight="bold")

    for bar, value in zip(bars, values):
        share = safe_percent(value, total) or 0
        ax.text(bar.get_width(), bar.get_y() + bar.get_height() / 2,
                f"  {currency}{value:,.0f} ({share:.0f}%)",
                va="center", ha="left", fontsize=9, color=TEXT_COLOR)
    ax.set_xlim(0, max(values) * 1.35)
    return figure_to_png(fig)


def trend_chart(summary, currency="₱", title="Income vs. expenses"):
    """Grouped bars of income vs expense per month. Returns PNG bytes or None."""
    if not summary or all(v["income"] == 0 and v["expense"] == 0 for v in summary.values()):
        return None
    months = list(summary.keys())
    labels = [pd.Period(m, freq="M").strftime("%b\n%Y") for m in months]
    income = [summary[m]["income"] for m in months]
    expense = [summary[m]["expense"] for m in months]

    positions = range(len(months))
    width = 0.36
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    ax.bar([p - width / 2 - 0.01 for p in positions], income, width, color=INCOME_COLOR, label="Income")
    ax.bar([p + width / 2 + 0.01 for p in positions], expense, width, color=EXPENSE_COLOR, label="Expenses")
    _style_axes(ax)
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.8)
    ax.set_xticks(list(positions))
    ax.set_xticklabels(labels)
    ax.yaxis.set_major_formatter(_money_formatter(currency))
    ax.set_title(title, loc="left", fontsize=12, color=TEXT_COLOR, pad=24, fontweight="bold")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, frameon=False,
              fontsize=9, labelcolor=TEXT_COLOR, handlelength=1, borderaxespad=0.2)
    return figure_to_png(fig)
