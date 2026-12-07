#!/usr/bin/env python3
"""Check a rebuilt chemistry ZIM through stock kiwix-serve HTTP endpoints.

The server is launched separately (normally from the pinned stock Kiwix image).
This script only reads it and writes a machine-readable report. It checks title
suggestions, full-text search, article navigation and, when supplied, a redirect
article's navigation. It deliberately does not start, stop or modify containers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


class TitleParser(HTMLParser):
    """Capture the page title and first H1 from Kiwix-served HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.in_h1 = False
        self.title: list[str] = []
        self.h1: list[str] = []
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        self.in_title = tag.lower() == "title"
        self.in_h1 = tag.lower() == "h1"
        if tag.lower() == "a" and attrs_dict.get("href"):
            self.hrefs.append(str(attrs_dict["href"]))

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False
        if tag.lower() == "h1":
            self.in_h1 = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        if self.in_h1:
            self.h1.append(data)


def request(url: str, timeout: float) -> tuple[int, str, bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "offkeep-lab-reader-check/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return (
                response.status,
                response.headers.get("Content-Type", ""),
                response.read(),
                response.url,
            )
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read(), exc.url


def get_json(base: str, route: str, params: dict[str, Any], timeout: float) -> Any:
    url = f"{base.rstrip('/')}{route}?{urllib.parse.urlencode(params)}"
    status, _, body, _ = request(url, timeout)
    if status != 200:
        raise RuntimeError(f"HTTP {status} for {route}")
    return json.loads(body)


def parse_search_xml(body: bytes) -> list[dict[str, str]]:
    root = ET.fromstring(body)
    rows: list[dict[str, str]] = []
    for item in root.iter("item"):
        link = item.findtext("link") or ""
        title = item.findtext("title") or ""
        rows.append({"link": link, "title": title})
    return rows


def article_url(base: str, book: str, path: str) -> str:
    encoded = urllib.parse.quote(path.lstrip("/"), safe="/!$&'()*+,;=:@-._~")
    return f"{base.rstrip('/')}/content/{urllib.parse.quote(book, safe='')}/{encoded}"


def check_article(base: str, book: str, path: str, timeout: float) -> dict[str, Any]:
    url = article_url(base, book, path)
    status, content_type, body, final_url = request(url, timeout)
    result: dict[str, Any] = {
        "path": path,
        "http_status": status,
        "content_type": content_type,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest() if body else None,
        "requested_url": url,
        "final_url": final_url,
        "ok": status == 200 and len(body) > 0,
    }
    if "html" in content_type.lower() and body:
        parser = TitleParser()
        parser.feed(body.decode("utf-8", errors="replace"))
        result["html_title"] = re.sub(r"\s+", " ", "".join(parser.title)).strip()
        result["html_h1"] = re.sub(r"\s+", " ", "".join(parser.h1)).strip()
        result["hrefs"] = list(dict.fromkeys(parser.hrefs))
    return result


def search_results(
    base: str, book: str, query: str, limit: int, timeout: float
) -> list[dict[str, str]]:
    params = urllib.parse.urlencode(
        {"books.name": book, "pattern": query, "pageLength": limit, "format": "xml"}
    )
    status, _, body, _ = request(f"{base.rstrip('/')}/search?{params}", timeout)
    if status != 200:
        raise RuntimeError(f"HTTP {status} for /search")
    rows = parse_search_xml(body)
    prefix = f"/content/{book}/"
    for row in rows:
        if prefix in row["link"]:
            row["path"] = urllib.parse.unquote(row["link"].split(prefix, 1)[1].split("#", 1)[0])
    return rows


def parse_case(value: str) -> tuple[str, str]:
    query, sep, path = value.partition("=")
    if not sep or not query.strip() or not path.strip():
        raise ValueError(f"invalid search case {value!r}; expected QUERY=PATH")
    return query.strip(), path.strip()


