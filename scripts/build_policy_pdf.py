"""Build docs/Credit_Policy.pdf from docs/SYSTEM_GUIDE.md + docs/POLICY.md + docs/ROUTING_TEST.md.

Markdown -> HTML (python-markdown) -> PDF (headless Microsoft Edge, already on Windows).
Usage: .venv/Scripts/python scripts/build_policy_pdf.py
"""
import re
import subprocess
import sys
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
sys.path.insert(0, str(ROOT))
from backend.policy_config import POLICY_VERSION  # noqa: E402

CSS = """
@page { size: A4; margin: 16mm 14mm 16mm 14mm; }
body { font: 10pt/1.45 'Segoe UI', Arial, sans-serif; color: #111827; }
h1 { font-size: 20pt; color: #1e3a8a; border-bottom: 2px solid #1e3a8a; padding-bottom: 4px; page-break-before: always; }
h1.first { page-break-before: avoid; }
h2 { font-size: 14pt; color: #1e3a8a; margin-top: 18px; page-break-after: avoid; }
h3 { font-size: 11.5pt; margin-top: 14px; page-break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 6px 0 10px; font-size: 8.8pt; page-break-inside: auto; }
tr { page-break-inside: avoid; }
th { background: #eef2ff; text-align: left; }
th, td { border: 1px solid #d1d5db; padding: 3px 6px; vertical-align: top; }
code { font-family: Consolas, monospace; font-size: 8.8pt; background: #f3f4f6; padding: 0 2px; }
pre { background: #f3f4f6; padding: 8px 10px; border-left: 3px solid #1e3a8a; font-size: 8.8pt; white-space: pre-wrap; page-break-inside: avoid; }
pre code { background: none; }
.cover { text-align: center; padding-top: 70mm; }
.cover h1 { border: 0; font-size: 28pt; page-break-before: avoid; }
.cover p { font-size: 12pt; color: #4b5563; }
.toc li { margin: 3px 0; }
"""


def md(text: str) -> str:
    return markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])


def main():
    guide = (DOCS / "SYSTEM_GUIDE.md").read_text(encoding="utf-8")
    policy = (DOCS / "POLICY.md").read_text(encoding="utf-8")
    policy = re.sub(r"^# Retail Credit Policy & Decision Model — v[\d.]+", "# Part II — Retail Credit Policy", policy, count=1)
    routing = (DOCS / "ROUTING_TEST.md").read_text(encoding="utf-8") if (DOCS / "ROUTING_TEST.md").exists() else ""
    routing = routing.replace("# Routing test — share of applications reaching an analyst", "# Part III — Routing test (how many cases reach an analyst)", 1)
    routing = routing.replace("](ROUTING_TEST.md)", "]")
    policy = policy.replace("[`docs/ROUTING_TEST.md`](ROUTING_TEST.md)", "Part III")

    cover = f"""<div class="cover"><h1>Credit Risk Decision Engine</h1>
<p><b>Retail Credit Policy {POLICY_VERSION}</b><br>System guide · Credit policy · Routing test</p>
<p style="font-size:10pt">Portfolio project — all identities, bureau data and documents are synthetic.</p></div>
<h2 style="page-break-before:always">Contents</h2><ol class="toc">
<li><b>Part I — How the system works</b>: components, life of an application, roles, glossary</li>
<li><b>Part II — Retail Credit Policy</b>: Layers 0–4, scoring formulas, segments, affordability, exceptions, authority, rejection codes, every situation and its answer</li>
<li><b>Part III — Routing test</b>: share of applications decided automatically vs. by an analyst</li></ol>"""
    body = cover + md(guide) + md(policy) + md(routing)
    html = f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Credit Policy {POLICY_VERSION}</title><style>{CSS}</style></head><body>{body}</body></html>"
    out_html = DOCS / "Credit_Policy.html"
    out_pdf = DOCS / "Credit_Policy.pdf"
    out_html.write_text(html, encoding="utf-8")
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={out_pdf}", out_html.as_uri()], check=True, capture_output=True, timeout=120)
    print(out_pdf, out_pdf.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
