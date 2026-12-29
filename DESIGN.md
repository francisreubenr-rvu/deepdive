# DeepDive design system

A marked-up paperback. Research is reading with a pen in your hand, so the interface is warm paper, black ink, one ballpoint blue, and a yellow highlighter that means exactly one thing: this passage was found on the page it cites.

## Principles

1. The highlighter is the one memorable element. It marks quoted evidence that passed the check, and nothing else. Never a button, a heading or a decoration.
2. The task comes first. On a 1160 x 760 window, the subject field and the Run button are both visible without scrolling.
3. Say each thing once. No panel exists to fill space, and an empty state says what to do next.
4. Show state honestly: what is running, which provider, what it has used, what was left out and why.

## Colour

| Token | Value | Role |
|---|---|---|
| --paper | #F4EDDD | Window ground, with a 24px grid of --grid lines |
| --grid | rgba(74, 58, 28, .055) | Grid lines. Ground only, never on a sheet |
| --sheet | #FFFDF6 | Forms, reports, rows |
| --shade | #EAE1CC | Selected rows, table heads, tracks |
| --ink | #211E19 | Text, borders of controls |
| --ink-2 | #5A5345 | Secondary text |
| --rule | #D3C8B0 | Dividers |
| --blue | #1C3F9E | Links, primary button, selection, focus ring |
| --marker | #FFE36E | Evidence that passed the check |
| --red | #A3241B | Errors and destructive actions |
| --amber | #7A4E00 | Estimated, partial, waiting |

No green, no violet, no gradients, no blurred shadows, no dark panels. State is never shown by colour alone.

## Type

System fonts that ship with macOS, so nothing is downloaded or bundled.

| Role | Face | Size / line |
|---|---|---|
| Screen title | Charter 700 | 30 / 1.15 |
| Section title | Charter 700 | 20 / 1.25 |
| Reading text | Charter 400 | 17 / 1.6, at most 68 characters |
| Interface text, labels, buttons | Charter 400 and 700 | 15 / 1.4 |
| Figures, model names, addresses, times, counts | ui-monospace, SF Mono, Menlo | 13 / 1.45 |

Stack: `Charter, 'Iowan Old Style', Georgia, serif`. Mono is for machine facts only, never for ordinary labels. Sentence case everywhere. No label above a title. Nothing under 13px.

## Shape and controls

- Radius 4px on controls and sheets. One radius.
- Buttons are physical keys: 1.5px ink border, a hard 0 3px 0 ink edge, no blur. Pressed: moves down 3px and the edge disappears. Primary is blue with white text; secondary is sheet with ink text; destructive has red text and edge. A quiet action is an underlined link.
- One primary button on a screen.
- Fields: sheet ground, 1.5px ink border, label above, help below, error below in red with a word, not only a colour. Height 44px.
- Focus: 3px blue outline, 2px offset, on everything that can be focused.
- Sheets have a 1px rule border and no shadow. No sheet inside a sheet: divide with rules.

## Layout

Header 56px: wordmark, three sections, Settings. Content at most 1080px, 32px gutters, 16px on a phone. Spacing 4, 8, 12, 16, 24, 32, 48.

Research, 1160 wide:

    What should DeepDive research?
    +-- request ------------------+  +-- this run (sticky) ---+
    | [Company|Lead|Market|Tech]  |  | 1 Groq   gpt-oss-120b  |
    | Company  [______________]   |  | 2 DeepSeek             |
    | What matters most [______]  |  | Search   Tavily        |
    |          [______________]   |  | Up to 12 calls, 8 srch |
    | > Website, market, pages    |  | [ ] I approve ...      |
    | > Limits                    |  | [ Run research ]       |
    +-----------------------------+  +------------------------+
    Recent reports: rows, only when there are any

With no usable provider, the right side becomes the setup: choose a provider, get a key, save it in Settings, test it. That is a real sequence, so it is numbered. Below 860px the run sheet follows the request.

Reports: one list of rows (subject, type, date, state), search above it, no cards. Report: a reading column with contents beside it on wide windows; quoted evidence is highlighted and one click from its source. Running: stage, provider, calls used, a short log, Stop. A failure says what happened and what to do.

Workspace: tabs. Providers is one ordered list, one compact row each: position, name, key state, model, use, test, with details opening in the row. Each provider appears once.

## Motion

Only in answer to an action: 120ms press, 160ms for a row that opens. A running report may show one quiet progress bar. Nothing moves under reduced motion.
