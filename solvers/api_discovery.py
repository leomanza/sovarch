"""
solvers/api_discovery.py — Dynamic API schema mapper + client generator

Given an unknown URL, this solver:
  1. Probes for OpenAPI/Swagger/GraphQL introspection
  2. Falls back to LLM analysis of the HTML docs
  3. Generates a DynamicAPIClient with auto-typed methods
  4. Saves the discovered schema to the session state

Usage:
    discovery = APIDiscovery()
    client = await discovery.build_client("https://some-unknown-api.xyz")
    result = await client.call("GET", "/users", params={"limit": 10})
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Literal
from urllib.parse import urlparse

import anthropic
import httpx
from pydantic import BaseModel

REQUEST_TIMEOUT = 15.0

# Common OpenAPI spec locations to probe
SPEC_PROBES = [
    "/openapi.json",
    "/swagger.json",
    "/api-docs",
    "/v1/openapi.json",
    "/v2/openapi.json",
    "/v3/openapi.json",
    "/docs/openapi.json",
    "/api/schema",
    "/api/openapi",
    "/schema.json",
]

GRAPHQL_PROBES = ["/graphql", "/api/graphql", "/gql"]

GRAPHQL_INTROSPECTION = {
    "query": """
    {
      __schema {
        queryType { name }
        mutationType { name }
        types {
          name kind
          fields { name args { name type { name kind ofType { name kind } } } type { name kind ofType { name kind } } }
        }
      }
    }
    """
}


# ─────────────────────────────────────────────────────────────────────────────
# Schema models
# ─────────────────────────────────────────────────────────────────────────────

class EndpointSpec(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    description: str
    params: dict[str, str] = {}          # name → type description
    body_schema: dict[str, Any] = {}
    auth_required: bool = True
    example_response: dict[str, Any] = {}


class APISchema(BaseModel):
    base_url: str
    title: str
    auth_type: str = "none"              # none | bearer | api_key | basic
    auth_header: str = "Authorization"
    endpoints: list[EndpointSpec]
    source: str = "unknown"              # openapi | graphql | llm_inferred


# ─────────────────────────────────────────────────────────────────────────────
# Dynamic client
# ─────────────────────────────────────────────────────────────────────────────

class DynamicAPIClient:
    """
    Auto-generated REST client built from a discovered APISchema.
    Supports Bearer token auth, JSON body, and query params.
    """

    def __init__(self, schema: APISchema, api_key: str = "") -> None:
        self.schema = schema
        self.api_key = api_key
        self.base_url = schema.base_url.rstrip("/")

    def _headers(self, extra: dict | None = None) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            if self.schema.auth_type == "bearer":
                h[self.schema.auth_header] = f"Bearer {self.api_key}"
            elif self.schema.auth_type == "api_key":
                h[self.schema.auth_header] = self.api_key
        if extra:
            h.update(extra)
        return h

    async def call(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        body: dict | None = None,
        headers: dict | None = None,
    ) -> Any:
        """Execute an API call and return the parsed JSON response."""
        url = self.base_url + path
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
        ) as client:
            resp = await client.request(
                method.upper(),
                url,
                params=params,
                json=body,
                headers=self._headers(headers),
            )
            resp.raise_for_status()
            try:
                return resp.json()
            except Exception:
                return resp.text

    def list_endpoints(self) -> list[str]:
        return [f"{e.method} {e.path}" for e in self.schema.endpoints]

    def find_endpoint(self, keyword: str) -> EndpointSpec | None:
        kw = keyword.lower()
        for ep in self.schema.endpoints:
            if kw in ep.path.lower() or kw in ep.description.lower():
                return ep
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Discovery engine
# ─────────────────────────────────────────────────────────────────────────────

_LLM_SYSTEM = """\
You are an API reverse-engineer. Given scraped content from an API docs page,
extract the API schema and return ONLY this JSON (no prose, no fences):

{
  "title": "<API name>",
  "auth_type": "<none|bearer|api_key|basic>",
  "auth_header": "<e.g. Authorization>",
  "endpoints": [
    {
      "method": "GET",
      "path": "/v1/resource",
      "description": "Brief description",
      "params": { "param_name": "string — description" },
      "body_schema": { "field": "type — description" },
      "auth_required": true,
      "example_response": {}
    }
  ]
}

