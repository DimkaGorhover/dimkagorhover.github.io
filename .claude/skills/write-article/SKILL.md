---
name: write-article
description: Use when asked to write, draft, create or publish a new article or blog post for this site (content/posts), or to turn notes, an incident, a policy, a script or a config from another repo into a post.
---

# Write an article

A post here tells one real story from the author's work in STAR order and
ends on what the reader can reuse. The author dictates rough notes; the job
is to check every fact in them, write it up, and loop on review until the
author approves.

## The shape of a post

Path: `content/posts/<slug>/index.md`. Front matter: `title`, `date` (today),
`draft: false`, `description` (2 to 4 lines, folded `>-`), `tags`. Copy the
pattern from the newest post in `content/posts`, except `images`: add
`images: ["social.png"]` only if you also export that file (see "Writing a
post" in `README.md`), otherwise leave the line out. A rewrite of a published
post keeps its `date` and sets `lastmod` to today.

Right after the front matter, before `## Background`, put one plain paragraph
starting `**TL;DR:**`: the problem and the fix in one or two sentences, no
code.

Sections, in this order:

| Section | STAR | Holds |
| --- | --- | --- |
| `## Background` | Situation | Who the author was and what they ran. 4 to 6 lines. |
| `## Issue` | Task | The incident or problem, with its numbers, and the first thing the author tried. |
| Why the obvious fix failed | Action | Optional. The approach that did not work, and the exact reason. |
| The solution | Action | The minimal snippet, what each non-obvious line does, then how to check it works. |
| How to do it now | Action | Only when the platform has since added a native way. |
| What it does not do | Result | Limits and failure modes, short. |
| `## Conclusion` | Result | 3 to 5 bullets: the takeaways a reader keeps. |
| `## Links` | | Official docs. Always the last section. |

**Background** for a story from a job comes from `data/cv.yaml`: find the
experience entry and take the role, the scale figures and the stack from its
`highlights`. Do not name the employer unless the author asks; describe it
("a large retail group"). For a personal setup (dotfiles, home tooling),
describe that setup with its numbers ("three identities across 40 repos on
two laptops"); ask for them in the grilling round.

**Why the obvious fix failed** is a section only when something was really
tried and failed. Otherwise give the naive approach one sentence in Issue.

**Numbers** follow Google XYZ where the story has them: accomplished X, as
measured by Y, by doing Z. "Ten executors wrote up to 1 TB each onto a few
nodes" beats "a job used a lot of disk". Use it in Issue and Conclusion. If
the author gave no number for the result, do not invent one.

**Checking it works.** When there is something to run, end the solution with
one command that proves the fix and its trimmed expected output.

**Conclusion** bullets state takeaways only. Caveats and migration chores
stay in the body.

**Title** names the tool and the problem in words a reader would search for,
about 70 characters at most, no clickbait.

## Process

The only skill this process uses is `devkit:diagram`, through the
`diagram-drawer` agent. Don't load another writing, diagram or review skill. The one
exception is the project's own `test-site`, which `CLAUDE.md` requires after
every content change.

1. **Read the sources.** The notes, the real file in the other repo, and one
   existing post for voice. Read `data/cv.yaml` for the Background.
2. **Check the facts before writing.** See the checklist below.
3. **Redact.** In every snippet and sentence, replace internal hostnames,
   IPs, account and project IDs, bucket and registry names, namespaces and
   any secret with neutral placeholders (`example.com`, `my-namespace`).
4. **One grilling round** (`AskUserQuestion`), all questions at once:
   - the title, as three variants with a recommendation
   - every fact only the author knows (how it failed, what caused it, how
     they deploy, what was tried first, the numbers of a personal setup)
   - any decision the fact check opened up (for example, show the deprecated
     API, the new one, or both)
   - the list of redactions, so the author can confirm nothing internal is
     left
5. **Write the draft**, then read it once more against "Style the author asked
   for" and cut what sounds generated.
6. **Draw the diagrams**, see "Diagrams" below.
7. **Verify** with the `test-site` skill, including its visual review of the
   post. In a fresh worktree the theme is missing and every shortcode fails:
   run `git submodule update --init`.
8. **Review loop.** `mcp__plannotator__plannotator` with `action: annotate`,
   `gate: true`, target the `index.md`. End the turn. When feedback arrives,
   apply every comment, run `test-site` again, reopen, and say what changed.
   Repeat until the message says Approved.
9. **Commit only when asked**, as `content: publish "<title>"`. Push is
   blocked for Claude.

A change to a published post, even one sentence or one diagram, also goes
through step 7. The post list, home page, RSS, search and tag pages are built
from the front matter: never edit them by hand, but a new title, date,
description or tag changes all of them, so the check has to run.

## Diagrams

A diagram has to explain something the text cannot say as fast. If a table or
two sentences do it, skip the diagram.

1. **Evaluate the article first.** List each diagram with the one thing a
   reader must understand from it, and what suits it:

   | Tool | Good at | Weak at |
   | --- | --- | --- |
   | draw.io | exact architecture, request flows, before and after, dense labels | looks formal; a white box in dark mode |
   | Excalidraw | mental models, concepts, timelines, small worked examples | handwritten labels get hard to read on a phone; a white box in dark mode |
   | SeeCode | motion or steps that explain the idea, dark mode | fixed layouts tend to lose detail; beige box on the white page |

2. **Draw every diagram in all three tools**: three `diagram-drawer` agents in
   parallel, one per tool, each with the full list of briefs and its own output
   directory outside the repo. Always name that agent type. A general agent may
   run on a much more expensive model. If the author already chose a tool, draw
   only in that one.
3. **Compare them yourself.** Open every version and check the facts against
   the text, arrow by arrow: the drawing agent has returned reversed arrows and
   reported them as correct. Judge in this order: is it correct, does the idea come across in
   five seconds, can it be read on a phone, does it fit the page.
4. **Recommend, then ask.** Put all versions into the draft under labels
   ("A. SeeCode", "B. Excalidraw", "C. draw.io") so the author sees them on the
   real page. Give a table with the best version of each diagram and why, and
   one recommendation for the whole article:
   - **One tool per article is the default**, because readers compare the
     diagrams with each other. A good idea from a losing version is redrawn in
     the winning tool.
   - Recommend a second tool when one part does a different job, for example a
     concept sketch before an exact architecture, or one diagram that needs
     motion. Say which section and why.
   - More than two needs a strong reason, stated to the author.

   The author decides (`AskUserQuestion`). Do not choose for them.
5. **Clean up.** Delete the losing files, the A/B/C labels and unused sources.
   Every file left in the post directory or added to `static/diagrams` must be
   used by the post, except the `.excalidraw` source of a diagram in use.

Where the files go:

- draw.io and Excalidraw: next to `index.md`, as
  `![alt text](name.drawio.svg)`. Keep `name.excalidraw` beside its SVG.
- SeeCode: `static/diagrams/<post>-<name>.html`, embedded with
  `{{< seecode src="diagrams/<file>.html" title="..." ratio="16/9" >}}`.

Put one sentence before a diagram saying what it shows. The alt text (or
`title`) tells the whole story of the picture to somebody who cannot see it.

## Fact checklist

Each of these was a real error in a past draft.

- **"X cannot do Y."** Search the current upstream docs for a native feature
  before building the post on that claim. Platforms move: a limit that was
  real when the author solved the problem may be gone. If it is gone, keep
  the story in the past tense and add a "how to do it now" section with the
  native snippet.
- **Version statements.** Say when a feature first appeared and when it
  became stable ("since 1.29, stable since 1.33"). Do not shorten that to
  the version where it turned on by default.
- **The version the author runs.** Read it from the source repo (chart
  dependency version, then the `appVersion` inside the vendored chart
  archive). Then check whether the API in the snippet is deprecated or
  removed in a later release.
- **Mechanism claims.** Every sentence about how a system behaves ("raising
  the weight makes it stronger", "the template is read before the ID
  exists") needs a doc behind it. If there is none, cut the sentence.
- **Cause of the incident.** If the notes do not say why it happened, ask in
  the grilling round. Do not leave a gap a reader will ask about.
- **How the author works.** Do not assume `kubectl apply`, restarts, or any
  workflow. The CV entry usually says (Argo CD, GitOps); otherwise ask.
- **Alternatives a reader will raise.** Name the obvious other tool for the
  job and give one sentence on why it was not enough.
- **Code never run.** A port or rewrite that was not run in a cluster is
  labelled as untested in the post.

## Snippets

- Start from the author's real file and delete: Helm templating, labels,
  annotations, defaults, and every setting outside the post's topic.
- Do not add a setting back to explain it. If the author removes a line in
  review, remove its explanation too.
- In YAML, write every list or object with more than one item in block style.
  Only one-item values may stay inline: `kinds: [Pod]`,
  `metadata: {name: web}`.
- Say in one sentence what was left out of the real file.
- State once which versions the snippet ran on ("Spark 3.5, Kyverno 1.12,
  Kubernetes 1.30").
- Every code block has a language tag (`yaml`, `bash`, `java`).

## Style the author asked for

- First person, plain sentences, no em dashes.
- No "not X but Y" contrasts, staged openers, one-line closers, lists of three
  for rhythm, sales words or inflated claims.
- Bold a few phrases that carry the point of a section (a figure, the root
  cause, the main benefit). About one per section, none in headings.
- Say what was tried first, even when it failed.
- Stay on the post's topic. When a paragraph starts teaching how the
  underlying platform works, cut it to two sentences and link the official
  docs.
- Images get alt text. Notes and warnings go in `{{< alert >}}`.
  In an alert, write a link to a section of the same post with its full path,
  `/posts/<slug>/#section`: a bare `#section` points at the home page there.
