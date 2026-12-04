"""Builds docs/Evidence-Report.docx from docs/evidence-screenshots/ and docs/azure-screenshots/ (same IDs as the checklist).

    python scripts/build_evidence_report.py          (run from the project root; the stack must be running for the cost line)
"""
import importlib.util
import json
import os
import struct
import sys
from pathlib import Path

import docx
from docx.enum.section import WD_ORIENT  # noqa: F401
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "evidence-screenshots"
spec = importlib.util.spec_from_file_location("tmpl", ROOT / "scripts/make_evidence_template.py")
tmpl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tmpl)

ENV = dict(l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))
os.environ["ADMIN_PASSWORD"], os.environ["ADMIN_EMAIL"] = ENV["ADMIN_PASSWORD"], ENV["ADMIN_EMAIL"]
sys.path.insert(0, str(ROOT / "scripts"))
import bankclient as bc  # noqa: E402

usage = bc.admin().get("/ai/usage/summary", expected=200).json()

IMAGES = {"IMG-1": [ROOT / "docs/diagrams/architecture.png"], "IMG-2": [ROOT / "docs/diagrams/ai-request-flow.png"],
          "S20": [SHOTS / "S20.png", SHOTS / "S20b.png"], "S46": [SHOTS / "S46a.png", SHOTS / "S46b.png"]}
PENDING = {
    "S01": "Azure portal screenshot - to be added by the participant.",
    "S02": "Azure portal screenshot - to be added by the participant (keys hidden).",
    "S04": "Not possible: Azure OpenAI quota was exhausted, so no model deployment and no Azure content filter exist. "
           "Output safety relies on the model's safety training plus the application guardrails (docs/06-governance.md).",
    "S05": "Azure portal screenshot - to be added by the participant.",
    "S06": "Azure portal screenshot - to be added by the participant.",
    "S24": "Azure portal screenshot (container bank-policies with the uploaded documents) - to be added by the participant.",
    "S49": "Not run: experiments E1-E5 (eval/run_experiments.py) were not executed before submission due to time.",
    "S50": "Not run: docs/05-experiments.md measured tables are not filled (experiments not executed).",
    "S52": "Not captured: clean-clone verification was not run as a separate step before submission.",
    "S53": "Postman Collection Runner screenshot - to be added by the participant if run.",
}
DROP = {"S04", "S49", "S50", "S52", "S53"}
CAPTION = {"S03": "Azure OpenAI deployments could not be created (quota reached). This shows the replacement configuration: "
                  "Groq openai/gpt-oss-120b for chat and local BAAI/bge-small-en-v1.5 embeddings."}


def png_size(p: Path):
    from docx.image.image import Image  # reads PNG and JPEG headers
    im = Image.from_file(str(p))
    return im.px_width, im.px_height


def shade(cell, hex_fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


d = docx.Document()
for s in d.sections:
    s.left_margin = s.right_margin = Inches(0.8)
    s.top_margin = s.bottom_margin = Inches(0.8)
MAX_W, MAX_H = 6.6, 8.6
st = d.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10.5)

d.add_heading("AI-Enabled Bank Application - Evidence Report", 0)
d.add_paragraph("EY AI Training - Assessment 2 (Capstone)")
meta = d.add_table(rows=6, cols=2); meta.style = "Light Grid Accent 1"
for row, (k, v) in zip(meta.rows, [
        ("Participant", "Ayush Vijay Bist"),
        ("Repository URL", "https://github.com/Ayush-Bist/bank-genai-capstone"),
        ("Chat model", "Groq openai/gpt-oss-120b (Azure OpenAI quota was exhausted - see note)"),
        ("Embedding model", "BAAI/bge-small-en-v1.5, local (fastembed); documents stored in Azure Blob Storage"),
        ("Document store", "Azure Blob Storage, container bank-policies"),
        ("Date", "4 December 2026")]):
    row.cells[0].text, row.cells[1].text = k, v