Rules:
- Include every endpoint you can identify.
- Use exact paths including version prefix (/v1/, /api/, etc.).
- If authentication is via Bearer token, set auth_type=bearer.
- For body_schema and params, use string descriptions of field types.
- Keep example_response empty if not shown in the docs."""


class APIDiscovery:
    """
    Discovers the schema of an unknown API and returns a ready-to-use DynamicAPIClient.

    Strategy (in order):
      1. Probe for OpenAPI/Swagger JSON spec
      2. Probe for GraphQL introspection
      3. Scrape docs page + LLM inference
    """

    def __init__(self, model: str = "claude-haiku-4-5-20251001") -> None:
        self._llm = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self.model = model

    async def _get(self, url: str) -> Any:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.json()

    async def _post_json(self, url: str, body: dict) -> Any:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            return resp.json()

    async def _probe_openapi(self, base: str) -> APISchema | None:
        """Try known OpenAPI spec paths."""
        for path in SPEC_PROBES:
            try:
                spec = await self._get(base + path)
                return self._parse_openapi(spec, base)
            except Exception:
                continue
        return None

    def _parse_openapi(self, spec: dict, base_url: str) -> APISchema:
        """Parse OpenAPI 3.x or Swagger 2.x spec into APISchema."""
        title = spec.get("info", {}).get("title", "Unknown API")
        server = base_url
        if "servers" in spec:
            server = spec["servers"][0].get("url", base_url)

        # Detect auth
        auth_type = "none"
        auth_header = "Authorization"
        sec_schemes = spec.get("components", {}).get("securitySchemes", {})
        for _, scheme in sec_schemes.items():
            t = scheme.get("type", "")
            if t == "http" and scheme.get("scheme") == "bearer":
                auth_type = "bearer"
            elif t == "apiKey":
                auth_type = "api_key"
                auth_header = scheme.get("in", "header") and scheme.get("name", "X-API-Key")

        endpoints: list[EndpointSpec] = []
        for path, path_item in spec.get("paths", {}).items():
            for method, op in path_item.items():
                if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    continue
                if not isinstance(op, dict):
                    continue

                params = {}
                for p in op.get("parameters", []):
                    pname = p.get("name", "")
                    ptype = p.get("schema", {}).get("type", "string")
                    params[pname] = ptype

                body = {}
                req_body = op.get("requestBody", {})
                if req_body:
                    content = req_body.get("content", {})
                    schema = (
                        content.get("application/json", {})
                        .get("schema", {})
                    )
                    body = schema.get("properties", {})

                endpoints.append(EndpointSpec(
                    method=method.upper(),
                    path=path,
                    description=op.get("summary", op.get("description", "")),
                    params=params,
                    body_schema=body,
                    auth_required=bool(op.get("security", spec.get("security", []))),
                ))

        return APISchema(
            base_url=server,
            title=title,
            auth_type=auth_type,
            auth_header=auth_header,
            endpoints=endpoints,
            source="openapi",
        )

    async def _probe_graphql(self, base: str) -> APISchema | None:
        """Try GraphQL introspection."""
        for path in GRAPHQL_PROBES:
            try:
                result = await self._post_json(base + path, GRAPHQL_INTROSPECTION)
                types = result.get("data", {}).get("__schema", {}).get("types", [])
                endpoints: list[EndpointSpec] = []
                for t in types:
                    if t.get("kind") == "OBJECT" and t["name"] not in (
                        "__Schema", "__Type", "__Field", "__InputValue",
                        "__EnumValue", "__Directive",
                    ):
                        for field in t.get("fields") or []:
                            endpoints.append(EndpointSpec(
                                method="POST",
                                path=path,
                                description=f"GraphQL {t['name']}.{field['name']}",
                                body_schema={"query": "string — GraphQL query"},
                                auth_required=True,
                            ))
                if endpoints:
                    return APISchema(
                        base_url=base,
                        title="GraphQL API",
                        auth_type="bearer",
                        endpoints=endpoints,
                        source="graphql",
                    )
            except Exception:
                continue
        return None

    async def _infer_from_html(self, url: str, base: str) -> APISchema:
        """Scrape the docs page and use LLM to infer the schema."""
        from solvers.research_rag import _fetch, _truncate

        try:
            text = await _fetch(url)
        except Exception as e:
            text = f"Could not fetch {url}: {e}"

        text = _truncate(text, 12_000)

        msg = self._llm.messages.create(
            model=self.model,
            max_tokens=2048,
            system=_LLM_SYSTEM,
            messages=[{
                "role": "user",
                "content": f"API docs from {url}:\n\n{text}",
            }],
        )

        raw = msg.content[0].text.strip()
        if raw.startswith("```"):
            parts = raw.split("```")
            raw = parts[1].lstrip("json").strip() if len(parts) > 1 else raw

        data = json.loads(raw)
        data["base_url"] = base
        data["source"] = "llm_inferred"
        return APISchema(**data)

    async def discover(self, url: str) -> APISchema:
        """
        Main discovery flow. Returns a fully populated APISchema.
        Tries OpenAPI → GraphQL → LLM inference.
        """
        parsed = urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"

        print(f"[api_discovery] Probing {base}...")

        # 1. OpenAPI
        schema = await self._probe_openapi(base)
        if schema:
            print(f"[api_discovery] Found OpenAPI spec ({len(schema.endpoints)} endpoints)")
            return schema

        # 2. GraphQL
        schema = await self._probe_graphql(base)
        if schema:
            print(f"[api_discovery] Found GraphQL schema ({len(schema.endpoints)} fields)")
            return schema

        # 3. LLM inference
        print(f"[api_discovery] No spec found — using LLM inference on {url}")
        schema = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: asyncio.run(self._infer_from_html(url, base)),
        )
        # Fix: we're already in an event loop, call directly
        schema = await self._infer_from_html(url, base)
        print(f"[api_discovery] LLM inferred {len(schema.endpoints)} endpoints")
        return schema

    async def build_client(self, url: str, api_key: str = "") -> DynamicAPIClient:
        """Discover schema and return a ready-to-use DynamicAPIClient."""
        schema = await self.discover(url)
        return DynamicAPIClient(schema, api_key)
