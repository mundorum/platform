---
title: LLM Agents
---

# LLM Agents

LLM Agents (the *Pub/Sub Multi-Agent System*) composes pipelines of agents
connected by a publish/subscribe bus. Each agent subscribes to a topic,
renders its prompt with `{{input}}` and the data sources it names, and
publishes its result on another topic. Agents can be LLMs (local through
Ollama, or external providers such as Groq, OpenRouter and Mistral), named
entity recognition models, SQL queries over a medical knowledge base, or
Prolog programs. Data sources hold text, dispatch CSV rows one by one, or
carry the text of PDF documents into prompts. A configuration is a vertical
stack of blocks, edited in the browser and kept in its local storage, with
versions, import and export.

It runs on the platform's shared server at `/agents/`, behind the shared
sign-in, and also on its own as a HuggingFace Space.

## Source and documentation

The app is an independent project, included here as the git submodule
`agents/app`: <https://github.com/mundorum/llm-agents>. Its developer
documentation lives in that repository's `docs/` folder. How the platform
runs it is described in the platform
[architecture](../docs/architecture.md#llm-agents) and
[deployment](../docs/deployment.md#llm-agents-and-ollama) pages.
