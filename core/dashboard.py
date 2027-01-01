"""Build a dashboard from a CSV. A dashboard is a small JSON 'spec' that the AI can edit."""
import copy
import html
import io
import json

import pandas as pd
import plotly.express as px

from core import llm

AGGS = {"sum", "mean", "count", "min", "max", "median", "nunique"}
TYPES = {"bar", "line", "area", "pie", "scatter", "histogram", "box"}
PALETTES = {
    "blue": ["#2a78d6", "#1baf7a", "#eda100", "#008300", "#4a3aa7", "#e34948"],
    "green": ["#008300", "#1baf7a", "#2a78d6", "#eda100", "#4a3aa7", "#e34948"],
    "warm": ["#eb6834", "#eda100", "#e34948", "#4a3aa7", "#2a78d6", "#1baf7a"],
    "purple": ["#4a3aa7", "#e87ba4", "#2a78d6", "#1baf7a", "#eda100", "#e34948"],
}


def load_csv(data):
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            df = pd.read_csv(io.BytesIO(data), sep=None, engine="python", encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    df.columns = [str(c).strip() for c in df.columns]
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            continue
        values = df[col].dropna().astype(str).str.strip()
        if values.empty:
            continue
        # Numbers written like "1,200" or "₹450"
        numbers = pd.to_numeric(values.str.replace(r"[,₹$€£%]", "", regex=True), errors="coerce")
        if numbers.notna().mean() > 0.95:
            df[col] = numbers.reindex(df.index)
            continue
        if values.str.match(r"^(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4})").mean() > 0.9:
            iso = values.str.match(r"^\d{4}").mean() > 0.9
            # Indian/European files usually write day first
            dates = pd.to_datetime(values, errors="coerce", format="mixed", dayfirst=not iso)
            if dates.notna().mean() > 0.9:
                df[col] = dates.reindex(df.index)
    return df


def column_groups(df):
    numbers, dates, categories = [], [], []
    for col in df.columns:
        s = df[col]
        name = col.lower().replace("_", " ")
        is_id = name == "id" or name.endswith(" id") or col.endswith(("ID", "Id"))
        if pd.api.types.is_datetime64_any_dtype(s):
            dates.append(col)
        elif pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
            if not is_id:
                numbers.append(col)
        elif 1 < s.nunique() <= max(50, len(df) // 2):
            categories.append(col)
    return numbers, dates, categories


def auto_spec(df):
    """Rule-based first dashboard. Works without using any AI quota."""
    numbers, dates, categories = column_groups(df)
    # Rates, prices and ages should be averaged, not added
    def agg(col):
        words = ("price", "rate", "age", "percent", "%", "score", "rating", "discount")
        return "mean" if any(w in col.lower() for w in words) else "sum"

    money = ("sales", "revenue", "amount", "profit", "total", "income", "cost", "expense")
    numbers = sorted(numbers, key=lambda c: (agg(c) != "sum", not any(w in c.lower() for w in money)))
    kpis = [{"label": "Rows", "column": None, "agg": "count"}]
    kpis += [{"label": f"{'Total' if agg(c) == 'sum' else 'Average'} {c}", "column": c, "agg": agg(c)}
             for c in numbers[:3]]
    charts = []
    main = numbers[0] if numbers else None
    how = agg(main) if main else "count"
    label = main or "rows"
    if dates:
        charts.append({"type": "line", "x": dates[0], "y": main, "agg": how,
                       "title": f"{label} over time", "wide": True})
    for col in categories[:3]:
        charts.append({"type": "bar", "x": col, "y": main, "agg": how,
                       "title": f"{label} by {col}", "top_n": 10})
    if main:
        charts.append({"type": "histogram", "x": main, "title": f"Spread of {main}"})
    if len(numbers) > 1:
        charts.append({"type": "scatter", "x": numbers[0], "y": numbers[1],
                       "title": f"{numbers[1]} vs {numbers[0]}"})
    return {"title": "Data Dashboard", "palette": "blue", "filters": categories[:3], "where": [],
            "kpis": kpis, "charts": charts}


def clean_spec(spec, df):
    """Drop anything the AI invented (unknown columns, chart types, etc.)."""
    if not isinstance(spec, dict):
        raise ValueError("The AI did not return a dashboard. Try rewording your request.")
    cols, numbers = set(df.columns), set(column_groups(df)[0])

    def items(key):
        value = spec.get(key)
        return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []

    def valid(col):
        return isinstance(col, str) and col in cols

    def usable(col, agg):
        if agg in ("count", "nunique"):
            return col is None or valid(col)
        return valid(col) and col in numbers

    kpis = []
    for k in items("kpis"):
        agg, col = str(k.get("agg", "sum")), k.get("column")
        if agg in AGGS and usable(col, agg):
            kpis.append({"label": str(k.get("label") or col or "Rows"), "column": col, "agg": agg})
    charts = []
    for c in items("charts"):
        kind, x, y = str(c.get("type")), c.get("x"), c.get("y")
        agg = str(c.get("agg") or ("sum" if y else "count"))
        if kind not in TYPES or not valid(x) or agg not in AGGS:
            continue
        if y is not None and not valid(y):
            continue
        if kind == "scatter" and y is None:
            continue
        if kind in ("bar", "line", "area", "pie") and not usable(y, agg) and not (agg == "count" and y is None):
            continue
        top = c.get("top_n")
        charts.append({"type": kind, "x": x, "y": y, "agg": agg, "title": str(c.get("title") or x),
                       "color": c.get("color") if valid(c.get("color")) else None,
                       "top_n": top if isinstance(top, int) and top > 0 else None,
                       "wide": bool(c.get("wide"))})
    filters = spec.get("filters")
    filters = [f for f in filters if valid(f)] if isinstance(filters, list) else []
    where = [{"column": w["column"], "values": [str(v) for v in w["values"]]}
             for w in items("where") if valid(w.get("column")) and isinstance(w.get("values"), list)]
    palette = str(spec.get("palette"))
    return {"title": str(spec.get("title") or "Data Dashboard"),
            "palette": palette if palette in PALETTES else "blue",
            "filters": filters, "where": where, "kpis": kpis[:8], "charts": charts[:12]}


def edit_spec(spec, df, request):
    numbers, dates, categories = column_groups(df)
    prompt = f"""You edit a dashboard described in JSON.
Columns: {list(df.columns)}
Numeric: {numbers}  Date: {dates}  Category: {categories}
Sample rows: {df.head(3).to_csv(index=False)}
Current JSON: {json.dumps(spec)}
User request (any language): {request}

Schema: title (text); palette ({list(PALETTES)}); filters (column list);
where: [{{column, values (list)}}] permanently keeps only those rows;
kpis: [{{label, column (or null for row count), agg}}];
charts: [{{type, x, y (or null), agg, color (column or null), top_n (int or null), wide (bool), title}}].
type is one of {sorted(TYPES)}; agg is one of {sorted(AGGS)}.
Use exact column names. Change only what was asked. Return the complete JSON only."""
    new = json.loads(llm.ask(prompt, json_mode=True))
    return clean_spec(new, df)


def apply_where(df, spec):
    for rule in spec.get("where", []):
        df = df[df[rule["column"]].astype(str).isin(rule["values"])]
    return df


def kpi_value(df, kpi):
    col, agg = kpi["column"], kpi["agg"]
    value = len(df) if col is None else df[col].agg(agg)
    if pd.isna(value):
        return "-"
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


def make_chart(df, c, palette):
    c = copy.copy(c)
    kind, x, y, color = c["type"], c["x"], c.get("y"), c.get("color")
    style = {"color_discrete_sequence": PALETTES[palette], "title": html.escape(c["title"])}
    if kind == "histogram":
        return px.histogram(df, x=x, color=color, **style)
    if kind in ("scatter", "box"):
        draw = px.scatter if kind == "scatter" else px.box
        return draw(df, x=x, y=y, color=color, **style)

    data = df
    if pd.api.types.is_datetime64_any_dtype(df[x]) and len(df):
        days = (df[x].max() - df[x].min()).days
        period = "D" if days <= 62 else "W" if days <= 200 else "M"
        data = df.assign(**{x: df[x].dt.to_period(period).dt.start_time})
    keys = [x] + ([color] if color and color != x and kind != "pie" else [])
    grouped = data.groupby(keys, dropna=True, observed=True)
    value = "_value"
    if c["agg"] == "count" or y is None:
        table = grouped.size().reset_index(name=value)
    else:
        table = grouped[y].agg(c["agg"]).reset_index(name=value)
    labels = {value: f"{c['agg']} of {y}" if y else "count"}
    if kind in ("bar", "pie"):
        table = table.sort_values(value, ascending=False)
        if c.get("top_n"):
            top = table.groupby(x, observed=True)[value].sum().nlargest(c["top_n"]).index
            table = table[table[x].isin(top)]
    if kind == "pie":
        return px.pie(table, names=x, values=value, labels=labels, hole=0.45, **style)
    draw = {"bar": px.bar, "line": px.line, "area": px.area}[kind]
    return draw(table.sort_values(x) if kind != "bar" else table, x=x, y=value,
                color=color if color in table.columns and color != x else None, labels=labels, **style)


def to_html(df, spec):
    cards = "".join(
        f"<div class='card'><small>{html.escape(k['label'])}</small><h2>{kpi_value(df, k)}</h2></div>"
        for k in spec["kpis"])
    plots = []
    for i, c in enumerate(spec["charts"]):
        figure = make_chart(df, c, spec["palette"])
        plots.append(figure.to_html(full_html=False, include_plotlyjs=(i == 0)))
    return ("<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            "<style>body{font-family:sans-serif;margin:16px}.row{display:flex;flex-wrap:wrap;gap:12px}"
            ".card{border:1px solid #ddd;border-radius:10px;padding:12px 24px}</style>"
            f"<h1>{html.escape(spec['title'])}</h1><div class='row'>{cards}</div>{''.join(plots)}")
