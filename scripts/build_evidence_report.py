"""Builds docs/Evidence-Report.docx: requirements coverage, screenshot evidence and the written deliverables.

Screenshots come from docs/evidence-screenshots/ (captured from the running stack) and docs/azure-screenshots/
(Azure portal). An evidence item without a screenshot is left out. The written deliverables (docs/01-06,
architecture) are converted from Markdown into the appendix.

    python scripts/build_evidence_report.py          (run from the project root; the stack must be running for the cost line)
"""
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "evidence-screenshots"
AZURE = ROOT / "docs" / "azure-screenshots"
spec = importlib.util.spec_from_file_location("tmpl", ROOT / "scripts/make_evidence_template.py")
tmpl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tmpl)

ENV = dict(l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))
os.environ["ADMIN_PASSWORD"], os.environ["ADMIN_EMAIL"] = ENV["ADMIN_PASSWORD"], ENV["ADMIN_EMAIL"]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import bankclient as bc  # noqa: E402
    USAGE = bc.admin().get("/ai/usage/summary", expected=200).json()
except Exception:  # stack not running: the cost line falls back to the exported file
    p = ROOT / "eval/results/usage_summary.json"
    USAGE = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

IMAGES = {"IMG-1": [ROOT / "docs/diagrams/architecture.png"], "IMG-2": [ROOT / "docs/diagrams/ai-request-flow.png"],
          "S20": [SHOTS / "S20.png", SHOTS / "S20b.png"], "S46": [SHOTS / "S46a.png", SHOTS / "S46b.png"]}
TITLE = {
    "S01": "Azure OpenAI resource ayushbist-openai (resource group Azure, East US, Standard tier)",
    "S02": "Azure OpenAI Keys and Endpoint - endpoint visible, keys hidden",
    "S03": "Model configuration in use (Azure OpenAI deployment not possible: quota reached)",
    "S05": "Storage account ayushblob - StorageV2, Standard, LRS, East US",
    "S06": "Storage account access keys and connection string - kept hidden (used only in local .env)",
    "S24": "Azure Blob container bank-policies holding the policy documents",
}
CAPTION = {
    "S49": "Experiments E1-E5 were run against the live stack; the run output is shown. Analysis and decisions are in S50 and Appendix E.",
    "S50": "Measured tables, conclusions and the justified final configuration from docs/05-experiments.md.",
    "S53": "The full Postman collection (61 requests, folders 0-7) ran with no request errors; 77 of 82 assertions passed. The 5 failures are the "
           "Blob calls in folder 6 and the AI ingest-from-Blob call: by the time of this run (4 Dec 2026, about 13:20 UTC) the storage "
           "account ayushblob no longer existed in Azure (DNS returns NXDOMAIN), so the document-service timed out. The same "
           "endpoints worked earlier the same day against that account - see S21-S24 and S29-S31.",
    "S03": "Azure OpenAI deployments could not be created because the subscription quota was exhausted. The service runs "
           "Groq openai/gpt-oss-120b for chat and local BAAI/bge-small-en-v1.5 embeddings; keys are never returned.",
    "S24": "document-service lists the blobs straight from the Azure Blob container bank-policies: 6 documents "
           "(PDF, DOCX, TXT) with ETags and upload metadata.",
}
REQUIREMENTS = [
    ("Microservices: 8 services, each with its own data store, single entry gateway", "IMG-1, S11, S12", "architecture.md"),
    ("Core banking B1-B7 (auth/JWT, accounts, deposit/withdraw, idempotent transfer, statement, notification, ownership)", "S14-S22", "README"),
    ("Event-driven notifications via message broker", "S13, S20", "architecture.md"),
    ("Policy documents stored in Azure Blob Storage (only document store)", "S05, S06, S23, S24", "04-rag-pipeline.md"),
    ("RAG: ingestion, chunking, embeddings, vector DB, threshold, citations, no-guessing", "S23, S25-S32", "04-rag-pipeline.md"),
    ("Prompt engineering: versioned templates, few-shot, JSON output validation", "S33, S34", "03-prompt-engineering.md"),
    ("Function calling with ownership checks", "S35, S36", "03-prompt-engineering.md"),
    ("Robust model API use: retries, 429/timeouts, content filter, tests", "S37", "03-prompt-engineering.md"),
    ("LLM fundamentals: tokens, context limits, cost per 1,000 questions", "S38-S40", "02-llm-fundamentals.md"),
    ("Guardrails: PII masking, injection, scope, escalation, rate limit, audit", "S41-S48", "06-governance.md"),
    ("Experiments E1-E5 with conclusions and final configuration", "S49-S51", "05-experiments.md"),
    ("Secrets only in .env, never in Git; one-command Docker Compose deployment", "S08-S11", "README, DEPLOYMENT-MANUAL.md"),
    ("Clean clone starts and passes the smoke test; Postman collection", "S52, S53", "DEPLOYMENT-MANUAL.md"),
    ("Generative AI use cases for the bank", "Appendix A", "01-use-cases.md"),
]
APPENDIX = [("A", "01-use-cases.md"), ("B", "02-llm-fundamentals.md"), ("C", "03-prompt-engineering.md"), ("D", "04-rag-pipeline.md"),
            ("E", "05-experiments.md"), ("F", "06-governance.md"), ("G", "architecture.md")]
