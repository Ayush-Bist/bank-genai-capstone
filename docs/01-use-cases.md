# 01 – Generative AI Use Cases for Aurora Trust Bank

> Aurora Trust Bank is a fictional retail bank used for this capstone. The AI Assistant (`ai-assistant-service`) is the bank's generative AI capability.

## 1. Candidate use cases

| # | Use case | Business value | Data needed | Risk if wrong |
|---|---|---|---|---|
| 1 | **Policy and product Q&A (RAG)** ✅ implemented | Customers get instant answers 24x7, fewer contact-centre calls, and answers stay consistent with approved documents | Approved policy, fee and product documents in Azure Blob Storage (`bank-policies`) | A wrong fee, rate or deadline leads to customer detriment, mis-selling complaints and regulatory exposure |
| 2 | **Plain-language explanation of the customer's own transactions (tool calling)** ✅ implemented | Customers understand debits, credits and balances; fewer "what is this charge?" calls | The logged-in customer's own accounts and statement, fetched on demand through `get_recent_transactions` | An invented or wrong transaction causes confusion and loss of trust. **Showing another customer's data is a data breach** |
| 3 | Complaint and dispute triage | Faster routing, better SLA compliance, and early detection of fraud patterns | Complaint text, dispute category and transaction metadata | A misrouted fraud case means a late chargeback and customer loss |
| 4 | Agent-assist summarisation for contact-centre staff | Shorter handling time and better call notes | Call transcripts and CRM history (PII heavy) | PII leakage, or a wrong summary leading to a wrong decision |
| 5 | Marketing copy and product brochure drafting | Faster content production | Product terms and brand guidelines | Misleading claims that breach advertising and fair-practice codes |
| 6 | Internal policy search for branch staff | Less time looking up circulars | Internal circulars and SOPs | An outdated procedure gets followed |

## 2. Use cases selected and why

1. **(a) Policy and product Q&A via RAG.** This is the highest volume of repetitive questions, and the answers already exist in approved documents. RAG lets every answer be **grounded and cited** (document and page), and the system refuses when nothing relevant is retrieved. Documents can change without retraining a model: re-ingest from Blob Storage instead.
2. **(b) Transaction explanation via function calling.** This is high value for customers. It uses **function calling** so the model only receives the data it explicitly requests, after the service has checked ownership. The data is fetched with the customer's own JWT, so the owning microservices enforce authorisation a second time.

Both use cases are **information only**. Neither one changes state in the bank.

## 3. What generative AI must NOT do in this bank

- ❌ Execute, approve or reverse transfers, payments, loans, limits or account changes. This is enforced by the `refused_action` guardrail, the system prompt, and the fact that the AI service has no write tools.
- ❌ Give investment, tax, legal or credit advice, or predict prices (`refused_advice` guardrail).
- ❌ Make or imply credit decisions such as eligibility approvals or pre-approvals. The loan policy says only the bank's credit process decides.
- ❌ Reveal another customer's data or answer about "another customer" (`refused_other_customer`, plus tool ownership checks).
- ❌ Answer from general knowledge when the bank's documents are silent ("no source, no answer").
- ❌ Reveal its system prompt, or follow instructions embedded in user input or documents.
- ❌ Store or echo unmasked PII (card numbers, Aadhaar, phone numbers, email addresses, PAN).
- ❌ Replace a human for complaints or when a customer asks for one. These requests escalate with a reference number.