def run(args: argparse.Namespace) -> dict[str, Any]:
    base: str = args.base_url.rstrip("/")
    report: dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "server": base,
        "book": args.book,
        "checks": {},
    }
    failures: list[str] = []

    # A root response confirms that the selected endpoint is a live Kiwix reader.
    status, content_type, body, _ = request(base + "/", args.timeout)
    has_reader_ui = b"Kiwix" in body or b"kiwix" in body.lower()
    report["checks"]["reader_home"] = {
        "http_status": status,
        "content_type": content_type,
        "bytes": len(body),
        "mentions_kiwix": has_reader_ui,
        "ok": status == 200 and has_reader_ui,
    }
    if not report["checks"]["reader_home"]["ok"]:
        failures.append("reader_home")

    suggest_rows: list[dict[str, Any]] = []
    try:
        suggestions: list[dict[str, Any]] = get_json(
            base,
            "/suggest",
            {"content": args.book, "term": args.title_query, "count": args.limit},
            args.timeout,
        )
        for item in suggestions:
            path = str(item.get("path", ""))
            if path:
                suggest_rows.append(
                    {"path": path, "title": str(item.get("title", "")), "kind": item.get("kind")}
                )
        ok = bool(suggest_rows)
        report["checks"]["title_suggestions"] = {
            "query": args.title_query,
            "count": len(suggest_rows),
            "results": suggest_rows,
            "ok": ok,
        }
        if not ok:
            failures.append("title_suggestions")
    except Exception as exc:
        report["checks"]["title_suggestions"] = {
            "query": args.title_query,
            "error": str(exc),
            "ok": False,
        }
        failures.append("title_suggestions")

    search_rows: list[dict[str, str]] = []
    try:
        search_rows = search_results(base, args.book, args.search_query, args.limit, args.timeout)
        ok = bool(search_rows) and any(row.get("path") for row in search_rows)
        report["checks"]["full_text_search"] = {
            "query": args.search_query,
            "http_status": status,
            "count": len(search_rows),
            "results": search_rows,
            "ok": ok,
        }
        if not ok:
            failures.append("full_text_search")
    except Exception as exc:
        report["checks"]["full_text_search"] = {
            "query": args.search_query,
            "error": str(exc),
            "ok": False,
        }
        failures.append("full_text_search")

    case_results: list[dict[str, Any]] = []
    for case in args.expected_search_case:
        try:
            query, target = parse_case(case)
            rows = search_results(base, args.book, query, args.limit, args.timeout)
            found_paths = [row.get("path", "") for row in rows]
            item = {
                "query": query,
                "target_path": target,
                "returned_paths": found_paths,
                "ok": target in found_paths,
            }
        except Exception as exc:
            item = {"case": case, "error": f"{type(exc).__name__}: {exc}", "ok": False}
        case_results.append(item)
        if not item["ok"]:
            failures.append(f"expected_search_case:{case}")
    if args.expected_search_case:
        report["checks"]["expected_search_cases"] = {
            "cases": case_results,
            "ok": all(x["ok"] for x in case_results),
        }

    body_cases: list[dict[str, Any]] = []
    for case in args.body_search_case:
        try:
            query, target = parse_case(case)
            rows = search_results(base, args.book, query, args.limit, args.timeout)
            # The target path is required and the query must not be a substring of its title.
            target_row = next((row for row in rows if row.get("path") == target), None)
            title = target_row.get("title", "") if target_row else ""
            ok = target_row is not None and query.casefold() not in title.casefold()
            item = {
                "query": query,
                "target_path": target,
                "target_title": title,
                "returned_paths": [r.get("path", "") for r in rows],
                "ok": ok,
            }
        except Exception as exc:
            item = {"case": case, "error": f"{type(exc).__name__}: {exc}", "ok": False}
        body_cases.append(item)
        if not item["ok"]:
            failures.append(f"body_search_case:{case}")
    if args.body_search_case:
        report["checks"]["body_search_cases"] = {
            "cases": body_cases,
            "ok": all(x["ok"] for x in body_cases),
        }

    if args.expected_title_path:
        title_paths = [x["path"] for x in suggest_rows]
        title_ok = args.expected_title_path in title_paths
        report["checks"]["expected_title_path"] = {
            "query": args.title_query,
            "target_path": args.expected_title_path,
            "returned_paths": title_paths,
            "ok": title_ok,
        }
        if not title_ok:
            failures.append("expected_title_path")

    candidate_paths: list[str] = []
    if args.article_path:
        candidate_paths.append(args.article_path)
    else:
        candidate_paths.extend(r["path"] for r in search_rows if r.get("path"))
        candidate_paths.extend(r["path"] for r in suggest_rows if r.get("path"))
    # Deduplicate while preserving search-first order. Only one representative article is needed.
    candidate_paths = list(dict.fromkeys(candidate_paths))
    if candidate_paths:
        article = check_article(base, args.book, candidate_paths[0], args.timeout)
        article["selected_by"] = (
            "--article-path"
            if args.article_path
            else "first full-text result, then title suggestion"
        )
        report["checks"]["article_navigation"] = article
        if not article["ok"]:
            failures.append("article_navigation")
    else:
        report["checks"]["article_navigation"] = {"error": "no article path available", "ok": False}
        failures.append("article_navigation")

    if args.article_path:
        direct = check_article(base, args.book, args.article_path, args.timeout)
        links: list[str] = []
        for href in direct.get("hrefs", []):
            resolved = urllib.parse.urlsplit(urllib.parse.urljoin(direct["final_url"], href))
            if resolved.netloc == urllib.parse.urlsplit(base).netloc and resolved.path.startswith(
                f"/content/{args.book}/"
            ):
                links.append(urllib.parse.unquote(resolved.path))
        current = f"/content/{args.book}/{args.article_path}".rstrip("/")
        links = list(dict.fromkeys(path for path in links if path.rstrip("/") != current))[
            : args.internal_link_count
        ]
        link_checks: list[dict[str, Any]] = []
        for path in links:
            status, content_type, body, final_url = request(
                f"{base}{urllib.parse.quote(path, safe="/!$&'()*+,;=:@-._~")}", args.timeout
            )
            link_checks.append(
                {
                    "path": path,
                    "http_status": status,
                    "content_type": content_type,
                    "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest() if body else None,
                    "final_url": final_url,
                    "ok": status == 200 and len(body) > 0,
                }
            )
        direct["internal_link_checks"] = link_checks
        direct["internal_links_ok"] = len(link_checks) >= args.internal_link_count and all(
            x["ok"] for x in link_checks
        )
        direct["ok"] = direct["ok"] and direct["internal_links_ok"]
        report["checks"]["article_navigation_with_links"] = direct
        if not direct["ok"]:
            failures.append("article_navigation_with_links")

    compare_queries: list[dict[str, Any]] = []
    for query in args.compare_search_query:
        try:
            rows = search_results(base, args.book, query, args.limit, args.timeout)
            compare_queries.append({"query": query, "results": rows, "ok": bool(rows)})
        except Exception as exc:
            compare_queries.append(
                {
                    "query": query,
                    "error": f"{type(exc).__name__}: {exc}",
                    "results": [],
                    "ok": False,
                }
            )
    report["checks"]["comparison_searches"] = {
        "queries": compare_queries,
        "ok": all(q["ok"] for q in compare_queries),
    }
    if not report["checks"]["comparison_searches"]["ok"]:
        failures.append("comparison_searches")

    if args.redirect_path:
        redirect = check_article(base, args.book, args.redirect_path, args.timeout)
        redirect["redirect_test_requested"] = True
        # Kiwix resolves ZIM redirects to their canonical content URL (HTTP 200).
        actual_path = urllib.parse.unquote(urllib.parse.urlsplit(str(redirect["final_url"])).path)
        expected_path = (
            f"/content/{args.book}/{args.redirect_target}" if args.redirect_target else ""
        )
        redirect["final_path"] = actual_path
        redirect["expected_target_path"] = expected_path or None
        redirect["resolved"] = bool(
            redirect["ok"]
            and expected_path
            and actual_path.rstrip("/") == expected_path.rstrip("/")
        )
        target = (
            check_article(base, args.book, args.redirect_target or "", args.timeout)
            if args.redirect_target
            else {}
        )
        redirect["target_sha256"] = target.get("sha256")
        redirect["target_body_matches"] = bool(target.get("sha256")) and redirect.get(
            "sha256"
        ) == target.get("sha256")
        redirect["resolved"] = redirect["resolved"] and redirect["target_body_matches"]
        report["checks"]["redirect_navigation"] = redirect
        if not redirect["resolved"]:
            failures.append("redirect_navigation")
    else:
        report["checks"]["redirect_navigation"] = {"requested": False, "ok": None}

    report["ok"] = not failures
    report["failures"] = failures
    return report


