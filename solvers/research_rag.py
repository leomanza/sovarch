"""
solvers/research_rag.py — Fast-RAG: scrape docs and extract structured facts

Given a URL or a free-text query, scrapes the relevant page(s) and uses an LLM
to extract challenge-specific constants: contract addresses, token amounts,
deadlines, API endpoints, limits, and any other domain-relevant values.

Usage:
    rag = ResearchRAG()
    facts = await rag.extract(
        urls=["https://docs.example.com/contracts"],
        query="NEAR contract address and deposit limit for the yield vault"
    )
    # facts = {"contract_address": "vault.near", "max_deposit": "100000000000000000000000000", ...}
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import anthropic
import httpx
from pydantic import BaseModel

try:
    from bs4 import BeautifulSoup
    _BS4 = True
except ImportError:
    _BS4 = False

MAX_CHARS_PER_PAGE = 8_000     # Trim scraped text before sending to LLM
MAX_PAGES = 5                  # Max pages to scrape per research call
REQUEST_TIMEOUT = 15.0


# ─────────────────────────────────────────────────────────────────────────────
# Models
# ─────────────────────────────────────────────────────────────────────────────

class FactSheet(BaseModel):
    query: str
    sources: list[str]
    facts: dict[str, Any]         # Structured extracted facts
    raw_summary: str              # Human-readable summary


# ─────────────────────────────────────────────────────────────────────────────
# Scraper
# ─────────────────────────────────────────────────────────────────────────────

def _html_to_text(html: str) -> str:
    """Extract readable text from HTML using BeautifulSoup or regex fallback."""
    if _BS4:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        return soup.get_text(separator="\n", strip=True)
    # Regex fallback (no bs4)
    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


async def _fetch(url: str) -> str:
    """Fetch a URL and return cleaned text content."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; SovArch/1.0; "
            "+https://github.com/ironclaw/sovarch)"
        )
    }
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
        headers=headers,
    ) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        ct = resp.headers.get("content-type", "")
        if "json" in ct:
            return json.dumps(resp.json(), indent=2)
        return _html_to_text(resp.text)


def _truncate(text: str, max_chars: int = MAX_CHARS_PER_PAGE) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n... [truncated at {max_chars} chars]"


# ─────────────────────────────────────────────────────────────────────────────
# LLM extraction
# ─────────────────────────────────────────────────────────────────────────────

_EXTRACT_SYSTEM = """\
You are a research assistant for an autonomous multi-chain AI agent.
Given scraped web content and a specific query, extract all relevant facts.

Return ONLY a JSON object with this structure (no prose, no markdown):
{
  "facts": {
    "<key>": "<value>",
    ...
  },
  "summary": "<2-3 sentence summary of what was found>"
}

IMPORTANT:
- Extract concrete values: contract addresses, token amounts, API endpoints,
  rate limits, deadlines, fee percentages, chain IDs, method names.
- Use snake_case keys. Values should be strings or numbers.
- If something is not found, omit the key — do not guess.
- For contract addresses, include the chain prefix in the key
  (e.g., "near_contract", "eth_contract").
- For amounts, preserve raw units and add a _human version if possible."""


# ─────────────────────────────────────────────────────────────────────────────
# ResearchRAG
# ─────────────────────────────────────────────────────────────────────────────

class ResearchRAG:
    """
    Fast-RAG: fetches URLs and extracts structured facts using an LLM.

    Usage:
        rag = ResearchRAG()
        facts = await rag.extract(
            urls=["https://docs.ref.finance/"],
            query="staking contract address and minimum deposit"
        )
        print(facts.facts)  # {"near_contract": "v2.ref-finance.near", ...}
    """

    def __init__(self, model: str = "claude-haiku-4-5-20251001") -> None:
        # Use Haiku for RAG — fast + cheap, good at extraction
        self._client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self.model = model

    async def scrape(self, urls: list[str]) -> list[tuple[str, str]]:
        """
        Scrape all URLs concurrently.
        Returns list of (url, text) tuples, skipping failed fetches.
        """
        tasks = [_fetch(url) for url in urls[:MAX_PAGES]]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        pages = []
        for url, result in zip(urls, results):
            if isinstance(result, Exception):
                print(f"[rag] Failed to fetch {url}: {result}")
                continue
            pages.append((url, _truncate(result)))
        return pages

    def _extract_sync(self, pages: list[tuple[str, str]], query: str) -> dict:
        """Call LLM to extract facts from all scraped pages."""
        # Build combined context
        content_blocks = []
        for url, text in pages:
            content_blocks.append(f"### Source: {url}\n\n{text}")
        combined = "\n\n---\n\n".join(content_blocks)

        # Trim total to fit context window
        if len(combined) > 30_000:
            combined = combined[:30_000] + "\n\n[content truncated]"

        msg = self._client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=_EXTRACT_SYSTEM,
            messages=[{
                "role": "user",
                "content": (
                    f"Query: {query}\n\n"
                    f"Content:\n{combined}"
                ),
            }],
        )

        raw = msg.content[0].text.strip()
        if raw.startswith("```"):
            parts = raw.split("```")
            raw = parts[1].lstrip("json").strip() if len(parts) > 1 else raw
        return json.loads(raw)

    async def extract(
        self,
        query: str,
        urls: list[str] | None = None,
        extra_text: str | None = None,
    ) -> FactSheet:
        """
        Main entry point. Scrapes URLs (if provided) then extracts structured facts.

        Args:
            query:       What to look for (e.g. "contract address and deposit limit")
            urls:        List of URLs to scrape
            extra_text:  Pre-fetched text to include alongside scraped content
        """
        pages: list[tuple[str, str]] = []
        if urls:
            pages = await self.scrape(urls)
        if extra_text:
            pages.append(("inline", _truncate(extra_text)))

        if not pages:
            raise ValueError("No content to research — provide urls or extra_text")

        result = await asyncio.get_event_loop().run_in_executor(
            None, self._extract_sync, pages, query
        )

        return FactSheet(
            query=query,
            sources=[u for u, _ in pages if u != "inline"],
            facts=result.get("facts", {}),
            raw_summary=result.get("summary", ""),
        )

    async def extract_from_api_spec(self, base_url: str) -> FactSheet:
        """
        Convenience: try to find and parse an OpenAPI/Swagger spec at base_url.
        Falls back to scraping the main page.
        """
        spec_paths = [
            "/openapi.json", "/swagger.json", "/api/docs.json",
            "/v1/openapi.json", "/docs/swagger.json",
        ]
        parsed = urlparse(base_url)
        base = f"{parsed.scheme}://{parsed.netloc}"

        # Try spec endpoints first
        for path in spec_paths:
            try:
                text = await _fetch(base + path)
                return await self.extract(
                    query="All API endpoints, authentication method, base URL, and data schemas",
                    extra_text=text,
                )
            except Exception:
                continue

        # Fallback: scrape main docs page
        return await self.extract(
            query="API endpoints, authentication, rate limits, contract addresses",
            urls=[base_url],
        )
