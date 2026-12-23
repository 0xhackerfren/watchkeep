# WATCHKEEP website

Static marketing site for WATCHKEEP. No build step, no dependencies to
install. Three.js loads from a CDN with an import map.

## Deploy on Vercel (GitHub connected)

1. Push this repository to GitHub.
2. In Vercel: Add New Project, import this repository.
3. Set **Root Directory** to `web`.
4. Framework Preset: **Other**. Build Command: leave empty (or `null`).
   Output Directory: leave default (the root directory itself).
5. Deploy. Every push to the connected branch redeploys automatically.

The `vercel.json` at the repository root is a safety net: if the project is
ever created with the repository root as Root Directory instead, Vercel
still serves this folder via `outputDirectory`.

## Scroll motion

GSAP + ScrollTrigger and Lenis load from CDN, progressive enhancement only:

One fixed Three.js castle fills the viewport behind the page. A single
scrubbed progress value (0 to 1 across the whole page) walks a
CatmullRomCurve3 camera through it, with a second curve for the look-at
target, fed to the scene via `window.__setJourneyProg`:

- Top of page: approach along the south road to the gatehouse.
- Capabilities: through the gate into the outer ward, past the great hall.
- Quickstart and safety: across the ward, armory side.
- Autonomy: to the keep door, then up the exterior spiral stair, looking
  along the climb.
- Bottom (CTA): the top of the keep, looking south over the walls and the
  animated horde of AI attackers massing on the field below.
- The battle is the product story: defenders man the south wall firing
  arrows, catapults loose flaming shot, and the horde carries enemy
  standards named for the problems WATCHKEEP solves (drift, silent
  failures, rogue changes, secret sprawl).
- Section words ride into the scene on heraldic banners and carved
  tablets along the journey, so the text layer and the world agree.

Fog hides the far side until the camera nears it. Reveals are batched
fade-up staggers, ghost words parallax scrubbed, plus a marquee and a top
progress bar. `prefers-reduced-motion` or any CDN failure leaves static
content over a still opening view.

## Local preview

```powershell
.venv\Scripts\python.exe -m http.server 8000 --directory web
```

Then open http://localhost:8000 in a browser.

## Brand

- Name: WATCHKEEP, always one word, all caps in display type.
- Sigil: a battlement-crowned shield bearing the watchful eye.
- Tagline: "The model plans. Deterministic code acts."
- Colors: midnight `#070b12`, steel blue `#6ea8e8`, stone greys,
  ash `#93a5b8`, torch amber `#ffb454` (small doses only).
- Type: Cinzel for display (inscribed capitals), a clean grotesque for
  body, IBM Plex Mono for labels and the terminal.
- Theme: the modern keep. Castle sections name the journey stops: outer
  walls, outer ward, great hall, armory, the ascent, the parapet.
- Voice: terse, factual, no hype words that the code cannot back up.
  UNKNOWN is never healthy. Every claim on the page maps to something in
  the repository.

## Rules for this folder

- Generic copy only. No site-specific values, hostnames, addresses, VM IDs
  or people. The public scrub gate covers this tree once `web/*` is in the
  sync allowlist.
- No em dashes.
- Keep it dependency free at deploy time: CDN scripts only, no bundler.
