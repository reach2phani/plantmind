# PlantMind
<sub>Learning project</sub>

An AI assistant that helps plant operators and managers troubleshoot machines, with sources for every answer.

A hands-on learning project exploring how AI agents, RAG, and knowledge graphs can combine answers from procedures, work instructions, shift logs, quality reports, and operator knowledge.

## The Idea

An operator describes a problem in natural language:

> "Just ran the changeover to the 330s on the filler, and cans keep jamming at the infeed. What should I check?"

PlantMind searches relevant factory documents, shift logs, and known machine faults, then generates a structured investigation report with findings, recommended next steps, and supporting sources.

## What It Does

- **Investigate:** Turns machine problem descriptions into structured investigation reports.
- **Ask:** Answers questions using factory documents and shift logs.
- **Knowledge Graph:** Connects machine faults, causes, parts, procedures, and safety rules.
- **Alerts:** Detects recurring alarms using simulated machine data.
- **Capture Knowledge:** Converts spoken operator experiences into searchable knowledge.
- **Work Orders:** Drafts work orders from investigation findings for human approval.

## Product Thinking

- **The problem:** The knowledge needed to fix machines is scattered across multiple documents and senior operators expertise, and operators won't rely on AI they can't trust.
- **Key choices:** Every agent answer shows its sources.
- **Where it's going:** Every operator troubleshooting like the expert is standing next to them.

## How It's Built

PlantMind combines multiple AI and software engineering techniques:

| Area | Technology |
| :--- | :--- |
| **Application** | Python, Flask, HTML, JavaScript |
| **AI Models** | GPT-OSS 20B / 120B via Groq |
| **Speech Recognition** | Whisper |
| **Document Retrieval** | Pinecone |
| **Knowledge Graph** | Neo4j |
| **Database & Storage** | Supabase |
| **Machine Messaging** | MQTT (HiveMQ) |
| **Tracing** | LangSmith |
| **Evaluation** | promptfoo, RAGAS, and custom Python checks |

## What I Explored

Building PlantMind gave me hands-on experience with:

- Designing multi-agent AI workflows.
- Building RAG pipelines and document retrieval.
- Combining vector search with knowledge graphs.
- Managing context across multiple AI agents.
- Implementing speech-to-text knowledge capture.
- Evaluating answer quality, safety, and reliability.
- Tracing AI workflows and investigating failure cases.

I also built an evaluation suite to understand where the system succeeds and where it fails. The results and detailed findings are available in [`evals/`](./evals/).

---

> **Note:** PlantMind is a learning project. All machines, documents, and incidents are synthetic, and machine data is simulated.