NAVY = RGBColor(0x1F, 0x38, 0x64)


def img_size(p: Path):
    from docx.image.image import Image  # reads PNG and JPEG headers
    im = Image.from_file(str(p))
    return im.px_width, im.px_height


def shade(cell, hex_fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


def images_for(sid):
    own = [AZURE / f"{sid}.{ext}" for ext in ("png", "jpg", "jpeg")]
    return [x for x in IMAGES.get(sid, [SHOTS / f"{sid}.png"]) + own if x.exists()]


# ------------------------------------------------------------------ markdown -> docx (headings, lists, tables, code)
INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")


def add_inline(par, text, size=None):
    text = text.replace("✍️", "").replace("📸", "").replace("&lt;", "<").replace("&gt;", ">")
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            r = par.add_run(part[2:-2]); r.bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = par.add_run(part[1:-1]); r.font.name = "Consolas"; r.font.color.rgb = RGBColor(0x0F, 0x76, 0x6E)
        elif part.startswith("["):
            m = re.match(r"\[([^\]]+)\]\(([^)]+)\)", part)
            r = par.add_run(m.group(1))
        else:
            r = par.add_run(part)
        if size:
            r.font.size = Pt(size)


def add_md_table(d, lines):
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in lines if not re.match(r"^\s*\|?\s*:?-{3,}", l)]
    ncol = max(len(r) for r in rows)
    t = d.add_table(rows=0, cols=ncol)
    t.style = "Table Grid"
    for i, r in enumerate(rows):
        cells = t.add_row().cells
        for j in range(ncol):
            cells[j].text = ""
            add_inline(cells[j].paragraphs[0], r[j] if j < len(r) else "", 8.5)
            if i == 0:
                shade(cells[j], "E2E8F0")
                for run in cells[j].paragraphs[0].runs:
                    run.bold = True
    d.add_paragraph()


