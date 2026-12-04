"""Generates docs/diagrams/architecture.svg and docs/diagrams/ai-request-flow.svg"""
import sys
from html import escape
from pathlib import Path

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
FONT = "Segoe UI, Arial, Helvetica, sans-serif"
NAVY, TEAL, ORANGE, AZ, GREY = "#1f3864", "#0f766e", "#c2410c", "#0369a1", "#475569"

DEFS = f"""<defs>
<marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{GREY}"/></marker>
<marker id="ao" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{ORANGE}"/></marker>
<marker id="ab" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{AZ}"/></marker>
<filter id="s" x="-5%" y="-5%" width="110%" height="120%"><feDropShadow dx="0" dy="1.5" stdDeviation="1.5" flood-opacity="0.18"/></filter>
</defs>"""


def text(x, y, s, size=13, weight="normal", fill="#0f172a", anchor="middle", italic=False):
    st = ' font-style="italic"' if italic else ""
    return f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}"{st}>{escape(s)}</text>'


def box(x, y, w, h, title, lines=(), fill="#ffffff", stroke=NAVY, tcolor=NAVY, size=14, rx=10):
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="1.6" filter="url(#s)"/>']
    ty = y + 22 if lines else y + h / 2 + 5
    out.append(text(x + w / 2, ty, title, size, "bold", tcolor))
    for i, ln in enumerate(lines):
        out.append(text(x + w / 2, ty + 18 + i * 15, ln, 11.5, fill="#334155"))
    return "\n".join(out)


def cyl(x, y, w, h, title, lines=(), fill="#f1f5f9", stroke=GREY):
    e = 8
    out = [f'<path d="M{x},{y + e} v{h - 2 * e} a{w / 2},{e} 0 0 0 {w},0 v-{h - 2 * e}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>',
           f'<ellipse cx="{x + w / 2}" cy="{y + e}" rx="{w / 2}" ry="{e}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>',
           text(x + w / 2, y + 30, title, 12, "bold", "#1e293b")]
    for i, ln in enumerate(lines):
        out.append(text(x + w / 2, y + 46 + i * 14, ln, 10.5, fill="#475569"))
    return "\n".join(out)


