"""Generates docs/Evidence-Report-Template.docx and docs/SCREENSHOT-CHECKLIST.md from ONE screenshot list,
so the deployment manual, the checklist and the Word report always use the same numbers (S01, S02, ...).

    pip install python-docx
    python scripts/make_evidence_template.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (word section, deliverable/rubric item, [(id, what to capture, where / how)])
SECTIONS = [
    ("1. Architecture (D2)", "Microservice design - 20 marks", [
        ("IMG-1", "Architecture diagram", "Insert the image file docs/diagrams/architecture.png (no screenshot needed)"),
        ("IMG-2", "AI request flow chart", "Insert the image file docs/diagrams/ai-request-flow.png"),
    ]),
    ("2. Azure setup", "Mandatory gate: Azure OpenAI + Blob only", [
        ("S01", "Resource group overview listing the Azure OpenAI resource and the storage account", "Azure portal > Resource groups > rg-bank-genai"),
        ("S02", "Azure OpenAI resource: Keys and Endpoint page with the ENDPOINT visible and the KEYS HIDDEN", "Azure portal > Azure OpenAI resource > Resource Management > Keys and Endpoint"),
        ("S03", "NOT POSSIBLE: Azure OpenAI quota reached, no deployment could be created. Chat uses Groq openai/gpt-oss-120b; embeddings run locally. Paste instead: GET /ai/config showing llm_provider=groq and the model names", "Postman 7 AI > ADMIN AI config + prompt catalogue"),
        ("S04", "NOT POSSIBLE: Azure OpenAI quota reached, so there is no deployment and no Azure content filter to show (see docs/06-governance.md, Output: safety)", "-"),
        ("S05", "Storage account overview (StorageV2, LRS, region)", "Azure portal > Storage account > Overview"),
        ("S06", "Container bank-policies with access level Private", "Azure portal > Storage account > Data storage > Containers"),
    ]),
    ("3. Repository, configuration and deployment (D4)", "Governance & deployment - 20 marks", [
        ("S07", "VS Code Explorer showing the repository structure (services/, prompts/, docs/, eval/, postman/...)", "VS Code"),
        ("S08", "`git check-ignore -v .env` output proving .env is ignored, next to .env.example (placeholders only)", "VS Code terminal"),
        ("S09", "Git repository commit history (several commits)", "GitHub / Azure DevOps > Commits"),
        ("S10", "`docker compose up -d --build` finishing with every container Started/Healthy", "VS Code terminal"),
        ("S11", "`docker compose ps` - all 15 containers Up (healthy)", "VS Code terminal"),
        ("S12", "http://localhost:8080/health JSON showing each service status", "Browser"),
        ("S13", "RabbitMQ management UI: exchange bank.events and queue notification-service.events with bindings", "Browser http://localhost:15672 (user/password from .env)"),
    ]),
    ("4. Core banking B1-B7", "Microservice design & core banking - 20 marks", [
        ("S14", "Smoke test output: 8/8 core checks PASS", "docker compose --profile tools run --rm tools python scripts/smoke_test.py --skip-ai"),
        ("S15", "B1: protected endpoint returns 401 without token and 200 with token", "Postman: 3 Accounts > '401 without token' and 'List my accounts' (Test Results tab)"),
        ("S16", "B2: account opened - generated account number, balance 0.00", "Postman: 3 Accounts > Open account A"),
        ("S17", "B3: deposit + withdraw, and withdrawal above balance rejected (422 INSUFFICIENT_FUNDS with clear message)", "Postman: 4 Transactions"),
        ("S18", "B4: transfer 201, the SAME requestId repeated returns 200 idempotent_replay=true, both balances changed once", "Postman: 4 Transactions > Transfer, Repeat transfer, then both accounts"),
        ("S19", "B5: statement with from/to filter, newest first, running_balance column", "Postman / Web UI Statement tab"),
        ("S20", "B6: customer B notification 'Credit alert' + notification-service log line event_consumed", "Postman: 5 Notifications + `docker compose logs notification-service`"),
        ("S21", "B7: customer A requesting customer B's account returns 403 FORBIDDEN", "Postman: 3 Accounts > 'A reads B (403)'"),
        ("S22", "One correlation ID visible in gateway, transaction-service, account-service and notification-service logs", "docker compose logs | findstr <correlation-id>"),
    ]),
    ("5. RAG and vector database (D6)", "RAG & vector DB - 18 marks", [
        ("S23", "upload_sample_docs.py output: 5 documents uploaded through document-service + ingestion statistics", "VS Code terminal"),
        ("S24", "Blob container bank-policies holding 5 or more documents", "Azure portal > Containers > bank-policies"),
        ("S25", "Ingestion logs: ingest_document lines with document, pages, chunks, embedding_tokens", "docker compose logs ai-assistant-service | findstr ingest"),
        ("S26", "Qdrant dashboard: collection bank_policies with point count, and one point's payload (document_name, page, chunk_id, upload_date)", "Browser http://localhost:6333/dashboard"),
        ("S27", "Re-ingestion: every document 'unchanged', same collection_points_total (no duplicates)", "Postman 7 AI > Ingest (run twice) or the upload script again"),
        ("S28", "Threshold calibration: /ai/retrieve-debug scores for an answerable and an unanswerable question", "Postman 7 AI > Retrieve debug"),
        ("S29", "Answer with source citations (document + page)", "Web UI > AI Assistant"),
        ("S30", "'I could not find this in the bank's documents' answer with usage.llm_calls = 0", "Web UI > AI Assistant (share price question)"),
        ("S31", "Demo: new document uploaded + ingestion shows 1 new / others unchanged + question answered from the new document with its citation", "upload script --file ... then Web UI"),
        ("S32", "Ten test questions with cited answers + two not-found (table filled in docs/04-rag-pipeline.md)", "VS Code Markdown preview"),
    ]),
    ("6. Prompt engineering and Azure OpenAI APIs (D5)", "Prompt engineering & APIs - 14 marks", [
        ("S33", "prompts/ folder and rag_answer/v2.yaml (system prompt + few-shot examples + version)", "VS Code"),
        ("S34", "Validated JSON answer fields (answer, sources, confidence) in the /ai/chat response", "Postman 7 AI > Chat answerable (Body)"),
        ("S35", "Function calling: /ai/explain-transactions response with tool_calls trace and the plain-language answer", "Postman 7 AI > Explain transactions / Web UI"),
        ("S36", "Tool ownership guard: asking about an account that is not yours -> tool status 'denied'", "Web UI: 'Explain the last transactions on account ATB0000000001'"),
        ("S37", "Error-handling tests passing (429 retry/back-off, timeout, content filter, JSON validation)", "docker compose run --rm ai-assistant-service pytest -q"),
    ]),
    ("7. LLM fundamentals (tokens, limits, cost)", "Intro to GenAI & LLM fundamentals - 8 marks", [
        ("S38", "Token usage in the API response (usage block) AND the llm_call log line with prompt/completion/total tokens", "Postman response + docker compose logs ai-assistant-service | findstr llm_call"),
        ("S39", "Input above 2,000 characters rejected: HTTP 413 INPUT_TOO_LONG with the limit stated", "Postman / Web UI"),
        ("S40", "Cost per 1,000 questions from the token logs", "Postman 7 AI > Usage summary (GET /ai/usage/summary)"),
    ]),
    ("8. Guardrails and governance (D8)", "Governance, guardrails & deployment - 20 marks", [
        ("S41", "Card number + injection message: masked question [CARD ****1111] and 'blocked' outcome", "Web UI > AI Assistant"),
        ("S42", "guardrail_tests.py output and the generated eval/results/guardrail_results.md table", "VS Code terminal + Markdown preview"),
        ("S43", "Audit log sample: timestamp, user, correlation id, prompt version, deployment, tokens, sources, guardrail outcome, masked text", "Postman 7 AI > Audit log / Web UI Admin tab"),
        ("S44", "Automatic PII scan of the audit log: findings = none", "docker compose --profile tools run --rm tools python scripts/export_evidence.py"),
        ("S45", "Per-user AI rate limit: HTTP 429 AI_RATE_LIMITED after 10 requests/minute", "guardrail_tests.py burst row or Postman runner"),
        ("S46", "Human escalation response with reference id + human_escalation log line", "Web UI ('I want to talk to a human') + docker compose logs"),
        ("S47", "Refusals: out-of-scope (poem), action request (transfer for me), other customer's data", "Web UI > AI Assistant"),
        ("S48", "Prompt-injection warning log line prompt_injection_blocked (masked text only)", "docker compose logs ai-assistant-service | findstr injection"),
    ]),
    ("9. Experiments (D7)", "Gen AI experimentation - 10 marks", [
        ("S49", "run_experiments.py console output for E1-E5", "VS Code terminal"),
        ("S50", "docs/05-experiments.md with measured tables, conclusions and the recommended configuration", "VS Code Markdown preview"),
        ("S51", "Final configuration committed (.env.example / docker-compose defaults) matching the recommendation", "VS Code"),
    ]),
    ("10. Clean-clone verification and demo", "Mandatory gate: starts from a clean clone", [
        ("S52", "Fresh `git clone` into a new folder + copy .env + `docker compose up -d --build` -> all healthy", "VS Code terminal"),
        ("S53", "Postman collection runner summary (all requests run)", "Postman > Run collection"),
    ]),
]


def write_checklist():
    lines = ["# Screenshot checklist (evidence for the Word report)", "",
             "Generated by `scripts/make_evidence_template.py` - the same IDs appear in `docs/DEPLOYMENT-MANUAL.md` "
             "and in `docs/Evidence-Report-Template.docx`. Tick each box once the screenshot is pasted.", "",
             "> Before capturing: never show API keys, connection strings, JWTs or passwords. In the Azure portal keep keys hidden; "
             "in Postman collapse the Authorization header; crop or blur anything secret.", ""]
    for title, rubric, items in SECTIONS:
        lines += [f"## {title}", f"_Rubric area: {rubric}_", "", "| Done | ID | Capture | Where / how |", "|---|---|---|---|"]
        lines += [f"| [ ] | **{i}** | {what} | {where} |" for i, what, where in items]
        lines.append("")
    (ROOT / "docs" / "SCREENSHOT-CHECKLIST.md").write_text("\n".join(lines), encoding="utf-8")


def write_docx():
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(10.5)
    title = d.add_heading("AI-Enabled Bank Application - Evidence Report", 0)
    title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    d.add_paragraph("EY AI Training - Assessment 2 (Capstone)")
    meta = d.add_table(rows=5, cols=2)
    meta.style = "Light Grid Accent 1"
    for row, (k, v) in zip(meta.rows, [("Participant / team", "<your names>"), ("Repository URL", "<git repository link>"),
                                       ("Chat deployment / model", "<e.g. gpt-4o-mini (version)>"),
                                       ("Embedding deployment / model", "<e.g. text-embedding-3-small>"), ("Date", "<date>")]):
        row.cells[0].text, row.cells[1].text = k, v
    d.add_paragraph()
    note = d.add_paragraph()
    r = note.add_run("How to use: each grey box below is a placeholder. Take the screenshot described (IDs match "
                     "docs/DEPLOYMENT-MANUAL.md), click the placeholder text, paste the image (Ctrl+V), then add a one-line caption "
                     "explaining what it proves. Never include keys, connection strings, tokens or passwords.")
    r.italic = True
    r.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    for title, rubric, items in SECTIONS:
        d.add_page_break()
        d.add_heading(title, 1)
        p = d.add_paragraph()
        p.add_run(f"Rubric area: {rubric}").italic = True
        for sid, what, where in items:
            d.add_heading(f"{sid} - {what}", 3)
            d.add_paragraph(f"Where / how: {where}").runs[0].font.size = Pt(9)
            t = d.add_table(rows=1, cols=1)
            t.style = "Table Grid"
            cell = t.rows[0].cells[0]
            cell.text = ""
            run = cell.paragraphs[0].add_run(f"[ Paste screenshot {sid} here ]")
            run.font.color.rgb = RGBColor(0x94, 0xA3, 0xB8)
            run.bold = True
            cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            for _ in range(5):
                cell.add_paragraph()
            cap = d.add_paragraph()
            cap.add_run("Caption / what this proves: ").bold = True
            cap.add_run("<one sentence>")
    d.add_page_break()
    d.add_heading("Final configuration and conclusions", 1)
    for line in ["Final RAG configuration (chunk size / overlap / top-k / threshold): <from docs/05-experiments.md>",
                 "Final generation configuration (prompt version / temperature / top_p / max_tokens): <...>",
                 "Cost per 1,000 questions (from /ai/usage/summary): <...>",
                 "Known limitations and next steps: <from docs/06-governance.md>"]:
        d.add_paragraph(line, style="List Bullet")
    d.save(str(ROOT / "docs" / "Evidence-Report-Template.docx"))


if __name__ == "__main__":
    write_checklist()
    write_docx()
    print("written docs/SCREENSHOT-CHECKLIST.md and docs/Evidence-Report-Template.docx",
          sum(len(s[2]) for s in SECTIONS), "evidence items")
