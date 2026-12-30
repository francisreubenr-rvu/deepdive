# DeepDive design system

A cut-paper sea. The owner supplied four references on 29 December 2026 (Craft, Duna, Snip, Terra) and they agree: torn paper in layers, a landscape across the top, a cream ground, a large calm serif headline, plain sans text, black pill buttons, and soft coloured paper cards held with tape. DeepDive's own version is the sea in cross-section: sun and headland above the waterline, torn blue sheets getting deeper below it. The deeper you go in the page, the closer you are to the evidence.

## Principles

1. The collage is the one memorable thing. It is large on Research, a shallow strip on the other screens, and absent beside text that has to be read. Everything around it is quiet.
2. The task comes first. On a 1160 x 760 window, the subject field and the Run button are both visible without scrolling, on a paper sheet that overlaps the collage.
3. The yellow highlighter still means exactly one thing: this passage was found on the page it cites. No decoration uses that yellow. The collage's ochre is browner on purpose.
4. Paper is real material: grain, an irregular torn edge with a pale fibrous lip, a soft shadow falling down and to the right. Never a zigzag, a sine wave or a CSS polygon standing in for a tear.
5. Say each thing once. Show state honestly: what is running, which provider, what it used, what was left out and why.

## Colour

| Token | Value | Role |
|---|---|---|
| --paper | #F5F1E8 | Window ground, with faint paper grain. No grid |
| --sheet | #FFFDF8 | Forms, reports, rows |
| --shade | #EBE4D4 | Selected rows, table heads, tracks |
| --ink | #1F2124 | Text, primary buttons |
| --ink-2 | #55565A | Secondary text |
| --rule | #DDD5C4 | Dividers |
| --blue | #2B5C94 | Links, selection, focus ring, progress |
| --marker | #FFE36E | Evidence that passed the check, nothing else |
| --red | #A3341F | Errors and destructive actions |
| --amber | #7D5200 | Estimated, partial, waiting |

Collage papers, used only in artwork and card grounds: sky #EFE3CF, sun #C9683F, ochre #DDA23A, sea #7FA9CF, #4C80B4, #2F6199, #1F4470, olive #59684A (one headland, never a scheme), kraft #C09A72. Card tints: sand #F0E6D3, sky #D5E2EF, sage #DAE2D0, clay #F2DACB. No violet, no glow, no gradients in the interface; artwork may shade.

## Type

System fonts that ship with macOS, so nothing is downloaded or bundled.

| Role | Face | Size / line |
|---|---|---|
| Research headline | New York (ui-serif), 500 | 46 / 1.06, tracking -.02em, two lines at most |
| Screen and report title | New York, 500 | 34 / 1.12 |
| Section title | New York, 600 | 21 / 1.25 |
| Report reading text | New York, 400 | 17 / 1.62, at most 68 characters |
| Interface text, labels, buttons | Avenir Next, 400, 500 and 600 | 15 / 1.45 |
| Figures, model names, addresses, times, counts | ui-monospace, SF Mono, Menlo | 13 / 1.45 |

Stacks: `ui-serif, 'New York', Charter, Georgia, serif` and `'Avenir Next', Avenir, -apple-system, sans-serif`. Mono is for machine facts only. Sentence case everywhere. No label above a title. Nothing under 13px.

## Shape and controls

- Buttons are pills, 40px high. Primary is ink with paper text; secondary is sheet with a 1px ink-2 border; destructive has red text and border. Pressed: 1px down. A quiet action is an underlined link. One primary button on a screen.
- Fields: sheet ground, 1px #8F897C border, radius 10px, height 44px, label above, help below, error below in red with a word.
- Sheets: torn on the edge that meets artwork, otherwise radius 14px, with one soft shadow (0 1px 2px, 0 10px 28px, ink at .06 and .08). No sheet inside a sheet: divide with rules.
- Tape marks a chosen or pinned thing: the selected research type, and nothing else.
- Focus: 3px blue outline, 2px offset, on everything that can be focused.

## Artwork

Made by `scripts/make_art.py` in this repository, from noise and layered sheets, so it is ours and can be regenerated. Shipped as WebP in `backend/public/art`, under 700 KB in total. Always decorative (empty alt or a CSS background). Nothing in it may look like a chart or a fact. The PDF and print views leave it out.

## 3D charts

Every report opens with "At a glance": isometric SVG drawn by `backend/public/charts3d.js`, with no library, animation or WebGL, so it prints sharp.

| Chart | Report | Drawn only when |
|---|---|---|
| What is known about each company | Company | A fact is matched or estimated |
| Money figures, as reported | Company | An observation has a US dollar amount |
| Where competitors overlap | Company | A competitor has a fit score |
| What each section rests on | Technical, lead magnets, market size, verification | A section has rows |
| Market size ranges | Market size | A row has a low, a high and a unit |
| Amount per buyer (terrain) | Guesstimate only | The scenario has a budget in US dollars |

- Only the report's records are drawn. A missing value is an empty tile or no chart, never a zero bar. The terrain is the one continuous surface and says it is arithmetic.
- Height is proportional. Amounts more than 50 times apart use a log scale, and the caption says so. Different units are never added; market size units each have their own scale.
- Tones are collage papers in three shades: deep sea for found in a source, ochre for estimated, sea for partial, warm red to sand for the terrain. State also differs by height or dashed outline, so black and white reads.
- Each chart has direct labels, a title and accessible name, and a closed "Values" table with the exact numbers. Two layouts: wide (also used on paper) and, below 600px, narrow.

## Layout

Header 60px on paper: wordmark, three sections, Settings as a pill. Content at most 1080px, 32px gutters, 16px on a phone. Spacing 4, 8, 12, 16, 24, 32, 48.

Research, 1160 wide:

    header
    ~~~~ collage, full width, about 300px: sky, sun, headland, torn sea ~~~~
      What should DeepDive research?            (headline on the sky paper)
      +-- torn sheet: request --------+  +-- torn sheet: this run ---+
      | [card][card][card][card] type |  | route, limits, consent    |
      | Company  [________________]   |  | ( Run research )          |
      | What matters most [_______]   |  +---------------------------+
      +-------------------------------+
    Recent reports on plain paper, then a kraft seabed footer strip

With no usable provider, the right side becomes the setup: choose a provider, get a key, save it in Settings, test it. That is a real sequence, so it is numbered. Below 860px the run sheet follows the request.

Reports: one list of rows (subject, type, date, state), search above it, no cards. Report: a reading column with contents beside it on wide windows; quoted evidence is highlighted and one click from its source. Running: stage, provider, calls used, a short log, Stop. A failure says what happened and what to do.

Workspace: tabs. Providers is one ordered list, one compact row each: position, name, key state, model, use, test, with details opening in the row. Each provider appears once.

## Motion

Only in answer to an action: 120ms press, 160ms for a row that opens. A running report may show one quiet progress bar. Nothing moves under reduced motion.