def line(x1, y1, x2, y2, color=GREY, marker="a", dash=None, width=1.6, both=False):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    ms = f' marker-start="url(#{marker})"' if both else ""
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}"{d} marker-end="url(#{marker})"{ms}/>'


def path(d, color=GREY, marker="a", dash=None):
    ds = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6"{ds} marker-end="url(#{marker})"/>'


def label(x, y, s, color=GREY, size=10.5):
    w = len(s) * size * 0.56 + 10
    return (f'<rect x="{x - w / 2}" y="{y - 12}" width="{w}" height="17" rx="4" fill="#ffffff" opacity="0.92"/>'
            + text(x, y, s, size, fill=color, italic=True))


# ============================================================================ architecture
W, H = 1600, 1010
p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">', DEFS,
     f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
     text(40, 38, "AI-Enabled Bank Application - Microservices Architecture", 24, "bold", NAVY, "start"),
     text(40, 62, "Local deployment: one docker compose command  |  Azure Blob Storage = document store  |  LLM: Groq (Azure OpenAI quota reached)", 13.5, fill=GREY, anchor="start")]

# docker compose boundary
p.append(f'<rect x="25" y="150" width="1200" height="840" rx="16" fill="#f8fafc" stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="8 6"/>')
p.append(text(45, 175, "Docker Compose network (local machine)  -  docker compose up -d --build", 13, "bold", GREY, "start"))

# client + gateway
p.append(box(560, 78, 380, 50, "Client: Web UI (localhost:8080)  /  Postman", fill="#eef2ff"))
p.append(line(750, 128, 750, 195))
p.append(label(820, 168, "HTTPS/JSON + Bearer JWT + X-Correlation-ID"))
p.append(box(440, 195, 620, 72, "api-gateway  :8080  (only port exposed)",
             ["routing  |  JWT validation (via auth-service, cached)  |  rate limiting  |  correlation ID  |  aggregated /health"],
             fill="#e0f2fe"))

svcs = [("auth-service", ["register / login", "JWT issue + validate", "roles CUSTOMER / ADMIN"]),
        ("customer-service", ["profile", "KYC status"]),
        ("account-service", ["open / list accounts", "balances (owner)", "atomic + idempotent ops"]),
        ("transaction-service", ["deposit / withdraw", "idempotent transfer", "statement + outbox"]),
        ("notification-service", ["consumes events", "records notifications"]),
        ("document-service", ["ADMIN upload / list", "fetch / delete docs"]),
        ("ai-assistant-service", ["/ai/chat  RAG + tools", "guardrails + prompts", "audit log + rate limit"])]
xs = [40 + i * 168 for i in range(7)]
SW, SY, SH = 155, 340, 100
for x, (name, lines) in zip(xs, svcs):
    p.append(box(x, SY, SW, SH, name, lines, fill="#ffffff" if name != "ai-assistant-service" else "#ecfdf5",
                 stroke=NAVY if name != "ai-assistant-service" else TEAL, tcolor=NAVY if name != "ai-assistant-service" else TEAL, size=13))
    p.append(line(750, 267, x + SW / 2, SY, width=1.3))
p.append(label(750, 300, "REST over HTTP (timeouts, structured JSON errors)"))

stores = [("auth-db", ["PostgreSQL", "users"]), ("customer-db", ["PostgreSQL", "customers"]),
          ("account-db", ["PostgreSQL", "accounts,", "applied_operations"]), ("transaction-db", ["PostgreSQL", "operations, ledger,", "outbox"]),
          ("notification-db", ["PostgreSQL", "notifications", "+ file log"]), None,
          ("qdrant + audit", ["vector DB (Qdrant)", "audit store", "(SQLite + JSONL)"])]
for x, st in zip(xs, stores):
    if st:
        p.append(cyl(x + 10, 520, SW - 20, 95, st[0], st[1]))
        p.append(line(x + SW / 2, SY + SH, x + SW / 2, 520, width=1.3))
p.append(text(1050, 690, "document-service data store =", 11.5, fill=AZ, italic=True))
p.append(text(1050, 706, "Azure Blob Storage (container bank-policies)", 11.5, "bold", AZ))

# sync inter-service calls
p.append(path(f"M{xs[2] + 20},{SY} C{xs[2] + 20},305 {xs[1] + SW - 20},305 {xs[1] + SW - 20},{SY}"))
p.append(label((xs[1] + xs[2]) / 2 + 80, 318, "KYC check", size=10))
p.append(path(f"M{xs[3] + 20},{SY} C{xs[3] + 20},305 {xs[2] + SW - 20},305 {xs[2] + SW - 20},{SY}"))
p.append(label((xs[2] + xs[3]) / 2 + 80, 318, "balance ops", size=10))
p.append(path(f"M{xs[6] + 30},{SY + SH} C{xs[6] + 30},480 {xs[3] + SW - 10},480 {xs[3] + SW - 10},{SY + SH}", color=TEAL))
p.append(path(f"M{xs[6] + 15},{SY + SH} C{xs[6] + 15},495 {xs[2] + SW - 10},495 {xs[2] + SW - 10},{SY + SH}", color=TEAL))
p.append(label(1000, 507, "tool calls with the user's own JWT (get_recent_transactions)", color=TEAL, size=10))

# rabbitmq
p.append(box(xs[3] - 10, 690, 370, 64, "RabbitMQ  (topic exchange bank.events)",
             ["durable queue notification-service.events  |  UI :15672"], fill="#fff7ed", stroke=ORANGE, tcolor=ORANGE, size=13))
p.append(path(f"M{xs[3] + 40},615 L{xs[3] + 40},690", color=ORANGE, marker="ao", dash="6 4"))
p.append(label(xs[3] + 40, 660, "transfer.completed (outbox relay)", color=ORANGE, size=10))
p.append(path(f"M{xs[0] + SW / 2},615 L{xs[0] + SW / 2},722 L{xs[3] - 10},722", color=ORANGE, marker="ao", dash="6 4"))
p.append(label(xs[0] + 200, 716, "user.login event", color=ORANGE, size=10))
p.append(path(f"M{xs[3] + 345},690 L{xs[3] + 345},462 L{xs[4] + SW - 18},462 L{xs[4] + SW - 18},{SY + SH + 4}", color=ORANGE, marker="ao", dash="6 4"))
p.append(label(xs[3] + 345, 668, "consume + ack", color=ORANGE, size=10))

# AI pipeline strip
p.append(f'<rect x="40" y="790" width="1170" height="185" rx="12" fill="#ecfdf5" stroke="{TEAL}" stroke-width="1.2"/>')
p.append(text(55, 814, "ai-assistant-service request pipeline (POST /ai/chat, /ai/explain-transactions)", 13.5, "bold", TEAL, "start"))
steps = [("1 Rate limit +", "input size check"), ("2 Input guardrails", "PII mask | injection | scope"), ("3 Route intent", "policy Q&A  or  transactions"),
         ("4a RAG: embed +", "top-k Qdrant + threshold"), ("4b Tools: model calls", "get_recent_transactions"), ("5 Prompt vN +", "Groq gpt-oss-120b"),
         ("6 Output checks", "JSON | grounding | PII"), ("7 Audit + respond", "sources, usage, disclaimer")]
sx, sw = 52, 135
for i, (a, b) in enumerate(steps):
    x = sx + i * 145
    p.append(box(x, 835, sw, 62, a, [b], fill="#ffffff", stroke=TEAL, tcolor=TEAL, size=12))
    if i < len(steps) - 1:
        p.append(line(x + sw, 866, x + 145, 866, color=TEAL, width=1.3))
p.append(text(625, 925, "No chunk above the similarity threshold  ->  safe 'not found' answer, chat model NOT called.   "
              "Injection / out-of-scope / action requests  ->  blocked or refused before the model.", 12, fill="#334155"))
p.append(text(625, 945, "Every request: masked question, prompt version, deployment, token counts, sources, guardrail outcome -> audit log (no unmasked PII).",
              12, fill="#334155"))

# Azure
p.append(f'<rect x="1250" y="300" width="330" height="430" rx="16" fill="#f0f9ff" stroke="{AZ}" stroke-width="1.6"/>')
p.append(text(1415, 330, "Cloud services", 17, "bold", AZ))
p.append(box(1275, 350, 280, 120, "Groq API (LLM)", ["chat: openai/gpt-oss-120b", "replaces Azure OpenAI", "(Azure quota reached)",
                                                  "embeddings: local bge-small"], stroke=AZ, tcolor=AZ))
p.append(box(1275, 520, 280, 120, "Azure Blob Storage", ["container: bank-policies", "PDF / DOCX / TXT policy docs", "(the only RAG document store)"],
             stroke=AZ, tcolor=AZ))
p.append(text(1415, 690, "keys only in local .env (never in Git)", 11.5, fill=AZ, italic=True))
# arrows to azure
ai_x = xs[6] + SW
p.append(path(f"M{ai_x},{SY + 30} L1275,{SY + 70}", color=AZ, marker="ab"))
p.append(label(1235, 385, "chat completions", color=AZ, size=10))
p.append(path(f"M{ai_x},{SY + 80} L1275,560", color=AZ, marker="ab"))
p.append(label(1235, 482, "ingest: read blobs", color=AZ, size=10))
p.append(path(f"M{xs[5] + SW / 2},{SY + SH} L{xs[5] + SW / 2},648 L1240,648 L1275,605", color=AZ, marker="ab"))
p.append(label(1120, 652, "upload / list / fetch / delete", color=AZ, size=10))

# legend
lx, ly = 1250, 770
p.append(f'<rect x="{lx}" y="{ly}" width="330" height="125" rx="10" fill="#ffffff" stroke="#cbd5e1"/>')
p.append(text(lx + 15, ly + 22, "Legend", 13, "bold", NAVY, "start"))
p.append(line(lx + 15, ly + 42, lx + 70, ly + 42))
p.append(text(lx + 80, ly + 46, "synchronous REST (timeout, JSON errors)", 11, anchor="start"))
p.append(line(lx + 15, ly + 64, lx + 70, ly + 64, color=ORANGE, marker="ao", dash="6 4"))
p.append(text(lx + 80, ly + 68, "asynchronous event (RabbitMQ)", 11, anchor="start"))
p.append(line(lx + 15, ly + 86, lx + 70, ly + 86, color=AZ, marker="ab"))
p.append(text(lx + 80, ly + 90, "call to cloud (Groq LLM / Azure Blob)", 11, anchor="start"))
p.append(text(lx + 15, ly + 112, "Each service: own container, own data store, /health", 11, fill=GREY, anchor="start"))
p.append("</svg>")
(OUT / "architecture.svg").write_text("\n".join(p), encoding="utf-8")

# ============================================================================ AI request flow (flow chart)
W2, H2 = 1300, 1060
q = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W2}" height="{H2}" viewBox="0 0 {W2} {H2}">', DEFS,
     f'<rect width="{W2}" height="{H2}" fill="#ffffff"/>',
     text(40, 40, "AI Assistant - request flow chart (guardrails, RAG, tool calling, audit)", 22, "bold", NAVY, "start")]


