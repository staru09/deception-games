# Game card previews

**Why:** a visitor should see what each game looks like before they click Play.

**What:** every game card on the home page has a "▶ Preview" chip in its art panel. While the mouse is on the
chip (and then anywhere over the panel), a short silent loop of a real recorded game plays in the panel. On touch
screens a tap on the chip starts or stops it; the rest of the card still opens the game. Keyboard: focus the chip,
Enter or Space toggles. Nothing downloads until someone previews.

**Approaches:** (A, picked) recordings of real AI games from the saved replays; (B) animated sketches of the
card emblem: lighter, but not the real game; (C) clips the owner makes by hand.

**How:**
- `scripts/record_previews.py` starts a throwaway loopback server (no API key, empty web data dir, a made-up
  admin so the admin-only replays open), records each replay at 16x from about a third of the way in, and trims
  10 s to a silent H.264 MP4 (720 px wide, ~100-300 KB) with ffmpeg. Which saved game each clip uses is in `CLIPS`.
- Clips live in `frontend/previews/<game>.mp4` and are committed. Re-run the script when a game's screen changes.
- `dashboard.js` `addPreview` adds the chip and creates the `<video>` on first use; `dashboard.css` lays it over
  the panel with `object-fit: cover`.

**Not done:** sound, per-device clips, regenerating clips automatically.