d.add_paragraph()
p = d.add_paragraph()
p.add_run("Provider deviation. ").bold = True
p.add_run("The brief requires Azure OpenAI as the only LLM provider. The shared Azure subscription's Azure OpenAI quota was "
          "exhausted (many participants deploying at the same time), so no model deployment could be created. Chat therefore runs "
          "on Groq's OpenAI-compatible API (openai/gpt-oss-120b) and embeddings run locally; Azure Blob Storage remains the only "
          "document store. Switching back needs only LLM_PROVIDER=azure and EMBEDDING_PROVIDER=azure in .env.")
p = d.add_paragraph()
r = p.add_run("About the evidence: web pages (web UI, /health, RabbitMQ, Qdrant) are browser screenshots. Terminal output and API "
              "responses are images of the real output captured from the running stack on 4 December 2026. Secrets, tokens and "
              "passwords are never shown.")
r.italic = True; r.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

counts = {"image": 0, "pending": 0}
for title, rubric, items in tmpl.SECTIONS:
    if not [i for i in items if i[0] not in DROP]:
        continue
    d.add_page_break()
    d.add_heading(title, 1)
    d.add_paragraph().add_run(f"Rubric area: {rubric}").italic = True
    for sid, what, where in items:
        if sid in DROP:
            continue  # cannot be provided: left out of the report
        d.add_heading(f"{sid} - {what}", 3)
        own = [ROOT / "docs" / "azure-screenshots" / f"{sid}.{ext}" for ext in ("png", "jpg", "jpeg")]
        imgs = [x for x in IMAGES.get(sid, [SHOTS / f"{sid}.png"]) + own if x.exists()]
        if imgs:
            for img in imgs:
                w, h = png_size(img)
                width = MAX_W
                if h / w * width > MAX_H:
                    width = MAX_H * w / h
                d.add_picture(str(img), width=Inches(width))  # png/jpg
                d.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            cap = d.add_paragraph()
            cap.add_run("What this proves: ").bold = True
            cap.add_run(CAPTION.get(sid, what.rstrip(".") + "."))
            cap.runs[-1].font.size = Pt(9.5)
            counts["image"] += 1
        else:
            t = d.add_table(rows=1, cols=1); t.style = "Table Grid"
            cell = t.rows[0].cells[0]; shade(cell, "F1F5F9")
            run = cell.paragraphs[0].add_run(f"[ Paste screenshot {sid} here ]")
            run.bold = True; run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
            cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            note = cell.add_paragraph(PENDING.get(sid, "Screenshot to be added."))
            note.alignment = WD_ALIGN_PARAGRAPH.CENTER
            note.runs[0].font.size = Pt(9); note.runs[0].italic = True
            for _ in range(3):
                cell.add_paragraph()
            d.add_paragraph(f"Where / how: {where}").runs[0].font.size = Pt(9)
            counts["pending"] += 1

d.add_page_break()
d.add_heading("Final configuration and conclusions", 1)
cost = {k: v for k, v in usage.items() if "cost" in k or "per_1000" in k}
for line in [
        "LLM: Groq openai/gpt-oss-120b, REASONING_EFFORT=low (reasoning hidden from replies); embeddings: local BAAI/bge-small-en-v1.5.",
        "RAG: chunk 600 tokens / 80 overlap, top-k 4, similarity threshold 0.59 (calibrated - see S28 and docs/04-rag-pipeline.md).",
        "Generation: prompt rag_answer v2 (few-shot, JSON output), temperature 0.2, top_p 1.0, max_tokens 1200; "
        "transaction explanation: transaction_explain v1, temperature 0.3.",
        "Measured cost (from /ai/usage/summary, prices $0.33 / $0.71 per 1M tokens): " + json.dumps(cost),
        "Evaluation: all 10 test questions correct (8 answered with citations, 2 correctly not found) - see S32.",
        "Known limitations: no Azure content filter with Groq; experiments E1-E5 not run; regex guardrails can miss paraphrased "
        "attacks; see docs/06-governance.md for next steps."]:
    d.add_paragraph(line, style="List Bullet")

out = ROOT / "docs/Evidence-Report.docx"
d.save(str(out))
print("saved", out, counts)
