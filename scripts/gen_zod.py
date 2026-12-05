#!/usr/bin/env python3
"""Generate protocol.schema.json and protocol.gen.ts from backend/api/protocol.py.

Usage:
  python scripts/gen_zod.py          # write files
  python scripts/gen_zod.py --check  # exit non-zero if committed files are stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.api.protocol import (  # noqa: E402
    CLIENT_MESSAGE_ADAPTER,
    PROTOCOL_VERSION,
    SERVER_MESSAGE_ADAPTER,
    BinaryTag,
    CloseCode,
    ErrorCode,
)

SCHEMA_PATH = REPO_ROOT / "frontend" / "src" / "types" / "protocol.schema.json"
TS_PATH = REPO_ROOT / "frontend" / "src" / "types" / "protocol.gen.ts"


def build_combined_schema() -> dict[str, Any]:
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "client": CLIENT_MESSAGE_ADAPTER.json_schema(mode="validation"),
        "server": SERVER_MESSAGE_ADAPTER.json_schema(mode="validation"),
    }


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _ts_ident(name: str) -> str:
    return f"{name}Schema"


def _schema_to_zod(node: dict[str, Any], defs: dict[str, Any]) -> str:
    if "$ref" in node:
        return _ts_ident(_ref_name(node["$ref"]))

    if "const" in node:
        return f"z.literal({json.dumps(node['const'])})"

    if "enum" in node:
        vals = node["enum"]
        if len(vals) == 1:
            return f"z.literal({json.dumps(vals[0])})"
        if all(isinstance(v, str) for v in vals):
            return f"z.enum([{', '.join(json.dumps(v) for v in vals)}])"
        lits = ", ".join(f"z.literal({json.dumps(v)})" for v in vals)
        return f"z.union([{lits}])"

    if "anyOf" in node or "oneOf" in node:
        variants = node.get("anyOf") or node.get("oneOf") or []
        non_null = [v for v in variants if v.get("type") != "null"]
        has_null = len(non_null) < len(variants)

        disc = node.get("discriminator")
        if disc and "propertyName" in disc and not has_null:
            prop = disc["propertyName"]
            members = ", ".join(_schema_to_zod(v, defs) for v in non_null)
            return f"z.discriminatedUnion({json.dumps(prop)}, [{members}])"

        if len(non_null) == 1:
            inner = _schema_to_zod(non_null[0], defs)
            return f"{inner}.nullable()" if has_null else inner

        members = ", ".join(_schema_to_zod(v, defs) for v in non_null)
        expr = f"z.union([{members}])"
        return f"{expr}.nullable()" if has_null else expr

    t = node.get("type")
    if t == "string":
        return "z.string()"
    if t == "integer":
        expr = "z.number().int()"
        if "minimum" in node:
            expr += f".min({node['minimum']})"
        return expr
    if t == "number":
        expr = "z.number()"
        if "minimum" in node:
            expr += f".min({node['minimum']})"
        return expr
    if t == "boolean":
        return "z.boolean()"
    if t == "null":
        return "z.null()"
    if t == "array":
        items = node.get("items")
        inner = _schema_to_zod(items, defs) if isinstance(items, dict) else "z.unknown()"
        return f"z.array({inner})"
    if t == "object":
        props = node.get("properties")
        if not props:
            return "z.record(z.string(), z.unknown())"
        required = set(node.get("required", []))
        lines: list[str] = []
        for key, prop_schema in props.items():
            zod_expr = _schema_to_zod(prop_schema, defs)
            is_discriminator = key == "type" and "const" in prop_schema
            if key not in required and not is_discriminator:
                zod_expr = f"{zod_expr}.optional()"
            lines.append(f"  {json.dumps(key)}: {zod_expr},")
        body = "\n".join(lines)
        return f"z.object({{\n{body}\n}})"

    return "z.unknown()"


def _collect_refs(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        if "$ref" in node:
            out.append(_ref_name(node["$ref"]))
        for v in node.values():
            _collect_refs(v, out)
    elif isinstance(node, list):
        for item in node:
            _collect_refs(item, out)


def _topo_sort_defs(defs: dict[str, Any]) -> list[str]:
    visited: set[str] = set()
    order: list[str] = []

    def visit(name: str) -> None:
        if name in visited or name not in defs:
            return
        visited.add(name)
        refs: list[str] = []
        _collect_refs(defs[name], refs)
        for r in refs:
            visit(r)
        order.append(name)

    for k in sorted(defs):
        visit(k)
    return order


def generate_ts(combined: dict[str, Any]) -> str:
    client_schema = combined["client"]
    server_schema = combined["server"]

    merged_defs: dict[str, Any] = {}
    merged_defs.update(client_schema.get("$defs", {}))
    merged_defs.update(server_schema.get("$defs", {}))

    ordered_defs = _topo_sort_defs(merged_defs)

    lines: list[str] = [
        "// AUTO-GENERATED by scripts/gen_zod.py from backend/api/protocol.py.",
        "// Do not edit manually; run `python scripts/gen_zod.py` to regenerate.",
        "",
        "import { z } from 'zod';",
        "",
        f"export const PROTOCOL_VERSION = {PROTOCOL_VERSION} as const;",
        "",
        "export const BinaryTag = {",
        *(f"  {tag.name}: 0x{tag.value:02x}," for tag in BinaryTag),
        "} as const;",
        "export type BinaryTagValue = (typeof BinaryTag)[keyof typeof BinaryTag];",
        "",
        "export const CloseCode = {",
        *(f"  {code.name}: {code.value}," for code in CloseCode),
        "} as const;",
        "export type CloseCodeValue = (typeof CloseCode)[keyof typeof CloseCode];",
        "",
        "export const ErrorCodeValues = {",
        *(f"  {err.name}: {json.dumps(err.value)}," for err in ErrorCode),
        "} as const;",
        "",
    ]

    for def_name in ordered_defs:
        zod_expr = _schema_to_zod(merged_defs[def_name], merged_defs)
        ident = _ts_ident(def_name)
        lines.append(f"export const {ident} = {zod_expr};")
        lines.append(f"export type {def_name} = z.infer<typeof {ident}>;")
        lines.append("")

    client_zod = _schema_to_zod(client_schema, merged_defs)
    server_zod = _schema_to_zod(server_schema, merged_defs)

    lines.extend([
        f"export const clientMessageSchema = {client_zod};",
        "export type ClientMessage = z.infer<typeof clientMessageSchema>;",
        "",
        f"export const serverMessageSchema = {server_zod};",
        "export type ServerMessage = z.infer<typeof serverMessageSchema>;",
        "",
        "export type ConversationState = StateMessage['state'];",
        "export type LangPin = SetLangMessage['pin'];",
        "export type RouteMode = RouteMessage['mode'];",
        "export type Percept = PerceptMessage;",
        "",
    ])

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate v4 protocol schema and Zod types.")
    parser.add_argument("--check", action="store_true", help="Verify committed files match generated output.")
    args = parser.parse_args()

    combined = build_combined_schema()
    schema_text = json.dumps(combined, indent=2, sort_keys=True) + "\n"
    ts_text = generate_ts(combined)

    if args.check:
        ok = True
        if not SCHEMA_PATH.exists() or SCHEMA_PATH.read_text(encoding="utf-8") != schema_text:
            print(f"STALE: {SCHEMA_PATH}", file=sys.stderr)
            ok = False
        if not TS_PATH.exists() or TS_PATH.read_text(encoding="utf-8") != ts_text:
            print(f"STALE: {TS_PATH}", file=sys.stderr)
            ok = False
        return 0 if ok else 1

    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(schema_text, encoding="utf-8")
    TS_PATH.write_text(ts_text, encoding="utf-8")
    print(f"Wrote {SCHEMA_PATH.relative_to(REPO_ROOT)} and {TS_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
