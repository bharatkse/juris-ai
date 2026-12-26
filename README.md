<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="clients/juris-ai-brand/logo-mark-dark.svg">
    <img src="clients/juris-ai-brand/logo-mark.svg" alt="Juris AI" width="64" height="64">
  </picture>
</p>

<h1 align="center">Juris AI</h1>

<p align="center"><strong>A research and drafting assistant for Indian law, with answers you can check.</strong></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL%20v3-blue.svg" alt="License: AGPL v3"></a>
  <a href="https://github.com/bharatkse/juris-ai/actions/workflows/ci-server.yml"><img src="https://github.com/bharatkse/juris-ai/actions/workflows/ci-server.yml/badge.svg" alt="CI"></a>
</p>

> **Juris AI assists legal research and drafting. It does not provide legal advice.**

Juris AI answers questions about Indian law from a library of real statutes and shows you the exact passages it relied on. It is built for advocates, law firms and in-house legal teams who want faster research without giving up the ability to check every claim. You run it yourself, so your matters and documents stay in your own deployment.

![A cited answer about Article 21, with the Sources panel open](docs/images/readme/answer-cited.png)

## Key features

- **Answers with cited sources.** Each answer lists the statutes it draws on. Click a citation to read the passage in a side panel.
- **A clear label when there is no source.** If nothing in the library supports an answer, it is marked **General information**, so you know to check it independently.
- **Matters.** Group the chats, documents and standing instructions for one piece of work in one place.
- **Document library.** Keep the statutes and files you work with, search them, and attach them to a matter.
- **Memory (optional).** Turn it on, and Juris AI remembers preferences you state, such as how you like answers laid out. You can review, edit or delete each item, and turning memory off erases them all.
- **Approval before anything is sent.** If your deployment connects email or Slack, Juris AI drafts the message and waits for you to approve, edit or reject it. Nothing is sent without your say-so.
- **Light and dark mode**, and a sidebar that folds away when you want more room.

<table>
  <tr>
    <td width="50%"><img src="docs/images/readme/home.png" alt="A new chat with suggested starting points"><br><sub>Start a chat</sub></td>
    <td width="50%"><img src="docs/images/readme/answer-general.png" alt="An answer labelled General information"><br><sub>An answer with no library source is labelled</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/readme/matters.png" alt="The list of matters"><br><sub>Matters</sub></td>
    <td><img src="docs/images/readme/matter.png" alt="One matter with its instructions, documents and chats"><br><sub>One matter: instructions, documents and chats</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/readme/library.png" alt="The document library"><br><sub>Document library</sub></td>
    <td><img src="docs/images/readme/settings.png" alt="Memory settings with saved preferences"><br><sub>Memory you can review and delete</sub></td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/images/readme/sidebar-collapsed-dark.png" alt="Dark mode with the sidebar folded away"><br><sub>Dark mode, sidebar folded away</sub></td>
  </tr>
</table>

<sub>Screenshots use invented example data.</sub>

## How it works

When you ask a question, Juris AI works out what it needs, searches your library for the relevant passages, and writes an answer from them. Before you see it, the answer is checked against those passages and reviewed for safety and personal data. If the library has nothing relevant, you get a general answer that is clearly labelled as such.

```mermaid
flowchart LR
    Q["Your question"] --> P["Work out what is needed"]
    P --> S["Search the library"]
    S --> D["Draft an answer"]
    D --> C{"Supported by the passages?"}
    C -- "Yes" --> A["Answer with citations"]
    C -- "No source found" --> G["Answer labelled General information"]
```

## Trust & safety

- **Citations you can check.** Cited answers point to the passage they rely on, and they are checked against it before you see them.
- **Screened questions.** Each message is screened for attempts to override the assistant's instructions. Clear attempts are refused.
- **Safety and privacy review.** Every answer is reviewed for harmful content, and personal identifiers such as PAN and Aadhaar numbers are masked.
- **An audit trail that can't be edited.** Every request and decision is recorded in a log that can't be changed or deleted afterwards.
- **Where your data goes.** Conversations, matters, documents and memory are stored in your own deployment. To write an answer, your question and the relevant library passages are sent to the language model your deployment uses: by default a local model running on your own server, so they don't leave it, or a hosted provider (Groq, xAI, Anthropic or Google Gemini) if your administrator adds its API key and you pick one of its models. Safety checks use Groq when it has a key, else the local model. A provider's API key is stored encrypted and is never shown again, to anyone. If web search is used, the search terms go to public search engines. Full detail is in the developer guide.
- **Know the limits.** Juris AI can be wrong or out of date, and it knows only what you tell it about your matter. It is not legal advice and does not create a lawyer–client relationship. Verify every answer against the source before you rely on it.

## Quick start

You need Docker, Git and Make, plus a [Groq key](https://console.groq.com/keys) for the language model.

1. Get the code:

   ```bash
   git clone https://github.com/bharatkse/juris-ai.git && cd juris-ai
   ```

2. Install and start the server. It asks for your Groq key and waits until everything is healthy:

   ```bash
   ./setup.sh --install
   ```

3. Start the web app:

   ```bash
   make web-up
   ```

4. Open <http://127.0.0.1:3100> and create an account.

The first install builds everything locally, so it takes a few minutes. For a full development setup, running from source and tests, see the [developer guide](docs/guides/development.md).

## Status and roadmap

Juris AI is under active development. Coming next:

- A usage page showing how much of your allowance you have used
- Matters saved on the server, so they follow you across devices
- Uploading your own documents to the library for use in answers
- Citation markers inside the answer text, next to the sentence they support

## For developers

- [Developer guide](docs/guides/development.md): setup, configuration, testing, deployment, the technical overview and repository layout
- [Architecture overview](docs/architecture/overview.md)
- [Runtime settings and feature flags](services/backend/docs/configuration.md)
- [Server reference](services/backend/docs/api.md)
- [Web client guide](clients/web/README.md)
- [Brand assets](clients/juris-ai-brand/README.md)

## Contributing

- Backend: see [`services/backend/CONTRIBUTING.md`](services/backend/CONTRIBUTING.md).
- Clients: see [`clients/CONTRIBUTING.md`](clients/CONTRIBUTING.md).

## Community

- Found a bug or want a feature? Open a [GitHub Issue](https://github.com/bharatkse/juris-ai/issues).
- Want to contribute code? See [`services/backend/CONTRIBUTING.md`](services/backend/CONTRIBUTING.md) or [`clients/CONTRIBUTING.md`](clients/CONTRIBUTING.md), then open a pull request.

Nothing beyond GitHub exists yet — no Discord, Slack, or mailing list.

## License

AGPL-3.0-only — see [`LICENSE`](LICENSE). Need a proprietary/commercial license instead? See [`legal/COMMERCIAL-LICENSE.md`](legal/COMMERCIAL-LICENSE.md).