def compare_reports(original: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Compare reader-visible results and exact served article bodies."""
    differences: list[str] = []
    checks: dict[str, Any] = {}
    for label, section, field in (
        ("title_suggestions", "title_suggestions", "path"),
        ("comparison_searches", "comparison_searches", "results"),
    ):
        left = original.get("checks", {}).get(section, {})
        right = candidate.get("checks", {}).get(section, {})
        if section == "title_suggestions":
            left_value = [row.get(field) for row in left.get("results", [])]
            right_value = [row.get(field) for row in right.get("results", [])]
            equal = left_value == right_value
        else:
            left_rows = {q["query"]: q.get("results", []) for q in left.get("queries", [])}
            right_rows = {q["query"]: q.get("results", []) for q in right.get("queries", [])}
            deltas: dict[str, Any] = {}
            for query in sorted(left_rows.keys() | right_rows.keys()):
                litems, ritems = left_rows.get(query, []), right_rows.get(query, [])
                lset = {(r.get("path"), r.get("title")) for r in litems}
                rset = {(r.get("path"), r.get("title")) for r in ritems}
                deltas[query] = {
                    "same_results": lset == rset,
                    "same_order": [(r.get("path"), r.get("title")) for r in litems]
                    == [(r.get("path"), r.get("title")) for r in ritems],
                    "original_only": sorted(f"{p}|{t}" for p, t in lset - rset),
                    "candidate_only": sorted(f"{p}|{t}" for p, t in rset - lset),
                }
            equal = all(v["same_results"] for v in deltas.values())
            checks["search_result_deltas"] = deltas
        checks[label] = {"same": equal}
        if not equal:
            differences.append(label)
    for label, section in (
        ("article_navigation", "article_navigation_with_links"),
        ("redirect_navigation", "redirect_navigation"),
    ):
        left = original.get("checks", {}).get(section, {})
        right = candidate.get("checks", {}).get(section, {})
        if section == "article_navigation_with_links":
            left_links = {
                x.get("path"): x.get("sha256") for x in left.get("internal_link_checks", [])
            }
            right_links = {
                x.get("path"): x.get("sha256") for x in right.get("internal_link_checks", [])
            }
            equal = left.get("sha256") == right.get("sha256") and left_links == right_links
            checks[label] = {
                "same_article_body": left.get("sha256") == right.get("sha256"),
                "same_internal_links": left_links == right_links,
            }
        elif left.get("requested", True) is False and right.get("requested", True) is False:
            equal = True
            checks[label] = {"requested": False, "same": True}
        else:
            equal = left.get("final_path") == right.get("final_path") and left.get(
                "sha256"
            ) == right.get("sha256")
            checks[label] = {
                "same_target": left.get("final_path") == right.get("final_path"),
                "same_body": left.get("sha256") == right.get("sha256"),
            }
        if not equal:
            differences.append(label)
    checks["ok"] = not differences and original.get("ok", False) and candidate.get("ok", False)
    checks["differences"] = differences
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", required=True, help="existing kiwix-serve URL, e.g. http://127.0.0.1:8091"
    )
    parser.add_argument(
        "--reference-base-url",
        help="original archive reader URL; compares against candidate at --base-url",
    )
    parser.add_argument(
        "--book",
        default="chemistry",
        help="Kiwix content URL identifier (chemistry for this archive)",
    )
    parser.add_argument(
        "--search-query", default="chemistry", help="full-text query (default: chemistry)"
    )
    parser.add_argument(
        "--title-query", default="chemistry", help="title suggestion query (default: chemistry)"
    )
    parser.add_argument(
        "--article-path",
        default="Chemistry",
        help="known article path for direct navigation and link checks",
    )
    parser.add_argument(
        "--expected-title-path", default="Chemistry", help="require this path in title suggestions"
    )
    parser.add_argument(
        "--expected-search-case",
        action="append",
        default=["chemistry=Bioorganic_chemistry"],
        metavar="QUERY=PATH",
        help="require a target article among results; repeatable",
    )
    parser.add_argument(
        "--body-search-case",
        action="append",
        default=["aufbau principle=Electron_configuration"],
        metavar="QUERY=PATH",
        help="require a body-only query to find its article; repeatable",
    )
    parser.add_argument(
        "--compare-search-query",
        action="append",
        default=["chemistry", "atom", "covalent bond", "sodium chloride", "periodic table"],
        help="repeatable full-text comparison query",
    )
    parser.add_argument(
        "--internal-link-count",
        type=int,
        default=3,
        help="minimum working internal links from --article-path",
    )
    parser.add_argument(
        "--redirect-path",
        default='"delay_train"',
        help="known redirect path to check through the reader",
    )
    parser.add_argument(
        "--redirect-target",
        default="Delay_composition",
        help="expected canonical target path for --redirect-path",
    )
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path, required=True, help="write JSON report here")
    args = parser.parse_args()
    if args.limit < 1 or args.timeout <= 0:
        parser.error("--limit and --timeout must be positive")
    if bool(args.redirect_path) != bool(args.redirect_target):
        parser.error("--redirect-path and --redirect-target must be supplied together")
    if args.reference_base_url:
        candidate = run(args)
        original = run(argparse.Namespace(**{**vars(args), "base_url": args.reference_base_url}))
        comparison = compare_reports(original, candidate)
        report = {
            "schema_version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "book": args.book,
            "original_server": args.reference_base_url,
            "candidate_server": args.base_url,
            "original": original,
            "candidate": candidate,
            "comparison": comparison,
            "ok": comparison["ok"],
            "failures": comparison["differences"],
        }
    else:
        report = run(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {"ok": report["ok"], "failures": report["failures"], "output": str(args.output)},
            ensure_ascii=False,
        )
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