def diamond(cx, cy, w, h, s1, s2=""):
    pts = f"{cx},{cy - h / 2} {cx + w / 2},{cy} {cx},{cy + h / 2} {cx - w / 2},{cy}"
    o = [f'<polygon points="{pts}" fill="#fffbeb" stroke="#b45309" stroke-width="1.6" filter="url(#s)"/>', text(cx, cy - (2 if s2 else -4), s1, 12, "bold", "#92400e")]
    if s2:
        o.append(text(cx, cy + 14, s2, 11, fill="#92400e"))
    return "\n".join(o)


def out_box(x, y, w, h, t, l):
    return box(x, y, w, h, t, l, fill="#fef2f2", stroke="#b91c1c", tcolor="#b91c1c", size=12)


C = 470
q.append(box(C - 170, 60, 340, 50, "POST /ai/chat  (via api-gateway, JWT)", fill="#eef2ff", size=13))
q.append(line(C, 110, C, 140))
q.append(diamond(C, 180, 260, 76, "Per-user rate limit OK?", "AI_RATE_LIMIT_PER_MINUTE"))
q.append(line(C + 130, 180, 800, 180)); q.append(label(700, 174, "no"))
q.append(out_box(800, 155, 230, 50, "HTTP 429 + Retry-After", ["audited"]))
q.append(line(C, 218, C, 250)); q.append(label(C + 18, 238, "yes"))
q.append(diamond(C, 290, 260, 76, "Length <= MAX_INPUT_CHARS?", "(2,000 characters)"))
q.append(line(C + 130, 290, 800, 290)); q.append(label(700, 284, "no"))
q.append(out_box(800, 265, 230, 50, "HTTP 413 INPUT_TOO_LONG", ["limit stated, audited"]))
q.append(line(C, 328, C, 360))
q.append(box(C - 190, 360, 380, 56, "Mask PII", ["card | Aadhaar | phone | email | PAN  ->  [CARD ****1111]"], fill="#ecfdf5", stroke=TEAL, tcolor=TEAL, size=13))
q.append(line(C, 416, C, 445))
q.append(diamond(C, 485, 260, 76, "Prompt injection?", "regex rules on normalised text"))
q.append(line(C + 130, 485, 800, 485)); q.append(label(700, 479, "yes"))
q.append(out_box(800, 460, 300, 50, "BLOCKED - safe refusal", ["warning logged + audit (masked)"]))
q.append(line(C, 523, C, 555)); q.append(label(C + 18, 543, "no"))
q.append(diamond(C, 595, 300, 76, "Human / action / other customer", "/ advice / off-topic?"))
q.append(line(C + 150, 595, 800, 595)); q.append(label(700, 589, "yes"))
q.append(out_box(800, 570, 300, 50, "Escalation message or refusal", ["reference id, audited"]))
q.append(line(C, 633, C, 665)); q.append(label(C + 18, 653, "no"))
q.append(diamond(C, 705, 260, 76, "Intent?", "policy Q&A vs my transactions"))
# left branch RAG
q.append(path(f"M{C - 130},705 L200,705 L200,745"))
q.append(label(260, 699, "policy Q&A"))
q.append(box(60, 745, 280, 56, "Embed question + top-k search", ["local bge-small embeddings -> Qdrant"], size=12.5))
q.append(line(200, 801, 200, 825))
q.append(diamond(200, 862, 250, 70, "Any chunk >= threshold?"))
q.append(path(f"M75,862 L40,862 L40,1000 L120,1000", color="#b91c1c"))
q.append(label(52, 935, "no"))
q.append(out_box(120, 978, 250, 50, "'Not found in bank documents'", ["chat model NOT called"]))
q.append(path(f"M325,862 L360,862 L360,770 L380,770"))
q.append(label(352, 850, "yes"))
# right branch tools
q.append(path(f"M{C + 130},705 L760,705 L760,745"))
q.append(label(690, 699, "transactions"))
q.append(box(620, 745, 300, 56, "Model requests tool call", ["list_my_accounts / get_recent_transactions"], size=12.5))
q.append(line(770, 801, 770, 825))
q.append(box(620, 825, 300, 70, "Ownership check + call services", ["account must belong to caller,", "request uses the caller's own JWT"], fill="#ecfdf5", stroke=TEAL, tcolor=TEAL, size=12.5))
q.append(line(770, 895, 770, 920))
q.append(box(620, 920, 300, 50, "Tool result -> model -> plain-language answer", [], size=12))
# generation (centre)
q.append(box(380, 745, 220, 100, "Prompt template vN", ["system + few-shot + context", "Groq gpt-oss-120b chat", "temp / top_p / max_tokens", "retry 429 / timeout"], fill="#e0f2fe", stroke=AZ, tcolor=AZ, size=12.5))
q.append(line(490, 845, 490, 880))
q.append(box(380, 880, 220, 76, "Validate output", ["JSON schema (pydantic)", "cited source required", "content-filter handling"], fill="#e0f2fe", stroke=AZ, tcolor=AZ, size=12.5))
# merge to final
q.append(box(980, 760, 290, 200, "Respond + audit", ["answer + sources (doc, page)", "confidence -> low? escalate", "output PII mask", "disclaimer (not financial advice)", "usage tokens + cost",
                                                     "audit: user, correlation id,", "prompt version, model, tokens,", "sources, guardrail outcome"], fill="#f8fafc", size=13))
q.append(path("M490,956 L490,1012 L1125,1012 L1125,960"))
q.append(path("M920,945 L950,945 L950,860 L980,860"))
q.append("</svg>")
(OUT / "ai-request-flow.svg").write_text("\n".join(q), encoding="utf-8")
print("diagrams written to", OUT)