def add_markdown(d, md: str, shift=1):
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("```"):
            lang = l[3:].strip()
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i]); i += 1
            i += 1
            if lang == "mermaid":
                d.add_paragraph("(Diagram: see the architecture and request-flow images in section 1.)").runs[0].italic = True
                continue
            p = d.add_paragraph()
            r = p.add_run("\n".join(block)); r.font.name = "Consolas"; r.font.size = Pt(8)
            p.paragraph_format.left_indent = Inches(0.2)
            continue
        if l.strip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i]); i += 1
            add_md_table(d, block)
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", l)
        if m:
            level = min(len(m.group(1)) + shift, 4)
            d.add_heading(re.sub(r"[`*]", "", m.group(2)), level)
        elif re.match(r"^\s*[-*]\s+", l):
            p = d.add_paragraph(style="List Bullet"); add_inline(p, re.sub(r"^\s*[-*]\s+", "", l))
        elif re.match(r"^\s*\d+\.\s+", l):
            p = d.add_paragraph(style="List Number"); add_inline(p, re.sub(r"^\s*\d+\.\s+", "", l))
        elif l.startswith(">"):
            p = d.add_paragraph(); add_inline(p, l.lstrip("> ").strip())
            p.paragraph_format.left_indent = Inches(0.3)
            for r in p.runs:
                r.italic = True
        elif l.strip() and not l.startswith("<!--"):
            p = d.add_paragraph(); add_inline(p, l.strip())
        i += 1


# ------------------------------------------------------------------ document
d = docx.Document()
for s in d.sections:
    s.left_margin = s.right_margin = Inches(0.8)
    s.top_margin = s.bottom_margin = Inches(0.8)
MAX_W, MAX_H = 6.6, 8.6
st = d.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10.5)

d.add_heading("AI-Enabled Bank Application - Evidence Report", 0)
d.add_paragraph("EY AI Training - Assessment 2 (Capstone)")
meta = d.add_table(rows=7, cols=2); meta.style = "Light Grid Accent 1"
for row, (k, v) in zip(meta.rows, [
        ("Participant", "Ayush Vijay Bist"),
        ("Repository URL", "https://github.com/Ayush-Bist/bank-genai-capstone"),
        ("Bank (fictional)", "Aurora Trust Bank"),
        ("Chat model", "Groq openai/gpt-oss-120b (Azure OpenAI quota was exhausted - see note)"),
        ("Embedding model", "BAAI/bge-small-en-v1.5, local (fastembed)"),
        ("Document store", "Azure Blob Storage, container bank-policies (storage account ayushblob)"),
        ("Date", "4 December 2026")]):
    row.cells[0].text, row.cells[1].text = k, v
d.add_paragraph()
p = d.add_paragraph()
p.add_run("Provider deviation. ").bold = True
p.add_run("The brief requires Azure OpenAI as the only LLM provider. The Azure OpenAI resource ayushbist-openai was created "
          "(S01, S02), but the shared subscription's quota was exhausted (many participants deploying at the same time), so no "
          "model deployment could be created. Chat therefore runs on Groq's OpenAI-compatible API (openai/gpt-oss-120b) and "
          "embeddings run locally; Azure Blob Storage remains the only document store. The Azure OpenAI client is kept in the "
          "code: LLM_PROVIDER=azure and EMBEDDING_PROVIDER=azure in .env switch back without code changes.")
p = d.add_paragraph()
p.add_run("Azure Blob account removed. ").bold = True
p.add_run("All Blob evidence (S05, S06, S21-S24, S29-S31) was captured while the storage account ayushblob existed. Later on "
          "4 December 2026 the account stopped resolving (NXDOMAIN - removed from the shared training subscription), so the final "
          "Postman run shows 5 Blob-related failures (S53), and the clean-clone check (S52) could not be completed: the gateway "
          "waits for a healthy document-service, which needs the Blob account. With a storage account and its connection string in "
          ".env, the steps in DEPLOYMENT-MANUAL.md Part 13 (clean-clone test) run unchanged.")
p = d.add_paragraph()
r = p.add_run("About the evidence: web pages (web UI, /health, RabbitMQ, Qdrant) and Azure portal pages are screenshots. Terminal "
              "output and API responses are images of the real output captured from the running stack on 4 December 2026. "
              "Keys, tokens and passwords are never shown.")
r.italic = True; r.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

