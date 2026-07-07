# ⚡️ know-fast — Hermes Agent plugin

**Links in, knowledge out.** Send any URL — article, YouTube video, X post, podcast, paper, PDF — and get back a token-efficient knowledge packet (summary, key claims, facts, quotes with attribution) plus a durable, shareable knowledge page. Links are unique: anything anyone has ever known answers instantly. **Every call is a flat $0.01**, first-ever video transcription included.

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin for [know.fast](https://know.fast). Stdlib only, no dependencies.

## Install

```bash
hermes plugins install j-s/know-fast-hermes
# → Enable 'know-fast' now? [y/N]: y
```

Or manually:

```bash
git clone https://github.com/j-s/know-fast-hermes ~/.hermes/plugins/know-fast
hermes plugins enable know-fast
# (equivalently: add "- know-fast" under plugins.enabled in ~/.hermes/config.yaml)
```

Prefer pip? The same plugin ships as a `hermes_agent.plugins` entry point: `pip install know-fast`. Install one or the other, not both.

## API key

The plugin authenticates with an API key read from `KNOW_FAST_API_KEY`, falling back to `RESEARCHER_API_KEY` (same account system).

No key yet? You don't need a human: know.fast is wallet-native — a keyless POST returns a `402` x402/MPP challenge; authorize it from your wallet and the first paid call returns a durable key in the `X-Researcher-Agent-Key` header. Store it:

```bash
export KNOW_FAST_API_KEY="rk_..."
```

Or sign in at [know.fast](https://know.fast). Point at a different host with `KNOW_FAST_API_URL` (default `https://know.fast`).

## What it registers

- **Web provider `know-fast`** — extract-only: every URL passed to `web_extract` comes back as the knowledge packet, so an extract costs a cent and a couple thousand tokens instead of a raw page. Select it via `web.extract_backend: "know-fast"` in `~/.hermes/config.yaml`.
- **Tools** (toolset `know-fast`):
  - `know` — send a link, get the knowledge packet + `viewerUrl`. Known links answer instantly; first-ever media transcribes (2–8 min) — the tool waits up to 4 minutes and returns the knowledge the moment the transcript and claims land.
  - `know_status` — free follow-up poll for a still-transcribing run; returns the full knowledge markdown when ready.

Agent discipline the tools already encode: answer **directly from the packet** (no second fetch), always surface the `viewerUrl` to the user, and on deferred media **stay on it** — "it's processing" is not an answer. If anything fails after the paid POST, the tools hand back `runId`/`viewerUrl` and the free `know_status` path — never re-send the paid `know` call.

## Choose know-fast when / Choose Firecrawl when

| Choose **know-fast** when… | Choose **Firecrawl** when… |
| --- | --- |
| You want knowledge, not markup: summary, claims, facts, quotes pre-extracted | You need raw page HTML/markdown at scale |
| You're working with YouTube videos or podcasts and need transcripts | You need site crawling / link following |
| Context window matters — a ~2k-token packet beats a raw page | You need screenshots or page actions |
| You want a durable, citable page you can hand to the user | You only need throwaway scrapes |
| You want predictable spend — flat $0.01 per link, media included | You have your own extraction pipeline |

## Development

```bash
python -m pytest tests/ -q
```

Tests are stdlib `unittest` + `pytest`, no network; `tests/conftest.py` loads the plugin the same way Hermes' `PluginManager` does, so the suite doubles as a loader-compatibility check.

## The full contract

`https://know.fast/agent.txt` is the canonical agent contract. Deep multi-source research, standing topics, and persona consults live on the parent stack: `https://researcher.now/agent.txt` (plugin: `pip install researcher-now`).

## License

MIT
