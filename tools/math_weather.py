"""Safe AST calculator, live weather, system clock, and currency exchange tools."""

from __future__ import annotations

import ast
import operator
import re
import urllib.parse
from datetime import datetime
import requests

from tools.base import get_dep, pick_arg

_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_ast_node(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    ):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large (max magnitude 1000).")
        return _BINARY_OPS[type(node.op)](left, right)
    raise ValueError(f"Unsupported syntax in math expression: {type(node).__name__}")


def calculator(expression: str = "", **kwargs) -> str:
    """Evaluate a math expression safely using AST (supports +, -, *, /, //, %, **, unary -, and parentheses)."""
    try:
        expr = pick_arg(expression, kwargs, "expr", "formula", "math", "query")
        if not expr:
            return "Error: Empty math expression."
        tree = ast.parse(expr, mode="eval")
        result = _eval_ast_node(tree)
        if isinstance(result, float) and result.is_integer():
            formatted = str(int(result))
        else:
            formatted = f"{result:.6g}" if isinstance(result, float) else str(result)
        return f"Result of {expr} = {formatted}"
    except Exception as e:
        return f"Error: {e}"


def get_weather(city: str = "", **kwargs) -> str:
    """Get the current weather and temperature for a given city name."""
    target_city = pick_arg(city, kwargs, "location", "place", "query") or "Chennai"
    try:
        req = get_dep("requests", requests)
        url = f"https://wttr.in/{urllib.parse.quote(target_city)}?format=%C+%t+(Feels+like+%f),+Humidity:+%h"
        response = req.get(
            url,
            headers={"User-Agent": "curl/8.0"},
            timeout=10,
        )
        if response.status_code == 200 and response.text.strip():
            return f"Weather in {target_city}: {response.text.strip()}"
        return f"Could not fetch weather for {target_city} (HTTP {response.status_code})."
    except Exception as e:
        return f"Weather error: {e}"


def get_current_datetime(query: str = "", **kwargs) -> str:
    """Return the exact current local system date, time, day of week, and timezone."""
    try:
        now = datetime.now().astimezone()
        tz_name = now.tzname() or "Local Time"
        return (
            f"Current Date: {now.strftime('%A, %B %d, %Y')}\n"
            f"Current Time: {now.strftime('%I:%M:%S %p')} ({now.strftime('%H:%M:%S')})\n"
            f"Timezone: {tz_name}"
        )
    except Exception as e:
        return f"DateTime error: {e}"


_CURRENCY_ALIASES = {
    "dollar": "USD", "dollars": "USD", "usd": "USD", "$": "USD",
    "rupee": "INR", "rupees": "INR", "inr": "INR", "rs": "INR", "₹": "INR",
    "euro": "EUR", "euros": "EUR", "eur": "EUR", "€": "EUR",
    "pound": "GBP", "pounds": "GBP", "gbp": "GBP", "£": "GBP",
    "yen": "JPY", "jpy": "JPY", "¥": "JPY",
    "aud": "AUD", "cad": "CAD", "sgd": "SGD", "aed": "AED", "chf": "CHF", "cny": "CNY",
}


def _parse_currency_query(raw: str) -> tuple[float, str, str]:
    text = (raw or "").strip()
    amt = 1.0
    m_amt = re.search(r"\b(\d+(?:\.\d+)?)\b", text)
    if m_amt:
        try:
            amt = float(m_amt.group(1))
        except ValueError:
            amt = 1.0

    codes: list[str] = []
    for tok in re.findall(r"[A-Za-z$€£¥₹]+", text):
        low = tok.lower()
        if low in _CURRENCY_ALIASES:
            code = _CURRENCY_ALIASES[low]
            if code not in codes:
                codes.append(code)
        elif tok.isupper() and len(tok) == 3 and tok not in codes:
            codes.append(tok)

    src = codes[0] if len(codes) >= 1 else "USD"
    dst = codes[1] if len(codes) >= 2 else ("INR" if src != "INR" else "USD")
    return amt, src, dst


def get_currency_rate(
    amount: str = "1",
    from_currency: str = "",
    to_currency: str = "",
    **kwargs,
) -> str:
    """Fetch live foreign currency exchange rate via ExchangeRate API."""
    try:
        raw_query = pick_arg("", kwargs, "query", "pair", "q")
        req = get_dep("requests", requests)
        if raw_query and not (from_currency and to_currency):
            amt_val, src_code, dst_code = _parse_currency_query(raw_query)
        else:
            try:
                amt_val = float(str(amount or "1").strip())
            except ValueError:
                amt_val = 1.0
            src_code = (from_currency or "USD").strip().upper()[:3]
            dst_code = (to_currency or "INR").strip().upper()[:3]

        url = f"https://open.er-api.com/v6/latest/{urllib.parse.quote(src_code)}"
        resp = req.get(url, headers={"User-Agent": "Ace-Local-Agent/1.0"}, timeout=8)
        if resp.status_code != 200:
            return f"Currency error: Exchange API returned HTTP {resp.status_code}."
        data = resp.json() if hasattr(resp, "json") else {}
        rates = data.get("rates") or {}
        if dst_code not in rates:
            return f"Currency error: Unsupported currency code '{dst_code}'."
        rate = float(rates[dst_code])
        converted = amt_val * rate
        updated = data.get("time_last_update_utc", "latest")
        return (
            f"Live Exchange Rate ({src_code} -> {dst_code}):\n"
            f"{amt_val:g} {src_code} = {converted:,.4f} {dst_code} "
            f"(1 {src_code} = {rate:,.4f} {dst_code}; updated: {updated})"
        )
    except Exception as e:
        return f"Currency error: {e}"