d.add_heading("Requirements coverage", 1)
t = d.add_table(rows=1, cols=3); t.style = "Table Grid"; t.alignment = WD_TABLE_ALIGNMENT.CENTER
for c, h in zip(t.rows[0].cells, ("Requirement", "Evidence in this report", "Written deliverable")):
    c.text = h; shade(c, "1F3864")
    c.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF); c.paragraphs[0].runs[0].bold = True
for req, ev, doc in REQUIREMENTS:
    cells = t.add_row().cells
    cells[0].text, cells[1].text, cells[2].text = req, ev, doc
    for c in cells:
        c.paragraphs[0].runs[0].font.size = Pt(9)
for row in t.rows:
    row.cells[0].width, row.cells[1].width, row.cells[2].width = Inches(3.9), Inches(1.3), Inches(1.6)

counts = {"items": 0, "skipped": []}
for title, rubric, items in tmpl.SECTIONS:
    present = [i for i in items if images_for(i[0])]
    counts["skipped"] += [i[0] for i in items if not images_for(i[0])]
    if not present:
        continue
    d.add_page_break()
    d.add_heading(title.replace("and Azure OpenAI APIs", "and model APIs"), 1)
    d.add_paragraph().add_run(f"Rubric area: {rubric}").italic = True
    for sid, what, where in present:
        d.add_heading(f"{sid} - {TITLE.get(sid, what)}", 3)
        for img in images_for(sid):
            w, h = img_size(img)
            width = MAX_W if h / w * MAX_W <= MAX_H else MAX_H * w / h
            d.add_picture(str(img), width=Inches(width))
            d.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        cap = d.add_paragraph()
        cap.add_run("What this proves: ").bold = True
        cap.add_run(CAPTION.get(sid, TITLE.get(sid, what).rstrip(".") + ".")).font.size = Pt(9.5)
        counts["items"] += 1

d.add_page_break()
d.add_heading("Final configuration and conclusions", 1)
cost = {k: v for k, v in USAGE.items() if "cost" in k or "per_1000" in k}
exp = (ROOT / "eval/results/experiment_summary.md")
for line in [
        "LLM: Groq openai/gpt-oss-120b, REASONING_EFFORT=low (reasoning hidden from replies); embeddings: local BAAI/bge-small-en-v1.5.",
        "RAG: chunk 600 tokens / 80 overlap, top-k 4, similarity threshold 0.59 (calibrated - S28, docs/04-rag-pipeline.md).",
        "Generation: prompt rag_answer v2 (few-shot, JSON output), temperature 0.2, top_p 1.0, max_tokens 1200; "
        "transaction explanation: transaction_explain v1, temperature 0.3.",
        "Measured cost (/ai/usage/summary, prices $0.33 / $0.71 per 1M tokens): " + json.dumps(cost),
        "Evaluation: all 10 test questions correct (8 answered with citations, 2 correctly not found) - S32.",
        "Experiments E1-E5: " + ("measured, see S49-S50 and Appendix E." if exp.exists() else "see Appendix E."),
        "Known limitations: no Azure content filter with Groq (model safety training + app guardrails instead); regex guardrails "
        "can miss paraphrased attacks; see Appendix F for production next steps."]:
    d.add_paragraph(line, style="List Bullet")

d.add_page_break()
d.add_heading("Appendices - written deliverables", 1)
d.add_paragraph("The following appendices are the written deliverables from the repository's docs/ folder, included in full.")
for letter, name in APPENDIX:
    md = (ROOT / "docs" / name).read_text(encoding="utf-8")
    first = md.splitlines()[0].lstrip("# ").strip()
    d.add_page_break()
    d.add_heading(f"Appendix {letter} - {first}", 1)
    body = "\n".join(md.splitlines()[1:])
    add_markdown(d, body, shift=1)

out = ROOT / "docs/Evidence-Report.docx"
d.save(str(out))
print("saved", out, "| evidence items:", counts["items"], "| left out (no screenshot):", counts["skipped"])
